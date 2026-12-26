#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""qa_agent.py — agent 批量语义校对交接脚本（单一 qa_batch.md 架构）。

用法：
    python qa_agent.py prepare --workspace <ws> [--all] [--limit N]
    python qa_agent.py ingest  --workspace <ws> [--apply]

流程：
    1. prepare → _tmp/qa_work/qa_batch.md（公共规则只列一次）
    2. agent 写入 _tmp/qa_work/qa_batch_out.md：
         * 无需修改：单行写 `<<<id:OK>>>`
         * 需要修改：先写 `<<<id>>>` 独占一行，下一行起写完整修改后译文
    3. ingest --apply 汇总 qa_patch.json、防截断校验、写回 zh.json 并刷新 translate_report.json
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import agent_translate as at  # noqa: E402
import auto_repair as ar  # noqa: E402
import normalize as nz  # noqa: E402

SYSTEM_NOTE = (
    "你是学术文献翻译的校对专家。检查给定译文中可能存在的问题，"
    "重点检查三类自动检查抓不到的盲区：\n"
    "1. 量级错：如 5×10^6 被译成 5×106（上标丢失）；\n"
    "2. 算术错：如 40+30 被译成 30；\n"
    "3. 统计学术语错：如 SEM（标准误）被译成标准偏差、SD 与 SEM 混淆。\n"
    "需要修改时必须输出**完整**的修改后译文——从第一句到最后一句全都要有，"
    "严禁只改前半段、用「……」省略、或用任何方式截断。宁可少改也不能丢内容。"
)

_QA_OK_RE = re.compile(r"^<<<\s*([A-Za-z0-9_]+)\s*:\s*OK\s*>>>\s*$", re.IGNORECASE)
_QA_FIX_RE = re.compile(r"^<<<\s*([A-Za-z0-9_]+)\s*>>>\s*$")


def hint_for_flags(item: dict) -> str:
    flags = set(item.get("flags") or [])
    hints: list[str] = []
    if "num_missing" in flags:
        miss = sorted(nz.numbers_core(item.get("en", "")) - nz.numbers_core(item.get("zh", "")))
        if miss:
            hints.append(
                f"自动检查发现原文数字 {', '.join(miss)} 在译文中缺失——"
                "必须在修改后的译文里按原位置补回这些数字，不能遗漏。"
            )
        else:
            hints.append("注意核对原文中的数字、单位与量级是否全部保留（含上标）。")
    if "truncated" in flags:
        hints.append("疑似被截断：译文必须覆盖原文的全部内容，不能只译前半段。")
    if "echo" in flags:
        hints.append("疑似照抄原文：必须真正翻译成中文。")
    if "term_missing" in flags:
        miss = [t for t in (item.get("terms") or []) if t and t not in (item.get("zh") or "")]
        if miss:
            hints.append(f"术语表要求保留/使用这些术语：{', '.join(miss[:12])}。")
    if "merged" in flags:
        hints.append("疑似多段被合并：检查段首序号是否重复、内容是否串行。")
    if "mask_broken" in flags:
        hints.append("占位符 {{k}} 丢失或重复：请对照原文补回科学计数法/引用/链接等原子内容。")
    if "sem_sd" in flags:
        warn = ar.sem_sd_warning(item.get("en", ""), item.get("zh", ""))
        if warn:
            hints.append(warn)
    return ("已知缺陷（必须优先处理）：\n- " + "\n- ".join(hints)) if hints else ""


def load_queue(ws: Path, all_mode: bool) -> list[dict]:
    tmp = ws / "_tmp"
    content = at.load_json(tmp / "content.json", {}) or {}
    items = {i["id"]: i for i in content.get("items", [])}
    zh = at.load_json(tmp / "zh.json", {}) or {}

    if all_mode:
        report = at.load_json(tmp / "translate_report.json", {}) or {}
        glossary = at.load_glossary(at.resolve_glossary(None))
        rows = []
        for item in content.get("items", []):
            iid = item.get("id")
            zh_text = zh.get(iid, "")
            if not zh_text or item.get("type") not in at.TRANSLATABLE:
                continue
            rows.append({
                "id": iid,
                "type": item.get("type"),
                "flags": (report.get(iid, {}).get("flags") or []),
                "en": item.get("en") or "",
                "zh": zh_text,
                "terms": [t["en"] for t in at.terms_in(item.get("en", ""), glossary, 40)],
            })
        print(f"[ALL] 构造全量校对队列 {len(rows)} 条", flush=True)
        return rows

    queue_path = tmp / "refine_queue.json"
    queue = at.load_json(queue_path)
    if not queue:
        sys.exit(f"[FATAL] 找不到 {queue_path}，先跑 refine.py（或用 --all）")
    # 双保险：按 id 回查 content.json 与 zh.json 全文
    rows = []
    for r in (queue.get("queue") or []):
        iid = r.get("id")
        full_r = dict(r)
        if iid in items:
            full_r["en"] = items[iid].get("en") or full_r.get("en") or ""
        if iid in zh and zh[iid]:
            full_r["zh"] = zh[iid]
        rows.append(full_r)
    return rows


def parse_qa_batch(path: Path) -> dict[str, dict]:
    if not path.exists():
        return {}
    out: dict[str, dict] = {}
    cur_id: str | None = None
    buf: list[str] = []

    def flush():
        if cur_id is not None:
            out[cur_id] = {"verdict": "fix", "zh_fixed": "\n".join(buf).strip(), "reason": "batch"}

    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        s = raw.strip()
        m_ok = _QA_OK_RE.match(s)
        if m_ok:
            flush()
            cur_id = None
            buf = []
            out[m_ok.group(1)] = {"verdict": "ok", "zh_fixed": "", "reason": ""}
            continue
        m_fix = _QA_FIX_RE.match(s)
        if m_fix:
            flush()
            cur_id = m_fix.group(1)
            buf = []
            continue
        if cur_id is not None:
            buf.append(raw)
    flush()
    return out


def prepare(ws: Path, all_mode: bool, limit: int) -> int:
    rows = load_queue(ws, all_mode)
    work = ws / "_tmp" / "qa_work"
    work.mkdir(parents=True, exist_ok=True)
    if not rows:
        print("[SKIP] 队列为空，无需校对")
        at.save_json(work / "qa_plan.json", {"rows": [], "total": 0})
        return 0
    if limit:
        rows = rows[:limit]

    head = [
        "# 批量语义校对（公共规则只列一次）",
        SYSTEM_NOTE,
        "",
        "# 输出写入 _tmp/qa_work/qa_batch_out.md，严格使用以下格式（不要代码块）：",
        "#   - 无需修改：单行写 `<<<id:OK>>>`",
        "#   - 需要修改：先写 `<<<id>>>` 独占一行，下一行起写完整修改后译文",
        "",
    ]
    blocks = []
    for item in rows:
        lines = [
            f"## {item.get('id')}  type={item.get('type') or '-'}  flags={','.join(item.get('flags') or []) or '-'}",
        ]
        hints = hint_for_flags(item)
        if hints:
            lines.append(hints)
        lines.extend([
            f"术语参照：{', '.join(item.get('terms') or []) or '（无）'}",
            "原文：",
            item.get("en", ""),
            "现有译文：",
            item.get("zh", ""),
        ])
        blocks.append("\n".join(lines))

    bpath = work / "qa_batch.md"
    bpath.write_text("\n".join(head) + "\n\n---\n\n".join(blocks) + "\n", encoding="utf-8")
    at.save_json(work / "qa_plan.json", {"rows": rows, "total": len(rows)})
    print(f"[DONE] 批量校对任务 {len(rows)} 条 → {bpath}")
    print(f"[NEXT] 结果写入 {work / 'qa_batch_out.md'}，然后跑 qa_agent.py ingest --apply")
    return 0


def ingest(ws: Path, apply: bool) -> int:
    tmp = ws / "_tmp"
    work = tmp / "qa_work"
    plan = at.load_json(work / "qa_plan.json")
    if not plan or not plan.get("rows"):
        sys.exit("[FATAL] 没有校对计划，先跑 qa_agent.py prepare")

    rows = plan["rows"]
    batch_objs = parse_qa_batch(work / "qa_batch_out.md")
    zh_current = at.load_json(tmp / "zh.json", {}) or {}
    patches: list[dict] = []
    failed: list[str] = []

    for n, item in enumerate(rows, 1):
        iid = item["id"]
        obj = batch_objs.get(iid)
        if obj is None:
            failed.append(iid)
            print(f"[{n}/{len(rows)}] {iid} MISSING", flush=True)
            continue
        new_zh = (obj.get("zh_fixed") or "").strip()
        if obj["verdict"] == "fix" and not new_zh:
            failed.append(iid)
            print(f"[{n}/{len(rows)}] {iid} FIX_BUT_EMPTY", flush=True)
            continue
        old_zh = zh_current.get(iid, "") or item.get("zh", "") or ""
        flags_set = set(item.get("flags") or [])
        if (obj["verdict"] == "fix" and len(old_zh) > 120
                and len(new_zh) < 0.5 * len(old_zh)
                and not (flags_set & {"echo", "merged"})):
            failed.append(iid)
            print(f"[{n}/{len(rows)}] {iid} SUSPECT_TRUNCATED "
                  f"({len(old_zh)} -> {len(new_zh)} ch，已拒收防截断)", flush=True)
            continue
        patches.append({
            "id": iid,
            "verdict": obj["verdict"],
            "zh_fixed": new_zh,
            "reason": (obj.get("reason") or "").strip(),
            "flags": item.get("flags") or [],
        })
        print(f"[{n}/{len(rows)}] {iid} {obj['verdict'].upper()}", flush=True)

    patch_path = tmp / "qa_patch.json"
    at.save_json(patch_path, {
        "workspace": str(ws),
        "total": len(rows),
        "fixed": sum(1 for p in patches if p["verdict"] == "fix"),
        "ok": sum(1 for p in patches if p["verdict"] == "ok"),
        "failed": failed,
        "applied": bool(apply),
        "reviewer": "agent",
        "patches": patches,
    })

    if apply:
        zh_path = tmp / "zh.json"
        zh = at.load_json(zh_path, {}) or {}
        items_map = {i["id"]: i for i in (at.load_json(tmp / "content.json", {}) or {}).get("items", [])}
        report_path = tmp / "translate_report.json"
        report = at.load_json(report_path, {}) or {}
        qcfg = (at.load_config().get("qa") or {}) if at.CONFIG_PATH.exists() else {}
        glossary = at.load_glossary(at.resolve_glossary(None))
        changed = 0
        for p in patches:
            if p["verdict"] == "fix" and p["zh_fixed"]:
                iid = p["id"]
                zh[iid] = p["zh_fixed"]
                changed += 1
                it = items_map.get(iid)
                if it is not None and iid in report:
                    terms_hit = set(report[iid].get("terms") or [])
                    hit_terms = [t for t in glossary if t["en"] in terms_hit]
                    en_text = it.get("en", "")
                    fl = ([] if it.get("type") == "reftitle"
                          else at.compute_flags(en_text, p["zh_fixed"], hit_terms, qcfg,
                                                itype=it.get("type", "p")))
                    report[iid]["chars_zh"] = len(p["zh_fixed"])
                    report[iid]["char_ratio"] = round(nz.char_ratio(en_text, p["zh_fixed"]), 3)
                    report[iid]["flags"] = fl
                    report[iid]["qa_fixed"] = True
        at.save_json(zh_path, zh)
        if report:
            at.save_json(report_path, report)
        print(f"[APPLY] {changed} 条译文已写回 {zh_path}（已刷新 translate_report.json）", flush=True)
        print("[NEXT] 重跑构建与断言：run_all.py --from build --to qa-check", flush=True)

    print(f"[DONE] {len(patches)} 条校对结果 -> {patch_path}", flush=True)
    return 2 if failed else 0


def main() -> int:
    ap = argparse.ArgumentParser(description="agent 批量语义校对交接脚本")
    ap.add_argument("command", choices=["prepare", "ingest"])
    ap.add_argument("--workspace", required=True)
    ap.add_argument("--all", action="store_true", help="全量校对（忽略 refine_queue）")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--apply", action="store_true", help="ingest 时把 fix 写回 zh.json")
    args = ap.parse_args()

    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, OSError):
        pass

    ws = Path(args.workspace).resolve()
    if args.command == "prepare":
        return prepare(ws, args.all, args.limit)
    return ingest(ws, args.apply)


if __name__ == "__main__":
    sys.exit(main())
