#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Step 1: dump per-page text + embedded-image inventory from a PDF.

Usage:
    python extract_pdf.py <pdf_path> <out_dir>

Outputs (into out_dir):
    raw_text.txt  -- page-by-page text, with an "IMG xref=... w=... h=..." line
                     per embedded image, so figure numbering can be mapped later.
    pdf_meta.json -- page count and document metadata.
"""
import json
import os
import sys

import pymupdf


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        return 1
    pdf_path, out_dir = sys.argv[1], sys.argv[2]
    os.makedirs(out_dir, exist_ok=True)

    doc = pymupdf.open(pdf_path)
    chunks = []
    chunks.append("pages=%d" % doc.page_count)
    chunks.append("meta=%s" % json.dumps(doc.metadata, ensure_ascii=False))

    for i in range(doc.page_count):
        page = doc[i]
        text = page.get_text()
        imgs = page.get_images(full=True)
        chunks.append(
            "\n########## PAGE %d  (textlen=%d, images=%d) ##########"
            % (i + 1, len(text), len(imgs))
        )
        for im in imgs:
            chunks.append(
                "  IMG xref=%s w=%s h=%s bpc=%s cs=%s" % (im[0], im[2], im[3], im[4], im[5])
            )
        chunks.append(text)

    with open(os.path.join(out_dir, "raw_text.txt"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(chunks))

    with open(os.path.join(out_dir, "pdf_meta.json"), "w", encoding="utf-8") as fh:
        json.dump(
            {"pages": doc.page_count, "metadata": doc.metadata},
            fh,
            ensure_ascii=False,
            indent=2,
        )

    print("ok: %d pages -> %s/raw_text.txt" % (doc.page_count, out_dir))
    return 0


if __name__ == "__main__":
    sys.exit(main())
