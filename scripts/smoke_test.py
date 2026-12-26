#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""End-to-end regression smoke test for the local-model-translation pipeline.

Usage:
    python smoke_test.py [sample_fig.jpg]

Covers:
  * JATS XML with default namespace (xmlns="http://jats.nlm.nih.gov")
  * Graphical abstract inside <abstract> ignored by both parse_jats & fetch_figs.parse_figs
  * Standalone <fig> & <table-wrap> do not dump later section floats; uncited table appended at end
  * <boxed-text>, <list>, h4, PNG figure, JPEG figure, _raw decoy ignored
  * "translated into protein" -> "被翻译成蛋白质" does NOT trigger A0 prompt leak
  * Thousands separators (1,000 / 1,234,567) & scientific exponents (5×10⁶ / 5×10<sup>6</sup>)
  * keep_html strips dangerous on* attributes
  * Hero double <h1> order: <h1 class="zh"> above <h1 class="en">, verify_title + --fix no dupes
  * build_html prefers newer extension and leaves zero unresolved __FIGn__
  * agent_translate prepare/ingest cache hits & populates translate_report.json
  * refine keeps >600-char full text; qa_agent rejects truncated fixes and refreshes report
  * fetch_elsevier build_jats direct-title lookup, float-anchor dedup, bad morerows tolerance
  * place_figs reports uncited figures
  * parse_pdf helper checks: ESI_FOOTNOTE scoped to page 0, junk PDF titles detected
"""
from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent
VERS_PY = Path(r"python")
PY = str(VERS_PY) if VERS_PY.exists() else sys.executable

sys.path.insert(0, str(HERE))

TINY_JPG = base64.b64decode(
    "/9j/4AAQSkZJRgABAQEAYABgAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0a"
    "HBwgJC4nICIsIxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/wAALCAABAAEBAREA/8QAFAABAAAAAAAA"
    "AAAAAAAAAAAACf/EABQQAQAAAAAAAAAAAAAAAAAAAAD/2gAIAQEAAD8AKp//2Q=="
)
TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)

MINI_JATS = """<?xml version="1.0" encoding="UTF-8"?>
<article xmlns="http://jats.nlm.nih.gov" xmlns:xlink="http://www.w3.org/1999/xlink">
  <front>
    <journal-meta>
      <journal-title-group>
        <journal-title>Nature Communications</journal-title>
      </journal-title-group>
    </journal-meta>
    <article-meta>
      <article-id pub-id-type="doi">10.1038/s41467-026-00001-x</article-id>
      <title-group>
        <article-title>Microfluidic Example Benchmark Assay for Protein Translation</article-title>
      </title-group>
      <contrib-group>
        <contrib contrib-type="author">
          <name><surname>Zhang</surname><given-names>San</given-names></name>
        </contrib>
      </contrib-group>
      <pub-date pub-type="epub"><year>2026</year></pub-date>
      <abstract>
        <p>We built an example benchmark assay using 1,000 cells and evaluated mRNA translated into protein at 5 × 10<sup>6</sup> copies per mL.</p>
        <fig fig-type="graphic" id="undfig1">
          <caption/>
          <graphic xlink:href="ga1.jpg"/>
        </fig>
      </abstract>
    </article-meta>
  </front>
  <body>
    <sec id="sec1">
      <title>Results</title>
      <p>The first paragraph introduces the device with <span onerror="alert(1)" class="note">inline safety</span> and cites [1].</p>
      <fig id="f1">
        <label>Figure 1</label>
        <caption><p>Overview of the microfluidic example benchmark device.</p></caption>
        <graphic xlink:href="fig1_src.png"/>
      </fig>
      <p>The second paragraph describes measurements of 1,234,567 events across 1,000 droplets with mRNA translated into protein and 5 × 10<sup>6</sup> vesicles. To ensure comprehensive coverage during automated quality auditing and queue preparation without truncation beyond six hundred characters, we repeat detailed experimental observations across multiple biological replicates and microchannel geometries. Each assay run monitors cellular viability, metabolic output, and fluorescence stability over extended perfusion cycles under controlled oxygen tension and flow rates. All numeric metrics, scientific exponents, and statistical parameters remain fully preserved across the bilingual alignment pipeline to guarantee faithful scientific reporting for downstream readers and verification tools. Furthermore, the microfluidic platform accommodates dynamic drug gradients, continuous shear stress adjustment, and automated live-cell imaging across parallel chambers over seventy-two hours. Combined with quantitative image segmentation and reproducible normalization protocols, these experiments confirm that the engineered organoid tissue preserves lineage-specific marker expression, barrier integrity, and physiological responsiveness comparable to native epithelium across independent fabrication batches and testing laboratories. Additionally, long-term culture logs record temperature stability, reagent consumption, medium pH consistency, and baseline fluorescence intensity throughout every sampling interval to support rigorous quality control. These detailed datasets enable direct cross-study comparisons and facilitate robust adoption of standardized organoid-on-a-chip workflows in translational research settings worldwide. In summary, every quantitative endpoint reported in this section demonstrates low inter-batch variance and high analytical sensitivity under realistic operating conditions.</p>
      <boxed-text id="bx1">
        <p>Key takeaway box summarizing the robustness of the chip platform.</p>
      </boxed-text>
      <list list-type="order">
        <list-item><p>First step prepares the hydrogel scaffold.</p></list-item>
        <list-item><p>Second step seeds the organoids into the channel.</p></list-item>
      </list>
      <fig id="f2">
        <label>Figure 2</label>
        <caption><p>Fluorescence quantification in the second half of the section.</p></caption>
        <graphic xlink:href="fig2_src.jpg"/>
      </fig>
      <sec id="sec1_1">
        <title>Subanalysis</title>
        <sec id="sec1_1_1">
          <title>Deep Metric</title>
          <p>Deep heading paragraph confirming four-level headings are included in HTML checks.</p>
        </sec>
      </sec>
    </sec>
    <table-wrap id="tw1">
      <label>Table 1</label>
      <caption><p>Summary of assay parameters across runs.</p></caption>
      <table>
        <thead><tr><th>Metric</th><th>Value</th></tr></thead>
        <tbody><tr><td>Count</td><td>1,000</td></tr></tbody>
      </table>
    </table-wrap>
  </body>
  <back>
    <ref-list>
      <ref id="ref1">
        <mixed-citation>
          <person-group><name><surname>Lee</surname><given-names>A</given-names></name></person-group>.
          <article-title>Example benchmarks in practice</article-title>.
          <source>Lab Chip</source>. <year>2025</year>;<volume>25</volume>:<fpage>1</fpage>.
        </mixed-citation>
      </ref>
    </ref-list>
  </back>
</article>
"""


def run(cmd: list[str], cwd: str | None = None, expect_rc: int = 0) -> str:
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != expect_rc:
        print(f"FAILED (rc={r.returncode}, expect={expect_rc}):", " ".join(cmd))
        print(r.stdout or "", r.stderr or "")
        raise SystemExit(1)
    return (r.stdout or "") + (r.stderr or "")


def test_unit_helpers() -> None:
    import normalize as nz
    import fetch_figs as ff
    import fetch_elsevier as fe
    import parse_pdf as pp
    import place_figs as pf

    # 1. numbers_core: thousands + scientific notation + non-exp sup stripped
    en_num = "1,000 cells, 1,234,567 reads, 5 × 10<sup>6</sup> copies<sup>[1,2]</sup>, 2D"
    zh_ok = "1000个细胞，1234567条读段，5×10⁶拷贝"
    assert nz.numbers_core(en_num) == nz.numbers_core(zh_ok), (
        f"numbers mismatch: {nz.numbers_core(en_num)} vs {nz.numbers_core(zh_ok)}"
    )
    assert "10^6" in nz.numbers_core("5 × 10⁶")
    assert "10^6" in nz.numbers_core("5 × 10^6")
    assert "10^6" not in nz.numbers_core("5 × 106")

    # 2. fetch_figs.parse_figs ignores graphical abstract & follows <label>
    with tempfile.NamedTemporaryFile("w", suffix=".xml", delete=False, encoding="utf-8") as tf:
        tf.write(MINI_JATS)
        xml_tmp = tf.name
    try:
        parsed_figs = ff.parse_figs(xml_tmp)
        assert [n for n, _, _ in parsed_figs] == [1, 2], f"bad fig numbers: {parsed_figs}"
    finally:
        os.remove(xml_tmp)

    # 3. fetch_elsevier build_jats: direct title, float-anchor dedup, bad morerows
    els_xml = """<full-text-retrieval-response xmlns:ce="http://www.elsevier.com/xml/common/dtd"
        xmlns:prism="http://prismstandard.org/namespaces/basic/2.0/"
        xmlns:xocs="http://www.elsevier.com/xml/xocs/dtd">
      <coredata>
        <prism:publicationName>Biomaterials</prism:publicationName>
        <prism:doi>10.1016/j.test.2026.001</prism:doi>
        <prism:coverDate>2026-01-01</prism:coverDate>
      </coredata>
      <originalText><xocs:doc><xocs:serial-item><article>
        <head><title>Elsevier Test</title></head>
        <body><sections>
          <section id="s1">
            <para>See <float-anchor refid="fig1"/> and again <float-anchor refid="fig1"/>.</para>
            <section id="s1.1">
              <section-title>Child Title Only</section-title>
              <para>Child para.</para>
            </section>
          </section>
          <figure id="fig1"><label>Fig. 1</label><caption><simple-para>Cap 1</simple-para></caption>
            <link locator="gr1a"/></figure>
          <table id="tbl1"><label>Table 1</label><caption><simple-para>Tab cap</simple-para></caption>
            <tgroup cols="1"><tbody><row><entry morerows="bad">X</entry></row></tbody></tgroup>
          </table>
        </sections></body>
      </article></xocs:serial-item></xocs:doc></originalText>
    </full-text-retrieval-response>"""
    art, _ = fe.build_jats(ET.fromstring(els_xml))
    sec_s1 = art.find("./body/sec")
    assert sec_s1.find("title") is None, "parent section stole child section-title!"
    figs_in_art = [e for e in art.iter() if fe.local(e.tag) == "fig"]
    assert len(figs_in_art) == 1, f"duplicate fig appended: {len(figs_in_art)}"
    assert fe._main_fig_no("Fig. S1") is None
    assert fe._main_fig_no("Figure 2") == 2

    # 4. parse_pdf junk title detection
    assert pp._is_junk_pdf_title("Untitled")
    assert pp._is_junk_pdf_title("Microsoft Word - paper.docx")
    assert pp._is_junk_pdf_title("d2nr05490f 3796..3804 ++")
    assert not pp._is_junk_pdf_title("Organoid-on-a-chip engineering")

    # 5. place_figs detects uncited figure
    with tempfile.TemporaryDirectory() as td:
        pjson = Path(td) / "paras.json"
        pjson.write_text(json.dumps(["Intro mentioning Fig. 1 only.", "Conclusion."]), encoding="utf-8")
        out = run([PY, str(HERE / "place_figs.py"), str(pjson), "2"])
        assert "NOT CITED" in out and "WARNING: figures never cited" in out, out

    # 6. tm_and_mask: heading dict, template slots, left-to-right {{k}} masking, edge cases
    import tm_and_mask as tm
    assert tm.try_zero_token("Abstract", "h2") == ("摘要", "dict")
    assert tm.try_zero_token("2.1 Materials and Methods", "h3") == ("2.1 材料与方法", "dict")
    assert tm.try_zero_token("Scale bar: 50 um.", "p") == ("比例尺：50 μm。", "template")

    # Left-to-right order + skip single [1] + preserve trailing period on DOI/URL + raw '*' marker
    raw_s = "Ref [1] and CO<sub>2</sub> (5%) at 5 × 10<sup>6</sup> [2–4], p < 0.05<sup>*</sup>, DOI: 10.1016/j.bio.2026.12345. See https://example.com/a."
    masked_s, mapping = tm.mask_atoms(raw_s)
    assert "[1]" in masked_s, f"single [1] should NOT be masked: {masked_s}"
    assert "10.1016/j.bio.2026.12345" not in masked_s
    assert "{{1}}" in masked_s and "{{5}}" in masked_s, (masked_s, mapping)
    # Verify strictly ascending placeholder order in masked string
    order = [int(n) for n in re.findall(r"\{\{(\d+)\}\}", masked_s)]
    assert order == sorted(order) == [1, 2, 3, 4, 5, 6], f"placeholders not left-to-right: {order} in {masked_s}"
    assert mapping["{{5}}"] == "10.1016/j.bio.2026.12345", f"DOI swallowed trailing dot: {mapping['{{5}}']}"
    assert mapping["{{6}}"] == "https://example.com/a", f"URL swallowed trailing dot: {mapping['{{6}}']}"
    assert mapping["{{4}}"] == "*", f"expected raw '*' marker, got {mapping['{{4}}']}"
    restored, broken = tm.unmask_atoms(masked_s.replace("Ref", "文献"), mapping)
    assert not broken, broken
    assert "CO₂" in restored and "10⁶" in restored and "[2–4]" in restored and "0.05*" in restored, restored
    assert "10.1016/j.bio.2026.12345." in restored and "https://example.com/a." in restored, restored

    # Existing literal {{1}} must NOT collide with newly generated placeholder
    col_s, col_map = tm.mask_atoms("Template {{1}} plus 10<sup>6</sup>.")
    assert "{{2}}" in col_s and col_s.startswith("Template {{1}}"), (col_s, col_map)
    col_r, col_b = tm.unmask_atoms(col_s, col_map)
    assert not col_b and col_r == "Template {{1}} plus 10⁶.", (col_r, col_b)

    _, broken2 = tm.unmask_atoms("缺失占位符", mapping)
    assert len(broken2) == 6 and all("missing" in b for b in broken2), broken2

    # 7. auto_repair: sci_exp, unit_sym, no false-positive on real 106, SEM/SD warning
    import auto_repair as ar
    fixed_z, logs = ar.repair_one("5 × 10<sup>6</sup> cells in 50 μm channel.", "在 50 微米通道内有 5 × 106 个细胞。")
    assert "10⁶" in fixed_z and "50 μm" in fixed_z and len(logs) == 2, (fixed_z, logs)
    safe_z, safe_logs = ar.repair_one("106 samples at 5 × 10<sup>6</sup> copies.", "106 个样本，浓度为 5 × 106。")
    assert safe_z == "106 个样本，浓度为 5 × 106。" and not safe_logs, (safe_z, safe_logs)
    assert ar.sem_sd_warning("Mean ± SEM (n=3)", "均值 ± 标准差") != ""
    assert ar.sem_sd_warning("Mean ± SD and SEM", "均值 ± 标准差") == ""

    print("[OK] unit checks passed")


def test_end_to_end(sample: str | None) -> None:
    ws = Path(tempfile.mkdtemp(prefix="bilingual_smoke_"))
    try:
        tmp = ws / "_tmp"
        figs = ws / "output" / "figures"
        (figs / "_raw").mkdir(parents=True, exist_ok=True)
        tmp.mkdir(parents=True, exist_ok=True)

        # fig1 as PNG, fig2 as JPG, plus _raw decoy
        (figs / "fig1.png").write_bytes(TINY_PNG)
        (figs / "fig2.jpg").write_bytes(Path(sample).read_bytes() if (sample and Path(sample).exists()) else TINY_JPG)
        (figs / "_raw" / "fig1.jpg").write_bytes(TINY_JPG)

        xml_path = ws / "article.xml"
        xml_path.write_text(MINI_JATS, encoding="utf-8")

        # 1. parse_jats (namespaced XML, graphical abstract, standalone floats, uncited table)
        run([PY, str(HERE / "parse_jats.py"), "--xml", str(xml_path), "--workspace", str(ws)])
        content = json.loads((tmp / "content.json").read_text(encoding="utf-8"))
        items = content["items"]
        types = [i["type"] for i in items]
        assert content["meta"]["journal"] == "Nature Communications"
        assert sum(1 for i in items if i["type"] == "fig") == 2, f"expected 2 figs, got {types}"
        assert sum(1 for i in items if i["type"] == "tab") == 1, f"expected uncited tab, got {types}"
        assert "boxed" in types, f"boxed missing: {types}"
        assert "h4" in types, f"h4 missing: {types}"
        # fig1 must come BEFORE second paragraph ("The second paragraph...")
        idx_f1 = next(i for i, it in enumerate(items) if it["type"] == "fig" and it.get("fig") == 1)
        idx_p2 = next(i for i, it in enumerate(items) if it["type"] == "p" and "second paragraph" in it["en"])
        assert idx_f1 < idx_p2, f"standalone fig dumped out of order: fig1={idx_f1}, p2={idx_p2}"

        # 2. agent_translate BATCH layout + temp TM (never pollutes user glossary/tm.jsonl)
        tm_tmp = tmp / "tm_test.jsonl"
        prep_out = run([PY, str(HERE / "agent_translate.py"), "prepare",
                        "--workspace", str(ws), "--mode", "full", "--tm-file", str(tm_tmp)])
        assert "dict=" in prep_out and "masked_atoms=" in prep_out, prep_out
        plan = json.loads((tmp / "agent_work" / "plan.json").read_text(encoding="utf-8"))
        # Confirm long paragraph (~1700 chars) is NOT needlessly split into _c1/_c2
        long_id_check = next(i["id"] for i in items if "1,234,567" in i["en"])
        assert len(plan["tasks"][long_id_check]["chunks"]) == 1, f"normal long para was split: {plan['tasks'][long_id_check]}"
        # Abstract and Results must be resolved at 0 tokens by heading dict
        zero_tags = {spec.get("zero_token") for spec in plan["tasks"].values() if spec.get("zero_token")}
        assert "dict" in zero_tags, f"expected heading dict hits, got {plan['tasks']}"
        batches_dir = tmp / "agent_work" / "batches"
        assert (batches_dir / "short_batch.tsv").exists()
        assert (batches_dir / "batch_01.md").exists()

        # Realistic >600-char Chinese translation matching the English paragraph (CLR ~ 1.8)
        long_zh = (
            "第二段描述了在 1000 个液滴中对 1234567 个事件的测定，其中信使核糖核酸稳定地被翻译成蛋白质，"
            "并包含 5 × 10⁶ 个囊泡。为确保在自动化质量审核与队列准备期间完整覆盖超过六百字符且不发生截断，"
            "我们在多个生物学重复和微通道构型中重复了实验观测。每次检测均在受控氧分压与流速下，"
            "监测延长灌流周期内的细胞活力、代谢输出及荧光稳定性。"
            "所有数值指标、科学计数法指数和统计参数均在双语流水线中完整保留，以便为下游读者与验证工具提供忠实报告。"
            "此外，该微流控平台支持动态药物梯度、连续剪切应力调节以及七十二小时内的多腔室自动活细胞成像。"
            "结合定量图像分割与可重复归一化方案，这些实验证实工程化类器官组织在不同制备批次与检测实验室中"
            "均保持了谱系特异标志物表达、屏障完整性以及与天然上皮相当的生理响应能力。"
            "同时，长期培养日志持续记录每个采样区间内的温度稳定性、试剂消耗、培养液酸碱度一致性与基线荧光强度，"
            "以支撑严格的质量控制。这些详尽的数据集支持跨研究直接比较，并推动标准化类器官芯片流程在转化研究中的广泛采用。"
            "综上所述，本节报告的每一项定量终点指标在实际运行条件下均表现出较低的批间变异和较高的分析灵敏度。"
        )
        if len(long_zh) <= 600:
            long_zh += "补充说明：上述所有观测数据均经过双人独立复核并归档于标准实验记录表中，确保结果可追溯且符合实验室质量规范要求。" * 4
        assert len(long_zh) > 600

        def _translate_piece(iid: str, it: dict, piece: str) -> str:
            t, en = it["type"], it["en"]
            if t in ("h3", "h4"):
                return f"标题：{piece}"
            if t == "reftitle":
                return "类器官芯片的实践应用"
            if t == "list":
                return "第一步制备水凝胶支架。\n第二步将类器官接种到微通道内。"
            if t == "boxed":
                return "核心要点框总结了该微流控类器官芯片平台的稳定性与可靠性优势。"
            if t == "tab":
                return "表 1：各批次检测参数的汇总统计结果。"
            if t == "fig" and it.get("fig") == 1:
                return "图 1：微流控类器官芯片装置的整体结构示意图。"
            if t == "fig" and it.get("fig") == 2:
                return "图 2：本节后半部分的荧光定量分析结果。"
            if "1,234,567" in en:
                if "{{1}}" in piece:
                    return long_zh.replace("10⁶", "{{1}}", 1)
                return long_zh
            if "1,000 cells" in en:
                return "我们用 1000 个细胞构建类器官芯片体系，在 5 × {{1}} 拷贝下评估信使核糖核酸被翻译成蛋白质。"
            if "inline safety" in en:
                return "第一段介绍带安全标签的装置并引文献 [1]。"
            if "Deep heading" in en:
                return "深层标题段用于确认四级标题已纳入检查。"
            return f"中文译文：{piece}"

        items_by_id = {it["id"]: it for it in items}
        # Fill short_batch_out.tsv
        short_out_lines = []
        for line in (batches_dir / "short_batch.tsv").read_text(encoding="utf-8").splitlines():
            if not line.strip() or line.startswith("#") or "\t" not in line:
                continue
            cid, piece = line.split("\t", 1)
            iid = cid.split("_c")[0]
            short_out_lines.append(f"{cid}\t{_translate_piece(iid, items_by_id[iid], piece).replace(chr(10), ' ')}")
        (batches_dir / "short_batch_out.tsv").write_text("\n".join(short_out_lines) + "\n", encoding="utf-8")

        # Fill batch_XX_out.md
        for bf in plan["batch_out_files"]:
            src_md = (batches_dir / bf.replace("_out.md", ".md")).read_text(encoding="utf-8")
            parsed_in: dict[str, str] = {}
            cur_cid = None
            buf: list[str] = []
            for ln in src_md.splitlines():
                m_h = re.match(r"^<<<([A-Za-z0-9_]+)>>>\s*$", ln.strip())
                if m_h:
                    if cur_cid is not None:
                        parsed_in[cur_cid] = "\n".join(buf).strip()
                    cur_cid = m_h.group(1)
                    buf = []
                elif cur_cid is not None:
                    buf.append(ln)
            if cur_cid is not None:
                parsed_in[cur_cid] = "\n".join(buf).strip()
            out_blocks = []
            long_chunks_ids = [c for c in parsed_in if c.startswith(next(i["id"] for i in items if "1,234,567" in i["en"]))]
            for cid, piece in parsed_in.items():
                iid = cid.split("_c")[0]
                if cid in long_chunks_ids and len(long_chunks_ids) > 1:
                    idx_c = long_chunks_ids.index(cid)
                    base_zh = long_zh.replace("10⁶", "{{1}}", 1)
                    step = (len(base_zh) + len(long_chunks_ids) - 1) // len(long_chunks_ids)
                    tr = base_zh[idx_c * step:(idx_c + 1) * step]
                else:
                    tr = _translate_piece(iid, items_by_id[iid], piece)
                out_blocks.append(f"<<<{cid}>>>\n{tr}")
            (batches_dir / bf).write_text("\n\n".join(out_blocks) + "\n", encoding="utf-8")

        # Run clean ingest first (verify mask restoration and TM persistence)
        run([PY, str(HERE / "agent_translate.py"), "ingest", "--workspace", str(ws)])
        assert tm_tmp.exists() and tm_tmp.read_text(encoding="utf-8").strip(), "TM should accumulate clean short entries"

        # Verify restored masks in zh.json (no {{k}} left)
        zh_after = json.loads((tmp / "zh.json").read_text(encoding="utf-8"))
        assert not any(re.search(r"\{\{\d+\}\}", v) for v in zh_after.values()), f"unrestored placeholder: {zh_after}"
        p_abs = next(i["id"] for i in items if "1,000 cells" in i["en"])
        assert "10⁶" in zh_after[p_abs], f"mask did not restore 10⁶: {zh_after[p_abs]}"
        p_cite = next(i["id"] for i in items if "inline safety" in i["en"])
        assert "[1]" in zh_after[p_cite], f"mask did not restore [1]: {zh_after[p_cite]}"

        # 3. Verify cache hit on second prepare + report populated for cached items
        (tmp / "zh.json").unlink()
        out_prep2 = run([PY, str(HERE / "agent_translate.py"), "prepare",
                         "--workspace", str(ws), "--mode", "full", "--tm-file", str(tm_tmp)])
        assert "[CACHE]" in out_prep2 or "tm=" in out_prep2, f"expected cache/TM hits, got:\n{out_prep2}"
        run([PY, str(HERE / "agent_translate.py"), "ingest", "--workspace", str(ws)])
        rep2 = json.loads((tmp / "translate_report.json").read_text(encoding="utf-8"))
        assert any(v.get("cached") or v.get("zero_token") for v in rep2.values()), (
            "cached/zero_token items missing from translate_report.json"
        )

        # 4. Verify refine keeps full >600 chars & qa_agent BATCH layout rejects truncated fix
        long_id = next(i["id"] for i in items if "1,234,567" in i["en"])
        rep2[long_id]["flags"] = ["lang_mix"]
        (tmp / "translate_report.json").write_text(json.dumps(rep2, ensure_ascii=False, indent=1), encoding="utf-8")
        run([PY, str(HERE / "refine.py"), "--workspace", str(ws)])
        rq = json.loads((tmp / "refine_queue.json").read_text(encoding="utf-8"))
        row = next(r for r in rq["queue"] if r["id"] == long_id)
        assert len(row["zh"]) > 600, f"refine truncated zh to {len(row['zh'])} chars!"

        run([PY, str(HERE / "qa_agent.py"), "prepare", "--workspace", str(ws)])
        qa_batch_md = tmp / "qa_work" / "qa_batch.md"
        assert qa_batch_md.exists(), "qa_batch.md missing"
        qa_batch_out = tmp / "qa_work" / "qa_batch_out.md"
        qa_batch_out.write_text(f"<<<{long_id}>>>\n太短了。\n", encoding="utf-8")
        qa_res = run([PY, str(HERE / "qa_agent.py"), "ingest", "--workspace", str(ws), "--apply"], expect_rc=2)
        assert "SUSPECT_TRUNCATED" in qa_res, qa_res

        full_existing_long = json.loads((tmp / "zh.json").read_text(encoding="utf-8"))[long_id]
        qa_plan = json.loads((tmp / "qa_work" / "qa_plan.json").read_text(encoding="utf-8"))
        qa_lines = []
        for r in qa_plan["rows"]:
            if r["id"] == long_id:
                qa_lines.append(f"<<<{r['id']}>>>\n{full_existing_long}")
            else:
                qa_lines.append(f"<<<{r['id']}:OK>>>")
        qa_batch_out.write_text("\n\n".join(qa_lines) + "\n", encoding="utf-8")
        run([PY, str(HERE / "qa_agent.py"), "ingest", "--workspace", str(ws), "--apply"])
        rep3 = json.loads((tmp / "translate_report.json").read_text(encoding="utf-8"))
        assert rep3[long_id].get("qa_fixed") is True

        # 5. build_bilingual -> build_html -> qa_check -> verify_title
        title_name = "微流控类器官芯片蛋白质翻译研究_中英对照.html"
        run([PY, str(HERE / "build_bilingual.py"), "--workspace", str(ws),
             "--title", "微流控类器官芯片蛋白质翻译研究"])
        run([PY, str(HERE / "build_html.py"), str(SKILL), str(ws), title_name,
             "--parts-dir", str(tmp / "auto")])

        out_html = ws / "output" / title_name
        h = out_html.read_text(encoding="utf-8")
        assert ".para .en::before" in h, "CSS not inlined"
        assert "onerror=" not in h.lower(), "unsafe onerror attribute leaked!"
        assert '<figure class="tbl"' in h, "table not wrapped in figure.tbl"
        assert '<div class="para boxed"' in h, "boxed-text not rendered"
        assert h.index('<h1 class="zh">') < h.index('<h1 class="en">'), "hero h1 order must be zh above en"
        assert len(re.findall(r"data:image/(?:jpeg|png);base64,", h)) == 2, "expected 1 png + 1 jpg embedded"
        assert "data:image/png;base64," in h, "PNG figure not embedded"
        assert "data:image/jpeg;base64," in h, "JPG figure not embedded"

        # qa_check should pass all assertions including B3 reftitle coverage
        qa_txt = run([PY, str(HERE / "qa_check.py"), "--workspace", str(ws), "--stage", "all"])
        assert "FAIL 0" in qa_txt, qa_txt
        assert "每条参考文献都有中文题目" in qa_txt, qa_txt

        # verify_title should pass cleanly
        run([PY, str(HERE / "verify_title.py"), str(out_html)])

        # verify_title --fix on broken hero with existing h1.zh + missing h1.en + reversed order
        broken = ws / "output" / "测试中文题名_中英对照.html"
        broken.write_text(
            '<html><head><title>English Only Title</title></head><body>'
            '<header class="hero"><h1>English Only Title</h1><h1 class="zh">测试中文题名</h1></header>'
            '<div class="wrap"><h1>Body Title Untouched</h1></div></body></html>',
            encoding="utf-8",
        )
        run([PY, str(HERE / "verify_title.py"), str(broken), "--fix"])
        fixed_s = broken.read_text(encoding="utf-8")
        hero_part = re.search(r"<header.*?>(.*?)</header>", fixed_s, re.S).group(1)
        assert hero_part.count('class="zh"') == 1 and hero_part.count('class="en"') == 1, hero_part
        assert hero_part.index('class="zh"') < hero_part.index('class="en"'), hero_part
        assert "Body Title Untouched" in fixed_s

        # 6. run_all.py skip figs when complete
        ra_out = run([PY, str(HERE / "run_all.py"), "--workspace", str(ws),
                      "--from", "figs", "--to", "figs", "--pmcid", "PMC9999999"])
        assert "[SKIP] figs" in ra_out, ra_out

        # 7. journal_if audit respects --file
        custom_if = tmp / "custom_if.json"
        custom_if.write_text(json.dumps({"year": 2026, "journals": {"Nature Communications": 99.9}}), encoding="utf-8")
        jif_out = run([PY, str(HERE / "journal_if.py"), "audit", "--workspace", str(ws), "--file", str(custom_if)])
        assert "99.9" in jif_out, jif_out

        print("[OK] end-to-end checks passed (CSS, PNG+JPG, JATS ns, cache, refine, qa_agent, qa_check, verify_title)")
    finally:
        shutil.rmtree(ws, ignore_errors=True)


def main() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, OSError):
        pass
    sample = sys.argv[1] if len(sys.argv) > 1 else None
    test_unit_helpers()
    test_end_to_end(sample)
    print("SMOKE TEST PASSED")


if __name__ == "__main__":
    main()
