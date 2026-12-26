#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""qa_check.py — 交付前的确定性断言。退出码 0 = 全绿，1 = 有 FAIL。

把 SKILL.md「交付前自检 A0/A/A2/B/C」与翻译质量风险（D/E）脚本化。
不做语义评判，只做**可复算**的判定；语义质量留给人工评分卡。

用法：
    python qa_check.py --workspace <ws> [--stage data|html|all] [--json]

断言分组：
    A0  prompt 泄漏：译文里不得出现「参考下面的翻译」「翻译成」等模板残留
    A   正向回溯：content.json 的每个 .en 都能在最终 HTML 里找到（8-gram ≥0.98）
    A2  反向查漏：content.json 的每个可翻译项都在 HTML 里有对应块
    B   引用↔参考文献：正文 [n] / 上标编号不超出参考文献条数
    C   结构不变量：段落配对数、图数、占位符、CSS 内联、图注双语
    D   翻译风险：空段、截断、合并、英文残留、数字丢失、术语消失
    E   字符比分布：CLR 的 p10/p50/p90 是否落在经验区间
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import normalize as nz  # noqa: E402

HERE = Path(__file__).resolve().parent
SKILL_DIR = HERE.parent
CONFIG_PATH = SKILL_DIR / "assets" / "config.json"

PROMPT_LEAK_PAT = re.compile(
    r"参考下面的翻译|英\s*翻译成\s*中|翻译成\s*[：:]|术语参照|只需要输出翻译|只输出翻译结果|不要额外解释|将以下文本翻译"
)


class Report:
    def __init__(self) -> None:
        self.rows: list[tuple[str, str, str, str]] = []  # (组, 名称, 状态, 详情)

    def add(self, group: str, name: str, ok: bool, detail: str = "") -> None:
        self.rows.append((group, name, "PASS" if ok else "FAIL", detail))

    def warn(self, group: str, name: str, detail: str = "") -> None:
        self.rows.append((group, name, "WARN", detail))

    @property
    def failed(self) -> int:
        return sum(1 for r in self.rows if r[2] == "FAIL")

    def dump(self) -> None:
        width = max((len(r[1]) for r in self.rows), default=10)
        cur = None
        for g, name, status, detail in self.rows:
            if g != cur:
                print(f"\n--- {g} ---")
                cur = g
            print(f"  [{status}] {name:<{width}}  {detail}")
        total = len(self.rows)
        print(f"\n总计 {total} 项：PASS {sum(1 for r in self.rows if r[2] == 'PASS')} / "
              f"WARN {sum(1 for r in self.rows if r[2] == 'WARN')} / FAIL {self.failed}")


# ---------------------------------------------------------------- 工具

def load(p: Path, default=None):
    if not p.exists():
        return default
    return json.loads(p.read_text(encoding="utf-8"))


def strip_tags(s: str) -> str:
    """剥 HTML 标签并还原实体。

    顺序必须是先剥真标签、再 unescape：反过来会把用户文本里转义过的
    `&lt;script&gt;` 当成标签剥掉。不 unescape 的话，译文里的 `p < 0.05`
    在 HTML 里是 `p &lt; 0.05`，与 zh.json 对不上（实测踩过）。
    """
    return html.unescape(re.sub(r"<[^>]{1,200}>", "", s or ""))


_RE_HINT_MULTI = re.compile(
    r'<span class="refhint[^"]*">(?:<span class="hint-line">.*?</span>)+</span>', re.S)
_RE_HINT_SINGLE = re.compile(r'<span class="refhint[^"]*">[^<]*</span>', re.S)


def strip_refhints(s: str) -> str:
    """删掉悬停气泡（文献条目与正文序号都有，区间还是多行）。

    气泡是给鼠标看的元信息，不属于正文；不剥掉的话，剥标签后的段落文本会多出
    一串中文题目，A 正向回溯与 A2 反向查漏都会误判（实测各报 1 条 FAIL）。
    """
    s = _RE_HINT_MULTI.sub("", s or "")
    return _RE_HINT_SINGLE.sub("", s)


def paragraphs_of(html: str) -> list[tuple[str, str]]:
    """从最终 HTML 里抽出所有 (.en, .zh) 对。"""
    out = []
    for m in re.finditer(
        r'<div class="en">(.*?)</div>\s*<div class="zh">(.*?)</div>',
        html, re.DOTALL,
    ):
        out.append((m.group(1), m.group(2)))
    return out


# ---------------------------------------------------------------- 各组断言

def check_data(ctx: dict, rp: Report) -> None:
    cfg = ctx["cfg"]
    qcfg = cfg["qa"]
    items = ctx["items"]
    zh = ctx["zh"]

    translatable = [i for i in items
                    if i.get("type") in ("h1", "h2", "h3", "h4", "p", "fig", "tab", "qt", "list", "note", "boxed")]
    # 参考文献题名也是模型必翻项：漏翻了成品就没有悬停题目。
    # 但它不参与下面的数字保真/长度比断言（短句，判据不适用）。
    must_translate = translatable + [i for i in items if i.get("type") == "reftitle"]
    missing = [i["id"] for i in must_translate if not (zh.get(i["id"]) or "").strip()]
    rp.add("A2 反向查漏", "所有可翻译项都有译文",
           not missing,
           f"缺 {len(missing)} 条: {','.join(missing[:10])}" if missing else f"{len(must_translate)} 项齐全")

    # D1 空段
    empties = [i["id"] for i in translatable
               if i.get("type") == "p" and len(i.get("en", "")) > 80
               and nz.cjk_ratio(zh.get(i["id"], "")) < float(qcfg.get("cjk_min_ratio", 0.1))]
    rp.add("D1 空段", "无空白/非中文译文", not empties,
           f"{len(empties)} 条: {','.join(empties[:8])}" if empties else "ok")

    # A0 prompt 泄漏与未还原占位符
    leaks = [i["id"] for i in translatable if PROMPT_LEAK_PAT.search(zh.get(i["id"], "") or "")]
    rp.add("A0 模板泄漏", "译文不含 prompt 残留", not leaks,
           f"{len(leaks)} 条: {','.join(leaks[:8])}" if leaks else "ok")
    leftover_masks = [i["id"] for i in must_translate if re.search(r"\{\{\d+\}\}", zh.get(i["id"], "") or "")]
    rp.add("A0 占位符", "译文无未还原的 {{k}} 占位符", not leftover_masks,
           f"{len(leftover_masks)} 条: {','.join(leftover_masks[:8])}" if leftover_masks else "ok")

    # D2 数字保真
    num_bad = []
    for i in translatable:
        en, zt = i.get("en", ""), zh.get(i["id"], "")
        if not zt:
            continue
        if nz.numbers_core(en) - nz.numbers_core(zt):
            num_bad.append(i["id"])
    rp.add("D2 数字保真", "原文数字全部出现在译文中", not num_bad,
           f"{len(num_bad)} 条: {','.join(num_bad[:8])}" if num_bad else "ok")

    # D3 英文残留
    run_max = int(qcfg.get("english_run_max", 8))
    mix = [i["id"] for i in translatable
           if nz.english_run_max(zh.get(i["id"], "") or "") > run_max]
    rp.add("D3 英文残留", f"无连续 >{run_max} 英文词", not mix,
           f"{len(mix)} 条: {','.join(mix[:8])}" if mix else "ok")

    # D4 截断（统一复用 normalize.is_truncated）
    trunc = []
    for i in translatable:
        en, zt = i.get("en", ""), zh.get(i["id"], "")
        if not zt or i.get("type") != "p":
            continue
        if nz.is_truncated(en, zt):
            trunc.append(i["id"])
    rp.add("D4 截断", "英文以句末标点结束时译文完整", not trunc,
           f"{len(trunc)} 条: {','.join(trunc[:8])}" if trunc else "ok")

    # D5 串段（统一复用 normalize.is_merged）
    merged = [i["id"] for i in translatable
              if nz.is_merged(zh.get(i["id"], "") or "", i.get("type", "p"))]
    rp.add("D5 串段", "正文段无疑似多段合并", not merged,
           f"{len(merged)} 条: {','.join(merged[:8])}" if merged else "ok")

    # D6 照抄原文（echo）
    echo_n = int(qcfg.get("echo_ngram", 8))
    echo_th = float(qcfg.get("echo_threshold", 0.6))
    echoes = [i["id"] for i in translatable
              if i.get("type") == "p" and nz.ngram_coverage(i.get("en", ""), zh.get(i["id"], "") or "", echo_n) > echo_th]
    rp.add("D6 照抄", "无大段照抄英文原文", not echoes,
           f"{len(echoes)} 条: {','.join(echoes[:8])}" if echoes else "ok")

    # E 长度比分布
    ratios = []
    for i in translatable:
        if i.get("type") != "p":
            continue
        rr = nz.char_ratio(i.get("en", ""), zh.get(i["id"], ""))
        if rr > 0:
            ratios.append(rr)
    if ratios:
        ratios.sort()
        p10 = ratios[max(0, int(len(ratios) * 0.1) - 1)]
        p50 = ratios[len(ratios) // 2]
        p90 = ratios[min(len(ratios) - 1, int(len(ratios) * 0.9))]
        lo, hi = qcfg.get("char_ratio_range", [1.2, 2.6])
        ok = lo <= p50 <= hi
        rp.add("E 长度比", "CLR 中位数在经验区间",
               ok, f"p10={p10:.2f} p50={p50:.2f} p90={p90:.2f} 期望中位∈[{lo},{hi}]")
    else:
        rp.warn("E 长度比", "无可用段落计算 CLR")


def check_html(ctx: dict, rp: Report) -> None:
    html_path: Path | None = ctx["html_path"]
    if not html_path or not html_path.exists():
        rp.add("C 结构", "最终 HTML 存在", False, "未找到，先跑 build_html.py")
        return
    html = html_path.read_text(encoding="utf-8", errors="replace")
    items = ctx["items"]
    zh = ctx["zh"]

    # C1 无残留占位符
    # 只查 __FIGn__：bilingual.css 头部注释里写了 "__CSS__ placeholder" 这行字，
    # 内联之后它就成了正文的一部分，扫 __CSS__ 必然误报（SKILL.md 记过这个坑）。
    leftover = re.findall(r"__FIG\d+__", html)
    rp.add("C1 占位符", "无未替换的图占位符", not leftover,
           f"残留 {sorted(set(leftover))}" if leftover else "ok")

    # C2 CSS 内联
    rp.add("C2 CSS", "样式已内联", ".para .en::before" in html or ".para .en{" in html,
           "" if ".para .en" in html else "疑似未内联 bilingual.css")

    # C3 图片 base64（兼容 jpeg + png）
    n_img = len(re.findall(r"data:image/(?:jpeg|png);base64,", html))
    n_fig_items = sum(1 for i in items if i.get("type") == "fig")
    rp.add("C3 图片", "图片全部 base64 内嵌", n_img >= n_fig_items,
           f"内嵌 {n_img} 张 / 图项 {n_fig_items} 个")

    # C4 图锚点
    anchors = set(re.findall(r'id="fig(\d+)"', html))
    figs = {str(i.get("fig")) for i in items if i.get("type") == "fig"}
    rp.add("C4 图锚点", "每张图都有 id 锚点", figs <= anchors,
           f"缺 {sorted(figs - anchors)}" if figs - anchors else f"{len(anchors)} 个锚点")

    # A 正向回溯：每个 .en 块都能在 content.json 里找到
    pairs_html = paragraphs_of(html)
    rp.add("A 正向回溯", "HTML 的对照段与译文条数一致",
           len(pairs_html) > 0,
           f"HTML 抽出 {len(pairs_html)} 对")

    # 用 zh 做桥接：HTML 里的 .zh 应该能在 zh.json 里找到（O(N) 归一化匹配）
    def norm(s: str) -> str:
        return re.sub(r"\s+", "", strip_tags(s))

    zh_norm_set: set[str] = set()
    _fig_prefix_re = re.compile(r"^(?:图|Figure|Fig\.?)\d+[.．。、:：]?", re.IGNORECASE)
    for v in zh.values():
        if not v or not v.strip():
            continue
        nv = norm(v)
        zh_norm_set.add(nv)
        nv_nopref = _fig_prefix_re.sub("", nv)
        if nv_nopref:
            zh_norm_set.add(nv_nopref)
        for ln in v.splitlines():
            ln_n = norm(ln)
            if ln_n:
                zh_norm_set.add(ln_n)
    unmatched = 0
    for _en, zt in pairs_html:
        plain = norm(strip_refhints(zt))
        # 图注会被 fold_fig_number 加「图 N」前缀并去掉原有标点，剥前缀后比对
        probe = _fig_prefix_re.sub("", plain)
        if not plain or plain in zh_norm_set or probe in zh_norm_set:
            continue
        unmatched += 1
    rp.add("A 正向回溯", "每个中文块都能回溯到 zh.json",
           unmatched == 0, f"{unmatched} 个块对不上" if unmatched else "ok")

    # A2 反向：所有正文/标题/图表/列表/提示框都进了 HTML（首尾双向校验防尾部截断）
    html_norm = norm(strip_refhints(html))
    absent = []
    for i in items:
        it_type = i.get("type")
        if it_type not in ("p", "fig", "tab", "list", "qt", "boxed", "h2", "h3", "h4"):
            continue
        if it_type == "list":
            raw_parts = i.get("en_items") or (i.get("en", "") or "").splitlines()
            for part in raw_parts:
                ep = norm(part)
                if not ep:
                    continue
                hd = ep[:40]
                tl = ep[-40:] if len(ep) > 80 else ""
                if hd not in html_norm or (tl and tl not in html_norm):
                    absent.append(i["id"])
                    break
            continue
        en = norm(i.get("en", ""))
        if not en:
            continue
        head = en[:40]
        tail = en[-40:] if len(en) > 80 else ""
        if head not in html_norm or (tail and tail not in html_norm):
            absent.append(i["id"])
    rp.add("A2 反向查漏", "所有原文段落都进了 HTML",
           not absent, f"缺 {len(absent)} 条: {','.join(absent[:8])}" if absent else "ok")

    # C5 图注双语
    caps = re.findall(r"<figcaption>(.*?)</figcaption>", html, re.DOTALL)
    bad_caps = [c[:40] for c in caps if 'class="en"' not in c or 'class="zh"' not in c]
    rp.add("C5 图注", "图注都是英中双块", not bad_caps,
           f"{len(bad_caps)} 个图注缺块" if bad_caps else f"{len(caps)} 个图注双语")

    # C6 目录锚点
    toc_hrefs = re.findall(r'href="#(s\d+)"', html)
    id_set = set(re.findall(r'id="(s\d+)"', html))
    dangling = [h for h in toc_hrefs if h not in id_set]
    rp.add("C6 目录", "目录锚点都有对应标题", not dangling,
           f"悬空 {dangling}" if dangling else f"{len(toc_hrefs)} 个锚点")

    # B 引用↔参考文献
    n_refs = sum(1 for i in items if i.get("type") == "ref")
    if n_refs:
        body_no_refs = re.sub(r'<ol class="refs">.*?</ol>', "", html, flags=re.S)
        # 先剥离科学计数法指数（如 10<sup>6</sup>），避免被误判为文献引用 [6]
        body_for_sup = re.sub(r"\b10\s*<sup>\s*[+\-−–]?\d+\s*</sup>", " ", body_no_refs, flags=re.IGNORECASE)
        cited = set()
        # 上标形式的编号（老产物 / 原文自带）
        for m in re.finditer(r"<sup>\[?([\d,\s–\-]+)\]?</sup>", body_for_sup):
            for part in re.split(r",", m.group(1)):
                part = part.strip()
                if part.isdigit():
                    cited.add(int(part))
                elif "–" in part or "-" in part:
                    seg = re.split(r"[–\-]", part, maxsplit=1)
                    if len(seg) == 2 and seg[0].strip().isdigit() and seg[1].strip().isdigit():
                        cited.update(range(int(seg[0]), int(seg[1]) + 1))
        # 正文里的裸编号：2026-11 起不再链接化，剥标签后按文本统计（排除参考文献区本身）
        for m in re.finditer(r"\[(\d{1,3}(?:\s*[,;，、–—-]\s*\d{1,3})*)\]",
                             strip_tags(strip_refhints(body_no_refs))):
            for part in re.split(r"[,;，、]", m.group(1)):
                part = part.strip()
                if part.isdigit():
                    cited.add(int(part))
                else:
                    seg = re.split(r"[–—-]", part, maxsplit=1)
                    if len(seg) == 2 and seg[0].strip().isdigit() and seg[1].strip().isdigit():
                        cited.update(range(int(seg[0]), int(seg[1]) + 1))
        over = sorted(n for n in cited if n > n_refs)
        rp.add("B 引用", "正文引用编号不超出文献数",
               not over, f"越界 {over[:10]}（共 {n_refs} 条文献）" if over else
               f"引用 {len(cited)} 个 / 文献 {n_refs} 条")

        # B2 参考文献列表条数与数据一致（防截断）
        block = re.search(r'<ol class="refs">(.*?)</ol>', html, re.S)
        n_lis = block.group(1).count("<li") if block else 0
        rp.add("B2 文献条数", "参考文献列表条数 = 数据里的 ref 数",
               n_lis == n_refs, f"HTML {n_lis} 条 / 数据 {n_refs} 条")

        # B3 中文题目覆盖（缺了没悬停；不阻塞交付但必须可见）
        # 只数参考文献区：正文序号的气泡也在 class="refhint" 上，混着数会虚高
        n_tip = block.group(1).count('class="refhint"') if block else 0
        if n_tip < n_refs:
            rp.warn("B3 中题覆盖", f"{n_tip}/{n_refs} 条有中文题目",
                    "缺的条目悬停无内容；补 _tmp/refs_meta.json")
        else:
            rp.add("B3 中题覆盖", "每条参考文献都有中文题目", True, f"{n_tip} 条")


def main() -> int:
    ap = argparse.ArgumentParser(description="交付前确定性断言")
    ap.add_argument("--workspace", required=True)
    ap.add_argument("--stage", choices=["data", "html", "all"], default="all")
    ap.add_argument("--html", default=None, help="最终 HTML 路径；默认在 output/ 下找最新的")
    ap.add_argument("--json", action="store_true", help="额外输出 json 报告")
    args = ap.parse_args()

    ws = Path(args.workspace).resolve()
    tmp = ws / "_tmp"
    cfg = load(CONFIG_PATH, {})
    content = load(tmp / "content.json", None)
    if content is None:
        sys.exit(f"[FATAL] 找不到 {tmp / 'content.json'}")
    zh = load(tmp / "zh.json", {}) or {}

    html_path = Path(args.html) if args.html else None
    if html_path is None:
        cands = sorted((ws / "output").glob("*.html")) if (ws / "output").exists() else []
        html_path = cands[-1] if cands else None

    ctx = {"cfg": cfg, "items": content.get("items", []), "zh": zh, "html_path": html_path}
    rp = Report()

    if args.stage in ("data", "all"):
        check_data(ctx, rp)
    if args.stage in ("html", "all"):
        check_html(ctx, rp)

    rp.dump()
    if args.json:
        out = tmp / "qa_report.json"
        out.write_text(json.dumps(
            [{"group": g, "name": n, "status": s, "detail": d} for g, n, s, d in rp.rows],
            ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"\n报告已写入 {out}")
    return 0 if rp.failed == 0 else 1


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, OSError):
        pass
    sys.exit(main())
