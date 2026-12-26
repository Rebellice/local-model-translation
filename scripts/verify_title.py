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
    name = re.sub(r"[_（(]中英对照.*?[）)]?$", "", name).strip()
    return name if CJK.search(name) else ""


def strip_tags(s: str) -> str:
    return htmlmod.unescape(re.sub(r"<[^>]+>", "", s or "")).strip()


_HERO_RE = re.compile(r'(<header\b[^>]*class\s*=\s*["\'][^"\']*\bhero\b[^"\']*["\'][^>]*>)(.*?)(</header>)', re.DOTALL | re.IGNORECASE)
_H1_RE = re.compile(r"<h1(\b[^>]*)>(.*?)</h1>", re.DOTALL | re.IGNORECASE)
_CLASS_ATTR_RE = re.compile(r'class\s*=\s*(?:"([^"]*)"|\'([^\']*)\')', re.IGNORECASE)


def _h1_classes(attrs: str) -> set[str]:
    m = _CLASS_ATTR_RE.search(attrs or "")
    if not m:
        return set()
    val = m.group(1) if m.group(1) is not None else (m.group(2) or "")
    return {c.strip().lower() for c in val.split() if c.strip()}


def check_one(path: str, zh: str | None, fix: bool) -> tuple[bool, str]:
    raw = open(path, encoding="utf-8").read()
    zh = zh or zh_from_filename(path)
    if not zh:
        return False, "文件名里没有中文题名，无法推断正确标题，请用 --zh 指定"
    problems = []

    m = re.search(r"<title>(.*?)</title>", raw, re.DOTALL | re.IGNORECASE)
    title_txt = strip_tags(m.group(1)) if m else ""
    if not title_txt:
        problems.append("缺 <title>")
    elif not CJK.search(title_txt):
        problems.append("<title> 无中文（%s）" % title_txt[:45])

    hero_m = _HERO_RE.search(raw)
    hero_body = hero_m.group(2) if hero_m else raw
    hs = [( _h1_classes(hm.group(1)), hm.group(2), hm) for hm in _H1_RE.finditer(hero_body)]
    zh_hs = [h for h in hs if "zh" in h[0]]
    en_hs = [h for h in hs if "en" in h[0]]
    if not zh_hs:
        problems.append('封面缺 <h1 class="zh">')
    elif not CJK.search(strip_tags(zh_hs[0][1])):
        problems.append("h1.zh 无中文")
    if len(zh_hs) > 1:
        problems.append(f'封面重复 <h1 class="zh">（{len(zh_hs)} 个）')
    if not en_hs:
        problems.append('封面缺 <h1 class="en">')
    if len(en_hs) > 1:
        problems.append(f'封面重复 <h1 class="en">（{len(en_hs)} 个）')
    if zh_hs and en_hs and zh_hs[0][2].start() > en_hs[0][2].start():
        problems.append("封面顺序反了（应 h1.zh 在上、h1.en 在下）")

    if not problems:
        return True, "ok"
    if not fix:
        return False, "; ".join(problems)

    # ---- 修复：限定在 <header class="hero"> 内重建双 h1（中文在上、英文在下）----
    s = raw
    zh_val = strip_tags(zh_hs[0][1]) if (zh_hs and CJK.search(strip_tags(zh_hs[0][1]))) else zh
    en_val = ""
    if en_hs:
        en_val = en_hs[0][1].strip()
    else:
        for cls_set, content, _ in hs:
            if "zh" in cls_set:
                continue
            cand = content.strip()
            sm = re.match(r'<span\s+class=["\']zh["\']>(.*?)</span>\s*<span\s+class=["\']en["\']>(.*?)</span>',
                          cand, re.DOTALL | re.IGNORECASE)
            if sm:
                en_val = sm.group(2).strip()
                break
            if not CJK.search(strip_tags(cand)):
                en_val = cand
                break

    if m:
        if CJK.search(title_txt):
            en_part = re.sub(r"^.*?[·:：]\s*", "", title_txt).strip()
            if CJK.search(en_part):
                en_part = strip_tags(en_val)
        else:
            en_part = title_txt or strip_tags(en_val)
        new_title = f"{zh_val} · {en_part}" if en_part else zh_val
        s = s[:m.start()] + f"<title>{htmlmod.escape(new_title)}</title>" + s[m.end():]

    hero_m2 = _HERO_RE.search(s)
    if hero_m2:
        h_open, h_inner, h_close = hero_m2.group(1), hero_m2.group(2), hero_m2.group(3)
        h_matches = list(_H1_RE.finditer(h_inner))
        if h_matches:
            new_lines = [f'<h1 class="zh">{htmlmod.escape(zh_val)}</h1>']
            if en_val:
                new_lines.append(f'<h1 class="en">{en_val}</h1>')
            new_block = "\n".join(new_lines)
            first_start = h_matches[0].start()
            # 用新双 h1 替换第一个 h1，并删除 hero 内其余 h1（防止重复）
            rebuilt = [h_inner[:first_start], new_block]
            prev_end = h_matches[0].end()
            for hm in h_matches[1:]:
                gap = h_inner[prev_end:hm.start()]
                if gap.strip():
                    rebuilt.append(gap)
                prev_end = hm.end()
            rebuilt.append(h_inner[prev_end:])
            new_hero = h_open + "".join(rebuilt) + h_close
            s = s[:hero_m2.start()] + new_hero + s[hero_m2.end():]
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
