#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Fetch figure bitmaps for a JATS article, cheapest-to-best-quality order.

Usage:
    python fetch_figs.py <article.xml> <PMCID> <DOI> <outdir> [--max-width 1500]

The XML supplies the authoritative label -> graphic-href mapping, so the
numbering always follows <fig><label>, never the file name order (Wiley files
are routinely out of order, e.g. Figure 1 <-> g004).

Three sources are tried per figure, best quality first:

  1. Springer Nature media CDN -- only for 10.1038/* DOIs.  The published
     figures sit at ".../full/springer-static/image/art%3A{DOI}/MediaObjects/
     {file}.png" and are 1500-2050 px wide, i.e. ~3x the PMC HTML version.
     This is the difference between a legible multi-panel figure and a blurry
     one; always try it first.
  2. Europe PMC "supplementaryFiles" -- returns ONE ZIP holding every figure
     plus supplementary PDFs/videos.  Reliable but heavy (60-105 MB is normal),
     so it is only downloaded when step 1 left figures unresolved.
  3. PMC article page -> cdn.ncbi.nlm.nih.gov blob URLs.  Small per-figure
     downloads, ~600-800 px.  Last resort, still better than nothing.

Known dead ends (do not retry): europepmc.org/articles/{PMCID}/bin/*.jpg -> 403;
onlinelibrary.wiley.com -> 403 (Cloudflare); ncbi.nlm.nih.gov/pmc/utils/oa/
oa.fcgi -> 404.  Wiley figures therefore cap out at the PMC resolution.

Writes fig1.jpg ... figN.jpg (JPEG, resized per the shared policy) plus
fig_manifest.json recording the source tier actually used for each figure.
"""
import io
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/120 Safari/537.36"}

MAXW_CAP = 1500   # hard ceiling for embedded bitmaps
MINW_TARGET = 820  # below this the figure looks tiny in an 840 px column -> upscale


def get(url, timeout=120):
    req = urllib.request.Request(url, headers=UA)
    return urllib.request.urlopen(req, timeout=timeout).read()


def parse_figs(xml_path):
    """[(index, label, href)] in document order."""
    root = ET.parse(xml_path).getroot()
    out = []
    for fig in root.iter():
        if fig.tag.split("}")[-1] != "fig":
            continue
        lab = fig.find(".//{*}label")
        lab = "".join(lab.itertext()).strip() if lab is not None else ""
        hrefs = []
        for g in fig.iter():
            if g.tag.split("}")[-1] in ("graphic", "inline-graphic"):
                for k, v in g.attrib.items():
                    if k.endswith("href"):
                        hrefs.append(v)
        if not hrefs:                      # e.g. graphics abstract, no <graphic>
            continue
        jpg = [h for h in hrefs if h.lower().endswith(".jpg")]
        out.append((len(out) + 1, lab, (jpg or hrefs)[0]))
    return out


def save_jpeg(raw, dst):
    """Normalise to JPEG. Sizing policy (2026-11-02): >1500 shrink, <820 upscale 1.5x."""
    try:
        from PIL import Image
    except ImportError:
        open(dst, "wb").write(raw)
        return None, None
    im = Image.open(io.BytesIO(raw))
    im = im.convert("RGB")
    w, h = im.size
    if w > MAXW_CAP:
        im = im.resize((MAXW_CAP, round(h * MAXW_CAP / w)), Image.LANCZOS)
    elif w < MINW_TARGET:
        nw = min(round(w * 1.5), 900)
        im = im.resize((nw, round(h * nw / w)), Image.LANCZOS)
    im.save(dst, "JPEG", quality=88, optimize=True, progressive=True)
    return im.size


def try_springer(doi, figs, outdir, got):
    if not doi.lower().startswith("10.1038/"):
        return
    tag = "springer-full"
    base = ("https://media.springernature.com/full/springer-static/image/"
            "art%3A" + urllib.parse.quote(doi, safe="") + "/MediaObjects/")
    for n, lab, href in figs:
        if n in got:
            continue
        stem = os.path.splitext(os.path.basename(href))[0]
        for ext in (".png", ".jpg"):
            try:
                raw = get(base + stem + ext, timeout=60)
                size = save_jpeg(raw, os.path.join(outdir, "fig%d.jpg" % n))
                got[n] = (tag, size)
                print("  fig%d <- springer-full %s" % (n, size))
                break
            except Exception:
                continue


def try_epmc_zip(pmcid, figs, outdir, got):
    if len(got) == len(figs):
        return
    print("  downloading EPMC supplementaryFiles ZIP (can be 60-100 MB)...")
    try:
        raw = get("https://www.ebi.ac.uk/europepmc/webservices/rest/%s/supplementaryFiles" % pmcid)
    except Exception as exc:
        print("  EPMC zip failed:", exc)
        return
    z = zipfile.ZipFile(io.BytesIO(raw))
    members = {os.path.basename(i.filename).lower(): i.filename for i in z.infolist()}
    for n, lab, href in figs:
        if n in got:
            continue
        key = os.path.basename(href).lower()
        member = members.get(key)
        if member is None:
            stem = os.path.splitext(key)[0]
            for k, v in members.items():
                if os.path.splitext(k)[0] == stem:
                    member = v
                    break
        if member is None:
            continue
        size = save_jpeg(z.read(member), os.path.join(outdir, "fig%d.jpg" % n))
        got[n] = ("epmc-zip", size)
        print("  fig%d <- epmc-zip %s" % (n, size))


def try_pmc_page(pmcid, figs, outdir, got):
    if len(got) == len(figs):
        return
    try:
        html = get("https://pmc.ncbi.nlm.nih.gov/articles/%s/" % pmcid, timeout=45).decode("utf-8", "ignore")
    except Exception as exc:
        print("  PMC page failed:", exc)
        return
    urls = []
    for u in re.findall(r"https://cdn\.ncbi\.nlm\.nih\.gov/pmc/blobs/[^\"'\s]+?\.(?:jpg|png)", html):
        if u not in urls:
            urls.append(u)
    by_name = {os.path.basename(u).lower(): u for u in urls}
    for n, lab, href in figs:
        if n in got:
            continue
        u = by_name.get(os.path.basename(href).lower())
        if u is None:
            continue
        size = save_jpeg(get(u), os.path.join(outdir, "fig%d.jpg" % n))
        got[n] = ("pmc-cdn", size)
        print("  fig%d <- pmc-cdn %s" % (n, size))


def main():
    if len(sys.argv) < 5:
        print(__doc__)
        return 1
    xml_path, pmcid, doi, outdir = sys.argv[1:5]
    os.makedirs(outdir, exist_ok=True)

    figs = parse_figs(xml_path)
    print("figures declared in XML: %d" % len(figs))
    got = {}

    t0 = time.time()
    try_springer(doi, figs, outdir, got)
    try_epmc_zip(pmcid, figs, outdir, got)
    try_pmc_page(pmcid, figs, outdir, got)

    missing = [n for n, _, _ in figs if n not in got]
    manifest = [{"n": n, "label": lab, "href": href,
                 "source": got.get(n, ("", None))[0],
                 "size": got.get(n, ("", None))[1]} for n, lab, href in figs]
    with open(os.path.join(outdir, "fig_manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, ensure_ascii=False, indent=1)

    print("\nresolved %d/%d in %.0fs" % (len(got), len(figs), time.time() - t0))
    if missing:
        print("STILL MISSING: %s" % missing)
        print("  -> copy them out of the publisher PDF by hand, or fall back to a")
        print("     full-page render; do NOT silently ship a translation with gaps.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
