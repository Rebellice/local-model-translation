#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Step 4b: decide WHERE each figure goes, then report it for eyeballing.

Usage:
    python place_figs.py <paragraphs.json> <n_figures> [--out placement.json]

<paragraphs.json> is the translated article's paragraph list in DOCUMENT order.
Accepted shapes (whatever your extractor already produces):
    ["first paragraph ...", "second ..."]                       # plain strings
    [{"en": "...", "zh": "..."}, ...]                           # dicts
    [["Section||Sub", "", "first paragraph ..."], ...]          # 3-tuples

Rule (2026-11-02, this is the part that keeps biting):
  * a figure belongs directly AFTER the paragraph that first cites it, not at
    the end of its section and not at the PDF's physical page position;
  * position must be MONOTONIC in figure number.  Methods sections routinely
    cite a results figure early ("... as shown in Fig. 6") and a naive
    first-match rule then drops Figure 6 into Methods, ahead of Figures 4-5.
    Clamping each position to >= the previous figure's position fixes it.

Prints one line per figure:  fig n -> paragraph k | section | first 40 chars of
that paragraph, so the placement can be checked without opening the HTML.
"""
import json
import os
import re
import sys

# "Fig. 3", "Figure 3", "FIGURE 3", "Fig 3"; the negative lookahead keeps
# "Figure 3" from matching inside "Figure 30".
FIG_RE = r"(?:Fig(?:ure)?\.?|FIGURE)\s*0*{n}(?!\d)"


def as_text(p):
    if isinstance(p, str):
        return p
    if isinstance(p, dict):
        return p.get("en") or p.get("text") or ""
    if isinstance(p, (list, tuple)):
        return p[-1] if p else ""
    return str(p)


def section_of(p):
    if isinstance(p, dict):
        return str(p.get("section", ""))
    if isinstance(p, (list, tuple)) and len(p) >= 2:
        return str(p[0]).split("||")[-1]
    return ""


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        return 1
    paras = json.load(open(sys.argv[1], encoding="utf-8"))
    nfig = int(sys.argv[2])
    out = None
    if "--out" in sys.argv:
        out = sys.argv[sys.argv.index("--out") + 1]

    texts = [as_text(p) for p in paras]
    pos, last, rows = [], -1, []
    for n in range(1, nfig + 1):
        pat = re.compile(FIG_RE.format(n=n), re.I)
        idx = next((i for i, t in enumerate(texts) if t and pat.search(t)), None)
        cited = idx is not None
        if idx is None:
            idx = len(texts) - 1          # never cited -> park at the end
        clamped = max(idx, last)
        last = clamped
        pos.append(clamped)
        rows.append({
            "fig": n, "paragraph": clamped, "first_citation": idx, "clamped": clamped != idx,
            "section": section_of(paras[clamped]),
            "preview": re.sub(r"\s+", " ", texts[clamped])[:40],
        })

    for r in rows:
        flag = " (clamped from %d)" % r["first_citation"] if r["clamped"] else ""
        if not r["clamped"] and r["first_citation"] is None:
            flag = " (NOT CITED - parked at last paragraph)"
        print("fig %-3d -> para %-4d | %-28s | %s%s"
              % (r["fig"], r["paragraph"], r["section"][:28], r["preview"], flag))

    # figures sharing a paragraph are emitted in ascending figure order
    order = {}
    for r in rows:
        order.setdefault(r["paragraph"], []).append(r["fig"])
    print("\nemission plan: %s" % {k: v for k, v in sorted(order.items())})

    uncited = [r["fig"] for r in rows if r["first_citation"] is None]
    if uncited:
        print("WARNING: figures never cited in the body: %s" % uncited)

    if out:
        with open(out, "w", encoding="utf-8") as fh:
            json.dump(rows, fh, ensure_ascii=False, indent=1)
        print("written: %s" % os.path.abspath(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
