#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""fetch_elsevier.py — DOI / PII → Elsevier 全文 XML（转成 JATS）+ 插图。

用法：
    python fetch_elsevier.py --doi 10.1016/j.example.2026.000001 --outdir <ws>
    python fetch_elsevier.py --pii S0000000000000000 --outdir <ws> --no-figs
    python fetch_elsevier.py --doi ... --outdir <ws> --json

key 来源（按优先级）：--key > --key-file（文本或 JSON） > 环境变量 ELSEVIER_API_KEY > ~/.secrets/elsevier.key

要点：
- 走官方 `api.elsevier.com/content/article/pii/{PII}`，纯 HTTP，不过 Cloudflare。
- 有机构 entitlement 时**默认 view 就返回全文**（含 originalText），不必加 view=FULL。
- 返回的是 Elsevier 自有 JA DTD，标签名与 JATS 不同（section/para/figure），
  本脚本做一层重命名 + 结构重排，产出可直接喂 `parse_jats.py` 的 article.xml。
- 插图从 `ars.els-cdn.com/content/image/1-s2.0-{PII}-gr{n}_lrg.jpg` 取（原图，带 Referer 即可，无需鉴权）。

输出：
    <outdir>/article.xml            JATS 兼容，`run_all.py --source jats` 直接用
    <outdir>/_raw/elsevier.xml      API 原始响应，留证/复查
    <outdir>/output/figures/figN.jpg

退出码：0 成功 / 2 DOI 或 PII 无效 / 3 无权限或未返回全文 / 4 网络错误 / 5 缺 key
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

API = "https://api.elsevier.com/content/article/pii/%s"
CDN = "https://ars.els-cdn.com/content/image/1-s2.0-%s-gr%d_lrg.jpg"
XLINK = "http://www.w3.org/1999/xlink"
XLINK_HREF = "{%s}href" % XLINK
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36")

KEEP_INLINE = {"bold": "b", "italic": "i", "sup": "sup", "sub": "sub",
               "underline": "u", "small-caps": "span", "monospace": "span"}
DROP = {"float-anchor", "cross-refs", "alt-text", "link"}


def local(t: str) -> str:
    return t.rsplit("}", 1)[-1]


def lname(e) -> str:
    """标签名，去命名空间也去 `prism:` / `xocs:` 这类前缀。"""
    return local(str(e.tag)).rsplit(":", 1)[-1]


def paras_of(node) -> list:
    """段落候选：Elsevier 正文用 `para`，摘要与部分段落用 `simple-para`。"""
    return [e for e in node.iter() if lname(e) in ("para", "simple-para")]


def find(node, name):
    for e in node.iter():
        if local(e.tag) == name:
            return e
    return None


def find_direct(node, name):
    """只在直接子节点中查找，避免 <section> 偷走子节标题或图注偷走内部标签。"""
    if node is None:
        return None
    for ch in node:
        if lname(ch) == name:
            return ch
    return None


def find_all(node, name):
    return [e for e in node.iter() if local(e.tag) == name]


def text_of(node) -> str:
    if node is None:
        return ""
    return re.sub(r"\s+", " ", "".join(node.itertext())).strip()


def norm_pii(s: str) -> str:
    return re.sub(r"[^0-9A-Za-z]", "", s or "").upper()


# ---------------------------------------------------------------- DOI -> PII
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def doi_to_pii(doi: str) -> str:
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}), _NoRedirect())
    url = "https://doi.org/" + doi
    for _ in range(6):
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        try:
            with opener.open(req, timeout=30) as r:
                raise ValueError("没拿到重定向，status=%s" % r.status)
        except urllib.error.HTTPError as e:
            loc = e.headers.get("Location") or ""
            m = re.search(r"pii/([A-Z0-9]{10,})", loc, re.I)
            if m:
                return m.group(1).upper()
            if not loc or loc.rstrip("/") == url.rstrip("/"):
                raise ValueError("重定向里没有 PII: %s" % loc[:80])
            url = loc
    raise ValueError("重定向链过长")


# ---------------------------------------------------------------- 取 XML
def fetch_xml(pii: str, key: str, timeout: int) -> bytes:
    req = urllib.request.Request(
        API % pii + "?httpAccept=text/xml",
        headers={"User-Agent": UA, "Accept": "text/xml", "X-ELS-APIKey": key})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=timeout) as r:
        return r.read()


# ---------------------------------------------------------------- 转 JATS
TRANSPARENT_INLINE = {"grant-sponsor", "grant-number", "funding-source", "sponsor"}


def copy_inline(src, dst_parent):
    """把 Elsevier inline 子树按**文档序**复制成 JATS inline。

    旧实现把每个 `ch.tail` 累加到 `dst_parent.text`，而 ElementTree 序列化时 parent.text
    永远排在最前，于是
    `This research is supported by “<grant-sponsor>…</grant-sponsor>” (<grant-number>…)`
    被印成 `… by “ ().Fundamental Research Funds…`；作者贡献里的粗体姓名同样错位。
    这里改用「最后一个已插入元素」当游标，tail 挂到它后面，顺序才与原文一致。
    """
    _copy_inline(src, dst_parent, {"last": None})


def _put(dst, state, text):
    if not text:
        return
    if state["last"] is None:
        dst.text = (dst.text or "") + text
    else:
        state["last"].tail = (state["last"].tail or "") + text


def _copy_inline(src, dst, state):
    _put(dst, state, src.text or "")
    for ch in src:
        name = lname(ch)
        if name in DROP:
            _put(dst, state, "".join(ch.itertext()))
        elif name in TRANSPARENT_INLINE:
            _copy_inline(ch, dst, state)          # 就地展开，不生成包裹标签
        else:
            if name in ("xref", "cross-ref"):
                tag = "xref"
            elif name in ("simple-para", "para", "p"):
                tag = "p"
            else:
                tag = KEEP_INLINE.get(name, name)
            new = ET.SubElement(dst, tag)
            _copy_inline(ch, new, {"last": None})
            state["last"] = new
        _put(dst, state, ch.tail or "")


def para_to_p(para):
    p = ET.Element("p")
    copy_inline(para, p)
    txt = re.sub(r"\s+", " ", "".join(p.itertext())).strip()
    if not txt:
        return None
    return p


def fig_to_jats(fig, pii=None):
    fid = fig.get("id") or ""
    label = text_of(find_direct(fig, "label"))
    cap = find_direct(fig, "caption")
    if not label or cap is None:
        return None
    out = ET.Element("fig", {"id": fid})
    ET.SubElement(out, "label").text = label
    c = ET.SubElement(out, "caption")
    for sp in find_all(cap, "simple-para") or [cap]:
        txt = text_of(sp)
        if txt:
            p = ET.SubElement(c, "p")
            p.text = txt
    loc = None
    for e in fig.iter():
        if local(e.tag) == "link" and (e.get("locator") or ""):
            loc = e.get("locator")
            break
    if loc:
        g = ET.SubElement(out, "graphic")
        g.set(XLINK_HREF, loc)
        g.set("id", "gr" + re.sub(r"\D", "", loc))
    return out


def table_to_jats(tbl):
    tid = tbl.get("id") or ""
    label = text_of(find_direct(tbl, "label"))
    cap = find_direct(tbl, "caption")
    out = ET.Element("table-wrap", {"id": tid})
    ET.SubElement(out, "label").text = label or ""
    c = ET.SubElement(out, "caption")
    if cap is not None:
        for sp in find_all(cap, "simple-para") or [cap]:
            txt = text_of(sp)
            if txt:
                p = ET.SubElement(c, "p")
                p.text = txt
    # 表格主体：转成 JATS/CALS 通用的 tr/td，并把 CALS 的合并信息翻成 rowspan/colspan
    # （`morerows="1"` → rowspan=2，`namest/nameend` 按 colspec 顺序算 colspan）。
    # 之前直接沿用 `row/entry`，parse_jats 的 render_table_html 不认，表格一律渲染成空。
    tg = find_direct(tbl, "tgroup") or find(tbl, "tgroup")
    if tg is not None:
        colnames = [c.get("colname") for c in find_all(tg, "colspec")]
        cidx = {n: i + 1 for i, n in enumerate(colnames) if n}
        t = ET.SubElement(out, "table")
        for sec_name in ("thead", "tbody"):
            for sec in find_all(tg, sec_name):
                s = ET.SubElement(t, sec_name)
                for row in find_all(sec, "row"):
                    r = ET.SubElement(s, "tr")
                    for cell in row:
                        if lname(cell) not in ("entry", "td", "th"):
                            continue
                        e = ET.SubElement(r, "td")
                        try:
                            rs = int(str(cell.get("morerows") or "0").strip() or 0) + 1
                        except ValueError:
                            rs = 1
                        if rs > 1:
                            e.set("rowspan", str(rs))
                        ns_, ne = cell.get("namest"), cell.get("nameend")
                        if ns_ in cidx and ne in cidx and cidx[ne] > cidx[ns_]:
                            e.set("colspan", str(cidx[ne] - cidx[ns_] + 1))
                        copy_inline(cell, e)
    return out


def ref_to_jats(br):
    label = text_of(find_direct(br, "label"))
    src = find(br, "source-text")
    body = text_of(src)
    if not body:
        body = text_of(find_direct(br, "reference") or find(br, "reference"))
    if not body:
        return None
    out = ET.Element("ref", {"id": br.get("id") or ""})
    ET.SubElement(out, "label").text = label
    mc = ET.SubElement(out, "mixed-citation")
    mc.text = body
    return out


def build_jats(raw_root):
    doc = find(raw_root, "doc")
    if doc is None:
        raise ValueError("响应里没有 <doc>，多半没拿到全文")
    head = find(doc, "head")
    body_el = find(doc, "body")
    tail = find(doc, "tail")
    if body_el is None:
        raise ValueError("响应里没有 <body>")

    article = ET.Element("article", {"article-type": "research-article"})

    # ---- front
    front = ET.SubElement(article, "front")
    # 题录：Elsevier 把刊名/年卷页/DOI 放在响应顶层的 <coredata>（prism:* 字段），
    # body/head 里没有。不搬过来，parse_jats 的 meta 就全是空的、来源行只能留白。
    core = find(raw_root, "coredata")

    def cval(name: str) -> str:
        if core is None:
            return ""
        for e in core.iter():
            if lname(e) == name:
                return text_of(e)
        return ""

    jm = ET.SubElement(front, "journal-meta")
    if cval("publicationName"):
        ET.SubElement(jm, "journal-title").text = cval("publicationName")
    if cval("issn"):
        ET.SubElement(jm, "issn").text = cval("issn")

    am = ET.SubElement(front, "article-meta")
    if cval("doi"):
        ET.SubElement(am, "article-id", {"pub-id-type": "doi"}).text = cval("doi")
    if cval("pii"):
        ET.SubElement(am, "article-id", {"pub-id-type": "pii"}).text = cval("pii")
    if cval("volume"):
        ET.SubElement(am, "volume").text = cval("volume")
    pr = cval("pageRange")
    if pr:
        a, _, b = pr.partition("-")
        ET.SubElement(am, "fpage").text = a.strip()
        if b.strip():
            ET.SubElement(am, "lpage").text = b.strip()
    cd = cval("coverDate")
    if len(cd) >= 4 and cd[:4].isdigit():
        pd = ET.SubElement(am, "pub-date", {"pub-type": "cover"})
        ET.SubElement(pd, "year").text = cd[:4]
        if len(cd) >= 7 and cd[5:7].isdigit():
            ET.SubElement(pd, "month").text = cd[5:7]

    tg = ET.SubElement(am, "title-group")
    title = text_of(find(head, "title")) if head is not None else ""
    ET.SubElement(tg, "article-title").text = title

    if head is not None:
        ag = find(head, "author-group")
        if ag is not None:
            cg = ET.SubElement(am, "contrib-group")
            for au in find_all(ag, "author"):
                c = ET.SubElement(cg, "contrib", {"contrib-type": "author"})
                nm = ET.SubElement(c, "name")
                ET.SubElement(nm, "surname").text = text_of(find(au, "surname"))
                ET.SubElement(nm, "given-names").text = text_of(find(au, "given-name"))

        for ab in find_all(head, "abstract"):
            # 图形摘要（class=graphical / id 含 graphical）不进正文摘要
            cls = (ab.get("class") or "") + " " + (ab.get("id") or "")
            if re.search(r"graphic", cls, re.I):
                continue
            abs_el = ET.SubElement(am, "abstract")
            secs = [s for s in find_all(ab, "abstract-sec")]
            if secs:
                for s in secs:
                    st = find(s, "section-title")
                    st_txt = text_of(st) if st is not None else ""
                    if st_txt:                      # 空标题不建 <title/>，会印成空行
                        ET.SubElement(abs_el, "title").text = st_txt
                    for p in paras_of(s):
                        np = para_to_p(p)
                        if np is not None:
                            abs_el.append(np)
            else:
                for p in paras_of(ab):              # 摘要段落是 simple-para
                    np = para_to_p(p)
                    if np is not None:
                        abs_el.append(np)
            if len(abs_el) == 0:
                am.remove(abs_el)

        kws = find(head, "keywords")
        if kws is not None:
            kg = ET.SubElement(am, "kwd-group")
            for k in find_all(kws, "keyword"):
                ET.SubElement(kg, "kwd").text = text_of(k)

    # ---- 图表池（按 id）
    pool = {}
    for f in find_all(doc, "figure"):
        j = fig_to_jats(f)
        if j is not None:
            pool[f.get("id") or ""] = j
    for t in find_all(doc, "table"):
        j = table_to_jats(t)
        if j is not None and (t.get("id") or ""):
            pool[t.get("id")] = j

    # ---- body
    body = ET.SubElement(article, "body")
    emitted_pool_ids: set[str] = set()

    def emit_section(se, parent):
        out = ET.SubElement(parent, "sec")
        st = find_direct(se, "section-title")
        if st is not None:
            ET.SubElement(out, "title").text = text_of(st)
        for ch in se:
            name = lname(ch)
            if name in ("para", "simple-para"):
                p = para_to_p(ch)
                if p is not None:
                    out.append(p)
                # 处理图锚点：把对应图表挂在该段之后（按 refid 去重，防重复 append）
                for an in ch.iter():
                    if local(an.tag) == "float-anchor":
                        rid = an.get("refid") or ""
                        if rid in pool and rid not in emitted_pool_ids:
                            out.append(pool[rid])
                            emitted_pool_ids.add(rid)
            elif name == "section":
                emit_section(ch, out)
            elif name == "figure":
                fid = ch.get("id") or ""
                if fid and fid in emitted_pool_ids:
                    continue
                j = fig_to_jats(ch)
                if j is not None:
                    out.append(j)
                    if fid:
                        emitted_pool_ids.add(fid)
            elif name == "table":
                tid = ch.get("id") or ""
                if tid and tid in emitted_pool_ids:
                    continue
                j = table_to_jats(ch)
                if j is not None:
                    out.append(j)
                    if tid:
                        emitted_pool_ids.add(tid)

    sections = find(body_el, "sections")
    if sections is not None:
        for se in [c for c in sections if local(c.tag) == "section"]:
            emit_section(se, body)
    else:
        for p in paras_of(body_el):
            np = para_to_p(p)
            if np is not None:
                body.append(np)

    # 没被锚点消费的图表，补到文末，避免丢图
    used = set()
    for e in body.iter():
        if local(e.tag) in ("fig", "table-wrap") and e.get("id"):
            used.add(e.get("id"))
    leftover = [v for k, v in pool.items() if k not in used]
    if leftover:
        tailsec = ET.SubElement(body, "sec")
        ET.SubElement(tailsec, "title").text = "Additional figures and tables"
        for j in leftover:
            tailsec.append(j)

    # ---- back
    back = ET.SubElement(article, "back")
    for name in ("acknowledgment", "conflict-of-interest"):
        node = find(body_el, name)
        if node is None and tail is not None:
            node = find(tail, name)
        if node is None:
            continue
        sec = ET.SubElement(back, "sec")
        ET.SubElement(sec, "title").text = (
            "Acknowledgements" if name == "acknowledgment" else "Declaration of competing interest")
        for p in paras_of(node):
            np = para_to_p(p)
            if np is not None:
                sec.append(np)

    bib = find(tail, "bibliography") if tail is not None else None
    if bib is not None:
        rl = ET.SubElement(back, "ref-list")
        for br in find_all(bib, "bib-reference"):
            r = ref_to_jats(br)
            if r is not None:
                rl.append(r)

    return article, title


# ---------------------------------------------------------------- 取图
def _main_fig_no(label: str) -> int | None:
    """只匹配主图号（如 Fig. 1 / Figure 2），跳过补充图（Fig. S1）与 Scheme。"""
    m = re.match(r"^\s*(?:fig(?:ure)?\.?)\s*(\d+)\b", label or "", re.I)
    return int(m.group(1)) if m else None


def fetch_figs(pii: str, article, outdir: str, timeout: int) -> tuple[int, int]:
    figdir = os.path.join(outdir, "output", "figures")
    os.makedirs(figdir, exist_ok=True)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    ok = fail = 0
    for fig in [e for e in article.iter() if local(e.tag) == "fig"]:
        label = text_of(find_direct(fig, "label"))
        n = _main_fig_no(label)
        if n is None:
            continue
        # 优先使用 XML 中提取出的 locator（如 ga1 / gr1a / fx1），回退到 -gr{n}_lrg.jpg
        g = find_direct(fig, "graphic")
        loc = (g.get(XLINK_HREF) or "").strip() if g is not None else ""
        candidates = []
        if loc:
            loc_clean = os.path.splitext(os.path.basename(loc))[0]
            for suf in ("_lrg.jpg", "_lrg.png", ".jpg", ".png"):
                candidates.append(f"https://ars.els-cdn.com/content/image/1-s2.0-{pii}-{loc_clean}{suf}")
        candidates.append(CDN % (pii, n))
        # 已有合格缓存（jpg 或 png，阈值与写入一致 >=5120）则跳过
        cached = any(
            os.path.exists(os.path.join(figdir, f"fig{n}.{ext}"))
            and os.path.getsize(os.path.join(figdir, f"fig{n}.{ext}")) >= 5120
            for ext in ("jpg", "png")
        )
        if cached:
            ok += 1
            continue
        saved = False
        for url in candidates:
            req = urllib.request.Request(url, headers={
                "User-Agent": UA, "Referer": "https://www.sciencedirect.com/"})
            try:
                with opener.open(req, timeout=timeout) as r:
                    data = r.read()
                if len(data) < 5120:
                    continue
                if data[:2] == b"\xff\xd8":
                    ext = "jpg"
                elif data[:8] == b"\x89PNG\r\n\x1a\n":
                    ext = "png"
                else:
                    continue
                dst = os.path.join(figdir, f"fig{n}.{ext}")
                with open(dst, "wb") as f:
                    f.write(data)
                saved = True
                break
            except Exception:
                continue
        if saved:
            ok += 1
        else:
            fail += 1
    return ok, fail


def _extract_key_from_file(path: str) -> str:
    raw = open(path, encoding="utf-8").read().strip()
    if not raw:
        return ""
    if path.lower().endswith(".json") or raw.startswith("{"):
        try:
            data = json.loads(raw)
        except Exception:
            return ""
        if isinstance(data, dict):
            for k in ("ELSEVIER_API_KEY", "elsevier_api_key", "api_key", "apiKey", "key"):
                v = data.get(k)
                if isinstance(v, str) and v.strip():
                    return v.strip()
        return ""
    return raw


def read_key(cli_key: str, key_file: str = "") -> str:
    if cli_key:
        return cli_key.strip()
    if key_file:
        if not os.path.exists(key_file):
            return ""
        return _extract_key_from_file(key_file)
    env = os.environ.get("ELSEVIER_API_KEY", "").strip()
    if env:
        return env
    p = os.path.join(os.path.expanduser("~"), ".secrets", "elsevier.key")
    if os.path.exists(p):
        return _extract_key_from_file(p)
    return ""


def main() -> int:
    ap = argparse.ArgumentParser(description="DOI/PII → Elsevier 全文 XML（JATS）+ 插图")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--doi")
    g.add_argument("--pii")
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--key", default="", help="Elsevier API key；默认读 --key-file、环境变量或 ~/.secrets/elsevier.key")
    ap.add_argument("--key-file", default="", help="包含 API key 的文本文件或 JSON 文件路径")
    ap.add_argument("--timeout", type=int, default=120)
    ap.add_argument("--no-figs", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    key = read_key(args.key, args.key_file)
    if not key:
        print("缺 key：用 --key、--key-file <路径>、环境变量 ELSEVIER_API_KEY，或写入 "
              "~/.secrets/elsevier.key", file=sys.stderr)
        return 5

    try:
        pii = norm_pii(args.pii) if args.pii else doi_to_pii(args.doi)
    except Exception as e:
        print("[fail] 拿不到 PII: %s" % e, file=sys.stderr)
        return 2

    try:
        raw = fetch_xml(pii, key, args.timeout)
    except urllib.error.HTTPError as e:
        hint = "PII 或 DOI 不对" if e.code == 404 else "key 无效，或本机 IP 无该刊订阅"
        print("[fail] HTTP %s %s（%s）" % (e.code, e.reason, hint), file=sys.stderr)
        return 3 if e.code in (401, 403) else 2
    except Exception as e:
        print("[fail] 网络错误: %s: %s" % (type(e).__name__, str(e)[:100]), file=sys.stderr)
        return 4

    raw_dir = os.path.join(args.outdir, "_raw")
    os.makedirs(raw_dir, exist_ok=True)
    raw_path = os.path.join(raw_dir, "elsevier.xml")
    with open(raw_path, "wb") as f:
        f.write(raw)

    try:
        article, title = build_jats(ET.fromstring(raw))
    except Exception as e:
        print("[fail] 转换失败: %s（原始响应已存 %s）" % (e, raw_path), file=sys.stderr)
        return 3

    xml_path = os.path.join(args.outdir, "article.xml")
    ET.ElementTree(article).write(xml_path, encoding="utf-8", xml_declaration=True)

    figs_ok = figs_fail = 0
    if not args.no_figs:
        figs_ok, figs_fail = fetch_figs(pii, article, args.outdir, args.timeout)

    n_sec = len([e for e in article.iter() if local(e.tag) == "sec"])
    n_p = len([e for e in article.iter() if local(e.tag) == "p"])
    n_fig = len([e for e in article.iter() if local(e.tag) == "fig"])
    n_tab = len([e for e in article.iter() if local(e.tag) == "table-wrap"])
    n_ref = len([e for e in article.iter() if local(e.tag) == "ref"])

    summary = {
        "ok": True, "pii": pii, "title": title, "xml": xml_path, "raw": raw_path,
        "sections": n_sec, "paras": n_p, "figs": n_fig, "tables": n_tab, "refs": n_ref,
        "figs_saved": figs_ok, "figs_failed": figs_fail,
        "next": 'run_all.py --workspace <ws> --source jats --input "%s"' % xml_path,
    }
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print("[ok] %s" % title[:70])
        print("     PII %s" % pii)
        print("     %d 节 / %d 段 / %d 图 / %d 表 / %d 文献" % (n_sec, n_p, n_fig, n_tab, n_ref))
        print("     article.xml -> %s" % xml_path)
        if not args.no_figs:
            print("     插图: 成功 %d，失败 %d -> %s" % (
                figs_ok, figs_fail, os.path.join(args.outdir, "output", "figures")))
        print("     下一步: %s" % summary["next"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
