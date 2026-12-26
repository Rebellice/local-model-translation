#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""journal_if.py — 维护 assets/journal_if.json（期刊 → 影响因子）。

为什么有这个小工具：IF 表不可能一次抓齐。每篇文献都会遇到新刊，agent 查证后应该是
「一条命令写回库」，下次所有文献自动共用；而不是每篇各自在 refs_meta.json 里填一遍、
下篇再填一遍。

用法：
    python journal_if.py list
    python journal_if.py add --name "Materials Today Bio" --if 10.2 \
        --alias "Mater Today Bio" --alias "Mater. Today Bio."
    python journal_if.py audit --workspace <ws> [--limit 30]

    add   写入/更新一组刊名（含别名），值统一保留一位小数，键按字母序重排便于 diff
    audit 检查**本文所载期刊**（content.json 的 meta.journal）是否在库里
          —— IF 只标在开头刊名后，参考文献条目不标

约定：
    * 只写 JCR 官方值；查不到就留在未收录状态，不要猜。
    * 同一刊的全称与常用缩写都写进去，值保持一致。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL_DIR = HERE.parent
sys.path.insert(0, str(HERE))

DEFAULT_PATH = SKILL_DIR / "assets" / "journal_if.json"


def load(p: Path, default=None):
    if not p.exists():
        return default
    return json.loads(p.read_text(encoding="utf-8"))


def save(p: Path, data) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def cmd_list(path: Path) -> int:
    data = load(path, {}) or {}
    journals = data.get("journals") or {}
    print(f"{path.name}  year={data.get('year', '?')}  {len(journals)} 条  "
          f"({data.get('source', '')})")
    for name, value in journals.items():
        print(f"  {float(value):>6.1f}  {name}")
    return 0


def cmd_add(path: Path, name: str, value: float, aliases: list[str], year: int | None) -> int:
    data = load(path, {}) or {}
    journals = data.setdefault("journals", {})
    keys = [name] + list(aliases or [])
    added = updated = 0
    for key in keys:
        key = (key or "").strip()
        if not key:
            continue
        old = journals.get(key)
        journals[key] = round(float(value), 1)
        if old is None:
            added += 1
        elif round(float(old), 1) != round(float(value), 1):
            print(f"  [CHANGE] {key}: {float(old):g} → {float(value):g}")
            updated += 1
    if year:
        data["year"] = int(year)
    data["journals"] = dict(sorted(journals.items(), key=lambda kv: kv[0].lower()))
    save(path, data)
    print(f"[OK] {path}")
    print(f"  新增 {added} / 改值 {updated}，库内共 {len(data['journals'])} 条"
          f"（year={data.get('year', '?')}）")
    return 0


def cmd_audit(path: Path, ws: Path) -> int:
    """检查**本文所载期刊**是否在库里（IF 只标在开头刊名后，不标参考文献）。"""
    import build_bilingual as bb  # 复用同一套刊名归一化，避免两处口径不一致

    content = load(ws / "_tmp" / "content.json", None)
    if content is None:
        sys.exit(f"[FATAL] 找不到 {ws / '_tmp' / 'content.json'}")
    meta = content.get("meta", {}) or {}
    journal = str(meta.get("journal") or "").strip()
    data = load(path, {}) or {}
    table = data.get("journals") or {}
    year = data.get("year", "?")

    if not journal:
        print("[SKIP] content.json 没有 meta.journal，无法标注 IF")
        print("       先确认 parse 阶段取到了期刊全名（Wiley/Elsevier 的 XML 都有 <journal-title>）")
        return 0

    value = bb.if_for_journal(journal, table)
    print(f"本文期刊：{journal}")
    print(f"库内状态：{'已收录 IF ' + format(value, '.1f') if value is not None else '未收录'}"
          f"（表 year={year}，共 {len(table)} 条）")
    if value is None:
        print("\n[NEXT] 查到官方 IF 后登记（一条命令写回库，以后同刊自动带徽标）：")
        print(f'  python journal_if.py add --name "{journal}" --if 12.3 --alias "常用缩写"')
        print("  → 然后 run_all.py --from build --to qa-check 重跑")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="维护期刊影响因子表")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("list")
    p.add_argument("--file", default=str(DEFAULT_PATH))

    p = sub.add_parser("add")
    p.add_argument("--name", required=True, help="刊名全称")
    p.add_argument("--if", dest="if_value", type=float, required=True, help="影响因子")
    p.add_argument("--alias", action="append", default=[], help="别名，可重复")
    p.add_argument("--year", type=int, default=None, help="更新表的年份标记")
    p.add_argument("--file", default=str(DEFAULT_PATH))

    p = sub.add_parser("audit")
    p.add_argument("--workspace", required=True)
    p.add_argument("--file", default=str(DEFAULT_PATH))

    args = ap.parse_args()
    if args.cmd == "list":
        return cmd_list(Path(args.file))
    if args.cmd == "add":
        return cmd_add(Path(args.file), args.name, args.if_value, args.alias, args.year)
    if args.cmd == "audit":
        return cmd_audit(Path(args.file), Path(args.workspace).resolve())
    return 1


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, OSError):
        pass
    sys.exit(main())
