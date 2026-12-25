# -*- coding: utf-8 -*-
"""交付前验标题：`--title` 只改文件名，不改 HTML 里的 <title> 与封面 h1。
本脚本用输出文件名里的中文题名核对成品；缺中文就报错，可 --fix 自动补齐。

用法：
    python verify_title.py <html_or_dir> [--fix] [--zh "中文题名"]

退出码：0 = 全部合格；1 = 存在缺中文标题的件（或 --fix 修不了）。
"""
import argparse
import html as htmlmod
import os
import re
import sys

CJK = re.compile(r"[\u4e00-\u9fff]")


def zh_from_filename(path: str) -> str:
    name = os.path.splitext(os.path.basename(path))[0]
    name = re.sub(r"（中英对照.*?）$", "", name).strip()
    return name if CJK.search(name) else ""


def strip_tags(s: str) -> str:
    return htmlmod.unescape(re.sub(r"<[^>]+>", "", s or "")).strip()


def check_one(path: str, zh: str | None, fix: bool) -> tuple[bool, str]:
    raw = open(path, encoding="utf-8").read()
    zh = zh or zh_from_filename(path)
    if not zh:
        return False, "文件名里没有中文题名，无法推断正确标题，请用 --zh 指定"
    problems = []

    m = re.search(r"<title>(.*?)</title>", raw, re.DOTALL)
    title_txt = strip_tags(m.group(1)) if m else ""
    if not title_txt:
        problems.append("缺 <title>")
    elif not CJK.search(title_txt):
        problems.append("<title> 无中文（%s）" % title_txt[:45])

    hs = re.findall(r"<h1(?:\s+class=\"([^\"]*)\")?[^>]*>(.*?)</h1>", raw, re.DOTALL)
    classes = [c or "" for c, _ in hs]
    if "zh" not in classes:
        problems.append("封面缺 <h1 class=\"zh\">")
    if "en" not in classes:
        problems.append("封面缺 <h1 class=\"en\">")
    if "zh" in classes:
        idx = classes.index("zh")
        if not CJK.search(strip_tags(hs[idx][1])):
            problems.append("h1.zh 无中文")

    if not problems:
        return True, "ok"
    if not fix:
        return False, "; ".join(problems)

    # ---- 修复：标题与封面都按「中文 · English」/ 双 h1 重建 ----
    s = raw
    if m:
        en_part = ""
        if CJK.search(title_txt):
            en_part = re.sub(r"^.*?[·:：]\s*", "", title_txt).strip()
        else:
            en_part = title_txt
        new_title = f"{zh} · {en_part}" if en_part else zh
        s = s[:m.start()] + f"<title>{htmlmod.escape(new_title)}</title>" + s[m.end():]

    hm = re.search(r"<h1(?:\s+[^>]*)?>(.*?)</h1>", s, re.DOTALL)
    if hm:
        en_h1 = hm.group(1).strip()
        # 若已有 span.zh/en 内层，拆开取出英文
        sm = re.match(r"<span class=\"zh\">(.*?)</span><span class=\"en\">(.*?)</span>", en_h1, re.DOTALL)
        if sm:
            en_h1 = sm.group(2).strip()
        new_h1 = f'<h1 class="zh">{htmlmod.escape(zh)}</h1>\n<h1 class="en">{en_h1}</h1>'
        s = s[:hm.start()] + new_h1 + s[hm.end():]
    open(path, "w", encoding="utf-8").write(s)
    return True, "已修复: " + "; ".join(problems)


def main() -> int:
    ap = argparse.ArgumentParser(description="交付前验标题（--title 只改文件名的坑）")
    ap.add_argument("target", help="HTML 文件或目录")
    ap.add_argument("--fix", action="store_true", help="缺中文题名时自动补齐")
    ap.add_argument("--zh", default=None, help="指定中文题名（文件名推断不出时用）")
    args = ap.parse_args()

    paths = []
    if os.path.isdir(args.target):
        for root, _, files in os.walk(args.target):
            paths += [os.path.join(root, f) for f in files if f.lower().endswith(".html")]
    elif os.path.isfile(args.target):
        paths = [args.target]
    else:
        print("目标不存在:", args.target, file=sys.stderr)
        return 1
    if not paths:
        print("没有 HTML 文件:", args.target, file=sys.stderr)
        return 1

    bad = []
    for p in sorted(paths):
        ok, msg = check_one(p, args.zh, args.fix)
        print(("OK  " if ok else "BAD "), os.path.basename(p)[:45], "|", msg)
        if not ok:
            bad.append(p)
    if bad:
        print(f"\n{len(bad)} 件标题不合格。修法：python verify_title.py <ws> --fix "
              f"（或在文件名里带中文题名）", file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
