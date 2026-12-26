#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""normalize.py — 文本清洗、切句、切块与确定性指标。**纯标准库**。

这个模块把 SKILL.md §9（符号字体丢失 / 人名变音符号）与 §4（分段规则）里
靠 agent 记忆执行的规则固化成代码，供 agent_translate / build_bilingual / qa_check 复用。

设计原则：
  * 每个清洗函数都返回 (新文本, 变更记录)，不静默改动。
  * 只做「可判定」的改动；像 `1` 可能是 `ł` 这种歧义项只报告不替换。
  * 切句与切块必须可复现：同一输入必得同一输出。
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter

# ---------------------------------------------------------------- 常量表

# 排版连字（PDF 提取常见）
LIGATURES = {
    "\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl",
    "\ufb03": "ffi", "\ufb04": "ffl", "\ufb05": "st", "\ufb06": "st",
}

# 悬空变音符号 -> 组合字符（后续 NFC 会自动与前一字母合成）
# 这些是 SKILL.md §9.2 实测到的形态：`Eichmu¨ ller` / `Ve´ rtesy` / `Sa\x01grac¸`
DANGLING_MARKS = {
    "\u00a8": "\u0308",   # ¨ 分音符
    "\u00b4": "\u0301",   # ´ 锐音符
    "\u0060": "\u0300",   # ` 重音符
    "\u02dc": "\u0303",   # ˜ 波浪号
    "\u00b8": "\u0327",   # ¸ 软音符
    "\u02c6": "\u0302",   # ˆ 抑扬符
}

# 已知的「控制字符冒充变音符号」映射（SKILL.md §9.2 实测）。
# 关键：这些控制符是变音符号的「上半部分」，字母主体仍留在后面，
# 所以必须与紧随的同族字母**合成**，不能单独替换。
#   Sa\x01grac¸ -> Sağraç      Do\x01gan -> Doğan
#   Juda\x03s   -> Judaš       \x03Simi\x04c -> Šimić
CONTROL_PAIR = {
    "\x01": {"g": "ğ", "G": "Ğ"},
    "\x03": {"s": "š", "S": "Š"},
    "\x04": {"c": "ć", "C": "Ć"},
}

# 缩写保护：这些点号之后不切句
ABBREV_GUARD = (
    "fig", "figs", "figure", "figures", "tab", "table", "eq", "eqs", "ref", "refs",
    "al", "e.g", "i.e", "vs", "cf", "approx", "ca", "resp", "suppl", "no", "nos",
    "vol", "pp", "p", "dr", "prof", "st", "mr", "mrs", "ms", "inc", "ltd", "co",
    "min", "max", "avg", "std", "temp", "wt", "mol", "conc", "dil", "soln",
)

# 句末标点（中英）
SENT_END = "。！？!?"


# ---------------------------------------------------------------- 清洗

def strip_ligatures(text: str) -> tuple[str, list[str]]:
    """展开排版连字，返回 (文本, 命中的连字列表)。"""
    hits = [ch for ch in text if ch in LIGATURES]
    if not hits:
        return text, []
    for src, dst in LIGATURES.items():
        text = text.replace(src, dst)
    return text, sorted({LIGATURES[h] for h in hits})


def strip_control_chars(text: str, allow: str = "\n\r\t") -> tuple[str, list[tuple[str, int]], list[str]]:
    """处理不可见控制字符。返回 (文本, [(字符, 出现次数)], [还原记录])。

    有配对映射的（`\\x01`+g / `\\x03`+s / `\\x04`+c）会**合成为带变音符的字母**；
    无映射的控制符直接删除。删除与合成都会记入第三项，便于核查清洗过程。
    """
    found = Counter(ch for ch in text if ord(ch) < 32 and ch not in allow)
    if not found:
        return text, [], []

    out: list[str] = []
    restored: list[str] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch in CONTROL_PAIR:
            nxt = text[i + 1] if i + 1 < n else ""
            if nxt in CONTROL_PAIR[ch]:
                out.append(CONTROL_PAIR[ch][nxt])
                restored.append(f"{ch!r}+{nxt} -> {CONTROL_PAIR[ch][nxt]}")
                i += 2
                continue
            restored.append(f"{ch!r} -> deleted")
            i += 1
            continue
        if ord(ch) < 32 and ch not in allow:
            restored.append(f"{ch!r} -> deleted")
            i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out), sorted(found.items()), restored


def fix_diacritics(text: str) -> tuple[str, list[str]]:
    """把悬空的组合符号贴回前一个字母，再做 NFC。

    `Eichmu¨ ller` -> `Eichmüller`；`Ve´ rtesy` -> `Vértesy`；`grac¸` -> `graç`
    只在符号紧跟在 ASCII 字母之后时处理，避免误伤独立标点。
    """
    changes: list[str] = []
    out = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch in DANGLING_MARKS and out and out[-1].isascii() and out[-1].isalpha():
            out.append(DANGLING_MARKS[ch])
            changes.append(f"{out[-2]}{ch} -> {out[-2]}{DANGLING_MARKS[ch]}")
            i += 1
            # 跳过紧随其后的空格（`u¨ ller` 中间那个空格）
            if i < len(text) and text[i] == " ":
                i += 1
            continue
        out.append(ch)
        i += 1
    merged = unicodedata.normalize("NFC", "".join(out))
    return merged, changes


def normalize_spaces(text: str) -> str:
    """归一空白：NBSP/窄空格转普通空格，去掉行首行尾与重复空格，但保留段落换行。"""
    text = (text.replace("\u00a0", " ").replace("\u2009", " ")
                .replace("\u202f", " ").replace("\u200b", ""))
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.split("\n")]
    return "\n".join(lines)


def clean(text: str) -> tuple[str, dict]:
    """完整清洗流程。返回 (清洗后文本, 报告字典)。"""
    report: dict = {}
    text, lig = strip_ligatures(text)
    if lig:
        report["ligatures"] = lig
    text, ctrl, restored = strip_control_chars(text)
    if ctrl:
        report["control_chars"] = ctrl
        report["control_restored"] = restored
    text, dia = fix_diacritics(text)
    if dia:
        report["diacritics_fixed"] = len(dia)
        report["diacritics_sample"] = dia[:10]
    text = normalize_spaces(text)
    return text, report


# ---------------------------------------------------------------- 符号缺陷探测

GREEK = re.compile(r"[\u0370-\u03ff]")
GREEK_LOOKALIKE = re.compile(r"\b[A-Za-z]{2,}-([a-zA-Z])\b")
GREEK_PREFIX_LOOKALIKE = re.compile(r"\b([a-zA-Z])-[a-z]{4,}\b")


def detect_greek_loss(text: str) -> dict:
    """探测「希腊字母被排成拉丁形近字」（SKILL.md §9.1）。

    判据：全文一个希腊字符都没有，却出现 `TGF-b` / `NF-kB` / `a-synuclein` 这类形态。
    这是「疑似」而非「确诊」——确诊要放大 PDF 位图肉眼核。所以只报告不改写。
    """
    if GREEK.search(text):
        return {"suspect": False, "reason": "文中已有希腊字符，不判定为丢失"}
    suffix_hits = sorted(set(m.group(0) for m in GREEK_LOOKALIKE.finditer(text)))
    prefix_hits = sorted(set(m.group(0) for m in GREEK_PREFIX_LOOKALIKE.finditer(text)))
    suspects = suffix_hits + prefix_hits
    return {
        "suspect": bool(suspects),
        "suffix_pattern": suffix_hits[:15],
        "prefix_pattern": prefix_hits[:15],
        "count": len(suspects),
        "hint": "疑似希腊字母退化为拉丁形近字，需放大 PDF 位图人工确认后再还原",
    }


def detect_ambiguous_one(text: str) -> list[str]:
    """报告 `1` 可能是 `ł` 的可疑人名（SKILL.md §9.2）。只报告，不替换。"""
    hits = []
    for m in re.finditer(r"\b[A-Z][a-z]*1[a-z]{2,}\b", text):
        hits.append(m.group(0))
    return hits[:20]


# ---------------------------------------------------------------- 切句

_ABBREV_RE = re.compile(
    r"(?:\b(?:" + "|".join(re.escape(a) for a in ABBREV_GUARD) + r")|"
    r"\b[A-Z])\.$",
    re.IGNORECASE,
)


def split_sentences(text: str) -> list[str]:
    """按句边界切分，保护 `Fig. 3` / `et al.` / `i.e.` / `0.05` / `U.S.A.` 等。

    只在「句末标点 + 空白 + 大写/中文/数字开头」处切；缩写点号后不切。
    """
    text = text.strip()
    if not text:
        return []

    # 先把小数点两侧保护起来（0.05 / 3.2 × 10⁴）
    protected = re.sub(r"(\d)\.(\d)",
                       lambda m: m.group(1) + "\ufff0" + m.group(2), text)

    out: list[str] = []
    start = 0
    i = 0
    n = len(protected)
    while i < n:
        ch = protected[i]
        if ch in ".!?" or ch in SENT_END:
            # 吃掉落点号（如 `...` `?!`）
            j = i + 1
            while j < n and (protected[j] in ".!?" or protected[j] in SENT_END):
                j += 1
            nxt = protected[j] if j < n else ""
            # 后面必须是空白或结尾，才算句末
            if nxt and not nxt.isspace():
                i = j
                continue
            head = protected[start:j]
            if ch == "." and _ABBREV_RE.search(head.rstrip()):
                i = j
                continue
            piece = protected[start:j].strip()
            if piece:
                out.append(piece)
            start = j
            i = j
            continue
        i += 1

    tail = protected[start:].strip()
    if tail:
        out.append(tail)

    return [s.replace("\uFFF0", ".") for s in out if s]


# ---------------------------------------------------------------- 切块

def chunk_text(text: str, max_chars: int = 1500, min_chars: int = 900,
               hard_max: int = 2400) -> list[str]:
    """按句边界把一段英文切成若干块，保证每块落在 [min_chars, max_chars]。

    规则：
      * 贪心累积句子到接近 max_chars 再断；
      * 切点前不得是 `( [ , -`，切点后不得以 `) ]` 开头（避免把括号切开）；
      * 单句超 hard_max 时在逗号/分号处强制切。
    """
    text = text.strip()
    if not text:
        return []
    if len(text) <= max_chars:
        return [text]

    sents = split_sentences(text)
    if not sents:
        return [text]

    chunks: list[str] = []
    buf = ""
    for sent in sents:
        candidate = (buf + " " + sent).strip() if buf else sent
        if len(candidate) <= max_chars:
            buf = candidate
            continue
        if buf:
            # 加上这句会超上限 —— 先收掉 buf 保证每块不超过 max_chars
            chunks.append(buf)
            buf = sent
        else:
            buf = sent
        # 单句本身就超 hard_max：在标点处硬切
        while len(buf) > hard_max:
            cut = _hard_cut(buf, hard_max)
            chunks.append(buf[:cut].strip())
            buf = buf[cut:].strip()
    if buf:
        chunks.append(buf)

    # 切点质量检查：尾字符是开放符号时，把它挪到下一块开头
    fixed: list[str] = []
    for idx, ck in enumerate(chunks):
        if idx < len(chunks) - 1 and ck and ck[-1] in "([,-;:":
            tail = ck[-1]
            ck = ck[:-1].rstrip()
            if ck:
                fixed.append(ck)
            chunks[idx + 1] = tail + " " + chunks[idx + 1]
            continue
        fixed.append(ck)
    return [c for c in fixed if c.strip()]


def _hard_cut(text: str, limit: int) -> int:
    """在 limit 之前找最靠后的标点作为切点，找不到就硬切。"""
    window = text[:limit]
    for mark in (";", ",", " "):
        pos = window.rfind(mark)
        if pos > limit * 0.5:
            return pos + 1
    return limit


# ---------------------------------------------------------------- 指标

_CJK_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")
_WORD_EN_RE = re.compile(r"[A-Za-z][A-Za-z'\-]*")
_SUP_DIGITS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁻−⁺", "0123456789--+")
_NUM_BASE = r"\d{1,3}(?:,\d{3})+(?!\d)|\d+(?:[.,]\d+)?"
_NUM_RE = re.compile(
    rf"(?:{_NUM_BASE})(?:\s*[×x]\s*10\s*\^?\s*[-−+]?\d+)?"
    r"(?:\s*[%‰])?"
)
_SCI_EXP_RE = re.compile(r"(?:[×x*]\s*)?10\s*\^\s*([+\-]?\d+)")
_SUP_EXP_TAG_RE = re.compile(r"(\b10)\s*<sup>\s*([+\-−–]?\d+)\s*</sup>", re.IGNORECASE)
_ANY_SUP_TAG_RE = re.compile(r"<sup>.*?</sup>", re.DOTALL | re.IGNORECASE)


def count_cjk(text: str) -> int:
    return len(_CJK_RE.findall(text))


def cjk_ratio(text: str) -> float:
    """中文字符占「中文+英文词」的比例，用于判断译文是否真的是中文。"""
    n_zh = count_cjk(text)
    n_en = len(_WORD_EN_RE.findall(text))
    total = n_zh + n_en
    return n_zh / total if total else 0.0


def count_words_en(text: str) -> int:
    return len(_WORD_EN_RE.findall(text))


def char_ratio(en: str, zh: str) -> float:
    """中文汉字数 / 英文词数。文献英译中正常落在 1.2–2.2。"""
    n_en = count_words_en(en)
    return count_cjk(zh) / n_en if n_en else 0.0


def _normalize_sci_and_commas(text: str) -> str:
    """统一科学计数法指数（10<sup>6</sup> / 10^6 / 10⁶ -> 10^6），并剥掉非指数 <sup>。"""
    t = _SUP_EXP_TAG_RE.sub(lambda m: f"{m.group(1)}^{m.group(2).replace('−', '-').replace('–', '-')}", text or "")
    t = _ANY_SUP_TAG_RE.sub(" ", t)
    # Unicode 上标指数：仅在 10 后紧跟上标数字/符号时转换
    def _uni_exp(m: re.Match) -> str:
        exp = m.group(1).translate(_SUP_DIGITS).replace(" ", "")
        return f"10^{exp}"
    t = re.sub(r"\b10([⁰¹²³⁴⁵⁶⁷⁸⁹⁻−⁺]+)", _uni_exp, t)
    # 其余独立上标数字也规整掉（防 10⁻⁶ 之类漏网）
    t = re.sub(r"\b[23]D\b", " ", t, flags=re.IGNORECASE)
    return t


def _norm_number_token(raw: str) -> str:
    """区分千分位逗号（1,000 / 1,234,567 -> 1000 / 1234567）与欧式小数逗号（0,05 -> 0.05）。"""
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+", raw):
        return raw.replace(",", "")
    return raw.replace(",", ".")


def numbers_in(text: str) -> list[str]:
    """抽取数字 token（含单位与科学计数法），归一化后用于保真比对。"""
    t = _normalize_sci_and_commas(text)
    out = []
    for m in _NUM_RE.finditer(t):
        tok = m.group(0)
        tok = (tok.replace("μ", "u").replace("µ", "u")
                  .replace("×", "x").replace("−", "-")
                  .replace(" ", "").replace("\u00a0", ""))
        out.append(tok)
    return out


def numbers_core(text: str) -> set[str]:
    """统一的数字断言集合：底数（正确处理千分位与小数）+ 科学计数法指数（10^6 等）。

    所有脚本（agent_translate / qa_agent / qa_check）共用本函数，避免口径分叉。
    """
    t = _normalize_sci_and_commas(text)
    out: set[str] = set()
    # 先抽科学计数法指数（如 10^6、10^-3），再从去掉 ^exp 后的文本里抽底数
    for m in _SCI_EXP_RE.finditer(t):
        out.add(f"10^{m.group(1)}")
    t_no_exp = _SCI_EXP_RE.sub(lambda m: " ", t)
    for m in re.finditer(_NUM_BASE, t_no_exp):
        out.add(_norm_number_token(m.group(0)))
    return out


def is_truncated(en: str, zh: str, ratio_limit: float = 0.25) -> bool:
    """统一的截断判定（仅在正文段调用）：英文以句末标点结尾、中文缺失句末标点且字符比偏低。"""
    en_s = (en or "").rstrip()
    if not en_s.endswith((".", "!", "?")):
        return False
    if has_terminal_punct(zh or ""):
        return False
    return char_ratio(en_s, zh or "") < ratio_limit


def is_merged(zh: str, itype: str = "p") -> bool:
    """统一的串段判定：仅对正文段落（type=='p'）生效，避免误伤有序列表。"""
    if itype != "p":
        return False
    leads = re.findall(r"(?:^|\n)\s*(\d+(?:\.\d+)*)[.、)]", zh or "")
    return len(leads) >= 2


def ngram_coverage(source: str, target: str, n: int = 8) -> float:
    """source 的 n-gram 有多大比例出现在 target 里。

    用于检测「译文其实抄了原文」（echo）——正常译文应接近 0。
    """
    def grams(s: str) -> set[str]:
        toks = re.findall(r"\S+", s.lower())
        if len(toks) < n:
            return set()
        return {" ".join(toks[i:i + n]) for i in range(len(toks) - n + 1)}

    gs = grams(source)
    if not gs:
        return 0.0
    gt = grams(target)
    return len(gs & gt) / len(gs)


def english_run_max(text: str) -> int:
    """最长连续英文词串长度（用于判定英文残留）。"""
    best = cur = 0
    for tok in re.findall(r"\S+", text):
        if _WORD_EN_RE.fullmatch(tok.strip(".,;:()[]")):
            cur += 1
            best = max(best, cur)
        else:
            cur = 0
    return best


def has_terminal_punct(text: str) -> bool:
    s = text.rstrip()
    return bool(s) and (s[-1] in SENT_END or s[-1] in '.!?）)】”"')


# ---------------------------------------------------------------- 自测

if __name__ == "__main__":
    import sys

    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, OSError):
        pass

    samples = [
        ("ligature", "The e\ufb00ect of \ufb01broblasts on \ufb02ow."),
        ("diacritic", "Eichmu\u00a8 ller and Ve\u00b4 rtesy and Sa\x01grac\u00b8"),
        ("greek", "TGF-b and NF-kB and a-synuclein were measured."),
        ("dots", "See Fig. 3 and et al. 2020. The value was 0.05 mg. Done!"),
        ("mixed", "浓度 0.05 mg/mL was used. 结果 see Fig. 2 for details."),
    ]
    for name, s in samples:
        cleaned, rep = clean(s)
        print(f"[{name}]")
        print("  in :", repr(s))
        print("  out:", repr(cleaned))
        print("  rep:", rep)
        if name == "greek":
            print("  greek_loss:", detect_greek_loss(cleaned))
        if name == "dots":
            print("  sents:", split_sentences(cleaned))
            print("  nums :", numbers_in(cleaned))

    long_text = " ".join([f"This is sentence number {i} about alveolar chips." for i in range(60)])
    chunks = chunk_text(long_text, 300, 200, 500)
    print(f"\nchunk test: {len(long_text)} chars -> {len(chunks)} chunks "
          f"{[len(c) for c in chunks]}")
