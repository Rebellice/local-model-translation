#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""parse_pdf.py — 从 PDF 重建结构化正文（无 JATS XML 时的降级路线）。

落实 SKILL.md §10.5 的六步流程：
  1. 逐块收集，用 x0/x1 标栏（跨栏判定 x1-x0 > 420，否则 x0 < 300 为左栏）
  2. 段内去断词：行尾 `-` 且下行首小写 → 去掉连字符；其余换行 → 空格
  3. 剔除噪声块：页眉页脚、Wiley 下载水印、纯页码、期刊页脚
  4. 合并跨栏/跨页续段：前块末尾不是 . ! ? : ; ) ] 就与后块合并（允许跨页）
  5. 首页元数据单独定角色（标题/作者/单位），不参与合并
  6. 参考文献：从首个 `[n]` 块起全部归为 ref，按 `[n]` 切分并校验编号连续

图注：PDF 文本自带「Figure 1.」前缀，此处**只识别不重加前缀**——加前缀会导致
「Figure 1　Figure 1. …」（SKILL.md 记录过这个双重陷阱）。

依赖：pymupdf（需使用已安装 pymupdf 的 Python 3.10+ 环境）。
用法：
    python parse_pdf.py --pdf paper.pdf --workspace <ws> [--first-page-body 2]
"""
from __future__ import annotations

import argparse
import hashlib
import html as htmlmod
import json
import re
import statistics
import sys
from pathlib import Path

FIG_START = re.compile(
    r"^(?:Figure|FIGURE|Fig\.|FIG\.|Fig)\s*0*(\d+)\s*(?:[.．:：]\s*|\s+(?=[A-Z(]))")
TAB_START = re.compile(
    r"^(?:Table|TABLE|Tab\.)\s*0*(\d+)\s*(?:[.．:：]\s*|\s+(?=[A-Z]))")
REF_START = re.compile(r"^\[(\d+)\]")
# 有的刊（Springer/Nature 系）用 `17. Nguyen, N. M. …` 而非 `[17]`。
# 必须靠「长度 + 含年份」与章节编号（`3 Results`）区分开。
REF_NUM_START = re.compile(r"^(\d{1,3})\.\s+[A-Z]")
YEAR_RE = re.compile(r"\b(?:19|20)\d{2}\b")
# 参考文献区结束的标志（文末声明/版权/补充材料等）
REF_STOP = re.compile(
    r"^(?:Declarations|Acknowledg|Author Contributions?|Competing interests?|"
    r"Additional information|Supplementary Information|Supplementary Material|"
    r"Open Access|©|Publisher|Reprints|Permissions|Data availability|"
    r"Code availability|Ethics|Consent for publication|Funding|"
    r"Electronic supplementary material|References?\s*$)", re.IGNORECASE)

# 期刊缩写（判文献条目用）
JOURNAL_HINT = re.compile(
    r"\b(?:J|Nat|Sci|Cell|Proc|Adv|Angew|Biomaterials|Lab Chip|ACS|RSC|Eur|Am|Int|"
    r"Front|Mol|Bioeng|Mater|ACS Appl|Chem|Phys|Bio|Med|Immunol|Commun|Rep|Dev|"
    r"Tissue Eng|Biotechnol|Anal|Sens|Microsyst|Nano)\b\.?", re.IGNORECASE)
NOISE_PATTERNS = [
    re.compile(r"^www\.", re.I),
    re.compile(r"Downloaded from", re.I),
    re.compile(r"^\d{4,}\s*,?\s*\d{4}.*Downloaded", re.I),
    re.compile(r"^(?:Adv\.|J\.|Nat\.|Sci\.|Cell|Nature)\s.{0,100}\d{4}\s*,\s*\d+(?!.*[.!?]\s*$)", re.I),
    re.compile(r"^Page\s+\d+\s+of\s+\d+$", re.I),
    re.compile(r"^\d{1,4}$"),
    re.compile(r"^(?:This article is protected|All rights reserved)", re.I),
    re.compile(r"^(?:Received|Accepted|Published)\s*:", re.I),
    # RSC 首页页边竖排的出版/授权声明，会插进跨栏续句中
    re.compile(r"^Published on\s+\d", re.I),
    re.compile(r"^Licensed under CC[\s-]?BY", re.I),
    re.compile(r"^\S+@\S+\.\S+$"),
    # 期刊页眉：<刊名> <卷> (<年>) <文章号>，可带 © / Elsevier / Available online
    re.compile(r"^[\w&.\- ]{3,60}\s+\d{1,4}\s*\(\s*(?:19|20)\d{2}\s*\)\s*\d{1,7}\b", re.I),
    re.compile(r"^Available online\s+\d", re.I),
    re.compile(r"^\S+/\s*©\s*(?:19|20)\d{2}", re.I),
    re.compile(r"^©\s*(?:19|20)\d{2}\s+\w+", re.I),
    # 首页版权行：`516 © The Korean Tissue Engineering…` / `ORIGINAL ARTICLE` / pISSN 行
    re.compile(r"^\d{1,4}\s+©\s", re.I),
    re.compile(r"^(?:ORIGINAL ARTICLE|REVIEW ARTICLE|RESEARCH ARTICLE|SHORT COMMUNICATION)$", re.I),
    re.compile(r"^[pe]?ISSN\s*\d{4}-\d{3}[\dX]", re.I),
    re.compile(r"^(?:https?://)?(?:dx\.)?doi\.org/\S+$", re.I),
    # 投稿日期链：Received …; Received in revised form …; Accepted …
    re.compile(r"^\S*https?://\S*\s+Received\s+\d", re.I),
    re.compile(r"^Received\s+\d{1,2}\s+\w+\s+(?:19|20)\d{2};", re.I),
    # 首页通讯/机构块（整块很短且是脚注性质）
    re.compile(r"^\*\s*Corresponding author", re.I),
    re.compile(r"^[a-z]\s+(?:State Key Laboratory|Key Laboratory|Department of|School of|Institute of|Centre for|Center for)", re.I),
    re.compile(r"^E-mail addresses?:", re.I),
    re.compile(r"^journal homepage:", re.I),
    re.compile(r"^Contents lists available at", re.I),
    # 页眉作者行：单个「姓氏缩写. et al.」，如 Z. Chen et al.
    re.compile(r"^[A-Z]\.\s+[A-Z][\w'\-]+\s+et al\.$"),
    # 作者行：多个「名 姓 上标」组（Zaozao Chen a,c,1, Jie Huang d,b,1, …）
    re.compile(r"^(?:[A-Z][\w-]+(?:\s+[A-Z][\w-]+)?\s+[a-z](?:,[a-z0-9*]+)+\s*,?\s*){3,}"),
    # 首页栏目标签（Elsevier 的 A R T I C L E I N F O / A B S T R A C T，
    # Springer/Wiley 的 Abstract / KEYWORDS 等），后跟冒号或纯大写空格串
    re.compile(r"^(?:A\s+R\s+T\s+I\s+C\s+L\s+E\s+I\s+N\s+F\s+O|A\s+B\s+S\s+T\s+R\s+A\s+C\s+T)\b", re.I),
    re.compile(r"^(?:Keywords?|Key words?|Keywords?\s*:)\b", re.I),
    # 竖排水印：单块内字符数很少但 y 跨度极大，另由几何判据处理
]

# —— 图内家具（figure furniture）——
# PDF 文本层会把图里的分幅字母、坐标轴刻度、轴标题、图内统计标注当成独立文本块，
# 字号常与正文相同，于是被判成 h2/p，混进正文中间。2026-12-02 的 #17 事故即由此而来。
FIG_FURNITURE = [
    re.compile(r"^[A-C]$"),                                              # 分幅字母 A/B/C
    re.compile(r"^(?:Mean|Avg|Average)\s*[:=]\s*[\d.]+", re.I),          # Mean: 0.95 Std: 0.08 …
    re.compile(r"^(?:Number|Count)\s+of\s+[A-Za-z]{3,14}$", re.I),       # Number of fibers
    re.compile(r"^\d[\d.\s]*$"),                                         # 0 0.7 0.8 0.9 1.0
    # 轴标题：Strain (%) / Stress (MPa) / Culture time (days)
    re.compile(r"^[A-Z][A-Za-z /\-]{2,26}\s*\(\s*(?:%|μm|um|nm|mm|cm|MPa|kPa|kV|h|min|s|days?|°C)\s*\)$"),
    # 表头残留：单独一个「(MPa)」、章节号后跟破折号、拉丁学名并列（S. aureus E. coli）
    re.compile(r"^\([^)]{1,12}\)$"),
    re.compile(r"^\d+(?:\.\d+)*\s*[−–-]$"),
    re.compile(r"^(?:[A-Z]\.\s*[a-z]{3,}\s*)+$"),
]
UNIT_TOK = re.compile(
    r"^(?:\d+(?:\.\d+)?|cm|mm|μm|um|nm|kV|h|min|s|%|°|MPa|kPa|S\d+P\d+|[A-C])$")


def is_fig_furniture(t: str) -> bool:
    """图内标注：短、且几乎全是数字/单位/单字母。真正文段不会长这样。"""
    t = (t or "").strip()
    if not t or len(t) > 70:
        return False
    for p in FIG_FURNITURE:
        if p.search(t):
            return True
    toks = t.split()
    if len(toks) >= 2 and sum(1 for x in toks if UNIT_TOK.match(x)) / len(toks) >= 0.6:
        return True
    return False


# 重复出现的短块 = 页眉/页脚（`518 Tissue Eng Regen Med 2016;13(5):516-526` 这类
# 跨页重复行，字号与正文不同，靠 pattern 猜不准，靠「重复」最稳）。
def mark_repeated_furniture(raw: list[dict]) -> int:
    """跨页重复的短行 = 页眉/页脚。

    只认**页面首尾带**（上下各 12%）的重复行：正文里同名的章节标题
    （`2.6 Dressing pH` / `3.5 Dressing pH`）归一化后会撞车，不能当页眉删掉。
    """
    from collections import defaultdict

    def in_zone(b) -> bool:
        y0, y1 = b["bbox"][1], b["bbox"][3]
        return y0 < b["page_h"] * 0.12 or y1 > b["page_h"] * 0.88

    seen: dict[str, set] = defaultdict(set)
    for b in raw:
        if 0 < len(b["text"]) <= 140 and in_zone(b):
            seen[re.sub(r"\d+", "#", b["text"].lower()).strip()].add(b["page"])
    n = 0
    for b in raw:
        if not (0 < len(b["text"]) <= 140) or not in_zone(b):
            continue
        key = re.sub(r"\d+", "#", b["text"].lower()).strip()
        if len(seen.get(key, ())) >= 2:
            b["repeat_noise"] = True
            n += 1
    return n


DOI_RE = re.compile(r"\b10\.\d{4,9}/[^\s,;\"'<>）)]+")


def crossref_meta(doi: str) -> dict:
    """按 DOI 取期刊全名/年份/卷期页/作者，补 PDF 路线的 meta 空洞。

    只返回取到的字段，失败返回空 dict——拿不到就不写，绝不猜。
    """
    import json as _json
    import urllib.parse
    import urllib.request
    try:
        url = "https://api.crossref.org/works/" + urllib.parse.quote(doi, safe="")
        req = urllib.request.Request(url, headers={"User-Agent": "AI agent-translation/1.0"})
        msg = _json.loads(urllib.request.urlopen(req, timeout=20).read())["message"]
    except Exception:
        return {}
    out = {}
    ct = msg.get("container-title") or []
    if ct:
        out["journal"] = ct[0].strip()
    for key in ("published-print", "published-online", "issued"):
        dp = (msg.get(key) or {}).get("date-parts") or [[None]]
        if dp and dp[0] and dp[0][0]:
            out["year"] = str(dp[0][0])
            break
    if msg.get("volume"):
        out["volume"] = str(msg["volume"])
    if msg.get("issue"):
        out["issue"] = str(msg["issue"])
    if msg.get("page"):
        out["pages"] = str(msg["page"]).replace("-", "–")
    authors = [f"{a.get('given','')} {a.get('family','')}".strip()
               for a in (msg.get("author") or []) if a.get("family")]
    if authors:
        out["authors"] = authors
    title = (msg.get("title") or [""])[0].strip()
    if title:
        out["title_crossref"] = title
    return out



# 粘在正文块开头的页眉前缀：合并跨栏时，页眉块若没被几何判据单独剔掉，
# 会作为「无句末标点」的块被 merge_continuations 吞进下一段正文。
# 这里在 classify 之后、merge 之前按块剥离。
RUNNING_HEADER = re.compile(
    r"^[\w&.\- ]{3,60}\s+\d{1,4}\s*\(\s*(?:19|20)\d{2}\s*\)\s*\d{1,7}\s+"
)


def strip_running_header(b: dict) -> dict:
    """剥掉正文块开头粘着的期刊页眉，返回新块（其原因记入 meta）。"""
    t = b.get("text", "")
    m = RUNNING_HEADER.match(t)
    if m:
        b = dict(b)
        b["text"] = t[m.end():].lstrip()
        b["header_stripped"] = m.group(0).strip()
    return b
SENT_TAIL = ".!?:;)]。"


def sha1(s: str) -> str:
    return hashlib.sha1(s.encode("utf-8")).hexdigest()[:12]


def fix_hyphen(text: str) -> str:
    """去断词：行尾 `-` 且下一行首字母小写 → 去掉连字符直接接上。"""
    return re.sub(r"(\w)-\s*\n\s*([a-z])", r"\1\2", text)


def join_lines(lines: list[str]) -> str:
    """块内多行合成一段：行尾连字符去掉，其余补空格。"""
    out = ""
    for ln in lines:
        ln = ln.rstrip()
        if not ln:
            continue
        if not out:
            out = ln
        elif out.endswith("-") and ln[:1].islower():
            out = out[:-1] + ln
        elif out.endswith("-") and ln[:1].isdigit():
            out = out[:-1] + ln
        else:
            out = out + " " + ln
    # 行尾斜杠换行（`transitions/` + `structural`）:补的空格要去掉，原文是连写
    out = re.sub(r"(?<=[a-z])/\s+([a-z])", r"/\1", out)
    return re.sub(r"\s+", " ", out).strip()


BIO_START = re.compile(r"^(?:Dr|Prof(?:essor)?)\.?\s+[A-Z]")
# 排版连字 → ASCII（PDF 文本层保留 U+FB01 等，会让全文搜索与复制失配）
LIGATURES = str.maketrans({"ﬁ": "fi", "ﬂ": "fl", "ﬀ": "ff", "ﬃ": "ffi",
                           "ﬄ": "ffl", "ﬅ": "ft", "ﬆ": "st"})
# 首页脚注：从 `†Electronic supplementary information` 起到块尾全部是脚注
ESI_FOOTNOTE = re.compile(r"[†*]?\s*Electronic supplementary information.*$",
                          re.IGNORECASE | re.DOTALL)


def is_noise(text: str, bbox: tuple, page_h: float, page_w: float) -> str:
    """返回噪声原因，空串表示不是噪声。"""
    t = text.strip()
    if not t:
        return "empty"
    # RSC 的 Author biographies 侧栏：`Dr Qingsong Li is an associate professor …`。
    # 它排在跨页断词处（正文 `…solu-` ｜ 传记 ｜ 下页 `tion carefully`），会把续段合并
    # 拦腰截断，产出以半个单词开头的段落。
    if len(t) > 150 and BIO_START.match(t) and re.search(
            r"received (?:his|her)|associate professor|\b(?:19|20)\d{2}\b", t):
        return "author-biography"
    # 首页脚注块：`†Electronic supplementary information (ESI) available. See DOI: …`
    # 后面还挂着全部单位地址与授权声明。它排在跨页断句处，会被续段规则吞进引言最后一段。
    if re.match(r"^[†*]?\s*Electronic supplementary information", t, re.I):
        return "esi-footnote"
    # 单位地址脚注：`aCAS Key Laboratory of …, Shenzhen 518055, China.`
    # 上标字母直接贴在大写机构名前（aCAS / bNational / cPrintable），正文不会这么写。
    if (len(t) > 80
            and re.match(r"^[a-c]\s*(?:[A-Z][A-Za-z]|National|State|Key|CAS|Printable)", t)
            and re.search(r"University|Institute|Laborator|Academy|College", t)):
        return "affiliation-footnote"
    for pat in NOISE_PATTERNS:
        if pat.search(t):
            return f"pattern:{pat.pattern[:24]}"
    x0, y0, x1, y1 = bbox
    # 页顶/页脚判定要放过「章节标题」：`2.4 Characterization` 常正好排在页顶
    heading_like = bool(re.match(r"^\d+(?:\.\d+)*\s+\S", t)) or bool(
        re.fullmatch(r"[A-Z][A-Z\s\-&]{2,40}", t))
    if y1 < page_h * 0.07 and len(t) < 120 and not heading_like:
        return "header"
    if y0 > page_h * 0.945 and len(t) < 160 and not heading_like:
        return "footer"
    # 竖排水印：高远大于宽，且字符极少
    if (y1 - y0) > (x1 - x0) * 6 and len(t) < 90:
        return "vertical-watermark"
    if (x1 - x0) < page_w * 0.06 and (y1 - y0) > page_h * 0.5:
        return "vertical-watermark"
    return ""


def collect_blocks(doc) -> tuple[list[dict], float]:
    """遍历所有页，返回块列表与正文字号中位数。"""
    raw: list[dict] = []
    all_sizes: list[float] = []
    for pno, page in enumerate(doc):
        page_h = page.rect.height
        page_w = page.rect.width
        d = page.get_text("dict")
        for blk in d.get("blocks", []):
            if blk.get("type") != 0:
                continue
            lines = blk.get("lines") or []
            if not lines:
                continue
            texts: list[str] = []
            sizes: list[float] = []
            fonts: list[str] = []
            for line in lines:
                span_text = "".join(s.get("text", "") for s in line.get("spans", []))
                if line.get("spans"):
                    for s in line["spans"]:
                        if s.get("text", "").strip():
                            sizes.append(float(s.get("size", 0)))
                            fonts.append(str(s.get("font", "")))
                texts.append(span_text)
            text = join_lines(texts)
            # PDF 的排版连字（ﬁ/ﬂ/ﬀ）看着一样，但搜索与复制会失配，统一还原成 ASCII
            text = text.translate(LIGATURES)
            # 仅在第 1 页下半部或明显脚注特征（带 †/* 或紧随 DOI）时截断，避免跨页误删正文
            if pno == 0 and ESI_FOOTNOTE.search(text):
                blk_y0 = float((blk.get("bbox") or (0, 0, 0, 0))[1])
                if blk_y0 > page_h * 0.65 or re.search(r"[†*]\s*Electronic supplementary information|Electronic supplementary information[^\n]{0,120}DOI", text, re.I):
                    text = ESI_FOOTNOTE.sub("", text).strip()
            if not text:
                continue
            size = statistics.median(sizes) if sizes else 0.0
            all_sizes.extend(sizes)
            # 首行缩进是判「新段落 vs 续段」的唯一可靠几何信号：
            # 段末若有上标引文（`…devices.29–32`）就不以句末标点收尾，
            # 纯靠标点会把整节吞成一段 3000 字的巨块。
            lx = [float(l.get("bbox", (0, 0, 0, 0))[0]) for l in lines]
            raw.append({
                "page": pno,
                "bbox": tuple(blk.get("bbox", (0, 0, 0, 0))),
                "text": text,
                "size": round(size, 2),
                "font": fonts[0] if fonts else "",
                "page_h": page_h,
                "page_w": page_w,
                "n_chars": len(text),
                "first_x0": lx[0] if lx else 0.0,
                # 用中位数当栏左边线：pymupdf 偶尔把相邻栏的碎块并进同一 block，
                # bbox/lines 的 min 会被拉到另一栏（实测 303.3→42.5），让缩进判断全乱
                "left": statistics.median(lx) if lx else 0.0,
            })
    body_size = statistics.median(all_sizes) if all_sizes else 10.0
    return raw, body_size


def classify(blocks: list[dict], body_size: float) -> list[dict]:
    """给每个块打上 type：noise / title / h2 / h3 / fig / tab / ref / p。"""
    out: list[dict] = []
    for b in blocks:
        if b.get("repeat_noise"):
            b["type"] = "noise"
            b["why"] = "repeat-header"
            out.append(b)
            continue
        reason = is_noise(b["text"], b["bbox"], b["page_h"], b["page_w"])
        if reason:
            b["type"] = "noise"
            b["why"] = reason
            out.append(b)
            continue
        t = b["text"]
        m_fig = FIG_START.match(t)
        m_tab = TAB_START.match(t)
        m_ref = REF_START.match(t)
        if m_fig:
            b["type"] = "fig"
            b["fig"] = int(m_fig.group(1))
        elif m_tab:
            b["type"] = "tab"
            b["tab"] = int(m_tab.group(1))
        elif m_ref:
            b["type"] = "ref"
            b["n"] = int(m_ref.group(1))
        elif is_fig_furniture(t):
            b["type"] = "noise"
            b["why"] = "fig-furniture"
        elif b["size"] >= body_size * 1.45 and len(t) < 200:
            b["type"] = "h1"
        elif b["size"] >= body_size * 1.15 and len(t) < 160:
            b["type"] = "h2"
        elif re.search(r"bold|medi|semib|heavy|black", b["font"], re.IGNORECASE) and len(t) < 120 and not t.endswith("."):
            # 不少刊的章节标题只比正文大 0.5–1 pt，靠字号判不出来，得看字重
            # （Springer 的粗体常叫 NimbusRomNo9L-Medi，不含 "bold" 字样）
            b["type"] = "h2"
        elif re.search(r"(?:^|[.\-_])B$", b["font"]) and len(t) < 120 and not t.endswith("."):
            # RSC/ACS 的 Adobe 子集字体把粗体写成 `AdvOTaa6301a5.B`（后缀 .B），
            # 字号与正文同为 9 pt，只能靠字体后缀名判
            b["type"] = "h2"
        elif re.match(r"^\d+(?:\.\d+){0,2}\.?\s+\S", t) and len(t) < 140:
            b["type"] = "h3"
        else:
            b["type"] = "p"
        out.append(b)
    return out


def drop_bio_captions(blocks: list[dict]) -> int:
    """把作者传记侧栏旁的姓名块（`Qingsong Li`，粗体小字）一起判噪。

    传记正文由 is_noise 的 author-biography 规则剔掉，但压在肖像上的姓名字块
    会被字号/字重判成 h2，夹在跨页断词处挡住续段合并。判据：与某个传记块
    纵向重叠、长度 ≤40 字的块。
    """
    bios = [b for b in blocks if b.get("why") == "author-biography"]
    if not bios:
        return 0
    n = 0
    for b in blocks:
        if b["type"] == "noise" or len(b["text"]) > 40:
            continue
        for a in bios:
            if b["page"] != a["page"]:
                continue
            overlap = min(b["bbox"][3], a["bbox"][3]) - max(b["bbox"][1], a["bbox"][1])
            if overlap > 0:
                b["type"] = "noise"
                b["why"] = "bio-caption"
                n += 1
                break
    return n


def mark_refs(blocks: list[dict]) -> list[dict]:
    """把参考文献区标成 ref。

    不能靠「找第一个编号块」：PDF 常把一条文献切成多块，多数块并不以 `17.` 开头
    （实测 161 块里只有 2 块以编号开头）。改用**从文末往前扫描**的连续段判定——
    参考文献总是末尾一长片，且每块都带年份 + 多个逗号 / doi / 长文本。

    阈值 8 块：太短的不认，避免把正文末尾那段带年份的讨论误判成文献。
    """
    n = len(blocks)
    # 首选：显式的 References 标题。RSC/ACS 的条目写作 `1 I. Kim, …`（编号后无点），
    # 编号判据完全失效，只有标题能确定边界。标题偶尔粘在正文末段尾部，剥掉再用。
    start = None
    anchored = False
    for i, b in enumerate(blocks):
        if b["type"] == "noise":
            continue
        if re.fullmatch(r"\s*(?:REFERENCES?|References?|参考文献)\s*", b["text"]):
            start = i + 1
            anchored = True
            break
        m = re.search(r"(?:^|\s)(?:REFERENCES?|References?|参考文献)\s*$", b["text"])
        if m and len(b["text"]) > 40:
            b["text"] = b["text"][:m.start()].rstrip()
            start = i + 1
            anchored = True
            break
    # 回退：文档后 40% 里第一个「N. 大写」或「[N]」块。
    # 不能要求单块含年份——PDF 会把一条文献切成多块，年份常在下一块里。
    # 正文的章节编号（`3.1 Methods`）后面跟数字或小写，不会误命中。
    if start is None:
        for i in range(int(n * 0.4), n):
            b = blocks[i]
            if b["type"] == "noise":
                continue
            t = b["text"]
            # 文献区第一块常带前缀：`REFERENCES 1. Klein J. …`，剥掉再判
            t2 = re.sub(r"^\s*(?:REFERENCES?|References?|参考文献)\s*", "", t)
            if (REF_START.match(t2) or (REF_NUM_START.match(t2) and len(t2) > 50)
                    or re.fullmatch(r"(?:REFERENCES?|References?|参考文献)", t.strip())):
                start = i
                break
    if start is None:
        return blocks

    cnt = 0
    for b in blocks[start:]:
        if b["type"] == "noise":
            continue
        if REF_STOP.match(b["text"].lstrip()):
            continue
        b["type"] = "ref"
        b["in_ref_run"] = True
        cnt += 1

    # 阈值不能只数「块」：解析器常把整页文献压成一两块。
    # 改数「条目编号」——5 条以上就认定是文献区。编号后有无句点两种写法都要认，
    # 否则 RSC/ACS 的 `1 I. Kim…` 会被判成 0 条，整片文献退回正文。
    joined = " ".join(b["text"] for b in blocks[start:] if b.get("in_ref_run"))
    n_entries = len(re.findall(r"(?:^|\s)(\d{1,3})\s*(?:\.\s*|\s+)(?=[^\Wa-z])", joined))
    if not anchored and cnt < 8 and n_entries < 5:
        for b in blocks[start:]:
            if b.get("in_ref_run"):
                b["type"] = "p"
                b.pop("in_ref_run", None)
        return blocks
    return blocks


def merge_continuations(blocks: list[dict]) -> list[dict]:
    """合并跨栏/跨页续段。标题、图注、参考文献不参与合并。

    关键：正文段落常被一张图**从中间截断**（`…at a collec-` → 图 → `tion distance…`），
    这种断口必须跨过 fig/tab 块接回去，否则会出现两段都以小写/半个单词开头或结尾。
    图块原位保留，只把被切开的两段文本合并到前一段。
    """
    merged: list[dict] = []
    for b in blocks:
        if b["type"] == "noise":
            continue
        if b["type"] in ("fig", "tab"):
            merged.append(b)
            continue
        # 往回找最近的非图块
        j = len(merged) - 1
        while j >= 0 and merged[j]["type"] in ("fig", "tab"):
            j -= 1
        prev = merged[j] if j >= 0 else None
        # 首行缩进 → 新段落。段末上标引文（`…devices.29–32`）不以句末标点收尾，
        # 只看标点会把整节并成巨块；缩进 12 pt 这类版面信号比标点可靠。
        indented = (b.get("first_x0", 0.0) - b.get("left", 0.0)) > 1.5
        can_merge = (
            prev is not None
            and prev["type"] == "p"
            and b["type"] == "p"
            and not prev["text"].rstrip().endswith(tuple(SENT_TAIL))
            and len(b["text"]) > 0
            and not indented
        )
        if can_merge:
            if prev["text"].rstrip().endswith("-"):          # 跨页断词，直接接
                prev["text"] = prev["text"].rstrip()[:-1] + b["text"].lstrip()
            else:
                prev["text"] = prev["text"].rstrip() + " " + b["text"].lstrip()
            prev["text"] = re.sub(r"\s+", " ", prev["text"])
            prev["merged"] = prev.get("merged", 0) + 1
        else:
            merged.append(b)
    return merged


def split_refs(ref_blocks: list[dict]) -> list[str]:
    """把连续的参考文献块按编号切开。

    编号必须**连续递增**才认（`编号 == 已收条数+1`），否则当上一条的续行——
    卷期页码里的 `2016;13(5):516` 很容易被误当成条目编号。
    首字母允许 Unicode 大写（`Mäkelä KT, …`），不能只写 [A-Z]。
    """
    joined = " ".join(b["text"] for b in ref_blocks)
    joined = re.sub(r"^\s*(?:REFERENCES?|References?|参考文献)\s*", "", joined.strip())
    joined = re.sub(r"(\w)-\s+([a-z])", r"\1\2", joined)
    # 两种编号形态：`17. Nguyen, N. M. …`（多数刊）与 `1 I. Kim, …`（RSC/ACS，
    # 编号后不带点）。后者只认「数字 + 空白 + 大写/数码开头」，靠连续递增过滤误命中。
    sep = re.compile(r"(?:^|(?<=\s))(\d{1,3})\s*(?:\.\s*|\s+)(?=[^\Wa-z])")
    marks = [(m.start(), int(m.group(1))) for m in sep.finditer(joined)]
    out: list[str] = []
    for i, (pos, num) in enumerate(marks):
        if num != len(out) + 1:
            continue
        end = marks[i + 1][0] if i + 1 < len(marks) else len(joined)
        body = re.sub(r"^\d{1,3}\s*\.?\s*", "", joined[pos:end].strip())
        if body:
            out.append(body)
    if len(out) < 3:                      # 切不动就整块保留，别把文献拆碎
        return [joined.strip()] if joined.strip() else []
    return out


AFF_LINE = re.compile(
    r"^[0-9a-z]{0,2}\s*(?:Department|School|College|Institute|Laboratory|Centre|Center|"
    r"Faculty|Hospital|University|Division|Unit of)", re.I)
AFF_PLACE = re.compile(r"(?:University|Institute|Hospital|College|Laboratory|Academy|"
                       r"China|Korea|Japan|Singapore|Germany|Italy|Spain|France)")
AUTHOR_LINE = re.compile(r"^(?:[A-Z][\w\-']+\s+[A-Z][\w\-']*[\d,*]*\s*,?\s*){2,}")


def is_affiliation(t: str) -> bool:
    """单位行：以序号/小写字母开头，且提到院校类机构（`2Jilin Provincial Key Lab…` 也算）。"""
    if len(t) >= 240:
        return False
    if AFF_LINE.match(t):
        return True
    return bool(re.match(r"^[0-9a-z]{1,2}\s*[A-Z]", t) and AFF_PLACE.search(t))


def lift_front_matter(blocks: list[dict]) -> tuple[list[dict], int, str]:
    """把首页的作者行/单位行摘掉，把无「Abstract」小标题的摘要提成独立一节。

    为什么必须在 merge 之前做：这些块都不以句号结尾（`…Bing Han1,2*`、`…Yanji, China`），
    merge_continuations 会把它们当成「没写完的续段」，一路接进上面那段正文——
    结果摘要与作者、单位全粘连成一段 2000+ 字的怪物，引言也被切成半句
    （`…good biocom` / `patibility…`）。2026-12-02 #17 事故就是这么来的。

    只认「作者行 ≥2 处 + 单位行 ≥2 处 + 600 字以上无引文的摘要块」同时成立才动手，
    普通版面不会被误伤。
    """
    idx = [i for i, b in enumerate(blocks) if b["page"] == 0 and b["type"] in ("p", "h1", "h2")]
    auth = [i for i in idx if blocks[i]["type"] == "p" and len(blocks[i]["text"]) < 220
            and AUTHOR_LINE.match(blocks[i]["text"])]
    affs = [i for i in idx if blocks[i]["type"] == "p" and is_affiliation(blocks[i]["text"])]
    if not auth or len(affs) < 2:
        return blocks, 0, ""

    first_front = min(auth + affs)
    abs_idx = [i for i in idx
               if blocks[i]["type"] == "p" and i > first_front
               and len(blocks[i]["text"]) >= 600 and "[" not in blocks[i]["text"]
               and not is_affiliation(blocks[i]["text"])]
    if not abs_idx:
        return blocks, 0, ""
    ai = max(abs_idx, key=lambda i: len(blocks[i]["text"]))
    abstract = blocks[ai]["text"].strip()
    # 块里常把「ABSTRACT」标签和摘要粘在一起（Wiley 系），标签要摘出来当小标题
    abstract = re.sub(r"^(?:ABSTRACT|Abstract|ABSTRACT:)\s*[:：]?\s*", "", abstract)
    abstract = re.split(r"\s+Key\s?words?\s*[:：]", abstract)[0].strip()

    drop = set(auth) | set(affs) | {ai}
    kept = [b for i, b in enumerate(blocks) if i not in drop]
    tmpl = blocks[ai]
    abs_head = {"page": 0, "bbox": tmpl["bbox"], "text": "ABSTRACT", "size": tmpl["size"],
                "font": tmpl["font"], "page_h": tmpl["page_h"], "page_w": tmpl["page_w"],
                "n_chars": 8, "type": "h2", "synthetic": True}
    abs_body = dict(tmpl, text=abstract, n_chars=len(abstract), synthetic=True)
    return [abs_head, abs_body] + kept, len(drop), abstract


def trim_front_before_first_section(blocks: list[dict]) -> tuple[list[dict], int, list[str]]:
    """首页在「第一个正式小节」之前的短块（标题、作者、单位、投稿日期、关键词）全摘掉。

    与 lift_front_matter 互补：#17 那种「引言在前、作者摘要在后」的版面靠 lift；
    Wiley/Elsevier 这种「标题→作者→ABSTRACT→Introduction」的正序版面靠 trim。
    """
    SEC = re.compile(r"^\s*(?:\d+\s*\.?\s*)?(?:ABSTRACT|Abstract|INTRODUCTION|Introduction|"
                     r"摘要|引言)\b")
    first = None
    for i, b in enumerate(blocks):
        if b["page"] != 0:
            continue
        if b["type"] in ("h1", "h2", "h3") and SEC.match(b["text"]):
            first = i
            break
    if first is None or first == 0:
        return blocks, 0, []
    keywords: list[str] = []
    for b in blocks[:first]:
        m = re.match(r"^Key\s?words?\s*[:：]\s*(.+)$", b["text"], re.I)
        if m:
            keywords = [k.strip() for k in re.split(r"[|;；]", m.group(1)) if k.strip()]

    # RSC 的摘要排在右栏、每行一个短块，逐块都 <300 字，直接按「短块」摘会连摘要一起丢。
    # 先把这些碎块拼回一整段，再把它插到首个正式小节之前。
    abs_idx = [i for i in range(first)
               if blocks[i]["page"] == 0 and blocks[i]["type"] == "p"
               and len(blocks[i]["text"]) >= 80
               and not is_affiliation(blocks[i]["text"])
               and not AUTHOR_LINE.match(blocks[i]["text"])
               and not re.search(r"Received\s+\d|Accepted\s+\d|DOI:|Cite this", blocks[i]["text"])]
    abs_text = " ".join(blocks[i]["text"].strip() for i in abs_idx).strip()
    if len(abs_text) >= 400:
        tmpl = blocks[first]
        abs_head = {"page": 0, "bbox": tmpl["bbox"], "text": "ABSTRACT", "size": tmpl["size"],
                    "font": tmpl["font"], "page_h": tmpl["page_h"], "page_w": tmpl["page_w"],
                    "n_chars": 8, "type": "h2", "synthetic": True}
        abs_body = dict(tmpl, text=abs_text, n_chars=len(abs_text), synthetic=True, type="p")
        rest = [b for i, b in enumerate(blocks) if i >= first]
        return [abs_head, abs_body] + rest, first, keywords

    drop = [i for i in range(first)
            if blocks[i]["page"] == 0 and blocks[i]["type"] != "noise"
            and len(blocks[i]["text"]) < 300]
    if not drop:
        return blocks, 0, keywords
    kept = [b for i, b in enumerate(blocks) if i not in set(drop)]
    return kept, len(drop), keywords


def collapse_heading_runs(blocks: list[dict]) -> int:
    """连续 ≥3 个「短、且不带章节编号」的标题块 = 表头单元格被当成了小标题。

    真章节之间一定夹着正文；表头（Films Thickness (mm) / Tensile strength / (MPa) …）
    则是连成一串、都不带 `3.1` 这种编号。
    """
    n = 0
    run: list[int] = []

    def flush():
        nonlocal n
        if len(run) >= 3:
            for i in run:
                blocks[i]["type"] = "noise"
                blocks[i]["why"] = "heading-run"
                n += 1
        run.clear()

    for i, b in enumerate(blocks):
        if b.get("type") == "noise":
            continue                      # 噪声块不打断连续串（表头中间常夹着噪声）
        is_head = b.get("type") in ("h1", "h2", "h3") and len(b["text"]) < 45 \
            and not re.match(r"^\d", b["text"])
        if is_head:
            run.append(i)
        else:
            flush()
    flush()
    return n


def split_abstract_label(blocks: list[dict]) -> tuple[list[dict], int]:
    """块内把 `ABSTRACT` 标签和摘要粘在一起时，拆成小标题 + 正文。"""
    n = 0
    out: list[dict] = []
    for b in blocks:
        m = re.match(r"^(?:ABSTRACT|Abstract)\s*[:：]?\s+(.{200,})$", b["text"])
        if b.get("type") == "p" and m:
            out.append(dict(b, text="ABSTRACT", type="h2", n_chars=8))
            out.append(dict(b, text=m.group(1).strip()))
            n += 1
        else:
            out.append(b)
    return out, n


def _is_junk_pdf_title(t: str) -> bool:
    s = (t or "").strip()
    if not s or len(s) < 4:
        return True
    if re.search(r"\d\s*\.\.\s*\d", s):
        return True
    return bool(re.search(
        r"^(?:untitled|microsoft word\b|arxiv:\s*\S+|doi:\s*\S+|\S+\.pdf$|\d+$|document\d*$)",
        s, re.I
    ))


def parse(pdf_path: Path, body_start_page: int = 1) -> dict:
    import pymupdf  # 延迟导入：JATS 路线不需要它

    doc = pymupdf.open(str(pdf_path))
    raw, body_size = collect_blocks(doc)
    page0_text = doc[0].get_text() if doc.page_count else ""

    # 第 1 页到底是不是「封面」？很多刊（Korean / Springer 系）把标题、摘要、
    # 引言首段全放第 1 页，无脑跳过会连摘要带开头一起丢 → 见 INTRODUCTION 就纳入正文。
    auto_note = ""
    if body_start_page == 1 and doc.page_count > 1:
        intro_re = re.compile(r"^\s*(?:\d+\s*\.?\s*)?(?:INTRODUCTION|Introduction)\s*$")
        if any(b["page"] == 0 and intro_re.match(b["text"]) for b in raw):
            body_start_page = 0
            auto_note = "第 1 页含 INTRODUCTION，已自动纳入正文"

    repeated = mark_repeated_furniture(raw)
    classified = classify(raw, body_size)
    # 正文块开头粘着的期刊页眉单独剥掉，避免被 merge 吞进正文
    classified = [strip_running_header(b) if b["type"] == "p" else b for b in classified]
    n_bio = drop_bio_captions(classified)
    classified = mark_refs(classified)

    # 标题要在裁前置件之前认出来：裁完标题块就没了，会误把 `1 Introduction` 当标题
    title_cands = [b for b in classified if b["type"] in ("h1", "h2") and b["page"] <= 1]
    title_blk = max(title_cands, key=lambda b: b["size"]) if title_cands else None

    n_split = 0
    kws: list[str] = []
    # 在判噪丢弃前提取 Keywords 行（兼容 body_start_page=0/1 与任意首页位置）
    for b in raw:
        if b["page"] > 1:
            break
        mkw = re.match(r"^(?:Keywords?|Key\s?words?)\s*[:：]\s*(.+)$", b["text"], re.I)
        if mkw:
            kws = [k.strip() for k in re.split(r"[|;；,，]", mkw.group(1)) if k.strip()]
            break
    if body_start_page == 0:
        classified, n_split, _abs = lift_front_matter(classified)
        if not n_split:                          # 正序版面：标题/作者/ABSTRACT 在前
            classified, n_trim, kws_trim = trim_front_before_first_section(classified)
            if kws_trim and not kws:
                kws = kws_trim
            n_split = n_trim

    classified, n_abs = split_abstract_label(classified)
    n_run = collapse_heading_runs(classified)

    meta = {
        "source": "pdf",
        "source_file": pdf_path.name,
        "n_pages": doc.page_count,
        "body_font_size": round(body_size, 2),
        "first_page_body": body_start_page,
        "repeat_furniture": repeated,
        "front_blob_split": n_split,
    }
    if auto_note:
        meta["auto_note"] = auto_note
    if kws and not meta.get("keywords"):
        meta["keywords"] = kws
    try:
        md = doc.metadata or {}
        meta["title"] = htmlmod.unescape((md.get("title") or "").strip())
        meta["authors"] = [htmlmod.unescape(a.strip())
                           for a in (md.get("author") or "").split(";") if a.strip()]
    except Exception:
        pass
    doc.close()

    # 首页/次页的大字号块当标题（title_blk 已在裁前置件之前认好）
    if title_blk is not None and _is_junk_pdf_title(meta.get("title", "")):
        meta["title"] = title_blk["text"]

    # 刊名/年份/卷期页/作者：PDF 文本里只有 DOI 可靠，其余交给 Crossref 补齐，
    # 这样 PDF 路线也能生成「刊名 · 年份 · DOI · IF」来源行（2026-12-02 #17 事故）。
    m_doi = DOI_RE.search(page0_text or "")
    if m_doi:
        doi = m_doi.group(0).rstrip(".")
        meta["doi"] = doi
        cr = crossref_meta(doi)
        for k in ("journal", "year", "volume", "issue", "pages"):
            if cr.get(k) and not meta.get(k):
                meta[k] = cr[k]
        if cr.get("authors") and not meta.get("authors"):
            meta["authors"] = cr["authors"]
        if cr.get("title_crossref") and _is_junk_pdf_title(meta.get("title", "")):
            meta["title"] = cr["title_crossref"]
        # PDF 自带的 metadata 常是排版流水号（`d2nr05490f 3796..3804 ++`），
        # 有 Crossref 题名时以它为准，否则封面与浏览器标签都是乱码。
        if cr.get("title_crossref") and re.search(r"\d\s*\.\.\s*\d", str(meta.get("title") or "")):
            meta["title"] = cr["title_crossref"]

    # 首页前置件（标题行/作者行/单位块）不当作正文段落输出
    front_ids: set[int] = set()
    if body_start_page == 0:
        if title_blk is not None:
            front_ids.add(id(title_blk))
        for idx_b, b in enumerate(classified):
            if b["page"] != 0 or b["type"] not in ("h1", "h2", "p"):
                continue
            t = b["text"]
            if (idx_b < 15 and len(t) < 240 and "[" not in t
                    and not t.rstrip().endswith(".")
                    and re.search(r"(?:Department of|School of|University|Institute|Hospital|Laboratory)", t)):
                front_ids.add(id(b))
            elif len(t) < 240 and re.match(
                    r"^(?:[A-Z][\w\-']+\s+[A-Z][\w\-']*[\d,*]*\s*,?\s*){3,}", t):
                front_ids.add(id(b))
    meta["front_matter_dropped"] = len(front_ids)
    # 前置件必须在 merge 之前摘掉：标题块夹在中间会挡住「被切断的正文段」的合并
    if front_ids:
        classified = [b for b in classified if id(b) not in front_ids]

    merged = merge_continuations(classified)

    # 参考文献段：第一个 ref 块之后的所有 ref 块
    ref_start = None
    for i, b in enumerate(merged):
        if b["type"] == "ref":
            ref_start = i
            break
    ref_blocks = [b for b in merged if b["type"] == "ref"] if ref_start is not None else []
    body_blocks = [b for b in merged if b["type"] != "ref"]

    items: list[dict] = []
    counter = {"h": 0, "p": 0, "f": 0, "t": 0, "r": 0}
    section = ""

    def add(typ: str, text: str, **kw) -> None:
        pref = {"h1": "h", "h2": "h", "h3": "h", "p": "p", "fig": "f", "tab": "t", "ref": "r"}.get(typ, "x")
        counter[pref] = counter.get(pref, 0) + 1
        item = {"id": f"{pref}{counter[pref]}", "type": typ, "en": text, "hash": sha1(text)}
        item.update(kw)
        items.append(item)

    for b in body_blocks:
        if b["page"] < body_start_page:
            continue
        if id(b) in front_ids:
            continue
        t = b["type"]
        if str(b["text"]).strip().upper().strip(" .:") in ("REFERENCES", "REFERENCE", "参考文献"):
            continue
        if t in ("h1", "h2", "h3"):
            section = b["text"]
            # build_bilingual 把 h1 当作文章标题（走封面 hero），正文里的 h1 会被整块跳过。
            # PDF 按字号判出的 h1 是章节而不是题名，这里整体降一级落到 h2/h3/h4。
            lvl = {"h1": "h2", "h2": "h3", "h3": "h4"}[t]
            if b.get("synthetic"):
                lvl = t          # 摘要是流水线自己插的顶级小节，不参与降级
            add(lvl, b["text"], section=section, font_size=b["size"])
        elif t == "fig":
            add("fig", b["text"], fig=b.get("fig", 0), section=section)
        elif t == "tab":
            add("tab", b["text"], tab=b.get("tab", 0), section=section)
        else:
            add("p", b["text"], section=section)

    for i, r in enumerate(split_refs(ref_blocks), start=1):
        add("ref", r, n=i, section="References")

    meta["counts"] = {
        "paras": sum(1 for i in items if i["type"] == "p"),
        "headings": sum(1 for i in items if i["type"] in ("h1", "h2", "h3", "h4")),
        "figs": sum(1 for i in items if i["type"] == "fig"),
        "tabs": sum(1 for i in items if i["type"] == "tab"),
        "refs": sum(1 for i in items if i["type"] == "ref"),
    }
    meta["words_body"] = sum(len(i["en"].split()) for i in items if i["type"] == "p")
    meta["noise_dropped"] = sum(1 for b in classified if b["type"] == "noise")
    meta["headers_stripped"] = sum(1 for b in classified if b.get("header_stripped"))
    meta["merged_continuations"] = sum(b.get("merged", 0) for b in merged)

    warnings = []
    if meta["counts"]["paras"] < 10:
        warnings.append("正文段落少于 10，可能分块或噪声剔除过激，请人工核对 raw_text")
    if meta["counts"]["refs"] and meta["counts"]["refs"] < 5:
        warnings.append("参考文献少于 5 条，检查 [n] 切分")
    if not meta.get("title"):
        warnings.append("未识别到标题，请手工写入 meta.title")

    return {"meta": meta, "items": items, "warnings": warnings}


def main() -> int:
    ap = argparse.ArgumentParser(description="PDF → content.json")
    ap.add_argument("--pdf", required=True)
    ap.add_argument("--workspace", required=True)
    ap.add_argument("--first-page-body", type=int, default=1,
                    help="从第几页（0 基）开始算正文，默认 1（跳过封面）")
    args = ap.parse_args()

    pdf_path = Path(args.pdf).resolve()
    if not pdf_path.exists():
        sys.exit(f"[FATAL] 找不到 {pdf_path}")
    ws = Path(args.workspace).resolve()
    tmp = ws / "_tmp"
    tmp.mkdir(parents=True, exist_ok=True)

    data = parse(pdf_path, args.first_page_body)
    out = tmp / "content.json"
    out.write_text(json.dumps({"meta": data["meta"], "items": data["items"]},
                              ensure_ascii=False, indent=1), encoding="utf-8")

    m = data["meta"]
    print(f"[OK] {out}")
    print(f"[META] {m.get('title')!r} pages={m.get('n_pages')} body_font={m.get('body_font_size')}")
    if m.get("journal") or m.get("doi"):
        print(f"[SRC] {m.get('journal') or '?'} · {m.get('year') or '?'} · "
              f"{m.get('doi') or '?'} · vol {m.get('volume') or '?'} p{m.get('pages') or '?'}")
    print(f"[COUNTS] {m['counts']}  words_body={m['words_body']}")
    print(f"[CLEAN] noise_dropped={m['noise_dropped']} headers_stripped={m.get('headers_stripped', 0)} "
          f"merged={m['merged_continuations']} repeat_furniture={m.get('repeat_furniture', 0)}")
    if m.get("auto_note"):
        print(f"[AUTO] {m['auto_note']}")
    if not (m.get("journal") and m.get("year")):
        print("[WARN] 未取到刊名/年份（DOI 缺失或 Crossref 失败）→ 来源行会缺，需手工补 meta")
    for w in data["warnings"]:
        print(f"[WARN] {w}")
    print("[HINT] PDF 路线是降级方案：能拿到 JATS XML 就优先用 parse_jats.py")
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, OSError):
        pass
    sys.exit(main())
