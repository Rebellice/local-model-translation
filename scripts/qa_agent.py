#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""qa_agent.py — agent 亲自语义校对的交接脚本（不调用任何本地模型）。

与 refine.py 的分工：
  * refine.py     只出清单（refine_queue.json），红黄绿判定，纯脚本。
  * qa_agent.py   读清单 → 出校对任务文件 → agent 逐条校对 → 回收成
                  qa_patch.json → 可选写回 zh.json。

用法：
    python qa_agent.py prepare --workspace <ws>      # 出校对任务（默认 refine 队列）
    python qa_agent.py prepare --workspace <ws> --all  # 全量校对
    python qa_agent.py ingest  --workspace <ws>      # 回收 agent 的校对结果
    python qa_agent.py ingest  --workspace <ws> --apply  # 并把 fix 写回 zh.json

agent 的工作流：
    1. prepare → _tmp/qa_work/tasks/*.txt（每条含原文+现译文+flags 提示）
    2. 逐条判断：verdict=ok 或 fix；fix 时给**完整**的修改后译文
       （禁止截断、禁止用「……」省略），写到 _tmp/qa_work/outputs/<id>.json
    3. ingest 汇总成 _tmp/qa_patch.json
    4. ingest --apply 写回 zh.json，然后 run_all.py --from build --to qa

输出格式（outputs/<id>.json）：
    {"verdict":"ok"|"fix", "zh_fixed":"...", "reason":"..."}
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL_DIR = HERE.parent
sys.path.insert(0, str(HERE))

import agent_translate as at  # noqa: E402

# 硬 flag：会误导读者，必须处理
HARD = {"empty", "echo", "truncated", "merged", "term_missing", "num_missing"}

SYSTEM_NOTE = (
    "你是学术文献翻译的校对专家。检查给定译文中可能存在的问题，"
    "重点检查三类自动检查抓不到的盲区：\n"
    "1. 量级错：如 5×10^6 被译成 5×106（上标丢失）；\n"
    "2. 算术错：如 40+30 被译成 30；\n"
    "3. 统计学术语错：如 SEM（标准误）被译成标准偏差、SD 与 SEM 混淆。\n"
    "verdict=fix 时必须输出**完整**的修改后译文——从第一句到最后一句全都要有，"
    "严禁只改前半段、用「……」省略、或用任何方式截断。宁可少改也不能丢内容。"
)


def hint_for_flags(item: dict) -> str:
    """把 flags 翻译成 agent 校对时能直接执行的提示。

    实测：只说「检查数字」不会主动找缺失值；必须把缺失的具体数字
    点名写出来，才会被补回。term_missing 同理。
    """
    flags = set(item.get("flags") or [])
    hints: list[str] = []
    if "num_missing" in flags:
        miss = sorted(at.numbers_core(item.get("en", "")) - at.numbers_core(item.get("zh", "")))
        if miss:
            hints.append(
                f"自动检查发现原文数字 {', '.join(miss)} 在译文中缺失——"
                f"必须在修改后的译文里按原位置补回这些数字，不能遗漏。"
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
    return ("\n已知缺陷（必须优先处理）：\n- " + "\n- ".join(hints) + "\n") if hints else ""


def render_task(item: dict) -> str:
    return "\n".join([
        f"# id={item.get('id')}  type={item.get('type') or '-'}  flags={', '.join(item.get('flags') or []) or '-'}",
        SYSTEM_NOTE,
        "",
        f"术语参照：{', '.join(item.get('terms') or []) or '（无）'}",
        hint_for_flags(item),
        "原文：",
        item.get("en", ""),
        "",
        "现有译文：",
        item.get("zh", ""),
        "",
        "请判断译文是否需要修改，把结果写成 JSON 文件 _tmp/qa_work/outputs/"
        + f"{item.get('id')}.json，格式：",
        '{{"verdict":"ok 或 fix", "zh_fixed":"修改后的中文译文（ok 时留空）", "reason":"修改理由（ok 时留空）"}}',
    ])


def load_queue(ws: Path, all_mode: bool) -> list[dict]:
    tmp = ws / "_tmp"
    if all_mode:
        content = at.load_json(tmp / "content.json", {}) or {}
        zh = at.load_json(tmp / "zh.json", {}) or {}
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
                # 校对必须看全文：截断会让校对只改前半段、后半段丢失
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
    return queue.get("queue") or []


def prepare(ws: Path, all_mode: bool, limit: int) -> int:
    rows = load_queue(ws, all_mode)
    if not rows:
        print("[SKIP] 队列为空，无需校对")
        work = ws / "_tmp" / "qa_work"
        work.mkdir(parents=True, exist_ok=True)
        (work / "tasks").mkdir(exist_ok=True)
        at.save_json(work / "qa_plan.json", {"rows": [], "total": 0})
        return 0
    if limit:
        rows = rows[:limit]

    work = ws / "_tmp" / "qa_work"
    tasks = work / "tasks"
    outs = work / "outputs"
    tasks.mkdir(parents=True, exist_ok=True)
    outs.mkdir(parents=True, exist_ok=True)

    for n, item in enumerate(rows, 1):
        (tasks / f"{item['id']}.txt").write_text(render_task(item), encoding="utf-8")
    at.save_json(work / "qa_plan.json", {"rows": rows, "total": len(rows)})
    print(f"[DONE] 校对任务 {len(rows)} 条 → {tasks}")
    print(f"[NEXT] agent 逐条校对，结果写 {outs}\\<id>.json，然后跑 ingest")
    return 0


def parse_output(p: Path) -> dict | None:
    """容忍 agent 把 JSON 包在代码块里、或前后带废话。"""
    try:
        s = p.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None
    if "```" in s:
        parts = [x for x in s.split("```") if x.strip()]
        if parts:
            s = parts[-1].strip()
            if s.lower().startswith("json"):
                s = s[4:].strip()
    start, end = s.find("{"), s.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        obj = json.loads(s[start:end + 1])
    except json.JSONDecodeError:
        return None
    if isinstance(obj, dict) and obj.get("verdict") in ("ok", "fix"):
        return obj
    return None


def ingest(ws: Path, apply: bool) -> int:
    tmp = ws / "_tmp"
    work = tmp / "qa_work"
    plan = at.load_json(work / "qa_plan.json")
    if not plan or not plan.get("rows"):
        sys.exit("[FATAL] 没有校对计划，先跑 qa_agent.py prepare")
    rows = plan["rows"]
    outs = work / "outputs"

    patches: list[dict] = []
    failed: list[str] = []
    for n, item in enumerate(rows, 1):
        obj = parse_output(outs / f"{item['id']}.json")
        if obj is None:
            failed.append(item["id"])
            print(f"[{n}/{len(rows)}] {item['id']} PARSE_FAIL", flush=True)
            continue
        if obj["verdict"] == "fix" and not (obj.get("zh_fixed") or "").strip():
            failed.append(item["id"])
            print(f"[{n}/{len(rows)}] {item['id']} FIX_BUT_EMPTY", flush=True)
            continue
        rec = {
            "id": item["id"],
            "verdict": obj["verdict"],
            "zh_fixed": (obj.get("zh_fixed") or "").strip(),
            "reason": (obj.get("reason") or "").strip(),
            "flags": item.get("flags") or [],
        }
        patches.append(rec)
        print(f"[{n}/{len(rows)}] {item['id']} {obj['verdict'].upper()} "
              f"{rec['reason'][:50]}", flush=True)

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
        changed = 0
        for p in patches:
            if p["verdict"] == "fix" and p["zh_fixed"]:
                zh[p["id"]] = p["zh_fixed"]
                changed += 1
        at.save_json(zh_path, zh)
        print(f"[APPLY] {changed} 条译文已写回 {zh_path}", flush=True)
        print("[NEXT] 重跑构建与断言：run_all.py --from build --to qa", flush=True)

    print(f"[DONE] {len(patches)} 条校对结果 -> {patch_path}", flush=True)
    return 2 if failed else 0


def main() -> int:
    ap = argparse.ArgumentParser(description="agent 亲自语义校对的交接脚本")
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