#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Smoke-test the build pipeline (build_html.py).

Usage:
    python smoke_test.py [sample_fig.jpg]

Builds a throw-away workspace containing one .para block and one <figure>,
runs the build, and asserts:
  * CSS actually inlined
  * exactly one figure embedded (and any figures/_raw/*.jpg decoy ignored)
  * the leftover-placeholder check does not false-positive on __CSS__

Run this after editing assets/bilingual.css or any script. The first run of
this test is what caught build_html.py reporting `__CSS__` as an unresolved
placeholder (bilingual.css mentions the token in its own header comment).
"""
import os
import shutil
import subprocess
import sys
import tempfile

SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = os.environ.get("PY_BIN") or sys.executable

PART = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>smoke test</title>
<style>__CSS__</style></head><body>
<header class="hero"><div class="inner"><span class="tag">SMOKE TEST</span>
<h1>TargetX expression in macrophage impairs glycolysis</h1>
<h1 class="zh">巨噬细胞中 TargetX 的表达损害糖酵解</h1></div></header>
<div class="wrap">
<div class="para">
  <div class="en">We measured TargetX expression in monocytes (p &lt; 0.05, 2<sup>-&Delta;&Delta;Ct</sup>).</div>
  <div class="zh">我们检测了单核细胞中的 TargetX 表达（p &lt; 0.05，2<sup>-&Delta;&Delta;Ct</sup>）。</div>
</div>
<figure>
  <img src="__FIG1__" alt="Figure 1">
  <figcaption>
    <div class="en"><span class="lbl">Figure 1.</span> TargetX is upregulated in monocytes.</div>
    <div class="zh"><span class="lbl">图 1.</span> TargetX 在单核细胞中表达上调。</div>
  </figcaption>
</figure>
</div></body></html>
"""


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
    if r.returncode != 0:
        print("FAILED:", " ".join(cmd))
        print(r.stdout or "", r.stderr or "")
        raise SystemExit(1)
    return r.stdout or ""


def main():
    sample = sys.argv[1] if len(sys.argv) > 1 else None
    ws = tempfile.mkdtemp(prefix="bilingual_smoke_")
    try:
        os.makedirs(os.path.join(ws, "_tmp"))
        figs = os.path.join(ws, "output", "figures")
        os.makedirs(os.path.join(figs, "_raw"))
        if sample and os.path.exists(sample):
            shutil.copyfile(sample, os.path.join(figs, "fig1.jpg"))
            shutil.copyfile(sample, os.path.join(figs, "_raw", "fig1.jpg"))  # decoy
        else:  # 1x1 white jpeg as a minimal sample figure
            import base64
            tiny = ("/9j/4AAQSkZJRgABAQEAYABgAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0a"
                    "HBwgJC4nICIsIxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/wAALCAABAAEBAREA/8QAFAABAAAAAAAA"
                    "AAAAAAAAAAAACf/EABQQAQAAAAAAAAAAAAAAAAAAAAD/2gAIAQEAAD8AKp//2Q==")
            for p in (os.path.join(figs, "fig1.jpg"), os.path.join(figs, "_raw", "fig1.jpg")):
                open(p, "wb").write(base64.b64decode(tiny))

        open(os.path.join(ws, "_tmp", "part1.html"), "w", encoding="utf-8").write(PART)

        print(run([PY, os.path.join(SKILL, "scripts", "build_html.py"), SKILL, ws, "smoke.html"]))
        out_html = os.path.join(ws, "output", "smoke.html")
        h = open(out_html, encoding="utf-8").read()
        n_img = h.count("data:image/jpeg;base64,")
        assert ".para .en::before" in h, "CSS not inlined"
        assert n_img == 1, "expected exactly 1 embedded figure, got %d" % n_img
        print("checks: css inlined OK | figure embedded = %d (raw decoy ignored) | %.2f MB"
              % (n_img, os.path.getsize(out_html) / 1048576.0))

        print("SMOKE TEST PASSED")
    finally:
        shutil.rmtree(ws, ignore_errors=True)


if __name__ == "__main__":
    main()
