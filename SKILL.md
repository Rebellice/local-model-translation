---
name: 文献中英对照翻译
display_name: 文献中英对照翻译
description: 把英文文献（PDF 或 JATS XML）翻成逐段中英对照的自包含单文件 HTML，图片 base64 内嵌。翻译与语义校对由 agent 亲自完成，不依赖任何本地模型。当用户要求「全文翻译」「中英对照」「逐段翻译」「翻译这篇文献 / 论文」并要求保留或重排图表时使用。
agent_created: true
---

# 文献中英对照翻译

**翻译与语义校对全部由 agent（AI agent）亲自完成**，脚本只做机械活：解析、取图、
分块出任务、回收译文、算确定性 flags、组装与断言。

产出是**上下对照**（英文段在上、中文段在下）的自包含单文件 HTML：CSS 内联、图片 base64 内嵌，
可直接预览与转发。

## 流水线总览

```
取底本 → parse（content.json）→ 取图（figs）
  → agent_translate.py prepare     零 token（标题字典/TM）+ 原子占位符 Mask + 分卷（batches/）
  → agent 批量翻译               读 glossary_sheet.md + short_batch.tsv + batch_XX.md（可选每卷派独立无状态子代理）
  → agent_translate.py ingest      还原占位符 + 自动后修复 + 写 zh.json / TM / flags
  → refine.py                      精修清单（红黄绿）
  → qa_agent.py prepare            出单一 qa_batch.md → agent 校对 → ingest --apply
  → run_all.py --from build        组装 → 内联 → 断言 → verify_title.py
```

## 第 0 步：全文获取（先分诊）

翻译之前先定底本，走错路线后面全白干（PDF 的段数/图数对不齐，补充材料还拿不到）。

|底本情况|路线|流水线参数|
|-|-|-|
|有 PMCID、EPMC 能取 fullTextXML（**OA**）|JATS XML|`--source jats`|
|**Springer（`10.1007/`）、BMC（`10.1186/`）、CUP（`10.1017/`）**|**出版方直连 PDF**|`--source pdf`|
|**Wiley（DOI 以 `10.1002/` 开头，机构有订阅）**|**TDM API `api.wiley.com`**|`--source pdf`|
|**Elsevier（DOI 以 `10.1016/` 开头，有 API key）**|**官方 API，转 JATS**|`--source jats`|
|无 PMCID，出版方直连可用（Nature / BMC / Frontiers）|直连 PDF|`--source pdf`|
|订阅墙 + Cloudflare 且无任何接口（RSC、部分 Atypon）|**内置浏览器离线保存**|`--source pdf`|
|订阅墙 + 无任何权限|不抓，转馆际互借|—|

```bat
python scripts\fetch_jats.py --doi <DOI> --outdir <ws>
python scripts\fetch_wiley_tdm.py --doi <DOI> --outdir <ws>     :: 需 WILEY_TDM_TOKEN
python scripts\fetch_elsevier.py --doi <DOI> --outdir <ws>      :: 需 ELSEVIER_API_KEY
```

`fetch_jats` 一条命令拿齐 `article.xml` + `supp/`（补充材料与插图，解压后自动清 `_supp.zip`，可加 `--keep-zip` 保留）+ `output/figures/figN.{jpg,png}`；退出码 2/3 表示「没 PMCID」或「没进开放全文」。`fetch_wiley_tdm` 直接落 `paper.pdf`，退出码 2/3/5 分别是无权限、非 PDF、缺 token。`fetch_elsevier` 落 `article.xml`（Elsevier JA DTD 已转成 JATS）+ `_raw/elsevier.xml` + 插图，是**四家里唯一直接拿到结构化全文 XML** 的。

一句话：**OA 抓 JATS；Springer 直连（IP 授权）；Wiley 走 TDM API（绕过 Cloudflare）；Elsevier 走官方 API（拿全文 XML）；剩下既没直连也没接口的才上内置浏览器。** 判断链、参数、五条路线的完整命令与坑 → `references/fulltext-acquisition.md`。

## 主流程（agent 执行）

命令前缀统一为 `"python" "<skill>\scripts\"`

### 1. 解析 + 取图 + 出翻译任务

```
run_all.py --workspace <ws> --input article.xml --source jats ^
    --title "标题_中英对照.html" --pmcid PMC0000000 --doi 10.1002/xxxx --to translate
```

跑到 `translate` 为止：解析 → 取图 → `agent_translate.py prepare`。
统一采用低 token 的 **`batch` 分卷模式**：
- 脚本先用固定标题字典、模板槽位与句级 TM 直接解决可确定性命中的项（**0 token**）；
- 对语序无关且值得保护的不可译原子（`10<sup>6</sup>`、`2<sup>-ΔΔCt</sup>`、`CO<sub>2</sub>`、多引用/区间引用 `[1–3]`、URL/DOI/Email）做保守占位符 Masking（纯 ASCII `{{1}}` `{{2}}`…，按左到右编号，跳过单条 `[1]`）；
- 其余内容打包到 `_tmp/agent_work/batches/`：`glossary_sheet.md`（去重术语，全篇只读一次）、`short_batch.tsv`（短标题/题名）与 2–4 个 `batch_XX.md`（正文分卷）。

* PDF 路线：`--source pdf`，`--input` 给 PDF 路径。**首页是否算正文由脚本自己判断**（第 1 页
有 `INTRODUCTION` 就自动纳入），`--first-page-body` 一般不用传；解析完先看 `[SRC]` 和
`[COUNTS]` 两行，判据见下节「PDF 降级路线」
* 断了续跑：`--from <step> --to <step>`（可选值：parse/figs/translate/refine/qa/build/inline/qa-check）

### 2. agent 翻译（默认 Batch 分卷，核心省 token 步骤）

先读一次 `_tmp/agent_work/batches/glossary_sheet.md`，再处理分卷（若宿主支持无状态子代理，可每卷派一个独立子代理并行翻，把 $O(T^2)$ 上下文压成 $O(N)$）：

- **`short_batch.tsv`** → 写 `batches/short_batch_out.tsv`（每行 `id<TAB>中文`，只写 TSV 行）
- **`batch_XX.md`** → 写 `batches/batch_XX_out.md`（每块用 `<<<id>>>` 独占一行分隔，不要代码块）

翻译规则（同样精简写在分卷顶部）：
1. **占位符 `{{1}}`、`{{2}}` 原样保留**，勿删勿改勿重复（回收时脚本会自动还原为上标/引用/链接）
2. 普通数字、单位符号（um、mL、h、μL）、统计量（P、n、±SD、SEM）照录，**不译单位**
3. 专有名词（基因/蛋白/细胞系/软件/数据库名）保留英文
4. 译文必须覆盖英文全部句子，不得省略或截断
5. 参考文献条目（type=ref）不译；reftitle（文献题名）要译

写完后回收：

```
agent_translate.py ingest --workspace <ws>
```

脚本自动完成：解析分卷 → 还原占位符并检错 → 确定性自动后修复（如 `106`→`10⁶`、`微米`→`μm`）→ 写入 `zh.json` + `translate_report.json` + 句级 TM 沉淀。若有缺失或占位符损坏，会自动生成 `batches/retry_batch.md` 仅补译出错项。

### 3. 精修队列 + agent 批量校对

```
refine.py --workspace <ws>                :: 出 refine_queue.json（红黄绿判定）
qa_agent.py prepare --workspace <ws>      :: 默认出单一 _tmp/qa_work/qa_batch.md
```

agent 一次读完 `qa_batch.md`，重点查三类盲区——**量级错**、**算术错**、**统计术语错（SEM≠SD）**。
结果只写 **1 个** `_tmp/qa_work/qa_batch_out.md`：
- 无需修改：单行写 `<<<id:OK>>>`
- 需要修改：先写 `<<<id>>>` 独占一行，下一行起写**完整译文**（禁止截断或「……」省略）。

```
qa_agent.py ingest --workspace <ws> --apply   :: 汇总 qa_patch.json 并写回 zh.json（刷新 report）
```

### 4. 组装 + 断言 + 标题验收

```
run_all.py --workspace <ws> --from build --to qa-check --title "标题_中英对照.html"
```

自动完成：组装 → 内联 → 19 项断言。最后跑标题验收：

```
python scripts\verify_title.py <ws或译本目录>          :: 逐件检查，缺中文即 exit 1
python scripts\verify_title.py <ws或译本目录> --fix    :: 缺中文时自动补双 h1 + 中文 <title>
```

> ⚠️ **`--title` 只决定输出文件名，不改 HTML 里的 `<title>` 和封面 h1。** 跑完**必须**验标题。
> 中文题名从输出文件名推断（文件名须形如「中文题名（中英对照）.html」）；推断不出时用 `--zh "中文题名"`。
> 正确结构是封面两个 h1：`<h1 class="zh">中文</h1>` + `<h1 class="en">English</h1>`（样式表已有规则），
> **不要用 `<span class="zh/en">` 塞进一个 h1**——那样不会套用 `.hero h1.zh` 样式。

## 五条铁律

1. **有一条 JATS XML 就别走 PDF。** PDF 路线的文献区靠位置启发式划界会过标，跨行编号会被切成
`1`+`7.`，补充材料图拿不到。有 XML 时段数 / 图数 / 文献数可精确对齐。
非 OA 拿不到 XML 时，用内置浏览器取 PDF 走 `--source pdf`，**不要指望 PDF 能凑出 XML 的对齐精度**。
2. **不要绕过 `build_html.py` 自己拼 HTML。** 它的「占位符 declared vs filled」判定与 `_raw` 剔除
是踩出来的，绕过会产出缺图或误嵌的件。
3. **`assets/bilingual.css` 是唯一正式样式规范，不许另立版本号。** 全字符（汉字/拉丁/数字/符号）统一用思源宋体，字体已子集化为 WOFF2 base64 内嵌在文件头部，跨设备自包含。各篇差异走 `content.json.print_overrides` 追加；确需改样式就改这个文件本身。
4. **交付前跑 `verify_title.py`，不靠文件名想当然。** `--title` 只改名文件不改内容，19 项断言也
不检查标题语言。每批跑完对输出目录跑一遍，exit 0 才算可交付。
5. **PDF 路线的结构问题一律回 `parse_pdf.py` 修，不许手改 `content.json`。** 手改一次要人肉认
40 多个块，改解析器则下次自动生效。判据见下节。

## PDF 降级路线：解析层已内置的 7 条兜底

PDF 文本层会把这些东西当独立段落吐出来，过去全靠人眼抓。现在 `parse_pdf.py` 自动处理：

|症状|判定|处理|
|-|-|-|
|图内 `A`/`B`/`C`、`0 0.7 0.8`、`Strain (%)`、`Mean: 0.95 Std: 0.08`、`Number of fibers`|短且几乎全是数字/单位/单字母（`is_fig_furniture`）|直接判噪声|
|每页重复的 `518 Tissue Eng Regen Med 2016;13(5):516-526`|页面**首尾 12%** 内、跨页重复（归一化数字后比对）|判页眉；正文中同名小节（`2.6`/`3.5 Dressing pH`）不受影响|
|连续 3 个及以上不带编号的短标题|`Films Thickness (mm)` / `Tensile strength` / `(MPa)` 这类表头|`collapse_heading_runs` 判噪声|
|一整页正文消失、首段从 `patibility,` 起|第 1 页有 `INTRODUCTION` 标题|自动 `first_page_body=0`，不再无脑跳封面|
|标题/作者/单位/摘要粘成一坨，或摘要占了正文开头|作者行≥1 + 单位行≥2 + 600 字无引文块|`lift_front_matter`（引言在前）或 `trim_front_before_first_section`（正序版面），摘要提成独立小节|
|段落被图从中间切断（`at a collec-` + 图 + `tion distance`）|前段不以 `.!?:;)]` 结尾|`merge_continuations` 跨 fig/tab 接回，行尾 `-` 直接拼|
|参考文献压成一个 19000 字的巨块|编号必须连续递增（`n == 已收条数+1`），允许 `1 .` 与 `Mäkelä`|拆成逐条 `ref`|

元信息也补上了：DOI 从首页正则抽，**刊名/年份/卷期页/作者走 Crossref 补**（只填不覆盖），
所以 PDF 路线现在同样有「刊名 · 年份 · DOI · IF」来源行。`--first-page-body` 一般不用再传。

**PDF 路线交付前只看三行输出 + 一个目录**（30 秒，别整篇读）：

1. `[SRC]` 有刊名和年份吗？没有 → 补 `meta`，**不许空着交付**（主人第一眼就看这个）。
2. `[COUNTS] refs` 与原文文献数接近吗？差得多 → 切分失败，回解析器。
3. `[CLEAN] repeat_furniture` 数以十计而正文段落数极少 → 判据过激，看 `--dry-run` 的块分类。
4. 成品的目录（TOC）里有没有 `A`、纯数字、`(MPa)`、表头串？有 → 还有家具漏网。

## 成品必备要素（缺一即返工）

|要素|标准|
|-|-|
|**标题中英对照**|封面 hero **两个 h1**：`<h1 class="zh">中文</h1>` 在上 + `<h1 class="en">English</h1>` 在下；`<title>` 必须是「中文标题 · English Title」，浏览器标签与转发时都靠它识别。`--title` 不管这些，**必须跑 `verify_title.py` 验收**|
|**期刊影响因子**|**本文所载期刊**（封面元信息里的刊名）后跟 `IF xx.x` 徽标；值取 `assets/journal_if.json`（JCR 2024），**参考文献条文不标**。表里没有的刊不标也不猜，查证后用 `journal_if.py add` 写回库|
|**悬停看中文题目**|**两处都能悬停**：① 参考文献条目；② 正文引用序号 `[n]`，区间 `[1-3]` 会**逐条列出区间内每一篇**。题名由 agent 翻译（`reftitle` 项随正文一起进翻译任务），只在译错或 PDF 路线缺题名时用 `refs_meta.json` 覆盖。正文序号**不插字**（会破坏句子）|
|**不做引用跳转**|同一篇文献常被正文多处引用，「回跳」只能回到其中一处，反而误导。正文 `[n]` 与参考文献编号保持纯文本对应，不加锚点|

## agent 要做的事

翻译与校对本身就是 agent 的活（见主流程 2、3 步），此外每篇还要做：

1. **参考文献中文题目**：`parse_jats` 从 `<article-title>` 抽出题名，作为 `reftitle` 项
随正文一起进翻译任务，成品直接带悬停。只有两种情况才写 `_tmp/refs_meta.json`（序号从 1 起）：

```json
   {"1": {"title_zh": "改正后的题目"}, "3": {"title_zh": "……"}}
   ```

   ① 题名译错；② 走 PDF 路线、解析阶段没抽到题名。人工条目**覆盖**自动译文

2. **收尾必做**：`journal_if.py audit --workspace <ws>` 确认本文期刊 IF 是否在库里；
未收录就查证后 `journal_if.py add --name "全称" --if 12.3 --alias "缩写"` 写回
`assets/journal_if.json`（库跨篇共用）。查不到的刊留空，不猜
3. **维护术语库**（每篇一次）：`glossary.py extract` → 补 `zh`/`mode` →
`glossary.py merge`。抽取是纯脚本零成本；库路径与 `--domain` 都从 `config.json` 读，
翻译不传 `--glossary` 也会自动注入内置库

## 质量闸门

`qa_check.py` 跑 19 项确定性断言：模板泄漏 / 正向回溯 / 反向查漏 / 引用对账 / 参考文献条数 /
中题覆盖 / 结构不变量 / 翻译风险 / 长度比。**exit=0 才可交付。**

⚠️ **自动判据有固有盲区**：量级错（`5×10⁶`→`5×106`）、算术错（`40+30`→`30`）、概念错（SEM→标准偏差）。
这三类已写进校对任务的提示词（`qa_agent.py::hint_for_flags()`），agent 校对时必须优先查。

**校对的两条硬约束（历史实测得出，勿删）**：

1. **必须喂全文**。把 en/zh 截断到 600 字符会让校对只改前半段、后半段整段丢失（实测截断率 12–26%）。
校对任务文件里传的是完整原文与完整译文，并要求「zh_fixed 必须覆盖全部内容，禁止用……省略」。
2. **缺失数字要点名**。只说「检查数字」不会主动找出丢了哪个数字；
把 `num_missing` 换算成「原文数字 50 在译文中缺失，必须补回」直接写进任务文件，才能修好。
该逻辑在 `qa_agent.py::hint_for_flags()`。

## 依赖

* **翻译与校对**：agent 亲自完成。
* `assets/config.json` — 唯一配置源：翻译交接参数（分块大小）、术语库路径、QA 阈值。
* `glossary/default.json` — 跨篇持久术语库空模板（可按研究方向另建 `glossary/<domain>.json`，默认已被 `.gitignore` 忽略）。
* **解释器要求**：`parse_pdf.py`、`extract_pdf.py` 与 `extract_figs.py` 依赖 `pymupdf`（`extract_figs.py` 另需 `Pillow`），需使用已安装对应依赖的 Python 3.10+ 环境；其余脚本（含 `smoke_test.py`）仅需标准库 Python 3.10+。

## 目录结构

```
SKILL.md                       本文件（入口）
assets/bilingual.css           唯一正式样式规范（字体内嵌，跨设备自包含）
assets/config.json             配置源（翻译交接参数 / 术语库 / QA 阈值）
assets/journal_if.json         期刊影响因子表（JCR 2024，刊名→IF）
glossary/<domain>.json         跨篇持久术语库（tm.jsonl 为句级翻译记忆）
scripts/                       23 个脚本，见 references/pipeline.md
references/                    按需读取的详细文档
```

## 详细文档（按需读，别一次全读）

|文件|内容|
|-|-|
|`references/pipeline.md`|分步命令、agent 翻译交接细则、术语注入三档、精修决策、人工抽检盲区|
|`references/manual-workflow.md`|**手工模式**工作流 1–8 步：脚本解析不出来、或需要逐段人工审校时用|
|`references/self-check.md`|交付前自检 A0/A/A2/B/C 五组的完整规则与做法|
|`references/fulltext-acquisition.md`|**全文获取分诊**：OA → JATS XML、非 OA → 内置浏览器离线保存；判断链、命令、缓存导出、合法边界|
|`references/parsing.md`|符号失真（希腊字母退化 / 变音符号拆散）、JATS 结构差异、各出版商端点实测、长图注分页|
|`references/history.md`|已验证的实例、各出版商结构差异、逐条变更记录|



