#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Step 5: assemble the bilingual HTML into one self-contained file.

Usage:
    python build_html.py <skill_dir> <workspace> <output_name> [--parts-dir DIR] [--fig-dir DIR]

Reads (in filename order):
    <workspace>/_tmp/part*.html      （或 --parts-dir 指定目录）
                                     片段须含 __FIG1__ .. __FIGn__，可含 __CSS__
Reads:
    <workspace>/output/figures/figN.{jpg,png}   （或 --fig-dir）
    <skill_dir>/assets/bilingual.css            （当 __CSS__ 出现时内联）

Writes:
    <workspace>/output/<output_name>
    <workspace>/_tmp/build_report.txt

2026-11 改动（均为向后兼容的可选增强）：
  * 新增 --parts-dir / --fig-dir；不传时行为与旧版完全一致
  * 图片支持 .png（SKILL.md 建议荧光/线图走 PNG 无损，旧版只 glob .jpg 导致
    「建议走 PNG」在脚本链路里无法落地）
  * <figure> 计数改用正则，带 id/class 属性的图不再漏计
"""
import argparse
import base64
import glob
import os
import re
import sys


def main():
    ap = argparse.ArgumentParser(add_help=False)
    ap.add_argument("skill_dir", nargs="?")
    ap.add_argument("workspace", nargs="?")
    ap.add_argument("out_name", nargs="?")
    ap.add_argument("--parts-dir", default=None)
    ap.add_argument("--fig-dir", default=None)
    ap.add_argument("-h", "--help", action="store_true")
    args = ap.parse_args()

    if args.help or not (args.skill_dir and args.workspace and args.out_name):
        print(__doc__)
        return 1 if not args.help else 0

    skill_dir, workspace, out_name = args.skill_dir, args.workspace, args.out_name

    parts_dir = args.parts_dir or os.path.join(workspace, "_tmp")
    part_paths = sorted(glob.glob(os.path.join(parts_dir, "part*.html")))
    if not part_paths:
        print("no part*.html found under %s" % parts_dir)
        return 1

    html = "\n".join(open(p, encoding="utf-8").read() for p in part_paths)

    # Collect the tokens as *authored in the part files*. Never re-scan the
    # assembled document for leftover tokens: bilingual.css documents the
    # __CSS__ token in its own header comment, so a post-substitution scan
    # would report it as an unresolved placeholder (it did).
    declared = set(re.findall(r"__[A-Z]+\d*__", html))
    filled = set()

    css_path = os.path.join(skill_dir, "assets", "bilingual.css")
    if "__CSS__" in declared:
        if not os.path.exists(css_path):
            print("__CSS__ present but %s missing" % css_path)
            return 1
        html = html.replace("__CSS__", open(css_path, encoding="utf-8").read())
        filled.add("__CSS__")

    fig_dir = args.fig_dir or os.path.join(workspace, "output", "figures")
    by_num = {}
    for ext in ("jpg", "jpeg", "png"):
        for p in glob.glob(os.path.join(fig_dir, "fig[0-9]*.%s" % ext)):
            m = re.search(r"fig(\d+)", os.path.basename(p))
            if not m:
                continue
            num = m.group(1)
            # 同号多格式并存时，优先取最新修改的文件（避免新 PNG 无法覆盖旧 JPG）
            if num not in by_num or os.path.getmtime(p) > os.path.getmtime(by_num[num]):
                by_num[num] = p

    embedded = []
    for num in sorted(by_num, key=lambda x: int(x)):
        fig_path = by_num[num]
        token = "__FIG%s__" % num
        if token not in html:
            continue
        mime = "image/png" if fig_path.lower().endswith(".png") else "image/jpeg"
        b64 = base64.b64encode(open(fig_path, "rb").read()).decode("ascii")
        html = html.replace(token, "data:%s;base64," % mime + b64)
        filled.add(token)
        embedded.append((num, os.path.getsize(fig_path)))

    leftover = sorted(declared - filled)
    if leftover:
        print("ERROR: unresolved placeholders: %s" % leftover)
        print("       (check part*.html for typos and %s for missing figN.jpg/png)" % fig_dir)
        return 1

    out_path = os.path.join(workspace, "output", out_name)
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(html)

    n_fig_open = len(re.findall(r"<figure\b", html))
    n_fig_close = html.count("</figure>")
    checks = [
        "parts merged: %d" % len(part_paths),
        "figures embedded: %d (total %.2f MB)"
        % (len(embedded), sum(s for _, s in embedded) / 1048576.0),
        "<figure> / </figure>: %d / %d" % (n_fig_open, n_fig_close),
        "bilingual paragraph blocks: %d" % len(re.findall(r'class="para\b', html)),
        "output: %s (%.2f MB)" % (out_path, os.path.getsize(out_path) / 1048576.0),
    ]
    report = "\n".join(checks)
    with open(os.path.join(workspace, "_tmp", "build_report.txt"), "w", encoding="utf-8") as fh:
        fh.write(report)
    print(report)
    return 0 if n_fig_open == n_fig_close else 2


if __name__ == "__main__":
    sys.exit(main())
