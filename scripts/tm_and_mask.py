#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""tm_and_mask.py — 零 Token 预处理层：固定标题字典 / 模板与句级 TM / 保守原子占位符。

纯标准库，无外部依赖。设计目标：
  1. 固定章节标题与常见声明句直接脚本秒出（0 token）。
  2. 句级/短句 Translation Memory（TM）跨篇累积复用（0 token）。
  3. 保守占位符 Masking：只锁值得保护且语序无关的不可译原子
     （HTML 上标/下标公式、多引用/区间引用、URL/DOI/Email），
     不碰单条 `[1]`、普通数字与单位；占位符采用纯 ASCII `{{1}}`、`{{2}}`……
     严格按原文出现位置从左到右编号，避免乱序与 BPE 符号膨胀。
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

# ---------------------------------------------------------------- 固定标题字典（0 Token）

HEADING_MAP: dict[str, str] = {
    "abstract": "摘要",
    "graphical abstract": "图文摘要",
    "highlights": "研究亮点",
    "summary": "概要",
    "introduction": "引言",
    "background": "背景",
    "materials and methods": "材料与方法",
    "material and methods": "材料与方法",
    "materials & methods": "材料与方法",
    "methods": "方法",
    "methodology": "方法学",
    "experimental": "实验部分",
    "experimental section": "实验部分",
    "experimental procedures": "实验步骤",
    "results": "结果",
    "results and discussion": "结果与讨论",
    "discussion": "讨论",
    "conclusion": "结论",
    "conclusions": "结论",
    "conclusions and outlook": "结论与展望",
    "concluding remarks": "结语",
    "acknowledgements": "致谢",
    "acknowledgments": "致谢",
    "acknowledgement": "致谢",
    "acknowledgment": "致谢",
    "funding": "基金资助",
    "author contributions": "作者贡献",
    "authors' contributions": "作者贡献",
    "competing interests": "利益冲突声明",
    "conflict of interest": "利益冲突声明",
    "conflicts of interest": "利益冲突声明",
    "declaration of competing interest": "利益冲突声明",
    "declaration of interests": "利益冲突声明",
    "declarations": "声明",
    "data availability": "数据可用性",
    "data availability statement": "数据可用性声明",
    "code availability": "代码可用性",
    "availability of data and materials": "数据与材料可用性",
    "ethics statement": "伦理声明",
    "ethics approval and consent to participate": "伦理审批与参与同意",
    "consent for publication": "发表同意",
    "supplementary information": "补充信息",
    "supplementary material": "补充材料",
    "supplementary materials": "补充材料",
    "supporting information": "支撑信息",
    "additional information": "附加信息",
    "additional files": "附加文件",
    "references": "参考文献",
    "appendix": "附录",
    "abbreviations": "缩略语",
    "statistical analysis": "统计分析",
    "cell culture": "细胞培养",
    "animal experiments": "动物实验",
    "limitations": "局限性",
    "outlook": "展望",
}

_HEAD_NUM_PREFIX = re.compile(r"^(\d+(?:\.\d+)*\.?\s+)(.+)$")
_HEADING_TYPES = {"h1", "h2", "h3", "h4"}

# ---------------------------------------------------------------- 常见模板槽位（0 Token）

_TEMPLATE_RULES: list[tuple[re.Pattern, callable]] = [
    (
        re.compile(r"^Scale bar[s]?\s*[:=]\s*([\d.,]+)\s*(μm|um|nm|mm|cm)\.?$", re.I),
        lambda m: f"比例尺：{m.group(1)} {'μm' if m.group(2).lower() == 'um' else m.group(2)}。",
    ),
    (
        re.compile(r"^Data are presented as (?:the )?mean\s*[±\+/-]+\s*SD\.?$", re.I),
        lambda _m: "数据以均值 ± SD 表示。",
    ),
    (
        re.compile(r"^Data are presented as (?:the )?mean\s*[±\+/-]+\s*SEM\.?$", re.I),
        lambda _m: "数据以均值 ± SEM 表示。",
    ),
    (
        re.compile(r"^The authors declare no competing (?:financial )?interests?\.?$", re.I),
        lambda _m: "作者声明无竞争性利益冲突。",
    ),
    (
        re.compile(r"^The authors declare no conflicts? of interest\.?$", re.I),
        lambda _m: "作者声明无利益冲突。",
    ),
    (
        re.compile(r"^Not applicable\.?$", re.I),
        lambda _m: "不适用。",
    ),
    (
        re.compile(r"^All data generated or analys?ed during this study are included in this published article(?: and its supplementary information files)?\.?$", re.I),
        lambda _m: "本研究产生或分析的所有数据均已包含在本文及其补充信息文件中。",
    ),
]


def _norm_key(text: str) -> str:
    s = re.sub(r"<[^>]{1,80}>", "", text or "")
    s = re.sub(r"\s+", " ", s).strip().lower()
    return s.rstrip(".;:")


def tm_hash(text: str) -> str:
    return hashlib.sha1(_norm_key(text).encode("utf-8")).hexdigest()[:16]


def lookup_heading(text: str) -> str | None:
    """精确匹配固定章节标题（保留编号前缀如 '2.1 '）。"""
    s = re.sub(r"<[^>]{1,80}>", "", text or "").strip()
    if not s:
        return None
    prefix = ""
    core = s
    m = _HEAD_NUM_PREFIX.match(s)
    if m:
        prefix, core = m.group(1), m.group(2).strip()
    hit = HEADING_MAP.get(core.lower().rstrip(":：."))
    return (prefix + hit) if hit else None


def lookup_template(text: str) -> str | None:
    """匹配高度标准化的学术声明/图注短句模板。"""
    s = re.sub(r"<[^>]{1,80}>", "", text or "").strip()
    if not s or len(s) > 220:
        return None
    for pat, builder in _TEMPLATE_RULES:
        m = pat.match(s)
        if m:
            return builder(m)
    return None


def load_tm(path: Path | None) -> dict[str, str]:
    """加载 JSONL 句级翻译记忆（key_hash -> zh）。"""
    if not path or not path.exists():
        return {}
    tm: dict[str, str] = {}
    with path.open("r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            k = rec.get("k")
            zh = (rec.get("zh") or "").strip()
            if k and zh:
                tm[k] = zh
    return tm


def append_tm(path: Path | None, existing_tm: dict[str, str], pairs: list[tuple[str, str, str]]) -> int:
    """把干净短句/标题追加进 JSONL TM；pairs: [(en, zh, itype)]。返回新增条数。"""
    if not path or not pairs:
        return 0
    new_recs = []
    for en, zh, itype in pairs:
        en_s = (en or "").strip()
        zh_s = (zh or "").strip()
        if not en_s or not zh_s:
            continue
        if itype not in ("h2", "h3", "h4", "p", "reftitle", "fig"):
            continue
        if len(en_s) > 260 or len(zh_s) > 260:
            continue
        if _PLACEHOLDER_RE.search(zh_s):
            continue
        k = tm_hash(en_s)
        if k in existing_tm:
            continue
        existing_tm[k] = zh_s
        new_recs.append({"k": k, "t": itype, "en": en_s, "zh": zh_s})
    if not new_recs:
        return 0
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        for rec in new_recs:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return len(new_recs)


def try_zero_token(en: str, itype: str, tm: dict[str, str] | None = None) -> tuple[str | None, str]:
    """尝试零 Token 直接命中：返回 (zh, source_tag)，未命中返回 (None, '')。"""
    if itype in _HEADING_TYPES:
        h = lookup_heading(en)
        if h:
            return h, "dict"
    tpl = lookup_template(en)
    if tpl:
        return tpl, "template"
    if tm:
        hit = tm.get(tm_hash(en))
        if hit:
            return hit, "tm"
    return None, ""


# ---------------------------------------------------------------- 保守原子占位符 Masking

_SUP_MAP = str.maketrans("0123456789+-−–=()", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁻⁻⁼⁽⁾")
_SUB_MAP = str.maketrans("0123456789+-−–=()", "₀₁₂₃₄₅₆₇₈₉₊₋₋₋₌₍₎")
_PURE_SCRIPT_RE = re.compile(r"^[0-9+\-−–=()]+$")
_RAW_MARKERS = {"*", "**", "***", "†", "‡", "§", "¶"}

_SUP_TAG_RE = re.compile(r"<sup>([^<]{1,24})</sup>", re.IGNORECASE)
_SUB_TAG_RE = re.compile(r"<sub>([^<]{1,24})</sub>", re.IGNORECASE)

# 仅匹配真正值得 mask 的原子：URL/Email/DOI（不吞末尾句读）、HTML 上标/下标、多引用或区间引用
_ATOM_PATTERNS = [
    re.compile(r"https?://[^\s<>\)\];,]+"),
    re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b"),
    re.compile(r"\b10\.\d{4,9}/[^\s,;\"'<>）)]+"),
    re.compile(r"\b(?:10|2|[A-Za-z]+)\s*<sup>[^<]{1,20}</sup>", re.IGNORECASE),
    re.compile(r"\b[A-Za-z][A-Za-z0-9]*<sub>[^<]{1,12}</sub>(?:\s*[A-Za-z0-9]*<sub>[^<]{1,12}</sub>)*", re.IGNORECASE),
    re.compile(r"<sup>[^<]{1,16}</sup>", re.IGNORECASE),
    re.compile(r"<sub>[^<]{1,16}</sub>", re.IGNORECASE),
    # 跳过单个 [1]/[2]（纯 ASCII 短引用本身已极省 token），只 mask 多引用/区间引用如 [1,2] / [2–5,8]
    re.compile(r"\[\s*\d{1,3}\s*[,;，、–—\-]\s*\d{1,3}(?:\s*[,;，、–—\-]\s*\d{1,3})*\s*\]"),
]

_PLACEHOLDER_RE = re.compile(r"\{\{(\d+)\}\}")
_TRAILING_PUNCT = ".,;:)"


def atom_to_display(raw_html: str) -> str:
    """把含 <sup>/<sub> 的原子转为安全纯文本/Unicode（避免 esc_text 转义出字面标签）。"""
    def _sup(m: re.Match) -> str:
        inner = m.group(1).strip()
        if inner in _RAW_MARKERS:
            return inner
        if _PURE_SCRIPT_RE.fullmatch(inner):
            return inner.translate(_SUP_MAP)
        return f"^({inner})"

    def _sub(m: re.Match) -> str:
        inner = m.group(1).strip()
        if _PURE_SCRIPT_RE.fullmatch(inner):
            return inner.translate(_SUB_MAP)
        return f"_{inner}"

    out = _SUP_TAG_RE.sub(_sup, raw_html)
    out = _SUB_TAG_RE.sub(_sub, out)
    return re.sub(r"<[^>]{1,60}>", "", out)


def mask_atoms(raw_en: str) -> tuple[str, dict[str, str]]:
    """按原文出现位置严格从左到右编号为 {{1}}, {{2}}, ...（跳过原文已有编号防撞车）。"""
    text = raw_en or ""
    if not text:
        return "", {}

    # 收集所有不重叠区间（按优先级排序，URL/DOI 先占坑）
    spans: list[tuple[int, int, str]] = []
    occupied: list[tuple[int, int]] = []

    def _overlaps(s: int, e: int) -> bool:
        return any(s < oe and os_ < e for os_, oe in occupied)

    for idx, pat in enumerate(_ATOM_PATTERNS):
        for m in pat.finditer(text):
            s, e = m.start(), m.end()
            # URL / Email / DOI 不吞末尾句号、逗号、分号、冒号或右括号
            if idx <= 2:
                while e > s and text[e - 1] in _TRAILING_PUNCT:
                    e -= 1
            if e <= s or _overlaps(s, e):
                continue
            occupied.append((s, e))
            spans.append((s, e, atom_to_display(text[s:e])))

    if not spans:
        return text, {}

    spans.sort(key=lambda x: x[0])
    existing_nums = [int(n) for n in _PLACEHOLDER_RE.findall(text)]
    next_id = max(existing_nums, default=0) + 1

    mapping: dict[str, str] = {}
    out: list[str] = []
    pos = 0
    for s, e, disp in spans:
        tok = f"{{{{{next_id}}}}}"
        next_id += 1
        mapping[tok] = disp
        out.append(text[pos:s])
        out.append(tok)
        pos = e
    out.append(text[pos:])
    return "".join(out), mapping


def unmask_atoms(zh_text: str, mapping: dict[str, str]) -> tuple[str, list[str]]:
    """仅核对与还原本次 mapping 生成的占位符，不误伤正文原本的字面量。"""
    if not mapping:
        return zh_text, []
    src = zh_text or ""
    broken: list[str] = []
    for tok in mapping:
        c = src.count(tok)
        if c != 1:
            broken.append(f"{tok}({'missing' if c == 0 else f'dup×{c}'})")

    out = src
    for tok, disp in mapping.items():
        out = out.replace(tok, disp)
    return out, broken
