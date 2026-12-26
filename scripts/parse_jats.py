#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""parse_jats.py — JATS XML（EPMC / PMC / 出版商转档）→ 结构化 content.json。

同时吃 Elsevier/EPMC 系与 Wiley/EJP 系，二者差异见 SKILL.md §10.1：
  * 参考文献：Elsevier 是 <mixed-citation> + person-group；Wiley 是
    <named-content content-type="citation-string"> 里一整条纯字符串
  * 正文引用：Wiley 是 <xref ref-type="bibr"><sup>1</sup></xref>，只取 xref.text 会丢编号
  * 公式：Wiley 的 <disp-formula> 可能是 <p> 的兄弟
  * 图文件：Wiley 图号与文件名乱序，必须 label↔graphic 配对
  * 文末：Wiley 可能没有 <back>，声明以 <sec> 挂在 <body>

另外落实 §10.2（body 直挂 boxed-text/notes/supplementary-material）与
§10.3（Elsevier 的 fig/table-wrap 嵌在 <p> 内，必须剥离后单独成块）。

用法：
    python parse_jats.py --xml article.xml --workspace <ws> [--journal "..."] [--doi "..."]
输出：
    <ws>/_tmp/content.json     统一 schema，供 agent_translate / build_bilingual 消费
    <ws>/_tmp/figures_map.json 图号 -> graphic href 映射（供 fetch_figs 用）
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

XLINK_HREF = "{http://www.w3.org/1999/xlink}href"

# 需要翻译的 inline 标签白名单
INLINE_KEEP = {"italic": "i", "i": "i", "bold": "b", "b": "b",
               "sup": "sup", "sub": "sub", "u": "u", "sc": "span", "small": "small"}


def tag(e: ET.Element) -> str:
    return e.tag.split("}")[-1]


def strip_namespaces(root: ET.Element) -> None:
    """原地剥离元素默认/前缀命名空间（保留 xlink:href），兼容带 xmlns 的 JATS XML。"""
    for e in root.iter():
        if isinstance(e.tag, str) and "}" in e.tag:
            e.tag = e.tag.split("}", 1)[1]
        if e.attrib:
            new_attrib = {}
            changed = False
            for k, v in e.attrib.items():
                if k == XLINK_HREF:
                    new_attrib[k] = v
                elif "}" in k:
                    local_k = k.split("}", 1)[1]
                    if local_k == "href" and "xlink" in k.lower():
                        new_attrib[XLINK_HREF] = v
                    else:
                        new_attrib[local_k] = v
                    changed = True
                else:
                    new_attrib[k] = v
            if changed:
                e.attrib.clear()
                e.attrib.update(new_attrib)


def esc(t: str) -> str:
    return html.escape(t, quote=False)


def clean(s: str) -> str:
    s = re.sub(r"\s+", " ", s or "").strip()
    s = s.replace(" ,", ",").replace(" .", ".").replace(" ;", ";").replace(" :", ":")
    return s


def sha1(s: str) -> str:
    return hashlib.sha1(s.encode("utf-8")).hexdigest()[:12]


# ---------------------------------------------------------------- inline 渲染

def render(node: ET.Element | None, skip_figs: bool = True) -> str:
    """递归渲染 inline 内容，返回 HTML 片段。**必须处理 tail**，否则丢标点与空格。"""
    if node is None:
        return ""
    out: list[str] = []
    if node.text:
        out.append(esc(node.text))
    for ch in node:
        t = tag(ch)
        if t in INLINE_KEEP:
            out.append(f"<{INLINE_KEEP[t]}>" + render(ch) + f"</{INLINE_KEEP[t]}>")
        elif t == "xref":
            # Wiley 的上标数字藏在 <sup> 里，必须递归子节点，不能只取 .text
            inner = render(ch)
            out.append(inner if inner.strip() else "")
        elif t in ("ext-link", "uri", "email"):
            inner = render(ch)
            out.append(inner)
        elif t in ("inline-formula", "disp-formula", "tex-math", "mml:math", "math"):
            out.append(render(ch))
        elif t in ("graphic", "fig", "table-wrap", "table", "object-id"):
            if skip_figs:
                pass
            else:
                out.append(render(ch))
        elif t == "break":
            out.append(" ")
        elif t == "named-content":
            out.append(render(ch))
        elif t in ("p", "list-item", "caption", "label", "title"):
            out.append(render(ch))
        else:
            out.append(render(ch))
        if ch.tail:
            out.append(esc(ch.tail))
    return "".join(out)


def plain(node: ET.Element | None) -> str:
    """取纯文本（用于计数校验）。"""
    if node is None:
        return ""
    return clean("".join(node.itertext()))


# Wiley 把 `[1]` 排成三段：<sup>[</sup> + <xref><sup>1</sup></xref> + <sup>]</sup>
# 多引用更碎：`[2` `, ` `3` `, ` `4]` 五段。
# ⚠️ 合并时**必须在相邻数字之间补逗号**：直接去掉标签会把 [2][3][4] 粘成 [234]。
_SUP_PAIR = re.compile(r"<sup>([^<]*)</sup>\s*(?:,\s*)?<sup>([^<]*)</sup>")


def _merge_sup_pair(m: re.Match) -> str:
    a, b = m.group(1), m.group(2)
    if not a or not b:
        return f"<sup>{a}{b}</sup>"
    if a[-1].isdigit() and b[0].isdigit():
        return f"<sup>{a},{b}</sup>"
    return f"<sup>{a}{b}</sup>"


def merge_adjacent_sup(s: str) -> str:
    """把紧邻的 <sup>…</sup> 合并成一个；相邻数字之间补逗号以保住引用编号边界。"""
    prev = None
    while prev != s:
        prev = s
        s = _SUP_PAIR.sub(_merge_sup_pair, s)
    return s


# ---------------------------------------------------------------- fig / table

FIG_NO_RE = re.compile(r"(?:Figure|Fig\.?|图|Table|TABLE)\s*0*(\d+)", re.IGNORECASE)


def label_to_no(label: str, fallback: int) -> int:
    m = FIG_NO_RE.search(label or "")
    if m:
        try:
            return int(m.group(1))
        except ValueError:
            pass
    m2 = re.search(r"(\d+)", label or "")
    if m2:
        try:
            return int(m2.group(1))
        except ValueError:
            pass
    return fallback


def _cell_span(c) -> str:
    a = ""
    rs = (c.get("rowspan") or "").strip()
    cs = (c.get("colspan") or "").strip()
    if rs.isdigit() and rs != "1":
        a += f' rowspan="{rs}"'
    if cs.isdigit() and cs != "1":
        a += f' colspan="{cs}"'
    return a


def _row_html(tr: ET.Element, cell_tag: str) -> str:
    cells = [f"<{cell_tag}{_cell_span(c)}>{esc(plain(c))}</{cell_tag}>"
             for c in tr if tag(c) in ("td", "th")]
    return "<tr>" + "".join(cells) + "</tr>"


def render_table_html(tw: ET.Element) -> str:
    """把 <table-wrap> 渲染成简洁 HTML 表体（带 th/td）。

    表头允许多行：CALS 的合并表头很常见（`Membrane (SFx)` 跨两行、
    `Mass ratio (%)` 跨两列），`rowspan`/`colspan` 原样透传；
    单行表头的老输出不变。
    """
    tbl = tw.find(".//table")
    if tbl is None:
        return ""
    head_rows: list[str] = []
    thead = tbl.find(".//thead")
    if thead is not None:
        for tr in thead.iter():
            if tag(tr) != "tr":
                continue
            row = _row_html(tr, "th")
            if row != "<tr></tr>":
                head_rows.append(row)
    rows: list[str] = []
    tbody = tbl.find(".//tbody")
    target = tbody if tbody is not None else tbl
    for tr in target.iter():
        if tag(tr) != "tr":
            continue
        cells = [c for c in tr if tag(c) in ("td", "th")]
        if not cells or not any(plain(c).strip() for c in cells):
            continue
        rows.append(_row_html(tr, "td"))
    if not head_rows and not rows:
        return ""
    out = ['<table class="tbl">']
    if head_rows:
        out.append("<thead>" + "".join(head_rows) + "</thead>")
    out.append("<tbody>" + "".join(rows) + "</tbody></table>")
    return "\n".join(out)


# ---------------------------------------------------------------- 参考文献

def initials(given: str) -> str:
    if not given:
        return ""
    return "".join(p[0] for p in re.split(r"[\s\-]+", given) if p)


def render_citation(node: ET.Element) -> str:
    """按文档顺序渲染一条引文，保留原生标点（tail），把 name/string-name 规范成
    `Surname Initials`。Wiley 的 <string-name> 不裹在 <person-group> 里，必须单独认。
    """
    parts: list[str] = []
    has_doi = any(tag(e) == "pub-id" and (e.get("pub-id-type") or "").lower() == "doi"
                  for e in node.iter())
    if node.text:
        parts.append(node.text)
    for ch in node:
        t = tag(ch)
        if t in ("string-name", "name"):
            sn = (ch.findtext("surname") or "").strip()
            gn = (ch.findtext("given-names") or "").strip()
            parts.append(f"{sn} {initials(gn)}".strip() if sn else plain(ch))
        elif t == "person-group":
            names = []
            for n in ch:
                if tag(n) in ("name", "string-name"):
                    sn = (n.findtext("surname") or "").strip()
                    gn = (n.findtext("given-names") or "").strip()
                    if sn:
                        names.append(f"{sn} {initials(gn)}".strip())
            parts.append(", ".join(names))
        elif t == "pub-id":
            kind = (ch.get("pub-id-type") or "").lower()
            v = plain(ch)
            if kind == "doi" and v:
                parts.append(f" doi: {v}")
            elif kind == "pmid" and v and not has_doi:
                # 只在没有 DOI 时保留 PMID，否则参考文献列表会被撑得很长
                parts.append(f" PMID: {v}")
        elif t in ("label", "object-id"):
            pass
        elif t in ("source", "article-title", "chapter-title", "year", "month", "day",
                   "volume", "issue", "fpage", "lpage", "elocation-id",
                   "publisher-name", "publisher-loc", "edition", "conf-name"):
            parts.append(plain(ch))
        else:
            parts.append(plain(ch))
        if ch.tail:
            parts.append(ch.tail)
    s = "".join(parts)
    s = re.sub(r"\s+", " ", s)
    for a, b in ((" ,", ","), (" .", "."), (" ;", ";"), (" :", ":"), ("( ", "("), (" )", ")")):
        s = s.replace(a, b)
    return re.sub(r"\s+", " ", s).strip()


def ref_title(r: ET.Element) -> str:
    """从一条 <ref> 里取英文题名。

    结构化引文（Elsevier 系）直接有 `<article-title>`；Wiley 的 citation-string 是一整条
    纯文本，只能切：按 `. ` 分段后取**最长且不含年份**的一段 —— 题目通常就是最长那段，
    而作者缩写 `Huh D.` 会把句子切得很碎，正好被这条规则过滤掉。
    """
    for e in r.iter():
        if tag(e) in ("article-title", "chapter-title"):
            t = clean(plain(e))
            if t:
                return t

    for nc in r.iter():
        if tag(nc) == "named-content" and nc.get("content-type") == "citation-string":
            s = clean(plain(nc))
            segs = [x.strip() for x in re.split(r"\.\s+", s) if x.strip()]
            cand = [x for x in segs
                    if not re.search(r"(?:19|20)\d{2}", x) and len(x) >= 15]
            if cand:
                best = max(cand, key=len)
                if len(best) <= 400:
                    return best
    return ""


def render_ref(r: ET.Element) -> str:
    """双分支：Wiley 的整条 citation-string，或 mixed/element-citation 逐节点渲染。"""
    # 分支 A：整条字符串型（Wiley/EJP 偶见）
    for nc in r.iter():
        if tag(nc) == "named-content" and nc.get("content-type") == "citation-string":
            s = clean(plain(nc))
            if s:
                return s

    # 分支 B：结构化（Elsevier 的 person-group/name 与 Wiley 的裸 string-name 都走这里）
    mc = None
    for e in r.iter():
        if tag(e) in ("mixed-citation", "element-citation"):
            mc = e
            break
    if mc is None:
        return clean(plain(r))
    text = render_citation(mc)
    return text if text else clean(plain(r))


# ---------------------------------------------------------------- 主解析

def parse(xml_path: Path, journal_hint: str = "", doi_hint: str = "") -> dict:
    tree = ET.parse(str(xml_path))
    root = tree.getroot()
    strip_namespaces(root)

    # 标记处于 <abstract> 子树内的 <fig>，避免把图形摘要误当作正文图
    abstract_figs: set[int] = set()
    for ab in root.iter("abstract"):
        for f in ab.iter("fig"):
            abstract_figs.add(id(f))

    items: list[dict] = []
    counters: Counter = Counter()

    def new_id(prefix: str) -> str:
        counters[prefix] += 1
        return f"{prefix}{counters[prefix]}"

    def add(typ: str, en: str, **kw) -> dict:
        pref = {"h1": "h", "h2": "h", "h3": "h", "h4": "h", "p": "p", "fig": "f",
                "tab": "t", "ref": "r", "reftitle": "rt", "list": "l", "qt": "q",
                "formula": "m", "boxed": "b"}.get(typ, "x")
        en = merge_adjacent_sup(en or "")
        item = {"id": new_id(pref), "type": typ, "en": en, "hash": sha1(en)}
        item.update(kw)
        items.append(item)
        return item

    # ---------- 元数据 ----------
    meta: dict = {"source": "jats", "source_file": xml_path.name}
    am = root.find(".//article-meta")
    front = root.find(".//front")

    def ftxt(xp: str) -> str:
        e = root.find(xp)
        return plain(e)

    meta["title"] = clean(render(am.find(".//title-group/article-title"))) if am is not None else ""
    jt = ftxt(".//journal-meta//journal-title") or ftxt(".//journal-title")
    meta["journal"] = clean(jt) or journal_hint
    meta["doi"] = doi_hint
    meta["pmcid"] = meta["pmid"] = meta["pii"] = ""
    if am is not None:
        for pid in am.findall(".//article-id"):
            t = pid.get("pub-id-type") or ""
            v = plain(pid)
            if t == "doi" and not meta["doi"]:
                meta["doi"] = v
            elif t == "pmcid":
                meta["pmcid"] = v
            elif t == "pmid":
                meta["pmid"] = v
            elif t == "pii":
                meta["pii"] = v
        stack = [am]
        years = []
        while stack:
            e = stack.pop()
            for ch in e:
                if tag(ch) == "pub-date":
                    y = ch.findtext("year")
                    if y and y.strip().isdigit():
                        years.append(int(y.strip()))
                stack.append(ch)
        meta["year"] = str(max(years)) if years else ""
        meta["volume"] = plain(am.find(".//volume"))
        meta["elocation"] = plain(am.find(".//elocation-id"))
        auths = []
        for c in am.iter():
            if tag(c) != "contrib":
                continue
            if (c.get("contrib-type") or "author") != "author":
                continue
            sn = (c.findtext(".//surname") or "").strip()
            gn = (c.findtext(".//given-names") or "").strip()
            if sn:
                auths.append(f"{gn} {sn}".strip())
        meta["authors"] = auths
        kws = []
        for k in am.iter():
            if tag(k) == "kwd":
                v = plain(k)
                if v:
                    kws.append(v)
        meta["keywords"] = kws

    # ---------- 摘要（含图形摘要剔除，§10.3-4） ----------
    abstract_paras: list[str] = []
    for ab in root.iter():
        if tag(ab) != "abstract":
            continue
        if (ab.get("abstract-type") or "").lower() in ("graphical", "graphic", "visual"):
            continue
        for p in ab.iter():
            if tag(p) == "p":
                t = clean(render(p))
                if t and t not in abstract_paras:
                    abstract_paras.append(t)
    meta["abstract_paras"] = abstract_paras

    # ---------- 图与表：先从全文收集，建立 label->entry 映射 ----------
    fig_entries: dict[int, dict] = {}
    tab_entries: dict[int, dict] = {}
    fig_seq = 0
    tab_seq = 0

    for f in root.iter():
        if tag(f) != "fig":
            continue
        if id(f) in abstract_figs:
            continue
        label = plain(f.find("label"))
        # 图形摘要：label 空且 id 含 undfig / 或 fig-type=graphic
        if not label and (("undfig" in (f.get("id") or "")) or f.get("fig-type") == "graphic"):
            continue
        if not label:
            continue
        fig_seq += 1
        no = label_to_no(label, fig_seq)
        cap = f.find("caption")
        caption_html = clean(render(cap)) if cap is not None else ""
        if not caption_html:
            continue
        g = None
        for e in f.iter():
            if tag(e) == "graphic":
                g = e
                break
        href = (g.get(XLINK_HREF) or "") if g is not None else ""
        fig_entries[no] = {"label": label, "caption": caption_html, "href": href}

    for tw in root.iter():
        if tag(tw) != "table-wrap":
            continue
        label = plain(tw.find("label"))
        tab_seq += 1
        no = label_to_no(label, tab_seq)
        cap = tw.find("caption")
        cap_html = clean(render(cap)) if cap is not None else ""
        body = render_table_html(tw)
        if not cap_html and not body:
            continue
        tab_entries[no] = {"label": label or f"Table {no}", "caption": cap_html, "html": body}

    # ---------- 正文 ----------
    section_stack: list[str] = []
    emitted_figs: set[int] = set()
    emitted_tabs: set[int] = set()

    def cur_section() -> str:
        return " / ".join([s for s in section_stack if s])

    # ---------- 摘要（在 <front> 里，不在 <body>） ----------
    # 以前只把 abstract_paras 记进 meta；build_bilingual 仅渲染 role="abstract" 的段，
    # 所以 JATS 路线的成品一直没有摘要。
    if abstract_paras:
        section_stack.append("Abstract")
        add("h2", "Abstract", section=cur_section())
        for txt in abstract_paras:
            add("p", txt, section=cur_section(), role="abstract")
        section_stack.pop()

    def emit_figs_within(node: ET.Element) -> None:
        """从段落子树里剥离 fig / table-wrap（Elsevier 系，§10.3）。"""
        for f in node.iter():
            if tag(f) != "fig":
                continue
            if id(f) in abstract_figs:
                continue
            label = plain(f.find("label"))
            if not label:
                continue
            cap = f.find("caption")
            cap_html = clean(render(cap)) if cap is not None else ""
            if not cap_html:
                continue
            no = label_to_no(label, len(fig_entries) + 1)
            g = None
            for e in f.iter():
                if tag(e) == "graphic":
                    g = e
                    break
            href = (g.get(XLINK_HREF) or "") if g is not None else ""
            if no in emitted_figs:
                continue
            emitted_figs.add(no)
            add("fig", cap_html, fig=no, label=label, href=href, section=cur_section())
        for tw in node.iter():
            if tag(tw) != "table-wrap":
                continue
            label = plain(tw.find("label"))
            no = label_to_no(label, len(tab_entries) + 1)
            if no in emitted_tabs:
                continue
            cap = tw.find("caption")
            cap_html = clean(render(cap)) if cap is not None else ""
            body = render_table_html(tw)
            if not cap_html and not body:
                continue
            emitted_tabs.add(no)
            add("tab", cap_html, tab=no, label=label or f"Table {no}",
                html=body, section=cur_section())

    def walk_sec(sec: ET.Element, level: int) -> None:
        ti = sec.find("title")
        title = clean(render(ti)) if ti is not None else ""
        if title:
            lvl = 2 if level <= 1 else (3 if level == 2 else 4)
            section_stack.append(title)
            add(f"h{lvl}", title, section=cur_section())
        for ch in sec:
            t = tag(ch)
            if t == "p":
                txt = clean(render(ch))
                if txt:
                    add("p", txt, section=cur_section())
                emit_figs_within(ch)   # 图在段落里，剥离后放该段之后
            elif t == "sec":
                walk_sec(ch, level + 1)
            elif t == "fig":
                emit_figs_within(ch)
            elif t == "table-wrap":
                emit_figs_within(ch)
            elif t == "disp-formula":
                txt = clean(render(ch))
                if txt:
                    add("formula", txt, section=cur_section())
            elif t == "list":
                lits = [clean(render(li)) for li in ch.iter() if tag(li) == "list-item"]
                lits = [x for x in lits if x]
                if lits:
                    add("list", "\n".join(lits), section=cur_section(),
                        en_items=lits)
            elif t == "boxed-text":
                txt = clean(render(ch))
                if txt:
                    add("boxed", txt, section=cur_section())
            elif t == "supplementary-material":
                cap = ch.find("caption")
                txt = clean(render(cap)) if cap is not None else ""
                if txt:
                    add("p", txt, section=cur_section(), role="supplementary")
            elif t == "notes":
                for p in ch.iter():
                    if tag(p) == "p":
                        txt = clean(render(p))
                        if txt:
                            add("p", txt, section=cur_section(), role="notes")
        if title:
            section_stack.pop()

    body = root.find(".//body")
    if body is not None:
        for ch in body:
            t = tag(ch)
            if t == "sec":
                walk_sec(ch, 1)
            elif t == "p":
                txt = clean(render(ch))
                if txt:
                    add("p", txt, section=cur_section())
                emit_figs_within(ch)
            elif t == "boxed-text":
                txt = clean(render(ch))
                if txt:
                    add("boxed", txt, section=cur_section())
            elif t == "fig":
                emit_figs_within(ch)
            elif t == "table-wrap":
                emit_figs_within(ch)
            elif t == "disp-formula":
                txt = clean(render(ch))
                if txt:
                    add("formula", txt, section=cur_section())

    # 未被正文引用的图/表，补在末尾（保证不漏图漏表）
    for no in sorted(fig_entries):
        if no not in emitted_figs:
            e = fig_entries[no]
            add("fig", e["caption"], fig=no, label=e["label"],
                href=e["href"], section=cur_section())
            emitted_figs.add(no)
    for no in sorted(tab_entries):
        if no not in emitted_tabs:
            e = tab_entries[no]
            add("tab", e["caption"], tab=no, label=e["label"],
                html=e["html"], section=cur_section())
            emitted_tabs.add(no)

    # ---------- 文末声明（Wiley 可能没有 <back>，§10.1） ----------
    def emit_back_sec(sec: ET.Element, level: int = 1) -> None:
        ti = sec.find("title")
        title = clean(render(ti)) if ti is not None else ""
        if title:
            lvl = 2 if level <= 1 else (3 if level == 2 else 4)
            section_stack.append(title)
            add(f"h{lvl}", title, section=cur_section())
        for ch in sec:
            t = tag(ch)
            if t == "p":
                txt = clean(render(ch))
                if txt:
                    add("p", txt, section=cur_section())
            elif t == "sec":
                emit_back_sec(ch, level + 1)
            elif t in ("notes", "ack"):
                emit_back_sec(ch, level + 1)
        if title:
            section_stack.pop()

    back = root.find(".//back")
    if back is not None:
        for ch in back:
            t = tag(ch)
            if t == "sec":
                emit_back_sec(ch)
            elif t == "ack":
                emit_back_sec(ch)
            elif t in ("ref-list", "fn-group", "glossary"):
                continue

    # ---------- 参考文献 ----------
    # 每条文献额外抽一次英文题名，作为可翻译项交给 agent 翻译（`reftitle`）。
    # 这样成品里的悬停中文题目不用 agent 逐条手写。
    seen_refs: set[str] = set()
    for r in root.iter():
        if tag(r) != "ref":
            continue
        text = render_ref(r)
        text = clean(text)
        if not text or text in seen_refs:
            continue
        seen_refs.add(text)
        add("ref", text, section="References")
        t_en = ref_title(r)
        if t_en:
            it = add("reftitle", t_en, section="References")
            it["ref"] = counters["r"]        # new_id() 使用前缀 "r"，而非 "ref"

    # ---------- 落盘 ----------
    meta["counts"] = {
        "paras": sum(1 for i in items if i["type"] == "p"),
        "headings": sum(1 for i in items if i["type"] in ("h1", "h2", "h3", "h4")),
        "figs": sum(1 for i in items if i["type"] == "fig"),
        "tabs": sum(1 for i in items if i["type"] == "tab"),
        "boxed": sum(1 for i in items if i["type"] == "boxed"),
        "refs": sum(1 for i in items if i["type"] == "ref"),
    }
    meta["words_body"] = sum(len(i["en"].split()) for i in items if i["type"] == "p")

    return {"meta": meta, "items": items, "figures_map": fig_entries,
            "tables_map": tab_entries}


def main() -> int:
    ap = argparse.ArgumentParser(description="JATS XML → content.json")
    ap.add_argument("--xml", required=True)
    ap.add_argument("--workspace", required=True)
    ap.add_argument("--journal", default="")
    ap.add_argument("--doi", default="")
    args = ap.parse_args()

    xml_path = Path(args.xml).resolve()
    if not xml_path.exists():
        sys.exit(f"[FATAL] 找不到 {xml_path}")

    ws = Path(args.workspace).resolve()
    tmp = ws / "_tmp"
    tmp.mkdir(parents=True, exist_ok=True)

    data = parse(xml_path, args.journal, args.doi)
    out = tmp / "content.json"
    out.write_text(json.dumps({"meta": data["meta"], "items": data["items"]},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    (tmp / "figures_map.json").write_text(
        json.dumps({str(k): v for k, v in data["figures_map"].items()},
                   ensure_ascii=False, indent=1), encoding="utf-8")

    m = data["meta"]
    print(f"[OK] {out}")
    print(f"[META] {m.get('journal')} {m.get('year')} doi={m.get('doi')} "
          f"pmcid={m.get('pmcid')} authors={len(m.get('authors') or [])}")
    print(f"[COUNTS] {m['counts']}  words_body={m['words_body']}")
    types = Counter(i["type"] for i in data["items"])
    print(f"[TYPES] {dict(types)}")
    if data["figures_map"]:
        print("[FIGS] " + ", ".join(
            f"{k}<-{v['href'] or '(no graphic)'}" for k, v in sorted(data["figures_map"].items())))
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, OSError):
        pass
    sys.exit(main())
