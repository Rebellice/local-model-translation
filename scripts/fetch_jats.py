#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""fetch_jats.py — DOI / PMID / PMCID → JATS XML（+ 补充材料与插图）。

一条命令拿到翻译流水线的 OA 底本：

    python fetch_jats.py --doi 10.1186/s12950-020-00266-0 --outdir <ws>
    python fetch_jats.py --PMID 00000000 --outdir <ws> --no-supp
    python fetch_jats.py --pmcid PMC0000002 --outdir <ws>

产出：
    <outdir>/article.xml       JATS 全文（可直接 --source jats）
    <outdir>/supp/             补充材料 + 插图（ZIP 解压，--no-supp 可跳过）

退出码：0 成功 / 2 找不到 PMCID / 3 有 PMCID 但未进入开放全文 / 4 网络或环境问题。
只访问 Europe PMC、NCBI、Unpaywall 的公开接口，不绕任何付费墙。
"""

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

UA = "AI agent-fetch-jats/1.0 (+local research use)"
EPMC = "https://www.ebi.ac.uk/europepmc/webservices/rest"
IDCONV = "https://www.ncbi.nlm.nih.gov/pmc/utils/idconv/v1.0/"
ESEARCH = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
ESUMMARY = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi"
UNPAYWALL = "https://api.unpaywall.org/v2/"


def log(msg):
    print("[fetch_jats] " + msg, flush=True)


def http_get(url, timeout=60):
    """返回 (bytes, final_url)。HTTP 错误返回 (None, code)。"""
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read(), r.geturl()
    except urllib.error.HTTPError as e:
        return None, e.code
    except Exception as e:  # 超时、DNS、代理抖动
        return None, str(e)


def look_pmcid_epmc_search(doi=None, pmid=None):
    if doi:
        q = 'DOI:"%s"' % doi
    else:
        q = "EXT_ID:%s" % pmid
    url = "%s/search?query=%s&format=json&pageSize=5" % (EPMC, urllib.parse.quote(q))
    body, _ = http_get(url, 45)
    if not body:
        return None
    try:
        js = json.loads(body.decode("utf-8", "replace"))
    except Exception:
        return None
    for rec in (js.get("resultList") or {}).get("result") or []:
        if rec.get("pmcid"):
            return rec["pmcid"], "epmc-search"
    return None


def look_pmcid_idconv(identifier, email):
    url = "%s?ids=%s&format=json&tool=AI agent-fetch-jats&email=%s" % (
        IDCONV, urllib.parse.quote(identifier), urllib.parse.quote(email))
    body, _ = http_get(url, 45)
    if not body:
        return None
    try:
        js = json.loads(body.decode("utf-8", "replace"))
    except Exception:
        return None
    for rec in js.get("records") or []:
        if rec.get("pmcid"):
            return rec["pmcid"], "idconv"
    return None


def look_pmcid_esummary(doi=None, pmid=None):
    if not pmid:
        url = "%s?db=pubmed&term=%s&retmode=json" % (
            ESEARCH, urllib.parse.quote('%s[DOI]' % doi))
        body, _ = http_get(url, 45)
        if not body:
            return None
        try:
            ids = json.loads(body.decode("utf-8", "replace")).get("esearchresult", {}).get("idlist") or []
        except Exception:
            return None
        if not ids:
            return None
        pmid = ids[0]
    url = "%s?db=pubmed&id=%s&retmode=json" % (ESUMMARY, pmid)
    body, _ = http_get(url, 45)
    if not body:
        return None
    try:
        js = json.loads(body.decode("utf-8", "replace"))
        rec = (js.get("result") or {}).get(pmid) or {}
    except Exception:
        return None
    for aid in rec.get("articleids") or []:
        if aid.get("idtype") == "pmc" and str(aid.get("value", "")).startswith("PMC"):
            return aid["value"], "esummary"
    return None


def look_pmcid_unpaywall(doi, email):
    url = "%s%s?email=%s" % (UNPAYWALL, urllib.parse.quote(doi, safe=""), urllib.parse.quote(email))
    body, _ = http_get(url, 45)
    if not body:
        return None
    try:
        js = json.loads(body.decode("utf-8", "replace"))
    except Exception:
        return None
    for loc in js.get("oa_locations") or []:
        m = re.search(r"(PMC\d+)", loc.get("url") or "")
        if m:
            return m.group(1), "unpaywall"
    return None


def resolve_pmcid(args):
    if args.pmcid:
        return args.pmcid if args.pmcid.startswith("PMC") else "PMC" + args.pmcid, "arg"

    attempts = []
    ident = args.doi or args.pmid
    if ident:
        attempts.append(("idconv", lambda: look_pmcid_idconv(ident, args.email)))
    if args.doi or args.pmid:
        attempts.append(("epmc-search", lambda: look_pmcid_epmc_search(args.doi, args.pmid)))
    if args.doi or args.pmid:
        attempts.append(("esummary", lambda: look_pmcid_esummary(args.doi, args.pmid)))
    if args.doi:
        attempts.append(("unpaywall", lambda: look_pmcid_unpaywall(args.doi, args.email)))

    for name, fn in attempts:
        got = fn()
        if got:
            log("PMCID 命中 (%s): %s" % (name, got[0]))
            return got
        log("%s 未命中，换下一路" % name)
        time.sleep(0.3)
    return None, None


def fetch_xml(pmcid, outdir, timeout):
    url = "%s/%s/fullTextXML" % (EPMC, pmcid)
    log("取全文 XML: " + url)
    body, final = http_get(url, timeout)
    if body is None:
        if final in (403, 404):
            return None, "HTTP %s" % final
        return None, str(final)
    head = body[:400].lower()
    if b"<html" in head or b"<!doctype html" in head:
        return None, "返回 HTML（未进入开放全文）"
    if b"<article" not in body[:4000]:
        return None, "响应不是 JATS（前 4000 字节无 <article>）"
    path = os.path.join(outdir, "article.xml")
    with open(path, "wb") as f:
        f.write(body)
    log("已写入 article.xml（%.1f KB）" % (len(body) / 1024.0))
    return path, None


def safe_extract(zip_path, dest):
    n = 0
    with zipfile.ZipFile(zip_path) as zf:
        base = os.path.realpath(dest)
        for member in zf.infolist():
            if member.is_dir():
                continue
            target = os.path.realpath(os.path.join(dest, member.filename))
            if not (target == base or target.startswith(base + os.sep)):
                log("跳过可疑路径: " + member.filename)
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with zf.open(member) as src, open(target, "wb") as dst:
                dst.write(src.read())
            n += 1
    return n


def fetch_supp(pmcid, outdir, timeout, keep_zip=False):
    url = "%s/%s/supplementaryFiles" % (EPMC, pmcid)
    log("取补充材料/插图 ZIP（可能较大，timeout=%ss）" % timeout)
    body, final = http_get(url, timeout)
    if body is None:
        log("补充材料失败（%s），正文已到手，可稍后重试 --only-supp" % final)
        return None, 0
    if body[:2] != b"PK":
        log("补充材料不是 ZIP（可能该文无补充材料）")
        return None, 0
    zpath = os.path.join(outdir, "_supp.zip")
    with open(zpath, "wb") as f:
        f.write(body)
    dest = os.path.join(outdir, "supp")
    os.makedirs(dest, exist_ok=True)
    n = safe_extract(zpath, dest)
    log("解压 %d 个文件 → supp/" % n)
    if not keep_zip:
        try:
            os.remove(zpath)
            log("已清理临时包 _supp.zip")
        except OSError:
            pass
    return dest, n


def place_figs(xml_path, supp_dir, outdir):
    """把 ZIP 里的原图按 <fig><label> 落成 output/figures/figN.jpg。

    复用 fetch_figs 的 label↔href 解析与 resize 策略，避免两套规则打架。
    落位后即使后面网络抽风，build 阶段仍有图可用。
    """
    if not supp_dir or not os.path.isdir(supp_dir):
        return 0, None
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    try:
        import fetch_figs as ff
    except Exception as exc:
        log("导入 fetch_figs 失败（%s），跳过图落位" % exc)
        return 0, None

    figs = ff.parse_figs(xml_path)
    files = {}
    for dp, _, fns in os.walk(supp_dir):
        for fn in fns:
            files[fn.lower()] = os.path.join(dp, fn)

    figdir = os.path.join(outdir, "output", "figures")
    os.makedirs(figdir, exist_ok=True)
    got = {}
    for n, lab, href in figs:
        key = os.path.basename(href).lower()
        src = files.get(key)
        if src is None:
            stem = os.path.splitext(key)[0]
            for k, v in files.items():
                if os.path.splitext(k)[0] == stem:
                    src = v
                    break
        if src is None:
            continue
        with open(src, "rb") as fh:
            raw = fh.read()
        size, actual = ff.save_image(raw, os.path.join(figdir, "fig%d" % n))
        got[n] = {"n": n, "label": lab, "href": href, "source": "epmc-supp", "size": size}
        log("fig%d <- supp/%s (%s) %s" % (n, os.path.basename(src), os.path.basename(actual), size))

    manifest = [got.get(n) or {"n": n, "label": lab, "href": href, "source": "", "size": None}
                for n, lab, href in figs]
    with open(os.path.join(figdir, "fig_manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, ensure_ascii=False, indent=1)
    return len(got), figdir


def main():
    ap = argparse.ArgumentParser(description="DOI/PMID/PMCID → JATS XML + 补充材料")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--doi", help="如 10.1186/s12950-020-00266-0")
    g.add_argument("--pmid", help="PubMed ID")
    g.add_argument("--pmcid", help="PMC ID，可带或不带 PMC 前缀")
    ap.add_argument("--outdir", default=".", help="输出目录（默认当前目录）")
    ap.add_argument("--email", default=os.environ.get("UNPAYWALL_EMAIL", "AI agent@example.com"),
                    help="Unpaywall/NCBI 要求的联系邮箱")
    ap.add_argument("--timeout", type=int, default=60, help="XML 请求超时秒数（默认 60）")
    ap.add_argument("--supp-timeout", type=int, default=150, help="ZIP 请求超时秒数（默认 150）")
    ap.add_argument("--no-supp", action="store_true", help="只要正文 XML，不取补充材料")
    ap.add_argument("--only-supp", action="store_true", help="仅重取补充材料与插图（复用已有 article.xml）")
    ap.add_argument("--keep-zip", action="store_true", help="解压后保留 _supp.zip")
    ap.add_argument("--no-place-figs", action="store_true",
                    help="不把 ZIP 里的图按图号落到 output/figures/")
    ap.add_argument("--json", action="store_true", help="输出机器可读摘要")
    args = ap.parse_args()

    if args.doi:
        args.doi = args.doi.strip().replace("https://doi.org/", "")
    outdir = os.path.abspath(args.outdir)
    os.makedirs(outdir, exist_ok=True)

    pmcid, via = resolve_pmcid(args)
    if not pmcid:
        msg = "找不到 PMCID：这篇文章可能未被 PMC 收录（Wiley 的 Adv. Mater. Technol. 等即属此类）。改走路线 B（内置浏览器）。"
        print(msg, file=sys.stderr)
        if args.json:
            print(json.dumps({"ok": False, "reason": "no_pmcid", "hint": "route B"}, ensure_ascii=False))
        return 2

    xml_path = os.path.join(outdir, "article.xml")
    if args.only_supp:
        if not os.path.exists(xml_path):
            print("找不到 %s，无法 --only-supp" % xml_path, file=sys.stderr)
            return 2
    else:
        xml_path, err = fetch_xml(pmcid, outdir, args.timeout)
        if not xml_path:
            msg = "有 PMCID（%s）但取不到开放全文：%s。多数是尚未进入 EPMC 开放全文，改走路线 B。" % (pmcid, err)
            print(msg, file=sys.stderr)
            if args.json:
                print(json.dumps({"ok": False, "reason": "no_open_fulltext", "pmcid": pmcid,
                                  "error": err, "hint": "route B"}, ensure_ascii=False))
            return 3

    supp_dir, nfiles = (None, 0)
    if not args.no_supp:
        supp_dir, nfiles = fetch_supp(pmcid, outdir, args.supp_timeout, keep_zip=args.keep_zip)

    fig_count, figdir = (0, None)
    if supp_dir and not args.no_place_figs:
        fig_count, figdir = place_figs(xml_path, supp_dir, outdir)

    summary = {
        "ok": True,
        "pmcid": pmcid,
        "resolved_via": via,
        "doi": args.doi,
        "xml": xml_path,
        "supp_dir": supp_dir,
        "supp_files": nfiles,
        "fig_dir": figdir,
        "figures": fig_count,
        "next": 'run_all.py --workspace <ws> --source jats --input "%s"' % xml_path,
    }
    if args.json:
        print(json.dumps(summary, ensure_ascii=False))
    else:
        log("完成：%s" % pmcid)
        log("下一步：python scripts/run_all.py --workspace <ws> --source jats --input article.xml")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
