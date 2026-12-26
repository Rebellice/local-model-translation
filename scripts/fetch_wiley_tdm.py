#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Wiley TDM API：DOI -> PDF（纯 HTTP，不过 Cloudflare）。

用法：
    set WILEY_TDM_TOKEN=<你的 token>
    python fetch_wiley_tdm.py --doi 10.1002/adhm.202401843 --outdir <ws>

    python fetch_wiley_tdm.py --dois doi1 doi2 doi3 --outdir <ws>
    python fetch_wiley_tdm.py --doi ... --outdir <ws> --json

接口（Wiley 官方 Text and Data Mining）：
    GET https://api.wiley.com/onlinelibrary/tdm/v1/articles/{DOI}
    header: Wiley-TDM-Client-Token: <token>

要点：
- 这个域名**不经过 Cloudflare**，所以不需要浏览器、不需要 cf_clearance。
- 权限按**出口 IP** 判定（机构订阅），与 onlinelibrary.wiley.com 的页面权限同源。
- 返回的是出版社原版 PDF，字节数与浏览器下载/离线保存版本一致。
- token 向机构图书馆或 Wiley 申请；**不建议**用占位值长期跑批量（服务端只校验 header 非空，
  但这属于对方校验松散，正式使用请用真 token，避免账号/IP 被风控）。

退出码：0 成功 / 2 无权限或 DOI 不存在（4xx）/ 3 响应不是 PDF / 4 网络错误 / 5 缺 token
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.wiley.com/onlinelibrary/tdm/v1/articles/%s"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36")


def safe_name(doi: str) -> str:
    s = re.sub(r"[^A-Za-z0-9._-]+", "_", doi)
    return s.strip("_") + ".pdf"


def fetch_one(doi: str, token: str, timeout: int) -> tuple[int, dict]:
    """返回 (退出码, 结果字典)。"""
    url = API % urllib.parse.quote(doi, safe="")
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Wiley-TDM-Client-Token": token,
        "Accept": "application/pdf",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            ctype = (r.headers.get("content-type") or "").lower()
            data = r.read()
            declared = r.headers.get("content-length")
    except urllib.error.HTTPError as e:
        hint = ""
        if e.code in (400, 401, 403):
            hint = "token 无效/缺失，或本机 IP 无该刊订阅权限"
        elif e.code == 404:
            hint = "DOI 不存在，或该刊不在 TDM 覆盖范围"
        return 2, {"doi": doi, "error": "HTTP %s %s" % (e.code, e.reason), "hint": hint}
    except Exception as e:
        return 4, {"doi": doi, "error": "%s: %s" % (type(e).__name__, str(e)[:120])}

    if "pdf" not in ctype or not data[:5] == b"%PDF-":
        return 3, {
            "doi": doi,
            "error": "响应不是 PDF",
            "content_type": ctype,
            "bytes": len(data),
            "head": data[:60].decode("utf-8", "replace"),
        }

    return 0, {
        "doi": doi,
        "bytes": len(data),
        "declared_length": declared,
        "data": data,
    }


def page_count(path: str) -> int | None:
    try:
        import pymupdf  # noqa
    except ImportError:
        return None
    try:
        d = pymupdf.open(path)
        n = d.page_count
        d.close()
        return n
    except Exception:
        return None


def main() -> int:
    ap = argparse.ArgumentParser(description="Wiley TDM API：DOI -> PDF（纯 HTTP）")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--doi", help="单个 DOI")
    g.add_argument("--dois", nargs="+", help="多个 DOI")
    ap.add_argument("--outdir", required=True, help="输出目录")
    ap.add_argument("--token", default=os.environ.get("WILEY_TDM_TOKEN", ""),
                    help="Wiley-TDM-Client-Token；默认读环境变量 WILEY_TDM_TOKEN")
    ap.add_argument("--timeout", type=int, default=120)
    ap.add_argument("--sleep", type=float, default=1.5, help="多篇之间的间隔秒数")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    if not args.token:
        print("缺 token：用 --token 或设环境变量 WILEY_TDM_TOKEN", file=sys.stderr)
        return 5

    dois = [args.doi] if args.doi else list(args.dois)
    os.makedirs(args.outdir, exist_ok=True)

    results = []
    worst = 0
    for i, doi in enumerate(dois):
        if i:
            time.sleep(args.sleep)
        code, info = fetch_one(doi, args.token, args.timeout)
        if code == 0:
            out = os.path.join(args.outdir, safe_name(doi))
            with open(out, "wb") as f:
                f.write(info.pop("data"))
            pages = page_count(out)
            info.update({"file": out, "pages": pages})
            if not args.json:
                print("[ok] %s -> %s (%s bytes, %s pages)" % (doi, out, info["bytes"], pages))
        else:
            worst = max(worst, code)
            if not args.json:
                print("[fail:%d] %s -> %s %s" % (code, doi, info.get("error"), info.get("hint", "")))
        results.append(info)

    if args.json:
        print(json.dumps({"ok": worst == 0, "results": results}, ensure_ascii=False, indent=2))

    return worst


if __name__ == "__main__":
    sys.exit(main())
