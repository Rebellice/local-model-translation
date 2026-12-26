#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""run_all.py — 一条命令跑完翻译流水线（解析 → 取图 → [agent 翻译] → 组装 → 内联 → QA）。

翻译与语义校对由 AI agent 完成（不调用任何本地模型）。
脚本侧只做机械步骤：解析、取图、出翻译任务、回收译文、组装、断言。

用法：
    # 从 JATS XML 跑到「翻译任务就绪」，agent 翻完后再续跑
    python run_all.py --workspace <ws> --input article.xml --source jats \
        --title "标题_中英对照.html" --pmcid PMC0000000 --doi 10.1002/xxxx --to translate

    # agent 完成翻译与校对后，续跑组装与断言
    python run_all.py --workspace <ws> --from build --to qa-check

    # 从 PDF 跑（PDF 仅作输入）
    python run_all.py --workspace <ws> --input paper.pdf --source pdf --title "x_中英对照.html"

    # 中途续跑（跳过已有产物的步骤）
    python run_all.py --workspace <ws> --from inline --to qa-check --title "x_中英对照.html"

设计：
    * 每步都是一次独立的 subprocess 调用，输出原样透传，失败即停并给出退出码。
    * `--from` 之前、`--to` 之后的步骤直接跳过，用于断点续跑。
    * translate / refine / qa 三步只产出「交给 agent 的任务」或「回收 agent 的结果」，
      不会自行翻译；agent 按 SKILL.md 的流程介入。
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL_DIR = HERE.parent
PY = sys.executable

STEPS = ["parse", "figs", "translate", "refine", "qa", "build", "inline", "qa-check"]
DESC = {
    "parse": "解析原文 → _tmp/content.json",
    "figs": "取图 → output/figures/figN.{jpg,png}",
    "translate": "生成 agent 翻译任务（agent 翻完后另行 ingest）",
    "refine": "生成精修队列 → _tmp/refine_queue.json",
    "qa": "agent 校对队列 → _tmp/qa_work/tasks（校对后 ingest --apply）",
    "build": "组装 → _tmp/auto/part_full.html",
    "inline": "内联 CSS 与图片 → output/*.html",
    "qa-check": "19 项质量断言",
}


def resolve_glossary(explicit: str | None) -> Path:
    """术语库路径：显式参数 > config.glossary 的内置库；一律返回绝对路径。

    以前 --glossary 缺省时就完全不注入（日志只留一个 glossary=0），而文档里给的
    相对路径在文献工作区 cwd 下同样静默失效 —— 两种都让人以为「术语库没起作用」
    却查不到原因。这里统一兜到绝对路径，并在文件缺失时明确警告。
    """
    if explicit:
        p = Path(explicit)
        if not p.is_absolute():
            cand = SKILL_DIR / p
            p = cand if cand.exists() else p
        return p.resolve()
    import json
    cfg: dict = {}
    cp = SKILL_DIR / "assets" / "config.json"
    if cp.exists():
        cfg = json.loads(cp.read_text(encoding="utf-8"))
    g = cfg.get("glossary") or {}
    d = Path(str(g.get("dir") or "glossary"))
    if not d.is_absolute():
        d = SKILL_DIR / d
    return (d / f"{g.get('default_domain') or 'default'}.json").resolve()


def run_step(name: str, argv: list[str], ws: Path) -> int:
    print("\n" + "=" * 66)
    print(f"[STEP] {name} — {DESC[name]}")
    print("=" * 66, flush=True)
    proc = subprocess.run([PY] + argv, cwd=str(ws), capture_output=False)
    if proc.returncode != 0:
        print(f"\n[FAIL] {name} 退出码 {proc.returncode}，流水线中止", flush=True)
        return proc.returncode
    print(f"[OK] {name}", flush=True)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="一条命令跑完翻译流水线")
    ap.add_argument("--workspace", required=True)
    ap.add_argument("--input", default=None, help="原始文件（PDF 或 JATS XML）")
    ap.add_argument("--source", choices=["jats", "pdf"], default="jats")
    ap.add_argument("--title", default=None, help="输出 HTML 文件名，默认从 meta.title 生成")
    ap.add_argument("--from", dest="from_step", choices=STEPS, default="parse")
    ap.add_argument("--to", dest="to_step", choices=STEPS, default="translate")
    ap.add_argument("--ingest", action="store_true",
                    help="translate 步骤跑完 prepare 后直接回收 agent 已写好的译文")
    ap.add_argument("--mode", choices=["none", "full", "slice"], default="full")
    ap.add_argument("--no-mask", action="store_true", help="关闭保守原子占位符 Masking")
    ap.add_argument("--no-tm", action="store_true", help="关闭固定标题字典/模板/句级 TM")
    ap.add_argument("--no-repair", action="store_true", help="关闭 ingest 后确定性自动修复")
    ap.add_argument("--glossary", default=None,
                    help="术语库 json；不传则用 config.glossary 指向的内置库（绝对路径）")
    ap.add_argument("--pmcid", default="", help="figs 步骤需要（JATS 路线）")
    ap.add_argument("--doi", default="", help="figs 步骤需要（JATS 路线）")
    ap.add_argument("--journal", default="")
    ap.add_argument("--first-page-body", type=int, default=1)
    args = ap.parse_args()

    ws = Path(args.workspace).resolve()
    tmp = ws / "_tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    out_dir = ws / "output"
    out_dir.mkdir(parents=True, exist_ok=True)

    i0 = STEPS.index(args.from_step)
    i1 = STEPS.index(args.to_step)
    if i0 > i1:
        sys.exit(f"[FATAL] --from {args.from_step} 排在 --to {args.to_step} 之后")

    do = {s: (i0 <= STEPS.index(s) <= i1) for s in STEPS}

    # ---------- 前置检查
    if do["parse"] and not args.input:
        sys.exit("[FATAL] 需要 --input（PDF 或 JATS XML）")
    if do["parse"] and args.input and not Path(args.input).exists():
        sys.exit(f"[FATAL] 找不到输入文件：{args.input}")
    if not do["parse"] and not (tmp / "content.json").exists():
        sys.exit(f"[FATAL] 从 {args.from_step} 开始需要 {tmp / 'content.json'}，先跑 parse")

    # ---------- parse
    if do["parse"]:
        inp = str(Path(args.input).resolve())
        if args.source == "jats":
            argv = [str(HERE / "parse_jats.py"), "--xml", inp, "--workspace", str(ws)]
            if args.journal:
                argv += ["--journal", args.journal]
            if args.doi:
                argv += ["--doi", args.doi]
        else:
            argv = [str(HERE / "parse_pdf.py"), "--pdf", inp, "--workspace", str(ws),
                    "--first-page-body", str(args.first_page_body)]
        rc = run_step("parse", argv, ws)
        if rc:
            return rc
        # parse 之后把 XML 复制到 _tmp，供 figs 步骤用
        if args.source == "jats":
            import shutil
            dst = tmp / "article.xml"
            if not dst.exists():
                shutil.copy2(inp, dst)

    # ---------- figs
    def _existing_fig_nums(d: Path) -> set[int]:
        import re
        nums: set[int] = set()
        if not d.exists():
            return nums
        for ext in ("jpg", "jpeg", "png"):
            for fp in d.glob(f"fig[0-9]*.{ext}"):
                m = re.search(r"fig(\d+)", fp.name)
                if m and fp.stat().st_size > 0:
                    nums.add(int(m.group(1)))
        return nums

    n_fig_got = -1
    if do["figs"]:
        import json as _json
        fig_dir = out_dir / "figures"
        content_data = _json.loads((tmp / "content.json").read_text(encoding="utf-8")) or {}
        declared_figs = {
            int(it["fig"]) for it in (content_data.get("items") or [])
            if it.get("type") == "fig" and str(it.get("fig") or "").isdigit()
        }
        have_figs = _existing_fig_nums(fig_dir)
        xml = tmp / "article.xml"
        if declared_figs and declared_figs <= have_figs:
            print(f"\n[SKIP] figs：output/figures 已有全部 {len(declared_figs)} 张图", flush=True)
            n_fig_got = len(have_figs)
        elif xml.exists() and (args.pmcid or args.doi):
            argv = [str(HERE / "fetch_figs.py"), str(xml), args.pmcid, args.doi, str(fig_dir)]
            rc = run_step("figs", argv, ws)
            have_figs = _existing_fig_nums(fig_dir)
            n_fig_got = len(have_figs)
            if rc or (declared_figs and n_fig_got == 0):
                # 取图全失败时立刻中止：继续跑只会在 inline 阶段因占位符填不上而失败，
                # 错误信息离现场太远，排查成本高（实测踩过）。
                print("\n[FATAL] 一张图都没取到，后续 inline 必然报 'unresolved placeholders'。")
                print("  三条路，任选其一：")
                print("    ① 重试：EPMC/PMC 偶发 5xx，隔几分钟再跑一次 --from figs --to inline")
                print("    ② 手工放图：把 fig1.{jpg,png}…figN.{jpg,png} 放进 output\\figures，再 --from build --to inline")
                print("    ③ 复用同篇旧工作区的图：copy <旧ws>\\output\\figures\\*.{jpg,png} 到本工作区")
                return 1
            if declared_figs and not (declared_figs <= have_figs):
                miss_figs = sorted(declared_figs - have_figs)
                print(f"[WARN] 取到 {n_fig_got}/{len(declared_figs)} 张图，缺失 {miss_figs}，inline 会报缺占位符", flush=True)
        else:
            print("\n[SKIP] figs：没有 _tmp/article.xml 或没给 --pmcid/--doi", flush=True)

    # ---------- translate（出 agent 翻译任务；--ingest 则顺带回收已写好的译文）
    if do["translate"]:
        argv = [str(HERE / "agent_translate.py"), "prepare",
                "--workspace", str(ws), "--mode", args.mode]
        if args.no_mask:
            argv += ["--no-mask"]
        if args.no_tm:
            argv += ["--no-tm"]
        gloss = resolve_glossary(args.glossary)
        if gloss.exists():
            argv += ["--glossary", str(gloss)]
        else:
            print(f"[WARN] 术语库不存在，本次裸翻：{gloss}", flush=True)
        rc = run_step("translate", argv, ws)
        if rc:
            return rc
        if args.ingest:
            in_argv = [str(HERE / "agent_translate.py"), "ingest", "--workspace", str(ws)]
            if args.no_repair:
                in_argv += ["--no-repair"]
            rc = run_step("ingest", in_argv, ws)
            if rc:
                print("[WARN] ingest 有缺项（agent 译文没写全），继续后续步骤", flush=True)

    # ---------- refine（只出清单，翻译/校对由 agent 做）
    if do["refine"]:
        rc = run_step("refine", [str(HERE / "refine.py"), "--workspace", str(ws)], ws)
        if rc:
            return rc

    # ---------- qa（出 agent 校对任务；校对结果由 agent 写入后另行 ingest）
    if do["qa"]:
        qa_argv = [str(HERE / "qa_agent.py"), "prepare", "--workspace", str(ws)]
        rc = run_step("qa", qa_argv, ws)
        if rc:
            print("[WARN] 校对任务生成有失败项，继续后续步骤", flush=True)

    # ---------- build
    if do["build"]:
        rc = run_step("build", [str(HERE / "build_bilingual.py"), "--workspace", str(ws)], ws)
        if rc:
            return rc

    # ---------- inline
    title = args.title
    if not title:
        import json
        meta = (json.loads((tmp / "content.json").read_text(encoding="utf-8")) or {}).get("meta", {})
        base = (meta.get("title_zh") or meta.get("title") or "translation").strip()
        base = "".join(c for c in base if c not in '\\/:*?"<>|')[:60]
        title = f"{base}_中英对照.html"
    if do["inline"]:
        argv = [str(HERE / "build_html.py"), str(SKILL_DIR), str(ws), title,
                "--parts-dir", str(tmp / "auto")]
        rc = run_step("inline", argv, ws)
        if rc:
            return rc

    # ---------- qa-check（交付前断言，必须最后跑）
    if do["qa-check"]:
        rc = run_step("qa-check", [str(HERE / "qa_check.py"), "--workspace", str(ws), "--stage", "all"], ws)
        if rc:
            print("[WARN] QA 有 FAIL，产物已生成但请人工核对后再交付", flush=True)
            return rc

    print("\n" + "=" * 66)
    print(f"[DONE] 产物目录：{out_dir}")
    for p in sorted(out_dir.glob("*")):
        if p.is_file():
            print(f"  {p.name}  ({p.stat().st_size / 1048576:.2f} MB)")
    print("=" * 66)
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, OSError):
        pass
    sys.exit(main())
