#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""glossary.py — 术语库的抽取、待定译、合并、统计与回滚。

设计原则（与「省 token」这个总目标一致）：
    * **抽取用纯脚本**，不调模型——只做词形统计与规则匹配，零成本。
    * **定译交给 agent**，因为它是一次性的（每篇 20–50 条），且质量比初翻更高。
      跑 `pending` 生成候选 → agent 写 `glossary_drafted.json` → `merge` 入库。
    * **跨篇累积**：`source=manual` 的条目永不被自动流程覆盖；自动条目的 `count`
      记「被多少篇文献支撑」（按 workspace 目录名去重，同篇重跑不虚增）。

用法：
    python glossary.py extract  --workspace <ws> [--min-freq 3]
    python glossary.py pending  --workspace <ws> [--domain <域>]
    python glossary.py merge    --workspace <ws> [--domain <域>] [--source auto]
                                [--prune --prune-min 2]
    python glossary.py stats    [--domain <域>]
    python glossary.py rollback --paper <doi-or-name> [--domain <域>]

    <域> 与库目录默认取 assets/config.json 的 glossary.default_domain / glossary.dir。

产物：
    <ws>/_tmp/glossary_candidates.json  抽取结果（含频次与样例上下文）
    <ws>/_tmp/glossary_pending.json     待 agent 定译（已排除库内已有）
    <ws>/_tmp/glossary_drafted.json     agent 写的定译结果（输入给 merge）
    glossary/<domain>.json              持久术语库
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL_DIR = HERE.parent
sys.path.insert(0, str(HERE))
import agent_translate as at  # noqa: E402

CFG_PATH = SKILL_DIR / "assets" / "config.json"
_CFG = json.loads(CFG_PATH.read_text(encoding="utf-8")) if CFG_PATH.exists() else {}
_GCFG = _CFG.get("glossary") or {}


def _glossary_dir() -> Path:
    """术语库目录：以 config.glossary.dir 为准，相对路径按 skill 根目录解析。

    以前这里硬编码 `SKILL_DIR / "glossary"`，config 里的同名字段改了也不生效。
    """
    d = Path(str(_GCFG.get("dir") or "glossary"))
    return d if d.is_absolute() else SKILL_DIR / d


GLOSSARY_DIR = _glossary_dir()
DEFAULT_DOMAIN = str(_GCFG.get("default_domain") or "default")

# 停用词：不参与名词短语抽取
STOP = set("""
a an the of in on for with and or to by from as at is are was were be been being
this that these those we our it its their they them has have had can may might
not but also such which where when than then more most less least all both each
other another into over under between during after before using used use
here there what who whom whose how why do does did done so if while because
about above across against along among around behind below beneath beside
besides beyond despite down except inside like near off onto out outside
past per since through throughout till toward towards under until up upon
via within without would should could must shall will just only very
""".split())

ABBREV = re.compile(r"\b[A-Z][A-Z0-9]{1,7}\b")
HYPHEN = re.compile(r"\b[a-z]{2,}(?:-[a-z]{2,}){1,3}\b")
GENE = re.compile(r"\b[A-Z]{2,}[0-9]{1,4}[A-Z]?\b")
TRANS = re.compile(r"\b([A-Z][a-z]+(?:[ \-][a-z]+){1,3})\b")

# 不该进术语库的常见噪声（国家/地名、图表词、泛化动词短语）
NOISE = {
    "usa", "uk", "u.s.a", "germany", "china", "japan", "france", "europe", "america",
    "netherlands", "england", "korea", "india", "canada", "australia", "sweden",
    "day", "days", "figure", "fig", "table", "video", "supporting", "information",
    "supplementary", "scale bar", "first step", "second step", "next step",
    "the chip", "the device", "the model", "the network", "the cell", "the cells",
    "in this study", "in this work", "as shown", "it is", "there is", "we used",
    "this work", "these results", "our results", "the results", "the present",
}

# 首词虽是停用词（in / ex）、但整体是真术语的组合。`in vitro` / `in vivo`
# 每篇都出现几十次，是这套抽取器最该抓到的东西；不放行的话会被 STOP 整对丢掉。
BIGRAM_ALLOW = {
    "in vitro", "in vivo", "ex vivo", "in situ", "in silico", "in utero",
    "in ovo", "ex utero", "in planta", "in toto",
}


def load(p: Path, default=None):
    if not p.exists():
        return default
    return json.loads(p.read_text(encoding="utf-8"))


def save(p: Path, data) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def body_text(items: list[dict]) -> str:
    """只取需要翻译的正文，跳过参考文献，并剥掉行内标签。

    不剥标签的话 `<sup>[1]</sup>` 会让 n-gram 抽出 `sup sup` 这种假高频
    （实测 49 次，直接污染候选表首位）。
    """
    keep = {"h1", "h2", "h3", "h4", "p", "fig", "tab", "qt", "list", "note", "boxed"}
    return "\n".join(at.strip_inline(i.get("en", "")) for i in items if i.get("type") in keep)


def heading_text(items: list[dict]) -> str:
    """标题文本。章节标题里的实词组合才是真术语，正文里的首字母大写串
    多半是句子开头（`The chip is placed`），不该进候选。"""
    keep = {"h1", "h2", "h3", "h4"}
    return "\n".join(at.strip_inline(i.get("en", "")) for i in items if i.get("type") in keep)


# ---------------------------------------------------------------- 抽取

def extract_candidates(items: list[dict], min_freq: int = 2) -> dict:
    """纯规则抽取候选术语，按类型分组，每项含 term / freq / sample。"""
    text = body_text(items)
    heads = heading_text(items)
    if not text.strip():
        return {}

    def noisy(term: str) -> bool:
        low = term.lower()
        if low in STOP or low in NOISE or term.isdigit():
            return True
        return any(w in NOISE for w in low.split())

    def collect(pattern: re.Pattern, kind: str, need_min: int, source: str | None = None) -> list[dict]:
        src = text if source is None else source
        cnt = Counter(m.group(0) for m in pattern.finditer(src))
        out = []
        for term, freq in cnt.most_common():
            if freq < need_min or noisy(term):
                continue
            out.append({"term": term, "freq": freq, "kind": kind,
                        "sample": find_sample(text, term, case_sensitive=False)})
        return out

    result: dict[str, list[dict]] = {}
    result["gene"] = collect(GENE, "gene", min_freq)          # GENE1 / GENE2 / CD31
    result["abbrev"] = collect(ABBREV, "abbrev", min_freq)    # PDMS / TEER / HUVEC
    result["hyphen"] = collect(HYPHEN, "hyphen", min_freq)    # organ-on-a-chip
    # 短语只从**标题**抽：正文里的首字母大写串多半是句子开头（`The chip is placed`）
    result["phrase"] = collect(TRANS, "phrase", min_freq, source=heads)[:60]

    # 高频二元组：统计时小写归并，但保留首次出现的原始大小写（HepG2 cells 而非 hepg cells）
    # 下限放到 2 字符，否则 `in vitro` 的 `in` 连分词都进不来。
    raw_words = re.findall(r"[A-Za-z][A-Za-z0-9]{1,}", text)
    bi: Counter = Counter()
    first_form: dict[str, str] = {}
    for a, b in zip(raw_words, raw_words[1:]):
        la, lb_ = a.lower(), b.lower()
        key = f"{la} {lb_}"
        if key in BIGRAM_ALLOW:
            pass                      # in vitro / ex vivo 这类整体放行
        elif la in STOP or lb_ in STOP:
            continue
        elif len(la) < 3 or len(lb_) < 3:
            continue                  # 其余 2 字母组合多是单位或缩写碎片（ml mg、w h）
        bi[key] += 1
        first_form.setdefault(key, f"{a} {b}")
    bigrams = []
    for key, freq in bi.most_common(120):
        if freq < max(3, min_freq):
            continue
        term = first_form[key]
        if noisy(term):
            continue
        bigrams.append({"term": term, "freq": freq, "kind": "bigram",
                        "sample": find_sample(text, key, case_sensitive=False)})
    result["bigram"] = bigrams[:80]

    # 跨类型去重（gene 与 abbrev 常重叠）
    seen = set()
    for kind in ("gene", "abbrev", "hyphen", "phrase", "bigram"):
        uniq = []
        for c in result.get(kind, []):
            key = c["term"].lower()
            if key in seen:
                continue
            seen.add(key)
            uniq.append(c)
        result[kind] = uniq
    return result


def find_sample(text: str, term: str, width: int = 90, case_sensitive: bool = True) -> str:
    if case_sensitive:
        i = text.find(term)
    else:
        i = text.lower().find(term.lower())
    if i < 0:
        return ""
    s = max(0, i - width // 2)
    e = min(len(text), i + len(term) + width // 2)
    return ("…" if s > 0 else "") + text[s:e].replace("\n", " ") + ("…" if e < len(text) else "")


# ---------------------------------------------------------------- 子命令

def cmd_extract(ws: Path, min_freq: int) -> int:
    content = load(ws / "_tmp" / "content.json", {}) or {}
    items = content.get("items", [])
    if not items:
        sys.exit(f"[FATAL] 找不到 {ws / '_tmp' / 'content.json'}")
    cands = extract_candidates(items, min_freq)
    out = ws / "_tmp" / "glossary_candidates.json"
    save(out, {"min_freq": min_freq, "counts": {k: len(v) for k, v in cands.items()},
               "candidates": cands})
    print(f"[OK] {out}")
    for kind, rows in cands.items():
        top = ", ".join(f"{r['term']}({r['freq']})" for r in rows[:8])
        print(f"  {kind:<8} {len(rows):>3} 条  例: {top}")
    return 0


def cmd_pending(ws: Path, domain: str) -> int:
    cands = load(ws / "_tmp" / "glossary_candidates.json", {}) or {}
    if not cands.get("candidates"):
        sys.exit("[FATAL] 先跑 extract")
    gpath = GLOSSARY_DIR / f"{domain}.json"
    gl = load(gpath, {}) or {}
    known = {e["en"].lower() for e in gl.get("entries", [])}

    rows = []
    for kind, items in cands["candidates"].items():
        for it in items:
            if it["term"].lower() in known:
                continue
            rows.append({
                "en": it["term"], "kind": kind, "freq": it["freq"],
                "sample": it.get("sample", ""),
                "zh": "", "mode": "translate",          # 待 agent 填
            })
    rows.sort(key=lambda r: (-r["freq"], r["kind"]))

    out = ws / "_tmp" / "glossary_pending.json"
    save(out, {"domain": domain, "note": "填 zh 与 mode（keep=保留英文/translate=译中文），然后跑 merge",
               "count": len(rows), "entries": rows})
    print(f"[OK] {out}  待定译 {len(rows)} 条（库内已有 {len(known)} 条）")
    print("[NEXT] agent 读该文件，补 zh 与 mode，另存为 _tmp/glossary_drafted.json，再跑 merge")
    for r in rows[:10]:
        print(f"  {r['kind']:<7} {r['en']:<40} freq={r['freq']}")
    return 0


def cmd_merge(ws: Path, domain: str, source: str, prune: bool, prune_min: int = 2) -> int:
    drafted = load(ws / "_tmp" / "glossary_drafted.json", None)
    if drafted is None:
        sys.exit("[FATAL] 找不到 _tmp/glossary_drafted.json（agent 定译的产物）")
    rows = drafted.get("entries") if isinstance(drafted, dict) else drafted
    if not rows:
        sys.exit("[FATAL] drafted 里没有 entries")

    gpath = GLOSSARY_DIR / f"{domain}.json"
    gl = load(gpath, {}) or {"domain": domain, "version": 1, "entries": []}
    entries = gl.setdefault("entries", [])
    index = {e["en"].lower(): e for e in entries}

    added = updated = skipped = seen_again = 0
    for r in rows:
        en = (r.get("en") or "").strip()
        zh = (r.get("zh") or "").strip()
        if not en or not zh or zh == "?":
            skipped += 1
            continue
        key = en.lower()
        if key in index:
            cur = index[key]
            if cur.get("source") == "manual":
                skipped += 1          # 人工条目永不覆盖
                continue
            # count 的语义是「出现在多少篇文献里」，所以按篇名去重：同一篇重跑不虚增。
            prev_seen = cur.get("last_seen") or cur.get("first_seen")
            if prev_seen != ws.name:
                cur["count"] = int(cur.get("count", 1)) + 1
                seen_again += 1
            cur["last_seen"] = ws.name
            if cur.get("zh") != zh or cur.get("mode") != r.get("mode", "translate"):
                cur["zh"] = zh
                cur["mode"] = r.get("mode", "translate")
                updated += 1
            continue
        entry = {"en": en, "zh": zh, "mode": r.get("mode", "translate"),
                 "source": source, "first_seen": ws.name, "last_seen": ws.name, "count": 1}
        if r.get("case"):
            entry["case"] = r["case"]
        entries.append(entry)
        index[key] = entry
        added += 1

    if prune:
        # 清理「支撑篇数 < prune_min」的自动条目；manual 永不删。
        # 默认 min=2，即删掉只被单篇文献支撑的自动词条 —— 会真掉东西，别随手加 --prune。
        before = len(entries)
        entries[:] = [e for e in entries
                      if e.get("source") == "manual" or int(e.get("count", 1)) >= prune_min]
        if before != len(entries):
            print(f"  prune: 删除 {before - len(entries)} 条（count < {prune_min} 的自动条目）")

    # 只有真的写进东西才推版本号；空跑（全部跳过/无变更）不再虚增
    if added or updated or seen_again:
        gl["version"] = int(gl.get("version", 1)) + 1
    save(gpath, gl)
    print(f"[OK] {gpath}")
    print(f"  新增 {added} / 更新 {updated} / 再次确认 {seen_again} / 跳过 {skipped}，"
          f"库内共 {len(entries)} 条  v{gl.get('version')}")
    return 0


def cmd_stats(domain: str) -> int:
    gpath = GLOSSARY_DIR / f"{domain}.json"
    gl = load(gpath, None)
    if gl is None:
        sys.exit(f"[FATAL] 找不到 {gpath}")
    entries = gl.get("entries", [])
    by_mode = Counter(e.get("mode", "translate") for e in entries)
    by_src = Counter(e.get("source", "manual") for e in entries)
    print(f"术语库 {gpath.name}  v{gl.get('version')}  {len(entries)} 条")
    print(f"  mode: {dict(by_mode)}")
    print(f"  source: {dict(by_src)}")
    longs = sorted(entries, key=lambda e: len(e.get("en", "")), reverse=True)[:5]
    print("  最长条目:")
    for e in longs:
        print(f"    {e['en']} -> {e['zh']} ({e.get('mode')})")
    return 0


def cmd_rollback(domain: str, paper: str) -> int:
    gpath = GLOSSARY_DIR / f"{domain}.json"
    gl = load(gpath, {}) or {}
    entries = gl.get("entries", [])
    keep, dropped = [], []
    for e in entries:
        if e.get("source") == "manual":
            keep.append(e)
        elif paper.lower() in str(e.get("first_seen", "")).lower():
            dropped.append(e)
        else:
            keep.append(e)
    if not dropped:
        print(f"[SKIP] 没有归属 '{paper}' 的自动条目")
        return 0
    gl["entries"] = keep
    gl["version"] = int(gl.get("version", 1)) + 1
    save(gpath, gl)
    print(f"[OK] 撤销 {len(dropped)} 条（来自 {paper}），剩余 {len(keep)} 条")
    for e in dropped[:8]:
        print(f"  - {e['en']} -> {e['zh']}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="术语库抽取/定译/合并/回滚")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("extract"); p.add_argument("--workspace", required=True)
    p.add_argument("--min-freq", type=int, default=2)

    p = sub.add_parser("pending"); p.add_argument("--workspace", required=True)
    p.add_argument("--domain", default=DEFAULT_DOMAIN)

    p = sub.add_parser("merge"); p.add_argument("--workspace", required=True)
    p.add_argument("--domain", default=DEFAULT_DOMAIN)
    p.add_argument("--source", default="auto")
    p.add_argument("--prune", action="store_true",
                   help="删除支撑篇数不足的自动条目（manual 永不删）")
    p.add_argument("--prune-min", type=int, default=2,
                   help="配合 --prune：count 低于此值的自动条目不保留（默认 2）")

    p = sub.add_parser("stats"); p.add_argument("--domain", default=DEFAULT_DOMAIN)

    p = sub.add_parser("rollback"); p.add_argument("--paper", required=True)
    p.add_argument("--domain", default=DEFAULT_DOMAIN)

    args = ap.parse_args()
    if args.cmd == "extract":
        return cmd_extract(Path(args.workspace).resolve(), args.min_freq)
    if args.cmd == "pending":
        return cmd_pending(Path(args.workspace).resolve(), args.domain)
    if args.cmd == "merge":
        return cmd_merge(Path(args.workspace).resolve(), args.domain, args.source,
                         args.prune, args.prune_min)
    if args.cmd == "stats":
        return cmd_stats(args.domain)
    if args.cmd == "rollback":
        return cmd_rollback(args.domain, args.paper)
    return 1


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, OSError):
        pass
    sys.exit(main())
