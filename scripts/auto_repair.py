#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""auto_repair.py — 译文确定性自动后修复（纯标准库，0 Token）。

只修 100% 可判定、不会引入新错的机械问题，每处改动都写入审计记录：
  1. 科学计数法上标退化：原文含 10<sup>6</sup>/10⁶/10^6、不含普通数字 106，
     且译文缺失 10⁶ 却出现裸 106（如 `5×106`）时，精准修回 `10⁶`。
  2. 明确单位误译回收：紧跟数字的中文单位（微米/毫升/微升/纳米/毫米）
     在原文确认存在对应符号（μm/um、mL、μL/uL、nm、mm）时改回符号。
  3. 仅提示不强改的统计术语风险：原文含 SEM 且不含 SD，译文出现「标准差」时
     返回告警列表，交给 refine / QA 处理。
"""
from __future__ import annotations

import re

_SUP_DIGITS = str.maketrans("0123456789-", "⁰¹²³⁴⁵⁶⁷⁸⁹⁻")
_REV_SUP_DIGITS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁻−⁺", "0123456789--+")

_EXP_EN_PATTERNS = [
    re.compile(r"\b10\s*<sup>\s*([+\-−–]?\d+)\s*</sup>", re.IGNORECASE),
    re.compile(r"\b10\s*\^\s*([+\-−–]?\d+)"),
    re.compile(r"\b10([⁰¹²³⁴⁵⁶⁷⁸⁹⁻−⁺]+)"),
]

_UNIT_RULES = [
    ("微米", "μm", re.compile(r"(?:μm|µm|\bum\b)")),
    ("毫升", "mL", re.compile(r"\bmL\b")),
    ("微升", "μL", re.compile(r"(?:μL|µL|\buL\b)")),
    ("纳米", "nm", re.compile(r"\bnm\b")),
    ("毫米", "mm", re.compile(r"\bmm\b")),
]


def _extract_en_exponents(en: str) -> set[str]:
    exps: set[str] = set()
    for pat in _EXP_EN_PATTERNS:
        for m in pat.finditer(en or ""):
            raw = m.group(1).translate(_REV_SUP_DIGITS).replace("−", "-").replace("–", "-").replace("+", "")
            if re.fullmatch(r"-?\d{1,2}", raw):
                exps.add(raw)
    return exps


def _plain_numbers_in_en(en: str) -> set[str]:
    """去掉科学计数法后的普通数字集合，防把原文真实存在的 106 误当成 10⁶。"""
    t = re.sub(r"\b10\s*<sup>\s*[^<]+</sup>", " ", en or "", flags=re.IGNORECASE)
    t = re.sub(r"\b10\s*\^\s*[+\-−–]?\d+", " ", t)
    t = re.sub(r"\b10[⁰¹²³⁴⁵⁶⁷⁸⁹⁻−⁺]+", " ", t)
    return set(re.findall(r"\b\d+\b", t))


def repair_one(en: str, zh: str) -> tuple[str, list[dict]]:
    """对单条译文做确定性安全后修复。返回 (new_zh, log_entries)。"""
    if not zh:
        return zh, []
    cur = zh
    logs: list[dict] = []

    # 1) 科学计数法上标退化修复（如 5×106 -> 5×10⁶）
    en_exps = _extract_en_exponents(en)
    en_plain_nums = _plain_numbers_in_en(en)
    for exp in sorted(en_exps, key=lambda x: len(x), reverse=True):
        if exp.startswith("-"):
            continue  # 负号通常写作 10-6，较易歧义，先仅自动修明确的正整数指数
        uni = exp.translate(_SUP_DIGITS)
        if f"10{uni}" in cur or f"10^{exp}" in cur or f"10<sup>{exp}</sup>" in cur:
            continue
        flat = f"10{exp}"
        if flat in en_plain_nums:
            continue  # 原文真的有数字 106，绝不误修
        pat = re.compile(rf"(?<!\d)10{re.escape(exp)}(?!\d)")
        if pat.search(cur):
            new_cur, cnt = pat.subn(f"10{uni}", cur)
            if cnt:
                logs.append({"rule": "sci_exp", "from": flat, "to": f"10{uni}", "count": cnt})
                cur = new_cur

    # 2) 数字紧跟的中文单位回收（原文确认含对应符号时才改）
    for zh_unit, sym, en_pat in _UNIT_RULES:
        if not en_pat.search(en or ""):
            continue
        pat = re.compile(rf"(\d(?:\.\d+)?)\s*{re.escape(zh_unit)}")
        if pat.search(cur):
            new_cur, cnt = pat.subn(rf"\1 {sym}", cur)
            if cnt:
                logs.append({"rule": "unit_sym", "from": zh_unit, "to": sym, "count": cnt})
                cur = new_cur

    return cur, logs


def sem_sd_warning(en: str, zh: str) -> str:
    """原文有 SEM 无 SD，但译文写了「标准差」且无「标准误」时返回提示。"""
    if (re.search(r"\bSEM\b", en or "")
            and not re.search(r"\bSD\b", en or "")
            and "标准差" in (zh or "")
            and "标准误" not in (zh or "")):
        return "原文含 SEM（无 SD），译文疑似误译为「标准差」，应改为「标准误」。"
    return ""
