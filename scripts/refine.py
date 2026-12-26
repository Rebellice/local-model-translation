#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""refine.py — 生成精修队列并给出「值不值得精修」的判定。

只出清单，不做翻译也不改译文。flags 命中的条目交给 agent 定点校对
（qa_agent.py prepare → agent 逐条校对 → ingest）。

用法：
    python refine.py --workspace <ws> [--json] [--limit 20]

输出：
    <ws>/_tmp/refine_queue.json   待处理清单（含原文、现译文、命中的 flag、相关术语）

判定规则（与 SKILL.md 的决策表一致）：
    命中率 ≤15%  绿：自动兜底即可，不必逐条精修
    15–25%       黄：先查翻译交接质量（分块是否切坏、术语是否注入），再复测
    25–45%       橙：停下来排查系统性问题（底本质量、分块粒度），别急着逐段改
    >45%         红：该配置淘汰
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL_DIR = HERE.parent
sys.path.insert(0, str(HERE))
import agent_translate as at  # noqa: E402

# 硬 flag：会误导读者，必须处理
HARD = {"empty", "echo", "truncated", "merged", "term_missing", "num_missing"}
# 软 flag：可能只是表述差异
SOFT = {"len_ratio", "lang_mix", "chunk_join_suspect", "sample_bad"}


def load(p: Path, default=None):
    if not p.exists():
        return default
    return json.loads(p.read_text(encoding="utf-8"))


def verdict(rate: float) -> tuple[str, str]:
    if rate <= 15:
        return "绿", "自动兜底即可，不必逐条精修"
    if rate <= 25:
        return "黄", "先做 prompt 手术（切片注入 / 查分段粒度）再复测，别急着逐段改"
    if rate <= 45:
        return "橙", "停精修，考虑换更大的模型或更长的上下文"
    return "红", "该配置淘汰：缺陷是系统性的，逐段打补丁不划算"


def main() -> int:
    ap = argparse.ArgumentParser(description="生成精修队列")
    ap.add_argument("--workspace", required=True)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--limit", type=int, default=20, help="清单里最多列几条")
    ap.add_argument("--glossary", default=None,
                    help="术语库 json；不传则复用 config.glossary 内置库")
    args = ap.parse_args()

    ws = Path(args.workspace).resolve()
    tmp = ws / "_tmp"
    content = load(tmp / "content.json", {}) or {}
    zh = load(tmp / "zh.json", {}) or {}
    report = load(tmp / "translate_report.json", {}) or {}
    if not report:
        sys.exit(f"[FATAL] 找不到 {tmp / 'translate_report.json'}，先跑 agent_translate.py ingest")

    gloss_path = at.resolve_glossary(args.glossary)
    glossary = at.load_glossary(gloss_path)
    items = {i["id"]: i for i in content.get("items", [])}

    rows = []
    for iid, rec in report.items():
        flags = rec.get("flags") or []
        if not flags:
            continue
        hard = [f for f in flags if f in HARD]
        rows.append({
            "id": iid,
            "type": rec.get("type"),
            "flags": flags,
            "severity": "hard" if hard else "soft",
            "chars_en": rec.get("chars_en", 0),
            "char_ratio": rec.get("char_ratio", 0),
            "en": items.get(iid, {}).get("en") or "",
            "zh": zh.get(iid, "") or "",
            "terms": [t["en"] for t in at.terms_in(items.get(iid, {}).get("en", ""), glossary, 40)],
        })
    rows.sort(key=lambda r: (r["severity"] != "hard", -r["chars_en"]))

    total = len(report)
    hit = len(rows)
    rate = hit / total * 100 if total else 0.0
    level, advice = verdict(rate)

    out = {
        "workspace": str(ws),
        "total": total,
        "flagged": hit,
        "hit_rate_pct": round(rate, 1),
        "level": level,
        "advice": advice,
        "hard": sum(1 for r in rows if r["severity"] == "hard"),
        "soft": sum(1 for r in rows if r["severity"] == "soft"),
        "queue": rows,
    }
    qpath = tmp / "refine_queue.json"
    qpath.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")

    print(f"命中 {hit} / {total} 段 = {rate:.1f}%   判定：【{level}】{advice}")
    print(f"  硬 flag {out['hard']} 条 / 软 flag {out['soft']} 条")
    if rows:
        print("\n待处理（前 %d 条）：" % min(args.limit, len(rows)))
        for r in rows[: args.limit]:
            mark = "!" if r["severity"] == "hard" else " "
            print(f" {mark} {r['id']:<6} {r['type']:<4} flags={','.join(r['flags']):<28} "
                  f"EN {r['chars_en']:>5} ch, ratio={r['char_ratio']}")
            print(f"     EN: {r['en'][:90]}")
            print(f"     ZH: {r['zh'][:90]}")
    print(f"\n[OK] 清单写入 {qpath}")
    print("[NEXT] agent 逐条校对：qa_agent.py prepare --workspace <ws>，"
          "校对结果 ingest 后 --apply 写回，再 run_all.py --from build --to qa-check")
    if args.json:
        print(json.dumps({k: v for k, v in out.items() if k != "queue"}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, OSError):
        pass
    sys.exit(main())
