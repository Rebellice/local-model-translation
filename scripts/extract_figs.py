#!/usr/bin/env python
# -*- coding: utf-8 -*-
r"""Step 3: extract embedded figure bitmaps and downscale them for HTML embedding.

Usage:
    python extract_figs.py <pdf_path> <fig_dir> "<page:figure,...>"

    <page:figure,...>  comma-separated map of 0-based PDF page index -> figure
                        number, e.g. "6:1,7:2,8:3" (page 7 holds Figure 1, ...).

Outputs (into fig_dir):
    _raw/fig{N}.{png,jpg}  -- original embedded bitmap, untouched
    fig{N}.jpg             -- normalised to the shared sizing policy, JPEG q88
    extract_report.txt     -- per-figure size log

Sizing policy (2026-11-02, shared with fetch_figs.py) -- the figure should fill
the reading column, and never be *upscaled* beyond what the bitmap can support:
    w > 1500  -> downscale to 1500   (3000-4100 px originals would blow up the HTML)
    w <  820  -> upscale x1.5, cap 900 (a 546 px Wiley figure in an 840 px column
                                       reads as a postage stamp; this was called out)
    otherwise -> keep as is
Do NOT force every image to one fixed width: the old code resized to 1700 px
unconditionally, which silently upscaled 1345 px figures into mush.

Raw bitmaps deliberately go into a `_raw/` subdir: build_html.py globs
`fig*.jpg`, and a leftover `figN_raw.jpg` would collide with `figN.jpg` on the
`fig(\d+)` regex (harmless only because of stable sort order -- don't rely on it).

Always prefer extract_image(xref) over rendering the page: the raw bitmap keeps
the publisher's full resolution and keeps multi-panel composites intact, while a
page render is downsampled to ~150 dpi and carries headers/footers.
"""
import os
import sys

import pymupdf
from PIL import Image

MAX_W = 1500
MIN_W = 820
QUALITY = 88


def main():
    if len(sys.argv) < 4:
        print(__doc__)
        return 1
    pdf_path, fig_dir, mapping = sys.argv[1], sys.argv[2], sys.argv[3]
    os.makedirs(fig_dir, exist_ok=True)
    raw_dir = os.path.join(fig_dir, "_raw")
    os.makedirs(raw_dir, exist_ok=True)

    pairs = {}
    for item in mapping.split(","):
        page_s, fig_s = item.split(":")
        pairs[int(page_s)] = int(fig_s)

    doc = pymupdf.open(pdf_path)
    report = []
    for page_idx in sorted(pairs):
        fig_num = pairs[page_idx]
        imgs = doc[page_idx].get_images(full=True)
        if not imgs:
            report.append("page %d: NO IMAGE FOUND" % (page_idx + 1))
            continue
        # 优先选取该页分辨率（像素面积）最大的嵌入图，避免误抓页眉/角标小 logo
        chosen = max(imgs, key=lambda im: (im[2] or 0) * (im[3] or 0))
        data = doc.extract_image(chosen[0])
        raw_path = os.path.join(raw_dir, "fig%d.%s" % (fig_num, data["ext"]))
        with open(raw_path, "wb") as fh:
            fh.write(data["image"])

        im = Image.open(raw_path).convert("RGB")
        w, h = im.size
        if w > MAX_W:
            new_w = MAX_W
        elif w < MIN_W:
            new_w = min(int(round(w * 1.5)), 900)
        else:
            new_w = w
        new_h = int(round(h * new_w / w))
        if new_w != w:
            im = im.resize((new_w, new_h), Image.LANCZOS)
        out_path = os.path.join(fig_dir, "fig%d.jpg" % fig_num)
        im.save(out_path, "JPEG", quality=QUALITY, optimize=True, progressive=True)
        report.append(
            "fig%d <- page %d (xref %s): %dx%d -> %dx%d, %.2f MB -> %.2f MB"
            % (
                fig_num, page_idx + 1, chosen[0], w, h, new_w, new_h,
                os.path.getsize(raw_path) / 1048576.0,
                os.path.getsize(out_path) / 1048576.0,
            )
        )

    total = sum(
        os.path.getsize(os.path.join(fig_dir, f))
        for f in os.listdir(fig_dir)
        if f.startswith("fig") and f.endswith(".jpg")
    )
    report.append("total embedded size: %.2f MB" % (total / 1048576.0))
    with open(os.path.join(fig_dir, "extract_report.txt"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(report))
    print("\n".join(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
