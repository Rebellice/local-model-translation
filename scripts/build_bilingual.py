#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""build_bilingual.py — 结构化内容 + 译文 → 单个 HTML 片段（交给 build_html.py 收尾）。

输入：
    _tmp/content.json       parse_*.py 产出的有序 items
    _tmp/zh.json            agent_translate.py ingest 产出的 id -> 中文
    _tmp/placement.json     可选，place_figs.py 的图位置（0 基段落下标）
    _tmp/refs_meta.json     可选，参考文献元数据 {"1": {"title_zh": "...", "journal": "...", "if": 48.5}}
    output/figures/figN.jpg 图片（由 build_html.py 内联为 base64）

输出：
    _tmp/auto/part_full.html   含 __CSS__ 与 __FIGn__ 占位符

DOM 严格遵循 assets/bilingual.css 的约定：
    .para > .en + .zh           对照段落（标签由 CSS ::before 生成，正文不写「原文/译文」）
    figure > img + figcaption   图片 + 双语图注
    h2.sec / h3.sub > .en       标题的中英双行
    nav.toc > ol > li > a       可点击目录
    ol.refs > li#refN           参考文献（不翻译）
    a.cite                      正文引用编号 → #refN
    a.refback                   参考文献条目 → 回跳首次引用它的段落
    span.jif                    刊名后的影响因子徽标
    span.refhint                悬停显示的中文题目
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


# ---------------------------------------------------------------- 文本处理

_ALLOWED_INLINE = re.compile(
    r"<(/?)(i|b|em|strong|sup|sub|span|br|scp|u|small)\b([^>]*)>", re.IGNORECASE
)
_SAFE_ATTR = re.compile(r'\s+(class|lang|dir|title)\s*=\s*(?:"([^"]*)"|\'([^\']*)\')', re.IGNORECASE)


def _sanitize_tag(m: re.Match) -> str:
    """仅保留安全属性（class/lang/dir/title），彻底剥离 on* 与 javascript: 等危险属性。"""
    slash, name, raw_attrs = m.group(1), m.group(2).lower(), m.group(3) or ""
    if slash:
        return f"</{name}>"
    safe_parts: list[str] = []
    for am in _SAFE_ATTR.finditer(raw_attrs):
        attr = am.group(1).lower()
        val = am.group(2) if am.group(2) is not None else (am.group(3) or "")
        if "javascript:" in val.lower():
            continue
        safe_parts.append(f' {attr}="{html.escape(val, quote=True)}"')
    self_close = " /" if raw_attrs.rstrip().endswith("/") and name == "br" else ""
    return f"<{name}{''.join(safe_parts)}{self_close}>"


def esc_text(s: str) -> str:
    """中文/纯文本：全量 HTML 转义。"""
    return html.escape(s or "", quote=False)


def keep_html(s) -> str:
    """英文片段：保留白名单行内标签，其余尖括号转义，`&` 转成实体（不动已有实体）。"""
    if not isinstance(s, str):
        if s is None:
            s = ""
        elif isinstance(s, (list, tuple)):
            s = ", ".join(str(x) for x in s)
        else:
            s = str(s)
    # 先把允许的标签换成哨兵
    holders: list[str] = []

    def stash(m: re.Match) -> str:
        holders.append(_sanitize_tag(m))
        return f"\x00{len(holders) - 1}\x00"

    masked = _ALLOWED_INLINE.sub(stash, s)
    masked = html.escape(masked, quote=False)
    # html.escape 会把 & 变成 &amp;，但已有实体（&amp; &lt; &#123;）不该二次转义
    masked = re.sub(r"&amp;(amp|lt|gt|quot|#\d+|#x[0-9a-fA-F]+);", r"&\1;", masked)
    for i, tag in enumerate(holders):
        masked = masked.replace(f"\x00{i}\x00", tag)
    return masked


def fig_label_zh(fig_no: int) -> str:
    return f'<span class="cnum">图 {fig_no}</span>'


def fold_fig_number(text: str, fig_no: int) -> str:
    """把中文图注开头的「图 3」/「图3」/「Figure 3」收进 .cnum，没有就补一个。"""
    t = (text or "").strip()
    if not t:
        return fig_label_zh(fig_no)
    m = re.match(r"^(?:图|Figure|Fig\.?)\s*0*(\d+)\s*[.．。、:：]?\s*", t, re.IGNORECASE)
    if m and int(m.group(1)) == fig_no:
        return fig_label_zh(fig_no) + " " + t[m.end():].strip()
    return fig_label_zh(fig_no) + " " + t


# ---------------------------------------------------------------- 各区块渲染

def render_hero(meta: dict, items: list[dict], zh: dict, if_table: dict | None = None) -> str:
    title_en = meta.get("title") or ""
    title_zh = meta.get("title_zh") or ""
    if not title_zh:
        for it in items:
            if it.get("type") in ("h1", "title"):
                title_zh = zh.get(it["id"], "")
                break

    authors = meta.get("authors") or ""
    if isinstance(authors, (list, tuple)):
        authors = ", ".join(str(a).strip() for a in authors if a)
    journal = meta.get("journal") or ""
    year = meta.get("year") or ""
    doi = meta.get("doi") or ""

    bits = []
    if journal:
        jif = if_for_journal(journal, if_table or {})
        tag = f'<span class="jif">IF {jif:.1f}</span>' if jif else ""
        bits.append(f"<b>{esc_text(journal)}</b>{tag}")
    if year:
        bits.append(esc_text(str(year)))
    if doi:
        # 颜色由样式表的 .doi-link 定义，不再写死内联色，
        # 否则换主题后 DOI 会与背景糊成一片。
        bits.append(f'DOI <a href="https://doi.org/{esc_text(doi)}" '
                    f'class="doi-link">{esc_text(doi)}</a>')

    parts = ['<header class="hero"><div class="inner">',
             '<span class="tag">中英对照全译本</span>']
    if title_zh:
        parts.append(f'<h1 class="zh">{esc_text(title_zh)}</h1>')
    if title_en:
        parts.append(f'<h1 class="en">{keep_html(title_en)}</h1>')
    if authors:
        parts.append(f'<div class="authors">{keep_html(authors)}</div>')
    if bits:
        parts.append(f'<div class="meta">{" · ".join(bits)}</div>')
    parts.append("</div></header>")
    return "\n".join(parts)


def render_toc(sections: list[tuple[str, str, str]]) -> str:
    """sections: [(anchor, 中文标题, 英文标题)]"""
    if not sections:
        return ""
    lis = "\n".join(
        f'<li><a href="#{a}">{esc_text(zh)}</a></li>' for a, zh, _ in sections
    )
    return (f'<nav class="toc">\n<h3>目录 · Contents</h3>\n<ol>\n{lis}\n</ol>\n</nav>')


def render_h2(item: dict, zh_text: str, anchor: str) -> str:
    en = keep_html(item.get("en", ""))
    zt = esc_text(zh_text or item.get("en", ""))
    return (f'<h2 class="sec" id="{anchor}">{zt}'
            f'<span class="en">{en}</span></h2>')


def render_h3(item: dict, zh_text: str) -> str:
    en = keep_html(item.get("en", ""))
    zt = esc_text(zh_text or item.get("en", ""))
    return f'<h3 class="sub">{zt}<span class="en">{en}</span></h3>'


def render_para(item: dict, zh_text: str, extra_class: str = "",
                title_of=None, n_refs: int = 0) -> str:
    cls = "para" + (f" {extra_class}" if extra_class else "")
    pid = str(item.get("id") or "")
    en = keep_html(item.get("en", ""))
    zt = esc_text(zh_text or "")
    if title_of is not None and n_refs:
        en = annotate_cites(en, title_of, n_refs)
        zt = annotate_cites(zt, title_of, n_refs)
    id_attr = f' id="{pid}"' if pid else ""
    return (f'<div class="{cls}"{id_attr}>\n'
            f'<div class="en">{en}</div>\n'
            f'<div class="zh">{zt}</div>\n</div>')


def render_figure(item: dict, zh_text: str) -> str:
    no = int(item.get("fig") or 0)
    en = keep_html(item.get("en", ""))
    zt = fold_fig_number(zh_text, no)
    anchor = f' id="fig{no}"' if no else ""
    long_cls = ' class="long"' if len(item.get("en", "")) > 420 else ""
    return (f'<figure{anchor}{long_cls}>\n'
            f'<img src="__FIG{no}__" alt="Figure {no}">\n'
            f'<figcaption>\n<div class="en">{en}</div>\n'
            f'<div class="zh">{zt}</div>\n</figcaption>\n</figure>')


def render_table_wrap(item: dict, zh_text: str) -> str:
    """表格目前只保留标题/说明的双语对照，表体由 parse 阶段生成原始 HTML。"""
    caption_en = item.get("caption_en") or item.get("en", "")
    body = item.get("html") or ""
    out = []
    if body:
        out.append(body)
    if caption_en or zh_text:
        out.append('<figcaption>')
        if caption_en:
            out.append(f'<div class="en">{keep_html(caption_en)}</div>')
        if zh_text:
            out.append(f'<div class="zh">{esc_text(zh_text)}</div>')
        out.append('</figcaption>')
    return "\n".join(out)


# ---------------------------------------------------------------- 正文引用悬停

CITE_RE = re.compile(r"\[\s*(\d{1,3}(?:\s*[,;，、–—-]\s*\d{1,3})*)\s*\]")
_RANGE_RE = re.compile(r"^(\d{1,3})\s*([–—-])\s*(\d{1,3})$")


def _cite_numbers(inner: str) -> list[int]:
    """把 `1,2` / `1-3` / `1; 2` 展开成编号列表（区间按闭区间展开）。"""
    nums: list[int] = []
    for part in re.split(r"[,;，、]", inner):
        part = part.strip()
        if not part:
            continue
        rm = _RANGE_RE.match(part)
        if rm:
            a, b = int(rm.group(1)), int(rm.group(3))
            if a <= b:
                nums.extend(range(a, b + 1))
        elif part.isdigit():
            nums.append(int(part))
    return nums


def annotate_cites(text_html: str, title_of, n_refs: int) -> str:
    """给正文里的 `[n]` 挂悬停气泡，显示对应文献的中文题目。不做跳转。

    - 单个编号：气泡里就一条题目
    - 区间 `[1-3]`：气泡里**逐条列出**区间内每一篇（带编号前缀）
    - 某篇没有中文题目就跳过该行；全区间都没有则保持纯文本，不产生空气泡
    """
    if not n_refs or not text_html:
        return text_html

    def repl(m: re.Match) -> str:
        nums = _cite_numbers(m.group(1))
        if not nums or any(n < 1 or n > n_refs for n in nums):
            return m.group(0)              # 越界编号原样保留，交给 QA 报错
        rows = [(n, title_of(n)) for n in nums]
        rows = [(n, t) for n, t in rows if t]
        if not rows:
            return m.group(0)
        if len(nums) == 1:
            hint = f'<span class="refhint citehint">{esc_text(rows[0][1])}</span>'
        else:
            lines = "".join(
                f'<span class="hint-line"><b>{n}</b>{esc_text(t)}</span>' for n, t in rows)
            hint = f'<span class="refhint citehint">{lines}</span>'
        return f'<span class="cite" tabindex="0">[{m.group(0)[1:-1]}]{hint}</span>'

    return CITE_RE.sub(repl, text_html)


def render_refs(items: list[dict], refs_meta: dict | None = None,
                ref_titles: dict | None = None) -> str:
    """参考文献：悬停显示中文题目；编号与正文 `[n]` 对应，但**不做跳转**。

    为什么不做跳转：同一篇文献常被正文多处引用，「回跳」只能回到其中一处，
    读者会以为那是唯一定位点，反而误导。

    中文题目有两个来源，后者覆盖前者：
        1. `_tmp/zh.json` 里 `type=reftitle` 的模型译文（parse_jats 抽出的 <article-title>）
        2. `_tmp/refs_meta.json` 的人工 `title_zh`（模型译错时改它）
    """
    refs_meta = refs_meta or {}
    ref_titles = ref_titles or {}
    entries = [it.get("en", "").strip() for it in items if it.get("en", "").strip()]
    if not entries:
        return ""

    lis = []
    for i, raw in enumerate(entries, 1):
        row = refs_meta.get(str(i)) or refs_meta.get(i) or {}
        title_zh = (str(row.get("title_zh") or "").strip()
                    or str(ref_titles.get(i) or "").strip())
        if title_zh:
            lis.append(f'<li tabindex="0">{keep_html(raw)}'
                       f'<span class="refhint">{esc_text(title_zh)}</span></li>')
        else:
            lis.append(f'<li>{keep_html(raw)}</li>')

    return (f'<h2 class="sec" id="refs">参考文献'
            f'<span class="en">References</span></h2>\n'
            f'<ol class="refs">\n{chr(10).join(lis)}\n</ol>')


# ---------------------------------------------------------------- 影响因子

_JIF_PATH = Path(__file__).resolve().parent.parent / "assets" / "journal_if.json"


def load_if_table() -> dict:
    if not _JIF_PATH.exists():
        return {}
    data = json.loads(_JIF_PATH.read_text(encoding="utf-8"))
    return data.get("journals") or {}


def _norm_journal(name: str) -> str:
    """刊名归一化：小写、去点号、标点压成空格。`Nat. Commun.` ↔ `Nat Commun`。"""
    return re.sub(r"[^a-z0-9]+", " ", (name or "").lower()).strip()


def if_for_journal(name: str, table: dict) -> float | None:
    """查**本文所载期刊**的影响因子（标注在开头的刊名后）。

    只做整名匹配：拿不到就返回 None，宁可不标也不错标。
    """
    key = _norm_journal(name)
    if not key or not table:
        return None
    for alias, value in table.items():
        if _norm_journal(alias) == key:
            try:
                return float(value)
            except (TypeError, ValueError):
                return None
    return None



def render_keywords(meta: dict) -> str:
    kws = meta.get("keywords") or []
    if not kws:
        return ""
    spans = "".join(f"<span>{esc_text(k)}</span>" for k in kws)
    return f'<div class="keywords">{spans}</div>'


# ---------------------------------------------------------------- 主构建

def main() -> int:
    ap = argparse.ArgumentParser(description="组装中英对照 HTML 片段")
    ap.add_argument("--workspace", required=True)
    ap.add_argument("--out", default=None, help="默认 _tmp/auto/part_full.html")
    ap.add_argument("--title", default=None, help="覆盖 meta.title_zh")
    args = ap.parse_args()

    ws = Path(args.workspace).resolve()
    tmp = ws / "_tmp"

    content = json.loads((tmp / "content.json").read_text(encoding="utf-8"))
    items: list[dict] = content.get("items", [])
    meta: dict = content.get("meta", {}) or {}
    zh: dict = {}
    zh_path = tmp / "zh.json"
    if zh_path.exists():
        zh = json.loads(zh_path.read_text(encoding="utf-8"))
    refs_meta_path = tmp / "refs_meta.json"
    refs_meta = (json.loads(refs_meta_path.read_text(encoding="utf-8"))
                 if refs_meta_path.exists() else {})
    if_table = load_if_table()

    if args.title:
        meta["title_zh"] = args.title

    # ---- 先扫一遍，确定章节锚点与图清单
    sections: list[tuple[str, str, str]] = []
    figs: list[dict] = []
    refs: list[dict] = []
    sec_i = 0
    for it in items:
        t = it.get("type")
        if t == "h2":
            sec_i += 1
            anchor = f"s{sec_i}"
            it["_anchor"] = anchor
            sections.append((anchor, zh.get(it["id"], "") or it.get("en", ""), it.get("en", "")))
        elif t == "fig":
            figs.append(it)
        elif t == "ref":
            refs.append(it)
        elif t == "refs":  # 兼容「一组参考文献」的写法
            refs.extend(it.get("entries") or [])

    # 参考文献题名的模型译文：parse_jats 产出的 type=reftitle 项，按 ref 序号归位
    ref_titles: dict[int, str] = {}
    for it in items:
        if it.get("type") != "reftitle":
            continue
        try:
            no = int(it.get("ref") or 0)
        except (TypeError, ValueError):
            continue
        z = str(zh.get(it.get("id")) or "").strip()
        if no and z:
            ref_titles[no] = z

    def title_of(n: int) -> str:
        """第 n 条文献的中文题目：人工覆盖 > 模型译文 > 空。"""
        row = refs_meta.get(str(n)) or refs_meta.get(n) or {}
        return (str(row.get("title_zh") or "").strip()
                or str(ref_titles.get(n) or "").strip())

    # ---- 正文
    body: list[str] = []
    placed_figs: set[int] = set()
    for it in items:
        t = it.get("type")
        zt = zh.get(it.get("id"), "")
        if t == "h1" or t == "title":
            continue  # 已在 hero 里
        if t == "h2":
            body.append(render_h2(it, zt, it["_anchor"]))
        elif t == "h3":
            body.append(render_h3(it, zt))
        elif t == "h4":
            body.append(f'<h3 class="sub">{esc_text(zt or it.get("en", ""))}'
                        f'<span class="en">{keep_html(it.get("en", ""))}</span></h3>')
        elif t == "p":
            body.append(render_para(it, zt, "abs" if it.get("role") == "abstract" else "",
                                    title_of, len(refs)))
        elif t == "list":
            en_items = item_list_en(it)
            zh_items = item_list_zh(zt, len(en_items))
            rows = []
            for i, e in enumerate(en_items):
                z = zh_items[i] if i < len(zh_items) else ""
                lid = f'{it.get("id") or "list"}-{i + 1}'
                e_html = keep_html(e)
                z_html = esc_text(z)
                if title_of is not None and refs:
                    e_html = annotate_cites(e_html, title_of, len(refs))
                    z_html = annotate_cites(z_html, title_of, len(refs))
                rows.append(f'<div class="para" id="{lid}">'
                            f'<div class="en">{e_html}</div>'
                            f'<div class="zh">{z_html}</div></div>')
            body.append("\n".join(rows))
        elif t == "fig":
            no = int(it.get("fig") or 0)
            body.append(render_figure(it, zt))
            placed_figs.add(no)
        elif t == "tab":
            no = int(it.get("tab") or 0)
            anchor = f' id="tab{no}"' if no else ""
            body.append(f'<figure class="tbl"{anchor}>\n' + render_table_wrap(it, zt) + "\n</figure>")
        elif t == "formula":
            body.append(f'<div class="formula">{esc_text(it.get("en", ""))}</div>')
        elif t == "boxed":
            body.append(render_para(it, zt, "boxed", title_of, len(refs)))
        elif t == "qt":
            body.append(render_para(it, zt, "", title_of, len(refs)))
        elif t in ("ref", "reftitle"):
            continue
        # 未知类型：跳过而不是崩

    # ---- 兜底：content.json 里没给位置但有图文件，追加到末尾（兼容 jpg/jpeg/png）
    fig_dir = ws / "output" / "figures"
    if fig_dir.exists():
        cand_figs = []
        for ext in ("jpg", "jpeg", "png"):
            cand_figs.extend(fig_dir.glob(f"fig[0-9]*.{ext}"))
        for p in sorted(cand_figs, key=lambda x: x.name):
            m = re.search(r"fig(\d+)", p.name)
            if not m:
                continue
            no = int(m.group(1))
            if no in placed_figs:
                continue
            body.append(f'<figure id="fig{no}"><img src="__FIG{no}__" alt="Figure {no}"></figure>')
            placed_figs.add(no)

    # ---- 组装
    # 文档标题中英并列：浏览器标签页与转发时的文件名提示都用它
    t_zh = str(meta.get("title_zh") or "").strip()
    t_en = str(meta.get("title") or "").strip()
    doc_title = " · ".join([x for x in (t_zh, t_en) if x]) or "中英对照"
    doc = [
        "<!DOCTYPE html>",
        '<html lang="zh-CN">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{esc_text(doc_title)}</title>",
        "<style>",
        "__CSS__",
        "</style>",
        "</head>",
        "<body>",
        render_hero(meta, items, zh, if_table),
        '<div class="wrap">',
        render_toc(sections),
        render_keywords(meta),
        "\n".join(body),
        render_refs(refs, refs_meta, ref_titles),
        "<footer>本译本由 AI agent 逐段翻译并校对排版<br>"
        "原文版权归原作者与出版方所有，本文件仅供个人研读使用。</footer>",
        "</div>",
        "</body>",
        "</html>",
    ]
    out_html = "\n".join(doc)

    out_path = Path(args.out) if args.out else (tmp / "auto" / "part_full.html")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(out_html, encoding="utf-8")

    declared = sorted(set(re.findall(r"__[A-Z]+\d*__", out_html)))
    print(f"[OK] {out_path}")
    print(f"[STATS] items={len(items)} sections={len(sections)} figs={len(figs)} "
          f"refs={len(refs)} bytes={len(out_html.encode('utf-8'))}")
    n_if = out_html.count('class="jif"')
    refs_block = re.search(r'<ol class="refs">(.*?)</ol>', out_html, re.S)
    n_tip = refs_block.group(1).count('class="refhint"') if refs_block else 0
    n_cite_tip = out_html.count("citehint")
    n_manual = sum(1 for i in range(1, len(refs) + 1)
                   if str((refs_meta.get(str(i)) or refs_meta.get(i) or {}).get("title_zh") or "").strip())
    journal_name = str(meta.get("journal") or "").strip()
    print(f"[REFS] 文献 {len(refs)} 条 / 中文题目 {n_tip} 条"
          f"（模型 {max(0, n_tip - n_manual)} + 人工 {n_manual}）/ "
          f"正文引用气泡 {n_cite_tip} 处 / "
          f"本文期刊《{journal_name or '-'}》IF {'已标' if n_if else '未标'}")
    if refs and n_tip < len(refs):
        print(f"[HINT] {len(refs) - n_tip} 条没有中文题目：parse 阶段没抽到 <article-title>"
              f"（PDF 路线常见），可在 _tmp/refs_meta.json 手工补 title_zh")
    if journal_name and not n_if:
        print(f"[HINT] 本文期刊不在 assets/journal_if.json：查证后用 "
              f'journal_if.py add --name "{journal_name}" --if 12.3 写回库')
    print(f"[PLACEHOLDERS] {declared}")
    if len(figs) != len(placed_figs & {int(f.get('fig') or 0) for f in figs}):
        print("[WARN] 有图项未渲染，检查 content.json 的 fig 字段")
    return 0


def item_list_en(it: dict) -> list[str]:
    v = it.get("en_items")
    if isinstance(v, list):
        return [str(x) for x in v]
    return [s for s in re.split(r"\n+", it.get("en", "")) if s.strip()]


def item_list_zh(zh_text: str, n: int) -> list[str]:
    if not zh_text:
        return []
    parts = [s for s in re.split(r"\n+", zh_text) if s.strip()]
    if len(parts) == n:
        return parts
    # 模型可能把列表译成一段：按「1. 2. 3.」或「①②」再切一次
    if n > 1:
        split = re.split(r"(?=(?:^|\s)(?:\d+[.、)]|[①②③④⑤⑥⑦⑧⑨⑩]))", zh_text)
        split = [s.strip() for s in split if s.strip()]
        if len(split) == n:
            return split
    return parts


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, OSError):
        pass
    sys.exit(main())
