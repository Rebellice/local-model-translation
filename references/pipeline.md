# 流水线详解：agent 翻译交接 / 分步命令 / 术语注入 / 精修

## 快速路径：agent 亲自翻译（**常规文献默认走这条**）

翻译与语义校对全部由 agent 完成，脚本只做机械活（解析、取图、分块出任务、回收、flags、组装、断言）。
不调用任何本地模型。

### 一条命令（到翻译任务就绪为止）

```
python scripts/run_all.py --workspace <ws> --input article.xml --source jats ^
    --title "标题_中英对照.html" --pmcid PMC0000000 --doi 10.1002/xxxx --to translate
```

跑到 translate 为止：解析 → 取图 → `agent_translate.py prepare` 出任务。
agent 翻完并 ingest 后，续跑组装与断言：

```
python scripts/run_all.py --workspace <ws> --from build --to qa-check --title "..."
```

PDF 路线把 `--source jats` 换成 `--source pdf`，`--input` 给 PDF 路径。

### 分步命令（要单独调某一步时）

| # | 命令 | 产出 |
|---|---|---|
| 1 | `parse_jats.py --xml article.xml --workspace <ws>` | `_tmp/content.json`、`figures_map.json` |
| 2 | `fetch_figs.py <ws>\_tmp\article.xml <PMCID> <DOI> <ws>\output\figures` | `output/figures/figN.jpg` |
| 3 | `agent_translate.py prepare --workspace <ws> --mode full` | `_tmp/agent_work/tasks/*.txt` + `plan.json` |
| 3′ | **agent 逐条翻译**：读 tasks/*.txt，写 outputs/<同名>.txt | 译文文件 |
| 3″ | `agent_translate.py ingest --workspace <ws>` | `_tmp/zh.json`、`translate_report.json` |
| 4 | `refine.py --workspace <ws>` | `_tmp/refine_queue.json` + 红黄绿判定 |
| 5 | `qa_agent.py prepare --workspace <ws>` → agent 校对 → `qa_agent.py ingest --workspace <ws> --apply` | `_tmp/qa_patch.json`，fix 写回 `zh.json` |
| 6 | `build_bilingual.py --workspace <ws>` | `_tmp/auto/part_full.html` |
| 7 | `build_html.py <skill_dir> <ws> "标题_中英对照.html" --parts-dir <ws>\_tmp\auto` | `output/*.html` |
| 8 | `qa_check.py --workspace <ws> --stage all` | 19 项断言，**exit=0 才可交付** |

命令前缀统一为 `"python" "<skill>\scripts\"`。

### agent 翻译交接细则（重要）

- **单一低 token `batch` 分卷架构**：
  - `prepare` 先走 `tm_and_mask.py`（固定标题字典 / 模板槽位 / 句级 `glossary/tm.jsonl` 零 token 直接命中），再对值得保护且语序无关的原子（`10<sup>6</sup>`、`2<sup>-ΔΔCt</sup>`、`CO<sub>2</sub>`、多引用/区间引用 `[1–3]`、URL/DOI/Email）做保守占位符 Masking（纯 ASCII `{{1}}` `{{2}}`…，按左到右顺序编号，跳过单条 `[1]`）。
  - 剩余项输出到 `_tmp/agent_work/batches/`：
    - `glossary_sheet.md`：本篇命中且去重的术语表（全篇只读 1 次）。
    - `short_batch.tsv`：短标题/文献题名/短图注 → 译为 `batches/short_batch_out.tsv`（`id<TAB>中文`）。
    - `batch_01.md`…`batch_XX.md`：正文分卷（默认每卷 ≤14,000 字符；单段 >4,500 字符才切块）→ 译为 `batches/batch_XX_out.md`（每块用 `<<<id>>>` 独占一行分隔）。
  - 若宿主支持无状态子代理，可每卷派一个独立子代理并行翻（彻底消除多轮 $O(T^2)$ 上下文累积）。
  - `ingest` 自动执行：还原占位符（`mask_broken` 会生成 `retry_batch.md`）→ `auto_repair.py` 确定性后修复（记录 `_tmp/auto_repair_log.json`）→ 写入 `zh.json` / `translate_report.json` / 句级 TM 沉淀。
- `plan.json` 记录 masks、每条 chunks 与零 token/缓存状态。
- **动过条目顺序就必须 `--force` 整篇重跑**：`zh.json` 按 item id 存，往正文前面插条目
  （如补摘要）会让所有 id 顺移，旧 id 会静默对上新内容。哈希缓存与 TM 命中时重跑一样快。
- `ingest` 会给每段算确定性 flags（空段/长度比/照抄/截断/英文残留/术语丢失/数字丢失/占位符损坏/SEM-SD 风险/合并），
  写进 `translate_report.json`，供 refine 与校对使用。

### 术语注入三档
- `--mode none`：裸翻（对照实验的 A 臂）
- `--mode full`：全量术语块（**默认**，任务文件头部列最多 40 条命中术语）
- `--mode slice`：按段只注入命中的 3–5 条（避免全量块稀释注意力）

术语库位置由 `config.json` → `glossary.dir` + `glossary.default_domain` 决定，默认
`glossary/default.json`，跨篇累积；`source=manual` 的条目永不被自动流程覆盖。

- 路径写相对值时按 **skill 根目录** 解析，不再受 cwd 影响；文件读不到会打 `[WARN] ... 本次裸翻`。
- `run_all.py` 不传 `--glossary` 时也会自动注入内置库（绝对路径），不必每次手写。
- 条目的 `count` 是「被多少篇文献支撑」，同一篇重跑不会虚增；`first_seen` / `last_seen` 记首末篇名。

### agent 校对流程

1. `refine.py` 出 `refine_queue.json`（红黄绿判定：≤15% 绿 / 15–25% 黄 / 25–45% 橙 / >45% 红）。
   绿档一般不用逐条改；黄橙档优先查交接质量（分块、术语注入），别急着逐段打补丁。
2. `qa_agent.py prepare` 出校对任务（默认只含 flags 命中项；`--all` 全量校对）。
   任务文件含**完整原文 + 完整译文 + 命中 flags + 缺陷提示**（缺失数字会点名）。
3. agent 逐条判断，结果写 `_tmp/qa_work/outputs/<id>.json`：
   `{"verdict":"ok"|"fix","zh_fixed":"完整译文","reason":"..."}`。
   - **重点查三类盲区**：量级错（上标丢失）、算术错、统计学术语错（SEM/SD/CI）
   - **fix 必须给完整译文**，禁止截断、禁止「……」省略
4. `qa_agent.py ingest --apply` 汇总 `qa_patch.json` 并写回 `zh.json`，
   再 `run_all.py --from build --to qa-check` 重跑。

### agent 还要做的事

1. **参考文献中文题目**：默认**不需要写**。`parse_jats` 已从 `<article-title>` 抽出题名，
   作为 `reftitle` 项随正文一起进翻译任务，翻完直接进成品。只在两种情况下补
   `_tmp/refs_meta.json`（序号从 1 起）：题名译错，或 PDF 路线没抽到题名。
   格式 `{"1":{"title_zh":"改正后的题目"}}`，人工条目覆盖自动译文。
   **收尾必做**：`journal_if.py audit --workspace <ws>` 确认本文期刊 IF 是否在库里；
   未收录就查证后 `journal_if.py add --name "全称" --if 12.3 --alias "缩写"` 写回
   `assets/journal_if.json`（库跨篇共用，补一次以后同刊自动带徽标）。查不到的刊留空，不猜
2. **维护术语库**（每篇一次）：
   `glossary.py extract --workspace <ws>` → 读 `_tmp/glossary_pending.json` 补 `zh` 与 `mode`
   → 存为 `_tmp/glossary_drafted.json` → `glossary.py merge --workspace <ws>`
   抽取是纯脚本零成本；`source=manual` 的条目永不被覆盖。
   `--domain` 和库路径都从 config 读，一般不用写；`--prune` 会删「支撑篇数 < `--prune-min`（默认 2）」的
   自动条目，**别顺手加**。

### 人工抽检盲区（agent 校对时的重点）

历史上本地模型译错、而自动判据查不出的三类错误，agent 校对时必须专门盯：

| 类型 | 实例 | 查法 |
|---|---|---|
| 算术关系丢失 | 「40 秒…加上冷却步骤，总共 30 秒」（应为 70 秒） | 逐段核对数字间的加减/换算关系 |
| 科学计数法上标 | 「5 × 106」（应为 5 × 10⁶） | 检查上标是否保真 |
| 统计量混淆 | 「标准误差作为均值的标准偏差」（SEM≠SD） | 核对 SEM/SD/CI 的译法 |

`qa_check.py` 的数字断言只比「数字是否出现」，查不出量级与算术错误。

### PDF 路线的已知限制（务必先读）

`parse_pdf.py` 是降级方案。实测：Springer 16 页 PDF → 正文 55 段 / 8199 词 / 6 张主图 / 104 条文献；
Chemical Select 14 页 → 59 段 / 7 图 / 2 表 / 68 条文献。

| 项 | 差异原因 |
|---|---|
| **文献区** | 靠位置启发式划界（文档后 40% 的第一个编号块）。可能过标/欠标 |
| **图数** | 只统计正刊主图。补充材料 S1–S18 不在 PDF 里（同一篇 JATS 路线能拿到 24 图，PDF 只有 6 图） |
| **章节标题** | 靠字号 + 字重判。正文 9 pt 而标题 9.5 pt 的刊会漏，只能靠 `Medi/Bold` 字体名兜 |
| **表格** | 表体常被压成一行文字（`Group Optical density RGR CTS 0.074±0.004 …`）。**表格结构仍需人工还原一次**，用 `content.json` 里该 `tab` 项的 `html` 字段写 `<table>`，正文不要动 |
| **词数** | 比 JATS 少 ~10%（页眉页脚剔除） |

**解析层内置 7 条兜底**（全部落在 `scripts/parse_pdf.py`）：

| 症状 | 判据 / 函数 |
|---|---|
| 图内字母、轴刻度、轴标题、`Mean: … Std: …`、`Number of fibers` | `is_fig_furniture()`：≤70 字且数字/单位 token 占比 ≥0.6，或命中 `FIG_FURNITURE` |
| 跨页重复的页眉页脚 | `mark_repeated_furniture()`：**只在页面上下 12% 带**，归一化数字后跨页比对（避免误删 `2.6`/`3.5 Dressing pH` 这类同名小节） |
| 表头串被当小标题 | `collapse_heading_runs()`：连续 ≥3 个 ≤45 字、不带编号的标题块 |
| 首页正文被整页跳过 | `parse()`：第 1 页出现 `INTRODUCTION` 标题即自动 `first_page_body=0` |
| 作者/单位/摘要粘进正文 | `lift_front_matter()`（引言在前、摘要在后）与 `trim_front_before_first_section()`（标题→作者→ABSTRACT 正序）互补；摘要提成独立小节 |
| 段落被图切断 | `merge_continuations()`：允许跨 `fig`/`tab` 块合并，行尾 `-` 直接拼接 |
| 文献压成巨块 | `split_refs()`：编号须连续递增（`n == 已收条数+1`），兼容 `1 .` 与 `Mäkelä` 这类 Unicode 大写 |

元信息：`DOI_RE` 抽首页 DOI，`crossref_meta()` 补刊名/年份/卷期页/作者（只填空字段）。拿不到刊名
会打 `[WARN]`，此时才需要手工补 `meta`——**不要空着交来源行**。

**排错口径：结构问题一律改 `parse_pdf.py`，不许手改 `content.json`。** 手改一次 = 人肉认 40+ 块，
而且下次同刊的稿子还要再改一遍。诊断命令：

```
python scripts/parse_pdf.py --pdf paper.pdf --workspace <临时目录>     :: 看 [SRC]/[COUNTS]/[CLEAN] 三行
python -c "import json;d=json.load(open(r'<ws>\_tmp\content.json',encoding='utf-8'));[print(i['type'],i['en'][:60]) for i in d['items']]"
```

**结论：能拿到 JATS XML 就一定走 `parse_jats.py`**（段数/图数/文献数可精确对齐）。
PDF 路线跑完先看 `[SRC]`、`[COUNTS] refs`、成品目录三处，再进入翻译。

---

## 参考文件

- `assets/config.json`：唯一配置源（翻译交接参数 / 术语库 / QA 阈值）。不含任何模型配置。
- `assets/journal_if.json`：期刊名 → 影响因子（JCR 2024），同一刊可写全称与缩写两个键。换年份只改这里。
- `scripts/journal_if.py`：维护上一行那张表。`audit --workspace <ws>` 查本文期刊是否已收录，
  `add --name "全称" --if 12.3 --alias "缩写"` 写回库，`list` 查看。<br>
  库是**跨篇共享**的：每篇收尾确认一次，后面同刊自动带 IF 徽标。
- 翻译规则与术语块：**内联在** `scripts/agent_translate.py` 的 `_write_batch_files()` 里（`glossary_sheet.md` + 极简分卷头），没有独立的 prompts 目录；改措辞直接改那个函数。
- `glossary/<domain>.json`：跨篇持久术语库。`source=manual` 条目不会被自动流程覆盖。
- `scripts/normalize.py`：**纯标准库**清洗层。连字、断行连字符、希腊形近字探测、悬空变音符号
  （`Eichmu¨ ller`）、控制字符（`\x01`+g→ğ）、切句、切块、CLR/THR/ELR 计算。§9 的规则全在这里。
- `scripts/fetch_jats.py`：**取底本（路线 A）**。DOI / PMID / PMCID → `article.xml` + `supp/` + `output/figures/figN.jpg`
  （图按 `<fig><label>` 配对落位，复用 `fetch_figs` 的缩放策略）。PMCID 解析四级兜底：
  NCBI `idconv` → EPMC `search` → PubMed `esummary` → Unpaywall。退出码 `2` = 该刊不被 PMC 收录，
  `3` = 有 PMCID 但未进开放全文，两种都转非 OA 路线（见 `fulltext-acquisition.md`）。
- `scripts/fetch_wiley_tdm.py`：**取底本（路线 A″，Wiley 订阅文）**。走官方 TDM 接口
  `api.wiley.com/onlinelibrary/tdm/v1/articles/{DOI}`，**不经 Cloudflare**，纯 HTTP 直落 `{outdir}/{DOI}.pdf`。
  支持 `--doi` / `--dois`（多篇，间隔默认 1.5 s）、`--json`；token 用 `--token` 或环境变量
  `WILEY_TDM_TOKEN`。退出码 `2` 无权限或 DOI 不存在、`3` 响应非 PDF、`4` 网络、`5` 缺 token。
- `scripts/fetch_elsevier.py`：**取底本（路线 E，Elsevier 订阅文）**。`api.elsevier.com/content/article/pii/{PII}`
  + `X-ELS-APIKey`，纯 HTTP、不过 Cloudflare。DOI→PII 走 `doi.org` 302 抠，无需 key。
  把 Elsevier 自有 **JA DTD** 转成 JATS 兼容（`section`→`sec`、`para`→`p`、`figure`→`fig`、
  `bib-reference`→`ref`），图按 `<float-anchor refid>` 插回原段落之后，再从 `ars.els-cdn.com` 下 `_lrg` 原图。
  产出 `article.xml`（`--source jats` 直接用）、`_raw/elsevier.xml`、`output/figures/figN.jpg`。
  key 三级 fallback：`--key` > `ELSEVIER_API_KEY` > `~/.secrets/elsevier.key`。
  退出码 `2` DOI/PII 无效、`3` 无权限或未返回全文、`4` 网络、`5` 缺 key。
- `scripts/parse_jats.py`：JATS XML → `content.json`。同时吃 Elsevier 与 Wiley 两系（§10.1 五处差异全实现）。
  参考文献除整条字符串外，还会单独抽出题名（`type=reftitle`，带 `ref` 序号）交给翻译环节。
- `scripts/parse_pdf.py`：PDF → `content.json`（降级路线，限制见上文）。依赖 pymupdf，
  需使用已安装 `pymupdf` 的 Python 3.10+ 环境运行。
- `scripts/agent_translate.py`：agent 翻译交接。`prepare` 分块出任务 + 术语注入 + 缓存；
  `ingest` 回收译文 + 实体还原 + 算 flags；`status` 看进度。
- `scripts/glossary.py`：术语库 `extract / pending / merge / stats / rollback`。抽取纯脚本零成本，定译交 agent。
- `scripts/refine.py`：精修队列 + 红黄绿判定（≤15% 绿 / 15–25% 黄 / 25–45% 橙 / >45% 红）。只出清单，不重译。
- `scripts/qa_agent.py`：agent 校对交接。`prepare` 出校对任务（默认 refine 队列，`--all` 全量）；
  `ingest` 回收 agent 的校对结果出 `qa_patch.json`，`--apply` 才写回 `zh.json`。
  任务含量级/算术/统计术语三类盲区检查与缺失数字点名。
- `scripts/build_bilingual.py`：content + zh + figures (+ refs_meta) → 单个 `part_full.html`。DOM 严格照 CSS。
  开头 hero 的刊名后带 IF 徽标；参考文献条目与正文 `[n]` 都能悬停看中文题目（区间 `[1-3]` 逐条列出）；
  正文序号不插字；全程**不做跳转锚点**。
- `scripts/qa_check.py`：19 项确定性断言，exit=0 才可交付。含「正向回溯 / 反向查漏 / 引用对账」。
- `scripts/run_all.py`：一条命令串起 parse/figs/translate/refine/qa/build/inline/qa-check，
  `--from/--to` 断点续跑。

### 原有脚本

- `assets/bilingual.css`：**唯一正式样式规范**。米白纸感 + 墨黑 + 暖红点缀，**上下对照**（英文段在上、中文段在下）；章节/段落编号水印，图区满栏无背景、图注双线收口。字体全字符统一用思源宋体（汉字/拉丁/数字/α/℃/±/×/→），已子集化为 WOFF2 base64 内嵌在文件头部，跨设备自包含、不依赖本机字体。构建脚本自动内联它；`@page` / `@media print` 仅用于浏览器打印预览，不产出 PDF 文件。**不要另立带版本号的样式副本**，改样式就改这个文件。
- `scripts/extract_pdf.py`、`scripts/extract_figs.py`、`scripts/build_html.py`：流水线脚本，参数见上文。
- `scripts/fetch_figs.py`：XML 路线取图，按「Springer 高清 → EPMC 整包 ZIP → PMC 页面 blob」三档降级，输出 `figN.jpg` 与 `fig_manifest.json`（记录每张图实际用的通道）。
- `scripts/place_figs.py`：算出每张图该插在哪一段（首次引用 + 图序单调夹紧），并把「图前那一段」打印出来供核对。
- `scripts/smoke_test.py`：改动样式或脚本后跑一遍，验证「CSS 真的内联了 / 图正好嵌了 n 张 / `_raw` 诱饵没被误嵌 / 占位符检查不误报」。用法 `python smoke_test.py [可选样图.jpg]`，自建临时工作区并在结束时清理。