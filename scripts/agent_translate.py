#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""agent_translate.py — 低 Token 批量翻译交接脚本（纯标准库，无本地模型依赖）。

工作流（单一 Batch 分卷架构）：
    1. prepare  零 Token 命中（固定标题字典/模板/句级 TM）→ 整段缓存 →
                保守原子占位符 Masking（{{1}} {{2}}…，按左到右编号）→
                产出 _tmp/agent_work/batches/：
                  * glossary_sheet.md（本篇命中且去重的术语，全篇只读 1 次）
                  * short_batch.tsv  （短标题/文献题名/短图注）
                  * batch_XX.md      （正文分卷，可单会话或派独立无状态子代理并行）
    2. ingest   解析 short_batch_out.tsv + batch_XX_out.md (+ retry_batch_out.md) →
                还原占位符 → 自动后修复（上标/单位）→ 算 flags →
                写 zh.json / translate_report.json / 整段缓存 / 句级 TM；
                缺失或占位符损坏的条目自动生成 retry_batch.md。
    3. status   查看当前分卷完成进度。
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
import auto_repair as ar  # noqa: E402
import normalize as nz  # noqa: E402
import tm_and_mask as tm  # noqa: E402

HERE = Path(__file__).resolve().parent
SKILL_DIR = HERE.parent
CONFIG_PATH = SKILL_DIR / "assets" / "config.json"

TRANSLATABLE = {"h1", "h2", "h3", "h4", "p", "fig", "tab", "qt", "list", "note", "boxed", "reftitle"}

_TAG_RE = re.compile(r"<[^>]{1,80}>")
_BATCH_HDR_RE = re.compile(r"^<<<\s*([A-Za-z0-9_]+)\s*>>>\s*$")
_ENTITY_FIX = {
    "&lt;": "<", "&gt;": ">", "&quot;": '"', "&#39;": "'",
    "&nbsp;": " ", "&amp;": "&",
}


# ---------------------------------------------------------------- 基础工具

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


def strip_inline(s: str) -> str:
    return _TAG_RE.sub("", s or "")


def clean_translation(s: str) -> str:
    if not s:
        return s
    for ent in ("&lt;", "&gt;", "&quot;", "&#39;", "&nbsp;"):
        s = s.replace(ent, _ENTITY_FIX[ent])
    return s.replace("&amp;", "&")


# ---------------------------------------------------------------- 术语与缓存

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
            "mode": e.get("mode", "translate"),
            "case": e.get("case", "insensitive"),
        })
    out.sort(key=lambda x: len(x["en"]), reverse=True)
    return out


def terms_in(text: str, glossary: list[dict], limit: int) -> list[dict]:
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


def make_cache_key(mode: str, plain: str, glossary: list[dict], max_terms: int) -> str:
    matched = terms_in(plain, glossary, max_terms) if mode != "none" else []
    term_sig = "|".join(f"{t['en']}={t['zh']}" for t in matched)
    return sha1(mode, plain, term_sig)


def resolve_glossary(explicit: str | None) -> Path | None:
    if explicit:
        p = Path(explicit)
        if not p.is_absolute():
            cand = SKILL_DIR / p
            p = cand if cand.exists() else p
        return p.resolve()
    g = load_config().get("glossary") or {}
    d = Path(str(g.get("dir") or "glossary"))
    if not d.is_absolute():
        d = SKILL_DIR / d
    return (d / f"{g.get('default_domain') or 'default'}.json").resolve()


def resolve_tm_path(explicit: str | None = None) -> Path:
    if explicit:
        return Path(explicit).resolve()
    cfg = load_config()
    raw = (cfg.get("translate") or {}).get("tm_file")
    if raw:
        p = Path(str(raw))
        return p if p.is_absolute() else (SKILL_DIR / p).resolve()
    d = Path(str((cfg.get("glossary") or {}).get("dir") or "glossary"))
    if not d.is_absolute():
        d = SKILL_DIR / d
    return (d / "tm.jsonl").resolve()


# ---------------------------------------------------------------- 确定性 flags

def compute_flags(en: str, zh: str, terms: list[dict], qcfg: dict,
                  itype: str = "p") -> list[str]:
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

    if itype == "p" and nz.is_truncated(en, zh):
        flags.append("truncated")

    if nz.english_run_max(zh) > int(qcfg.get("english_run_max", 8)):
        flags.append("lang_mix")

    for t in terms:
        if t.get("mode") != "keep":
            continue
        if t["en"].lower() in en.lower() and t["en"].lower() not in zh.lower() and t["zh"] not in zh:
            flags.append("term_missing")
            break

    if nz.numbers_core(en) - nz.numbers_core(zh):
        flags.append("num_missing")

    if ar.sem_sd_warning(en, zh):
        flags.append("sem_sd")

    if nz.is_merged(zh, itype):
        flags.append("merged")

    return flags


# ---------------------------------------------------------------- Batch 文件读写

def parse_batch_md(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    out: dict[str, str] = {}
    cur_id: str | None = None
    buf: list[str] = []
    for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        m = _BATCH_HDR_RE.match(raw_line.strip())
        if m:
            if cur_id is not None:
                out[cur_id] = "\n".join(buf).strip()
            cur_id = m.group(1)
            buf = []
        elif cur_id is not None:
            buf.append(raw_line)
    if cur_id is not None:
        out[cur_id] = "\n".join(buf).strip()
    return out


def parse_short_tsv(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    out: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "\t" not in s:
            continue
        iid, zh = s.split("\t", 1)
        iid = iid.strip()
        if iid and zh.strip():
            out[iid] = zh.strip()
    return out


def _write_batch_files(work: Path, short_rows: list[tuple[str, str, str]],
                       long_chunks: list[tuple[str, str, str]],
                       all_terms: list[dict], batch_max_chars: int,
                       enable_masking: bool) -> list[str]:
    batches_dir = work / "batches"
    batches_dir.mkdir(parents=True, exist_ok=True)
    for old in batches_dir.glob("batch_*.md"):
        old.unlink()
    created: list[str] = []
    mask_note = "保留 {{1}} 这类占位符原样不动（勿删勿改）；" if enable_masking else ""

    if all_terms:
        g_lines = [
            "# 本篇命中术语表（去重，全篇只需读一次）",
            "",
            *[f"- {t['en']} -> {t['zh']}" for t in all_terms],
        ]
        (batches_dir / "glossary_sheet.md").write_text("\n".join(g_lines), encoding="utf-8")
        created.append("glossary_sheet.md")

    if short_rows:
        s_lines = [
            f"# 短文本批量翻译：每行 `id<TAB>英文` 译为 `id<TAB>中文` 写入 batches/short_batch_out.tsv。{mask_note}专有名词保留英文，只输出 TSV 行。",
            *[f"{cid}\t{text.replace(chr(10), ' ').replace(chr(9), ' ')}" for cid, _it, text in short_rows],
        ]
        (batches_dir / "short_batch.tsv").write_text("\n".join(s_lines), encoding="utf-8")
        created.append("short_batch.tsv")

    vols: list[list[tuple[str, str, str]]] = []
    cur: list[tuple[str, str, str]] = []
    cur_len = 0
    for row in long_chunks:
        piece_len = len(row[2]) + 16
        if cur and cur_len + piece_len > batch_max_chars:
            vols.append(cur)
            cur = []
            cur_len = 0
        cur.append(row)
        cur_len += piece_len
    if cur:
        vols.append(cur)

    term_hint = "参照 batches/glossary_sheet.md；" if all_terms else ""
    for v_no, rows in enumerate(vols, 1):
        fname = f"batch_{v_no:02d}.md"
        out_name = f"batch_{v_no:02d}_out.md"
        head = (
            f"# 正文批量翻译（第 {v_no}/{len(vols)} 卷）：{term_hint}{mask_note}"
            f"数字/单位符号/统计量照录，不得截断省略。\n"
            f"# 输出到 batches/{out_name}，每块严格用 `<<<id>>>` 独占一行分隔（不要代码块）：\n"
        )
        body = "\n\n".join(f"<<<{cid}>>>\n{piece}" for cid, _it, piece in rows)
        (batches_dir / fname).write_text(head + "\n" + body + "\n", encoding="utf-8")
        created.append(fname)
    return created


# ---------------------------------------------------------------- prepare / ingest / status

def prepare(ws: Path, mode: str, glossary_path: Path | None,
            limit: int, force: bool, enable_masking: bool | None = None,
            enable_tm: bool | None = None, batch_max_chars: int | None = None,
            tm_file: str | None = None) -> int:
    cfg = load_config()
    tcfg = cfg["translate"]
    gcfg = cfg["glossary"]

    if enable_masking is None:
        enable_masking = bool(tcfg.get("enable_masking", True))
    if enable_tm is None:
        enable_tm = bool(tcfg.get("enable_tm", True))
    batch_max_chars = int(batch_max_chars or tcfg.get("batch_max_chars", 14000))

    content_path = ws / "_tmp" / "content.json"
    if not content_path.exists():
        sys.exit(f"[FATAL] 找不到 {content_path}，先跑 parse_pdf.py 或 parse_jats.py")
    items = (load_json(content_path, {}) or {}).get("items", [])
    if not items:
        sys.exit("[FATAL] content.json 里没有 items")

    glossary = load_glossary(glossary_path)
    tm_path = resolve_tm_path(tm_file)
    tm_data = tm.load_tm(tm_path) if enable_tm else {}
    log(f"[INIT] mode={mode} mask={enable_masking} tm={enable_tm} "
        f"items={len(items)} glossary={len(glossary)} tm_entries={len(tm_data)}")

    todo = [it for it in items if it.get("type") in TRANSLATABLE and it.get("en", "").strip()]
    if limit:
        todo = todo[:limit]

    zh_path = ws / "_tmp" / "zh.json"
    existing: dict = {} if force else (load_json(zh_path, {}) or {})
    cache: dict = {} if force else (load_json(ws / "_tmp" / ".translate_cache.json", {}) or {})
    pending = [it for it in todo if it.get("id") not in existing]
    log(f"[PLAN] 待翻 {len(pending)} / 总 {len(todo)}（已有译文 {len(todo) - len(pending)}）")

    work = ws / "_tmp" / "agent_work"
    work.mkdir(parents=True, exist_ok=True)
    chunk_cfg = tcfg.get("chunk", {})
    # Batch 模式下只切分极端超长段落，不再把普通 2000 字长段硬劈成 _c1/_c2
    seg_max = int(chunk_cfg.get("max_chars", 4500))
    seg_hard = int(chunk_cfg.get("hard_max_chars", 6000))
    max_terms = int(gcfg["max_terms_per_prompt"] if mode == "full"
                    else gcfg["slice_terms_per_prompt"])

    plan: dict = {
        "mode": mode,
        "enable_masking": enable_masking,
        "enable_tm": enable_tm,
        "total": len(todo),
        "pending": len(pending),
        "tasks": {},
        "masks": {},
        "glossary": str(glossary_path) if glossary_path else None,
        "tm_file": str(tm_path) if enable_tm else None,
    }
    stats = {"dict": 0, "template": 0, "tm": 0, "cached": 0, "masked_atoms": 0}
    short_rows: list[tuple[str, str, str]] = []
    long_chunks: list[tuple[str, str, str]] = []
    doc_terms_seen: dict[str, dict] = {}
    n_pending_items = 0

    for it in pending:
        iid = it["id"]
        itype = it.get("type", "")
        raw_en = it.get("en", "")
        plain = strip_inline(raw_en)

        if enable_tm:
            zt_hit, zt_src = tm.try_zero_token(raw_en, itype, tm_data)
            if zt_hit:
                existing[iid] = zt_hit
                plan["tasks"][iid] = {"chunks": [], "zero_token": zt_src, "type": itype, "terms": []}
                stats[zt_src] = stats.get(zt_src, 0) + 1
                continue

        terms = terms_in(plain, glossary, max_terms) if mode != "none" else []
        cache_key = make_cache_key(mode, plain, glossary, max_terms)
        if cache_key in cache:
            existing[iid] = cache[cache_key]
            plan["tasks"][iid] = {"chunks": [], "cached": True,
                                  "terms": [t["en"] for t in terms], "type": itype}
            stats["cached"] += 1
            log(f"[CACHE] {iid} 命中缓存，直接复用")
            continue

        if enable_masking:
            masked_raw, mapping = tm.mask_atoms(raw_en)
            prepared_text = strip_inline(masked_raw)
            if mapping:
                plan["masks"][iid] = mapping
                stats["masked_atoms"] += len(mapping)
        else:
            prepared_text = plain

        for t in terms:
            doc_terms_seen.setdefault(t["en"].lower(), t)

        pieces = nz.chunk_text(prepared_text, max_chars=seg_max, min_chars=seg_max // 2, hard_max=seg_hard)
        chunk_names = []
        for k, piece in enumerate(pieces, 1):
            name = iid if len(pieces) == 1 else f"{iid}_c{k}"
            chunk_names.append(name)
            is_short = (
                len(pieces) == 1
                and (itype in ("h1", "h2", "h3", "h4", "reftitle")
                     or (itype in ("fig", "tab", "qt", "boxed") and len(piece) <= 180))
            )
            if is_short:
                short_rows.append((name, itype, piece))
            else:
                long_chunks.append((name, itype, piece))
        n_pending_items += 1
        plan["tasks"][iid] = {"chunks": chunk_names, "cached": False,
                              "terms": [t["en"] for t in terms], "type": itype}

    save_json(ws / "_tmp" / "zh.json", existing)
    all_terms = sorted(doc_terms_seen.values(), key=lambda t: t["en"].lower())
    batch_files = _write_batch_files(work, short_rows, long_chunks, all_terms,
                                     batch_max_chars, enable_masking)
    plan["batch_files"] = batch_files
    plan["has_short_batch"] = bool(short_rows)
    plan["batch_out_files"] = [f.replace(".md", "_out.md") for f in batch_files if f.startswith("batch_")]
    save_json(work / "plan.json", plan)

    log(f"[SAVED] dict={stats['dict']} template={stats['template']} tm={stats['tm']} "
        f"cached={stats['cached']} masked_atoms={stats['masked_atoms']} "
        f"files={len(batch_files)} (待翻 {n_pending_items} 项)")
    log(f"[DONE] 分卷任务 → {work / 'batches'}：{batch_files}")
    log("[NEXT] 读 batches/glossary_sheet.md + 各分卷（单会话或每卷派独立无状态子代理），"
        "写出 short_batch_out.tsv 与 batch_XX_out.md，然后跑 ingest")
    return 0


def ingest(ws: Path, qcfg: dict, glossary_path: Path | None, force: bool,
           enable_repair: bool | None = None) -> int:
    work = ws / "_tmp" / "agent_work"
    plan_path = work / "plan.json"
    if not plan_path.exists():
        sys.exit(f"[FATAL] 找不到 {plan_path}，先跑 prepare")
    plan = load_json(plan_path, {})
    tasks = plan.get("tasks") or {}
    if not tasks:
        sys.exit("[FATAL] plan.json 里没有任务，先跑 prepare")

    cfg = load_config()
    if enable_repair is None:
        enable_repair = bool((cfg.get("translate") or {}).get("auto_repair", True))
    masks = plan.get("masks") or {}
    enable_tm = bool(plan.get("enable_tm", True))
    tm_path = Path(plan["tm_file"]) if plan.get("tm_file") else resolve_tm_path()
    tm_data = tm.load_tm(tm_path) if enable_tm else {}

    batches_dir = work / "batches"
    batch_results: dict[str, str] = {}
    if plan.get("has_short_batch"):
        batch_results.update(parse_short_tsv(batches_dir / "short_batch_out.tsv"))
    for out_name in (plan.get("batch_out_files") or []):
        batch_results.update(parse_batch_md(batches_dir / out_name))
    batch_results.update(parse_batch_md(batches_dir / "retry_batch_out.md"))

    items = {i["id"]: i for i in (load_json(ws / "_tmp" / "content.json", {}) or {}).get("items", [])}
    glossary = load_glossary(glossary_path)
    gcfg = cfg.get("glossary") or {}
    mode = plan.get("mode", "full")
    max_terms = int(gcfg.get("max_terms_per_prompt", 40) if mode == "full"
                    else gcfg.get("slice_terms_per_prompt", 5))
    cache_path = ws / "_tmp" / ".translate_cache.json"
    cache = {} if force else (load_json(cache_path, {}) or {})

    zh_path = ws / "_tmp" / "zh.json"
    existing: dict = {} if force else (load_json(zh_path, {}) or {})
    report: dict = {}
    failed: list[str] = []
    retry_items: list[tuple[str, str, str]] = []
    repair_logs: list[dict] = []
    tm_new_pairs: list[tuple[str, str, str]] = []
    done = 0

    for iid, spec in tasks.items():
        if spec.get("zero_token") or spec.get("cached"):
            it = items.get(iid, {})
            zh_auto = existing.get(iid, "")
            if it and zh_auto:
                terms_hit = spec.get("terms") or []
                hit_terms = [t for t in glossary if t["en"] in set(terms_hit)]
                src_tag = spec.get("zero_token") or "cache"
                fl = ([] if (it.get("type") == "reftitle" or src_tag == "dict")
                      else compute_flags(it.get("en", ""), zh_auto, hit_terms, qcfg,
                                         itype=it.get("type", "p")))
                report[iid] = {
                    "type": it.get("type"),
                    "chars_en": len(it.get("en", "")),
                    "chars_zh": len(zh_auto),
                    "char_ratio": round(nz.char_ratio(it.get("en", ""), zh_auto), 3),
                    "chunks": 0,
                    "cached": bool(spec.get("cached")),
                    "zero_token": spec.get("zero_token"),
                    "terms": terms_hit,
                    "flags": fl,
                    "translator": src_tag,
                }
            continue
        chunk_names = spec.get("chunks") or []
        if not chunk_names:
            failed.append(iid)
            log(f"[FAIL] {iid}: plan 里没有块")
            continue
        parts = []
        missing = False
        for name in chunk_names:
            txt = batch_results.get(name)
            if not txt:
                missing = True
                log(f"[MISS] {iid}: batch 输出缺 {name}")
                break
            parts.append(txt.strip())
        if missing or not parts:
            failed.append(iid)
            it_miss = items.get(iid, {})
            if it_miss:
                raw_m = it_miss.get("en", "")
                retry_txt = strip_inline(tm.mask_atoms(raw_m)[0]) if (plan.get("enable_masking") and iid in masks) else strip_inline(raw_m)
                retry_items.append((iid, "missing", retry_txt))
            continue

        it = items.get(iid, {})
        en_raw = it.get("en", "")
        plain = strip_inline(en_raw)
        zh = clean_translation("\n".join(parts))

        mask_broken: list[str] = []
        if iid in masks:
            zh, mask_broken = tm.unmask_atoms(zh, masks[iid])

        repaired_entries: list[dict] = []
        if enable_repair:
            zh, repaired_entries = ar.repair_one(en_raw, zh)
            if repaired_entries:
                repair_logs.append({"id": iid, "repairs": repaired_entries})

        cache_key = make_cache_key(mode, plain, glossary, max_terms)
        if not mask_broken:
            cache[cache_key] = zh
        existing[iid] = zh
        terms_hit = spec.get("terms") or []
        hit_terms = [t for t in glossary if t["en"] in set(terms_hit)]
        fl = ([] if it.get("type") == "reftitle"
              else compute_flags(en_raw, zh, hit_terms, qcfg, itype=it.get("type", "p")))
        if mask_broken:
            fl.append("mask_broken")
            log(f"[WARN] {iid} 占位符损坏: {', '.join(mask_broken)}")
            retry_items.append((iid, f"mask_broken:{','.join(mask_broken)}",
                                strip_inline(tm.mask_atoms(en_raw)[0])))
        if enable_tm and not fl:
            tm_new_pairs.append((en_raw, zh, it.get("type", "p")))

        report[iid] = {
            "type": it.get("type"),
            "chars_en": len(en_raw),
            "chars_zh": len(zh),
            "char_ratio": round(nz.char_ratio(en_raw, zh), 3),
            "chunks": len(chunk_names),
            "cached": False,
            "terms": terms_hit,
            "flags": fl,
            "repaired": len(repaired_entries),
            "translator": "agent",
        }
        if mask_broken:
            report[iid]["mask_errors"] = mask_broken
        done += 1
        log(f"[{done}] {iid} {len(en_raw)}->{len(zh)}ch flags={fl or '-'}"
            + (f" repaired={len(repaired_entries)}" if repaired_entries else ""))

    save_json(zh_path, existing)
    old_report = load_json(ws / "_tmp" / "translate_report.json", {}) or {}
    old_report.update(report)
    save_json(ws / "_tmp" / "translate_report.json", old_report)
    save_json(cache_path, cache)
    if repair_logs:
        save_json(ws / "_tmp" / "auto_repair_log.json", repair_logs)
        log(f"[REPAIR] 自动修复 {len(repair_logs)} 段 → _tmp/auto_repair_log.json")
    if enable_tm and tm_new_pairs:
        n_tm_add = tm.append_tm(tm_path, tm_data, tm_new_pairs)
        if n_tm_add:
            log(f"[TM] 新增沉淀 {n_tm_add} 条干净短句 → {tm_path}")

    if retry_items:
        rpath = work / "batches" / "retry_batch.md"
        r_head = (
            "# 补译/修复清单：仅包含缺失或占位符损坏的条目。"
            "保留 {{k}} 占位符原样，写出 batches/retry_batch_out.md：\n"
        )
        r_body = "\n\n".join(f"<<<{rid}>>>\n# reason={rsn}\n{txt}" for rid, rsn, txt in retry_items)
        rpath.write_text(r_head + "\n" + r_body + "\n", encoding="utf-8")
        log(f"[RETRY] 已生成 {rpath}（{len(retry_items)} 条），补译后重跑 ingest")

    hit = sum(1 for r in report.values() if r["flags"])
    log(f"[DONE] 收 {done} 条 / flags 命中 {hit} / 缺 {len(failed)}")
    if failed:
        log(f"[MISSING_IDS] {','.join(failed)}")
        return 2
    return 0


def status(ws: Path) -> int:
    work = ws / "_tmp" / "agent_work"
    plan = load_json(work / "plan.json", {})
    if not plan:
        sys.exit("[FATAL] 找不到 plan.json，先跑 prepare")
    bdir = work / "batches"
    batch_results: dict[str, str] = {}
    if plan.get("has_short_batch"):
        batch_results.update(parse_short_tsv(bdir / "short_batch_out.tsv"))
    for name in (plan.get("batch_out_files") or []):
        batch_results.update(parse_batch_md(bdir / name))
    batch_results.update(parse_batch_md(bdir / "retry_batch_out.md"))
    done = missing = 0
    for iid, spec in (plan.get("tasks") or {}).items():
        if spec.get("cached") or spec.get("zero_token"):
            done += 1
            continue
        if all(bool(batch_results.get(n)) for n in spec.get("chunks") or []):
            done += 1
        else:
            missing += 1
    log(f"[STATUS] 任务 {len(plan.get('tasks') or {})} 条：已完成 {done}，缺输出 {missing}")
    return 0


# ---------------------------------------------------------------- CLI

def main() -> int:
    ap = argparse.ArgumentParser(description="低 Token 批量翻译交接脚本")
    ap.add_argument("command", choices=["prepare", "ingest", "status"])
    ap.add_argument("--workspace", required=True)
    ap.add_argument("--mode", choices=["none", "full", "slice"], default="full",
                    help="术语注入：none 裸翻 / full 全量 / slice 按段命中")
    ap.add_argument("--batch-max-chars", type=int, default=None,
                    help="每卷英文字符上限（默认读 config.json）")
    ap.add_argument("--no-mask", action="store_true", help="关闭保守原子占位符 Masking")
    ap.add_argument("--no-tm", action="store_true", help="关闭固定标题字典/模板/句级 TM")
    ap.add_argument("--tm-file", default=None, help="自定义句级 TM JSONL 路径")
    ap.add_argument("--no-repair", action="store_true", help="关闭 ingest 后确定性自动修复")
    ap.add_argument("--glossary", default=None)
    ap.add_argument("--limit", type=int, default=0, help="只准备前 N 条（调试用）")
    ap.add_argument("--force", action="store_true", help="忽略已有译文与缓存")
    args = ap.parse_args()

    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, OSError):
        pass

    ws = Path(args.workspace).resolve()
    qcfg = (load_config().get("qa") or {})
    glossary_path = resolve_glossary(args.glossary)

    if args.command == "prepare":
        return prepare(
            ws, args.mode, glossary_path, args.limit, args.force,
            enable_masking=(False if args.no_mask else None),
            enable_tm=(False if args.no_tm else None),
            batch_max_chars=args.batch_max_chars,
            tm_file=args.tm_file,
        )
    if args.command == "ingest":
        return ingest(ws, qcfg, glossary_path, args.force,
                      enable_repair=(False if args.no_repair else None))
    return status(ws)


if __name__ == "__main__":
    sys.exit(main())
