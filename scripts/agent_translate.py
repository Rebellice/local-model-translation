#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""agent_translate.py — agent 亲自翻译的结构化交接脚本（不调用任何本地模型）。

翻译与语义校对全部由 AI agent 完成。本脚本只做机械活：

    prepare   读 _tmp/content.json → 分块、注入术语 → 出
              _tmp/agent_work/plan.json（agent 要翻的全部任务）
              + 每块一个待翻文件（_tmp/agent_work/tasks/<id>.txt）
    ingest    读 _tmp/agent_work/outputs/<id>.txt → 合并分块 →
              实体还原 → 算 flags → 写 _tmp/zh.json / translate_report.json /
              .translate_cache.json
    status    看进度（多少条已翻、还差哪些 id）

agent 的工作流：
    1. python agent_translate.py prepare --workspace <ws> [--mode full]
    2. 逐个读 _tmp/agent_work/tasks/*.txt，按文件头部的术语与规则翻译，
       把译文写到 _tmp/agent_work/outputs/<同名>.txt（UTF-8，只写译文）
    3. python agent_translate.py ingest --workspace <ws>
    4. python refine.py --workspace <ws>          （出精修清单，纯脚本）
    5. python qa_agent.py --workspace <ws>        （出校对任务，agent 校对后 ingest）
    6. run_all.py --from build --to qa            （组装 + 内联 + 断言）

特性：分块、缓存、断点续传、确定性 flags。无第三方依赖，也不调用任何模型——翻译由 agent 完成。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import normalize as nz  # noqa: E402

HERE = Path(__file__).resolve().parent
SKILL_DIR = HERE.parent
CONFIG_PATH = SKILL_DIR / "assets" / "config.json"

# 需要翻译的 item 类型；ref 是参考文献，按原文保留不译（reftitle 只译题名）
TRANSLATABLE = {"h1", "h2", "h3", "h4", "p", "fig", "tab", "qt", "list", "note", "reftitle"}

_TAG_RE = re.compile(r"<[^>]{1,80}>")

_ENTITY_FIX = {
    "&lt;": "<", "&gt;": ">", "&quot;": '"', "&#39;": "'",
    "&nbsp;": " ", "&amp;": "&",
}


# ---------------------------------------------------------------- 基础

def load_json(path: Path, default=None):
    if not path.exists():
        return default
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def save_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    tmp.replace(path)


def sha1(*parts: str) -> str:
    h = hashlib.sha1()
    for p in parts:
        h.update(p.encode("utf-8"))
        h.update(b"\x1f")
    return h.hexdigest()


def log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)


def load_config() -> dict:
    if not CONFIG_PATH.exists():
        sys.exit(f"[FATAL] 找不到配置文件: {CONFIG_PATH}")
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


# ---------------------------------------------------------------- 文本处理

def strip_inline(s: str) -> str:
    """送翻译前剥掉行内 HTML 标签（agent 不该模仿标签输出）。"""
    return _TAG_RE.sub("", s or "")


def clean_translation(s: str) -> str:
    """还原 agent 误输出的 HTML 实体（顺序：先尖括号类，最后 &）。"""
    if not s:
        return s
    for ent in ("&lt;", "&gt;", "&quot;", "&#39;", "&nbsp;"):
        s = s.replace(ent, _ENTITY_FIX[ent])
    s = s.replace("&amp;", "&")
    return s


def numbers_core(text: str) -> set[str]:
    """数字集合，只取每个数字 token 的底数（剥上标、剔 2D/3D）。"""
    t = re.sub(r"<sup>.*?</sup>", " ", text or "", flags=re.DOTALL)
    t = re.sub(r"\b[23]D\b", " ", t, flags=re.IGNORECASE)
    out: set[str] = set()
    for tok in nz.numbers_in(t):
        m = re.match(r"^(\d+(?:[.,]\d+)?)", tok)
        if m:
            out.add(m.group(1).replace(",", "."))
    return out


# ---------------------------------------------------------------- 术语

def load_glossary(path: Path | None) -> list[dict]:
    if not path or not path.exists():
        return []
    data = load_json(path, {}) or {}
    entries = data.get("entries", data if isinstance(data, list) else [])
    out = []
    for e in entries:
        en = (e.get("en") or "").strip()
        zh = (e.get("zh") or "").strip()
        if not en or not zh:
            continue
        out.append({
            "en": en,
            "zh": zh,
            "mode": e.get("mode", "translate"),   # keep | translate
            "case": e.get("case", "insensitive"),
        })
    # 长词优先，避免 `membrane` 抢在 `basement membrane` 之前命中
    out.sort(key=lambda x: len(x["en"]), reverse=True)
    return out


def terms_in(text: str, glossary: list[dict], limit: int) -> list[dict]:
    """挑出这段英文里真正出现的术语，长词优先、互不重叠。"""
    if not glossary:
        return []
    remaining = text
    hits: list[dict] = []
    for term in glossary:
        if len(hits) >= limit:
            break
        pat = re.escape(term["en"])
        if len(term["en"]) <= 4:
            pat = r"\b" + pat + r"\b"
        flags = 0 if term.get("case") == "sensitive" else re.IGNORECASE
        m = re.search(pat, remaining, flags)
        if m:
            hits.append(term)
            remaining = remaining[:m.start()] + " " * (m.end() - m.start()) + remaining[m.end():]
    hits.sort(key=lambda t: text.lower().find(t["en"].lower()))
    return hits


def render_term_block(terms: list[dict]) -> str:
    return "\n".join(f"{t['en']} 翻译成 {t['zh']}" for t in terms)


def render_task_file(item_id: str, itype: str, chunk_no: int, n_chunks: int,
                     terms: list[dict], piece: str) -> str:
    """一个待翻块 = 一个 txt 文件。头部是给 agent 的指令，正文是英文。"""
    head = [
        f"# id={item_id}  type={itype}  chunk={chunk_no}/{n_chunks}",
        "# 任务：把下方英文翻译成简体中文。规则：",
        "#   1) 只输出译文本身，不要任何解释、不要 markdown 代码块、不要重复本头部。",
        "#   2) 数字、单位符号（um、mL、h、μL）、统计量（P、n、±SD、SEM）一律照录，",
        "#      不要把单位译成中文（不要写「微米」「毫升」）。",
        "#   3) 专有名词（基因/蛋白/细胞系/软件/数据库名）保留英文。",
        "#   4) 科学计数法保留上标形式（如 5 × 10⁶），不要写成 5 × 106。",
        "#   5) 译文必须覆盖英文的全部句子，不得省略或用「……」截断。",
    ]
    if terms:
        head.append("# 术语参照（英 翻译成 中）：")
        head.append("# " + "\n# ".join(render_term_block(terms).splitlines()))
    head.append("")
    head.append(piece)
    return "\n".join(head)


def build_prompt(text: str, terms: list[dict], mode: str) -> str:
    """等价指令的紧凑版（--dry-run 用，与任务文件头部同规则）。"""
    body = ("将以下文本翻译为中文。只输出译文，不要补充解释。"
            "原文里的数字、单位符号（如 um、mL、h、μL）、统计量（P、n、±SD）一律保持原样，"
            "不要把单位翻译成中文（不要写「微米」「毫升」）：")
    if mode == "none" or not terms:
        return f"{body}\n\n{text}"
    return (
        "参考下面的翻译：\n"
        f"{render_term_block(terms)}\n\n"
        f"{body}\n\n{text}"
    )


# ---------------------------------------------------------------- flags

def compute_flags(en: str, zh: str, terms: list[dict], qcfg: dict) -> list[str]:
    """确定性质量判据。返回命中的 flag 名单，空列表表示通过。"""
    flags: list[str] = []
    if not zh.strip():
        return ["empty"]
    if len(en) > 80 and nz.cjk_ratio(zh) < float(qcfg.get("cjk_min_ratio", 0.10)):
        flags.append("empty")

    ratio = nz.char_ratio(en, zh)
    lo, hi = qcfg.get("char_ratio_range", [1.2, 2.6])
    if len(en) >= 60 and (ratio < lo or ratio > hi):
        flags.append("len_ratio")

    if nz.ngram_coverage(en, zh, int(qcfg.get("echo_ngram", 8))) > float(qcfg.get("echo_threshold", 0.6)):
        flags.append("echo")

    if en.rstrip().endswith((".", "!", "?")) and not nz.has_terminal_punct(zh) and ratio < 0.25:
        flags.append("truncated")

    if nz.english_run_max(zh) > int(qcfg.get("english_run_max", 8)):
        flags.append("lang_mix")

    for t in terms:
        if t.get("mode") != "keep":
            continue
        if t["en"].lower() in en.lower():
            if t["en"].lower() not in zh.lower() and t["zh"] not in zh:
                flags.append("term_missing")
                break

    miss = numbers_core(en) - numbers_core(zh)
    if miss:
        flags.append("num_missing")

    leads = re.findall(r"(?:^|\n)\s*(\d+(?:\.\d+)*)[.、)]", zh)
    if len(leads) >= 2:
        flags.append("merged")

    return flags


# ---------------------------------------------------------------- prepare

def prepare(ws: Path, mode: str, glossary_path: Path | None,
            limit: int, force: bool) -> int:
    cfg = load_config()
    tcfg = cfg["translate"]
    gcfg = cfg["glossary"]

    content_path = ws / "_tmp" / "content.json"
    if not content_path.exists():
        sys.exit(f"[FATAL] 找不到 {content_path}，先跑 parse_pdf.py 或 parse_jats.py")

    content = load_json(content_path, {})
    items = content.get("items", [])
    if not items:
        sys.exit("[FATAL] content.json 里没有 items")

    glossary = load_glossary(glossary_path)
    log(f"[INIT] mode={mode} items={len(items)} glossary={len(glossary)}")

    todo = [it for it in items if it.get("type") in TRANSLATABLE and it.get("en", "").strip()]
    if limit:
        todo = todo[:limit]

    zh_path = ws / "_tmp" / "zh.json"
    existing: dict = {} if force else (load_json(zh_path, {}) or {})
    cache: dict = {} if force else (load_json(ws / "_tmp" / ".translate_cache.json", {}) or {})
    pending = [it for it in todo if it.get("id") not in existing]
    log(f"[PLAN] 待翻 {len(pending)} / 总 {len(todo)}（已有译文 {len(todo) - len(pending)}）")

    work = ws / "_tmp" / "agent_work"
    tasks = work / "tasks"
    outs = work / "outputs"
    tasks.mkdir(parents=True, exist_ok=True)
    outs.mkdir(parents=True, exist_ok=True)

    chunk_cfg = tcfg.get("chunk", {})
    max_terms = int(gcfg["max_terms_per_prompt"] if mode == "full"
                    else gcfg["slice_terms_per_prompt"])

    plan: dict = {"mode": mode, "total": len(todo), "pending": len(pending),
                  "tasks": {}, "glossary": str(glossary_path) if glossary_path else None}
    n_task = 0
    for it in pending:
        iid = it["id"]
        plain = strip_inline(it.get("en", ""))
        cache_key = sha1(mode, plain,
                         "|".join(f"{t['en']}={t['zh']}"
                                 for t in (glossary if mode != "none" else [])))
        if cache_key in cache:
            # 缓存命中：直接写回 zh.json，不用 agent 再翻
            existing[iid] = cache[cache_key]
            plan["tasks"][iid] = {"chunks": [], "cached": True}
            log(f"[CACHE] {iid} 命中缓存，直接复用")
            continue
        terms = terms_in(plain, glossary, max_terms) if mode != "none" else []
        pieces = nz.chunk_text(
            plain,
            max_chars=int(chunk_cfg.get("max_chars", 1500)),
            min_chars=int(chunk_cfg.get("min_chars", 900)),
            hard_max=int(chunk_cfg.get("hard_max_chars", 2400)),
        )
        chunk_names = []
        for k, piece in enumerate(pieces, 1):
            name = iid if len(pieces) == 1 else f"{iid}_c{k}"
            (tasks / f"{name}.txt").write_text(
                render_task_file(iid, it.get("type", ""), k, len(pieces), terms, piece),
                encoding="utf-8")
            chunk_names.append(name)
            n_task += 1
        plan["tasks"][iid] = {"chunks": chunk_names, "cached": False,
                              "terms": [t["en"] for t in terms], "type": it.get("type")}

    save_json(ws / "_tmp" / "zh.json", existing)   # 缓存命中的先落盘
    save_json(work / "plan.json", plan)
    log(f"[DONE] 任务文件 {n_task} 个 → {tasks}")
    log(f"[NEXT] agent 逐个翻译 {tasks}\\*.txt，译文写到 {outs}\\<同名>.txt，"
        f"然后跑 ingest")
    return 0


# ---------------------------------------------------------------- ingest

def ingest(ws: Path, qcfg: dict, glossary_path: Path | None, force: bool) -> int:
    work = ws / "_tmp" / "agent_work"
    plan_path = work / "plan.json"
    if not plan_path.exists():
        sys.exit(f"[FATAL] 找不到 {plan_path}，先跑 prepare")
    plan = load_json(plan_path, {})
    tasks = plan.get("tasks") or {}
    if not tasks:
        sys.exit("[FATAL] plan.json 里没有任务，先跑 prepare")

    outs = work / "outputs"
    content = load_json(ws / "_tmp" / "content.json", {})
    items = {i["id"]: i for i in content.get("items", [])}
    glossary = load_glossary(glossary_path)
    max_terms = int((load_config().get("glossary") or {}).get("max_terms_per_prompt", 40))
    cache_path = ws / "_tmp" / ".translate_cache.json"
    cache = {} if force else (load_json(cache_path, {}) or {})

    zh_path = ws / "_tmp" / "zh.json"
    existing: dict = {} if force else (load_json(zh_path, {}) or {})
    report: dict = {}
    failed: list[str] = []
    done = 0

    for iid, spec in tasks.items():
        if spec.get("cached"):
            continue
        chunk_names = spec.get("chunks") or []
        if not chunk_names:
            failed.append(iid)
            log(f"[FAIL] {iid}: plan 里没有块")
            continue
        parts = []
        missing = False
        for name in chunk_names:
            p = outs / f"{name}.txt"
            if not p.exists():
                missing = True
                log(f"[MISS] {iid}: 缺 {name}.txt")
                break
            parts.append(p.read_text(encoding="utf-8", errors="replace").strip())
        if missing or not parts:
            failed.append(iid)
            continue
        zh = clean_translation("\n".join(parts))
        it = items.get(iid, {})
        plain = strip_inline(it.get("en", ""))
        cache_key = sha1(plan.get("mode", "full"), plain,
                         "|".join(f"{t['en']}={t['zh']}"
                                 for t in terms_in(plain, glossary, max_terms)))
        cache[cache_key] = zh
        existing[iid] = zh
        terms_hit = spec.get("terms") or []
        hit_terms = [t for t in glossary if t["en"] in set(terms_hit)]
        # 题名是短句：长度比 / 数字断言不适用于它，别让它污染 refine 队列
        fl = ([] if it.get("type") == "reftitle"
              else compute_flags(it.get("en", ""), zh, hit_terms, qcfg))
        report[iid] = {
            "type": it.get("type"),
            "chars_en": len(it.get("en", "")),
            "chars_zh": len(zh),
            "char_ratio": round(nz.char_ratio(it.get("en", ""), zh), 3),
            "chunks": len(chunk_names),
            "cached": False,
            "terms": terms_hit,
            "flags": fl,
            "translator": "agent",
        }
        done += 1
        log(f"[{done}] {iid} {len(it.get('en', ''))}->{len(zh)}ch flags={fl or '-'}")

    save_json(zh_path, existing)
    old_report = load_json(ws / "_tmp" / "translate_report.json", {}) or {}
    old_report.update(report)
    save_json(ws / "_tmp" / "translate_report.json", old_report)
    save_json(cache_path, cache)

    hit = sum(1 for r in report.values() if r["flags"])
    log(f"[DONE] 收 {done} 条 / flags 命中 {hit} / 缺 {len(failed)}")
    if failed:
        log(f"[MISSING_IDS] {','.join(failed)}")
        return 2
    return 0


# ---------------------------------------------------------------- status

def status(ws: Path) -> int:
    work = ws / "_tmp" / "agent_work"
    plan = load_json(work / "plan.json", {})
    if not plan:
        sys.exit("[FATAL] 找不到 plan.json，先跑 prepare")
    outs = work / "outputs"
    done = missing = 0
    for iid, spec in (plan.get("tasks") or {}).items():
        if spec.get("cached"):
            done += 1
            continue
        ok = all((outs / f"{n}.txt").exists() for n in spec.get("chunks") or [])
        if ok:
            done += 1
        else:
            missing += 1
    log(f"[STATUS] 任务 {len(plan.get('tasks') or {})} 条：已完成 {done}，缺输出 {missing}")
    return 0


# ---------------------------------------------------------------- CLI

def resolve_glossary(explicit: str | None) -> Path | None:
    if explicit:
        p = Path(explicit)
        if not p.is_absolute():
            cand = SKILL_DIR / p
            p = cand if cand.exists() else p
        return p.resolve()
    cfg = load_config()
    g = cfg.get("glossary") or {}
    d = Path(str(g.get("dir") or "glossary"))
    if not d.is_absolute():
        d = SKILL_DIR / d
    return (d / f"{g.get('default_domain') or 'default'}.json").resolve()


def main() -> int:
    ap = argparse.ArgumentParser(description="agent 亲自翻译的交接脚本")
    ap.add_argument("command", choices=["prepare", "ingest", "status"])
    ap.add_argument("--workspace", required=True)
    ap.add_argument("--mode", choices=["none", "full", "slice"], default="full",
                    help="术语注入：none 裸翻 / full 全量 / slice 按段命中")
    ap.add_argument("--glossary", default=None)
    ap.add_argument("--limit", type=int, default=0, help="只准备前 N 条（调试用）")
    ap.add_argument("--force", action="store_true", help="忽略已有译文与缓存")
    ap.add_argument("--dry-run", action="store_true", help="只打印示例任务，不落盘")
    args = ap.parse_args()

    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, OSError):
        pass

    ws = Path(args.workspace).resolve()
    cfg = load_config()
    qcfg = cfg.get("qa") or {}
    glossary_path = resolve_glossary(args.glossary)

    if args.command == "prepare":
        if args.dry_run:
            content = load_json(ws / "_tmp" / "content.json", {}) or {}
            items = [i for i in content.get("items", [])
                     if i.get("type") in TRANSLATABLE and i.get("en", "").strip()][:2]
            for it in items:
                terms = terms_in(it.get("en", ""), load_glossary(glossary_path), 40)
                print("=" * 60)
                print(build_prompt(it.get("en", "")[:400], terms, args.mode)[:1200])
            return 0
        return prepare(ws, args.mode, glossary_path, args.limit, args.force)
    if args.command == "ingest":
        return ingest(ws, qcfg, glossary_path, args.force)
    return status(ws)


if __name__ == "__main__":
    sys.exit(main())