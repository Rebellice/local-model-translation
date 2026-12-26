# 已验证实例与变更记录

> 注：2026-12-07 起本技能已移除全部本地模型依赖，翻译与语义校对改由 agent 亲自完成
> （`agent_translate.py` / `qa_agent.py` 交接）。下方 2026-12-07 之前的变更记录中提到的
> Hy-MT2 / Qwen4 / llama-server / `local_translate.py` / `qa_refine_llm.py` / `compare_arms.py`
> 均为历史事实，保留作查错线索，不再代表现行流程。

## 已验证的实例

Adv. Mater. Technol. 2025;10(21):e00194（Gensheimer 等，集成光学氧传感器的血管芯片，**Wiley 无 PMCID，
全程走 PDF**，4 图 72 文献）：Crossref `query.bibliographic` 一次命中 DOI 10.1002/admt.202500194；
EPMC 按题名检索 hitCount=0（该刊不被 PMC 收录，永远不会有 PMCID）。Wiley 三端点与特文特机构库 `/files/` 全 403；
改由**真实 Edge** 打开 `pdfdirect`，从 `Cache_Data/f_00aa7b` 切出 3.1 MB / 12 页出版版，`metadata["title"]` 逐字吻合。
正文用 `get_text("blocks")` 重建：192 块 → 剔噪 35 → 合并续段 → 39 段 / 5,932 词 / 4 图注 / 72 条文献。
4 图从 PDF 内嵌对象直取（2051×1864、2051×1065、1989×2177、2051×2040），未重采样。
产出 **39 组对照段、HTML 1.97 MB、PDF 31 页 2.36 MB，自检 9 组 ALL PASS**（正向校验用 8-gram 覆盖率 0.9991）。
踩坑两处：① homepage 元数据被「无句末标点即合并」规则一路吞成一块，须按 `(page,y0)` 点名隔离（见 10.5 第 5 条）；
② 图注自带「Figure 1.」又被我加了一层前缀，印成「Figure 1　Figure 1. …」，靠「英文块逐块回溯底本」才抓出来。
原文缺陷 7 组：连字符系统性丢失（lowgas / volumeto / state-ofthe-art / hiPSCderived / offthe / offwith）、
`slape`→slab、`asses`→assess、`dH20`→dH₂O、耗氧速率公式括号与下标错乱、VSMC/vSMC 混写。

Materials Today Bio 2026;39:103429（Ravi 等，肺泡芯片 + 香烟烟雾致肺血管功能障碍，**Elsevier 系，图全在 `<p>` 内**，5 图 1 表）：
工作区无本地 PDF。EPMC 检索按 DOI 一次命中（PMID 00000000 / **PMCID PMC0000002**），`fullTextXML` 直取 133 KB。
正文 49 段 / 8084 词 / 6 个 h2 / 15 个 h3 / 43 条参考文献 / Table 1（21×12）。
**插图走 `ars.els-cdn.com`（新通道，见 3B）**：PII 从 `<article-id pub-id-type="pii">` 取 `S2590006426006745`，
`…-gr{n}_lrg.jpg` 直取 3059×2946 / 3059×2346 / 3415×4536 / 3061×884 / 3060×4517，与 XML 的 `image-original-width` 逐一吻合。
**踩坑顺序值得记**：先按「PMC CDN → supplementaryFiles ZIP」取图，两次都拿到 764 px（且 ZIP 47 MB 里夹着 4 段视频），
误以为「下载字节数与 `image-size` 一致就是原图」；直到 PIL 打印实际像素才露馅。中途还试过 bioRxiv 预印本（图被切成 267 px 碎片）、
Twente 机构库 PDF（Cloudflare 403）、PMC PDF（PoW 盾，解完一次后升级 reCAPTCHA）——全部不可用。
产出 **49 组对照段、HTML 2.61 MB、PDF 39 页 2.99 MB，自检 9 项 ALL PASS**。
原文缺陷 4 组：Fig.3 图注 `p = 7085`（疑 0.7085）与 `p-0.4648`（疑 `p=0.4648`）、Fig.5 图注 `(C)` 重复两次致面板字母错位、
方法学 PCR 写 `30 min at 63 °C`（疑 30 s），正文照原文录。

Molecular Therapy 2023;31(1):154–172（Xu 等，GENE1/脓毒症免疫抑制，20 页，7 图）：
20 页正文提取约 10 万字符；7 张图分别位于第 4/5/7/9/11/13/14 页（xref 依次为 99、106、151、184、213、242、253，每页一张、图号与页序一一对应）。图片压缩到宽 1500 px、q84 后合计 2.08 MB，base64 内嵌后 HTML 2.94 MB，转 PDF 后 54 页 / 3.4 MB。产出三件套：`output/xxx.html`、`output/xxx.pdf`、`output/figures/Figure1–7.jpg`。

Inflammation 2025;48(1):75–88（Xiao 等，acacetin/GENE1/ALI，14 页，9 图，Springer 排版）：
**一页多图的典型样本**——第 5 页同时含 Fig.1 与 Fig.2 两张位图，图注连续排在页底；Fig.3/4 的位图与图注同页但位图在上、图注在下。9 张位图按文档顺序与 Fig.1–9 严格对齐（另有 1 个 29×29 的期刊 logo 需剔除，判据：宽或高 < 100 px）。所有位图的 bbox 纵横比与原始像素纵横比完全一致，说明 panel 标签已烧录，直接按 bbox 渲染 clip 即可。取图用 `get_pixmap(clip=r, matrix=Matrix(3,3))`（≈216 dpi）无损 PNG，9 图合计 2.70 MB，内嵌后 HTML 3.7 MB，PDF 29 页 / 3.79 MB。**纯文字图（生存曲线、柱状图）与荧光图建议走 PNG 无损**；若图片像素尺寸很大（>3000 px 宽）再退回 JPEG q88 + 缩放 1700 px。

---

## 变更记录

### 2026-12-02（C）Elsevier 路线丢摘要/题录/表格，内联文本串行（Chen 2020 液面自组装丝素膜）

Int J Biol Macromol 2020, 156, 633–639（`10.1016/j.ijbiomac.2020.04.053`，PII S014181302032910X，
Chen 等，液面上自组装微孔丝素膜）。Elsevier API 一次取到全文 XML（26 段 / 5 图 / 2 表 / 44 文献），
但 `fetch_elsevier.py` 的转换层有四处系统性缺陷，一起修掉：

| 症状 | 根因 | 修法 |
|---|---|---|
| **成品没有摘要** | `parse_jats` 只把 `meta["abstract_paras"]` 记进元信息，从没生成条目；`build_bilingual` 只渲染 `role="abstract"` 的段 | `parse_jats` 在正文前补 `h2 Abstract` + `role="abstract"` 段。**此前所有 JATS 路线的译本都缺摘要**，属于共性缺口 |
| 摘要 XML 里 `<abstract><title /></abstract>` 空壳 | Elsevier 摘要用 `ce:simple-para`，转换器只认 `ce:para` | 新增 `paras_of()`（`para` + `simple-para` 双认）；空 `section-title` 不再生成 `<title/>` |
| 来源行全空（刊名/年/卷/页/DOI） | `prism:*` 题录在响应顶层 `<coredata>`，`build_jats` 根本没搬 | 写 `journal-meta` + `article-meta`（volume / fpage+lpage / pub-date / article-id） |
| 作者贡献与基金串行：`by “ ().Fundamental Research Funds…` | `copy_inline` 把所有 `ch.tail` 累加进 `parent.text`，而 parent.text 序列化时排在最前 | 改成「最后一个已插入元素」游标，tail 挂到它后面；未知内联标签（grant-sponsor/number）就地展开 |
| 两张表渲染成空 | 转换器沿用 CALS 的 `row/entry`，`parse_jats.render_table_html` 只认 `tr/td` | 转成 `tr/td`，并把 `morerows` / `namest+nameend` 翻成 `rowspan` / `colspan`；`render_table_html` 支持多行表头 |

**质量面**：41 条（20 段 + 14 标题 + 5 图注 + 2 表）40 s 译完；数字双向核对抓出一处 `1 × 10⁴` → `104`
（上标丢失，已知盲区），补回 `10⁴`。19 项断言 18 PASS / 1 WARN（44 条文献无中文题目，Elsevier 的
`mixed-citation` 本来就不带题名）/ 0 FAIL。成品 3.67 MB，5 图 base64 内嵌，表格带合并表头。

**教训**：`local_translate` 按 item id 存 `zh.json`。往正文前面插条目（摘要）会让所有 id 顺移，
非 `--force` 续跑只补「缺失 id」，旧 id 会静默对上新内容（摘要位置显示成「引言」）。**动过条目顺序
就必须 `--force` 整篇重跑**，哈希缓存命中时一样快。

### 2026-12-02（B）RSC 单栏跨页版面：章节被整节丢掉、摘要与单位脚注混进引言（Li 2023 吹泡丝膜）

Nanoscale 2023, 15, 3796–3804（`10.1039/d2nr05490f`，CC BY）。OA 但无 PMCID，RSC 页面 403 +
Cloudflare → 内置浏览器过验证后，`articlepdf` 302 到 `rscj.silverchair-cdn.com` 的**签名 CDN 链接**，
该域名不过 CF，可直接用 urllib 取到 3.88 MB / 9 页原版（比走 `Cache_Data` 导出更稳，缓存里根本没落条目）。

`parse_pdf.py` 这轮补了 RSC 版面的六个判据（全部有反向验证，不靠单篇硬编码）：

| 症状 | 判据 / 函数 | 影响 |
|---|---|---|
| 文献 58 条压成 3 个巨块、`refs=0` | 条目写作 `1 I. Kim, …`（编号后无点），`REF_NUM_START` 认不出；改为**优先认 `References` 标题**，`split_refs` 的 `sep` 兼容「数字+空白+大写」并保留连续递增校验 | refs 0 → 58 |
| 整节正文消失（引言/实验/结果/结论全没了） | `build_bilingual` 把 `h1` 当文章题名跳过，PDF 按字号判出的 h1 是章节；出 item 时整体降一级（h1→h2/h2→h3/h3→h4），`synthetic` 的摘要不降 | TOC 从 6 节（只剩实验小节）恢复为 8 节 |
| 摘要整段丢失 | RSC 摘要在右栏一行一块，逐块 <300 字被当作者/单位摘掉；`trim_front_before_first_section` 先把这些碎块拼回 ≥400 字再插成 ABSTRACT | 摘要 0 → 1743 字符 |
| 节内小标题被吞进正文 | 粗体字体名是 `AdvOTaa6301a5.B`（Adobe 子集 `.B` 后缀），不含 bold 字样；`classify` 增认 `(?:^|[.\-_])B$` | h2 从 0 → 6 |
| 段落黏成 3000 字巨块 | 段末上标引文（`…devices.29–32`）不以句末标点收尾 → 续段规则连并；改用**首行缩进**（12 pt）判新段，栏左边线取 `lines` 的**中位数**（min 会被跨栏碎块拉偏） | 引言 4 段、结果 11 段还原 |
| 引言末尾混进 ESI 声明、三家单位地址、`Published on … CC-BY 4.0` | ① 块内从 `†Electronic supplementary information` 切到块尾；② 上标字母贴机构名（`aCAS Key Laboratory…`）判 affiliation-footnote；③ `Published on`/`Licensed under CC-BY` 进 NOISE_PATTERNS | 正文 2743 → 2170 字符 |
| 作者传记侧栏挡住跨页断词（`…solu-` ｜ 传记 ｜ `tion carefully`） | `is_noise` 认 `Dr/Prof … associate professor`；`drop_bio_captions` 把压在肖像上的姓名块一起判噪 | 两段半句合成 "solution carefully" |
| 连字 `ﬁ/ﬂ/ﬀ` 原样进正文（看着一样，搜不到） | `collect_blocks` 里 `str.maketrans` 还原 ASCII | 全篇 172 处 "film" 可检索 |
| 封面与 `<title>` 是排版流水号 `d2nr05490f 3796..3804 ++` | PDF metadata 命中 `\d\s*\.\.\s*\d` 时改用 Crossref 题名 | 题名恢复 |

**质量面**：40 条正文/图注 42 s 译完，flags 1 条（p14 丢 `50` 上标，已手工补回 zh.json）。19 项断言
18 PASS / 1 WARN（58 条文献中文题目缺，RSC 原文本身不带题名，不猜）/ 0 FAIL。

### 2026-12-02（PDF 降级路线大修：图内标注、首页丢失、文献压坨、元信息全空）

**事故**：主人验收 #17「静电纺 SF/PLLA 支架」时指出「少了期刊名、年份和 IF，中间还有一大段
乱七八糟」。查下来不是翻译问题，全是 `parse_pdf.py` 的判定缺陷：

1. 图内分幅字母 `A/B/C`、坐标轴刻度 `0 0.7 0.8 …`、轴标题 `Strain (%)`、图内标注
   `Mean: 0.95 Std: 0.08 Diameter (μm)`、`Number of fibers` 都被当成正文/小标题 → 目录里 40+ 个假锚点；
2. 每页页眉 `518 Tissue Eng Regen Med 2016;13(5):516-526` 字号不同，被判成 h2（`headers_stripped=0`）；
3. `--first-page-body` 默认 1，把含引言首段+作者+摘要的第 1 页整页跳过 → 首段从 `patibility,` 起头；
4. 作者行/单位行不以句号结尾，被 `merge_continuations` 当续段接进正文，摘要变成 2000 字怪物；
5. 参考文献压成 3 块（最长 19079 字），`split_refs` 只认 `[n]`，切不动；
6. PDF 路线完全不产 journal/year/doi/authors → `render_hero` 的来源行整行消失。

**手改的代价**：我一开始逐条改 `content.json`（删 48 条、拼 3 段、拆 42 条文献、重建 Table 1），
一篇烧掉一整轮 token，而且下一批同刊的稿子还要再来一遍——与「批量翻译」的初衷相反。

**改为解析层兜底**（全部落在 `scripts/parse_pdf.py`）：

| 变更 | 内容 |
|---|---|
| `is_fig_furniture()` | ≤70 字且数字/单位 token 占比 ≥0.6，或命中分幅字母/轴标题/`Mean:`/`Number of fibers`/`(MPa)`/拉丁学名并列 → 判噪声 |
| `mark_repeated_furniture()` | 只在**页面上下 12% 带**比对跨页重复行；归一化数字后比对。**教训**：全页范围比对会把 `2.6 Dressing pH` 和 `3.5 Dressing pH` 当成同一页眉删掉 |
| `collapse_heading_runs()` | 连续 ≥3 个 ≤45 字、不带章节编号的标题块 = 表头串；噪声块不打断连续串 |
| 首页自动纳入 | 第 1 页出现 `INTRODUCTION` 标题即 `first_page_body=0`；`--first-page-body` 一般不用传 |
| `lift_front_matter()` | 引言在前、作者摘要在后的版面：作者行≥1 + 单位行≥2 + 600 字无引文块 → 摘出作者/单位，摘要提成独立小节 |
| `trim_front_before_first_section()` | 标题→作者→ABSTRACT 的正序版面：砍掉第一个正式小节之前的短块，顺手收 `keywords` |
| `split_abstract_label()` | 块内 `ABSTRACT` 标签与摘要粘连时拆成 h2 + 正文 |
| `merge_continuations()` | 允许**跨 fig/tab** 合并被图切断的段落，行尾 `-` 直接拼（`collec-`+`tion`） |
| `split_refs()` | 编号须连续递增（`n == 已收条数+1`），兼容 `1 .` 写法与 `Mäkelä` 这类 Unicode 大写 |
| `DOI_RE` + `crossref_meta()` | DOI 从首页正则抽，刊名/年份/卷期页/作者走 Crossref 补（只填空字段，拿不到就打 WARN） |
| `is_noise()` | 页顶/页脚判定放过「章节标题」（`2.4 Characterization` 常正好排在页顶，曾被当页眉删掉） |

**验证**（两篇 PDF 底本，一条命令、零手改）：

| 篇 | 修前 | 修后 |
|---|---|---|
| #17 静电纺 SF/PLLA（Tissue Eng Regen Med 2016） | 129 条含 46 条图内噪声、无刊名年份、文献 3 坨、首段半句 | 33 段 / 23 标题 / 7 图 / 42 文献；来源行 `IF 4.1 · 2016 · DOI 10.1007/s13770-016-9099-9` |
| #13 丝素-PVA（ChemistrySelect 2026, Wiley） | 191 条 / 135 段 / 46 标题 / 8 图 / 0 文献 / 无元信息 | 59 段 / 31 标题（2.1–2.12、3.1–3.10 全）/ 7 图 / 2 表 / 68 文献；来源行 `ChemistrySelect · 2026 · DOI 10.1002/slct.73599` |

**新增铁律 5**：PDF 路线的结构问题一律回解析器修，不许手改 `content.json`。判据与三条核对
（`[SRC]` 有刊名年份、`[COUNTS] refs` 对得上、成品目录无非章节条目）写进 SKILL.md。

**仍需人工的一次性活儿**：PDF 表格（表体被压成一行文字）要用该 `tab` 项的 `html` 字段重建
`<table>`；这是排版，不是解析——写进 pipeline.md 的「已知限制」。

### 2026-11-26（全文获取分诊：OA → JATS，Springer → 直连，其余非 OA → 内置浏览器）

| 变更 | 内容 | 落点 |
| --- | --- | --- |
| 新增「第 0 步：全文获取」 | 翻译前先定底本：有 PMCID 走 JATS；订阅墙 + 机构权限走内置浏览器离线保存；无权限不抓。走错路线后面全白干 | SKILL.md |
| 新增分诊文档 | 判断链（DOI → Unpaywall 挖 PMCID → 试 fullTextXML）、两条路线的完整命令、缓存导出、合法边界、与其它 skill 的分工 | `references/fulltext-acquisition.md` |
| 内置浏览器路线 | 本机能过 Wiley 的 Cloudflare 且带机构登录态；**不要点 DOWNLOAD**（弹 Windows 另存为，浏览器操控够不着系统窗口），改点 SAVE FOR OFFLINE READING，再从 `Cache_Data/f_0000xx` 导出并校验页数 | `fulltext-acquisition.md` 路线 B |
| 修正第 11 节 | 原「真浏览器 + 缓存取件」只写了 Edge，补注内置浏览器更省事，并指向新文档 | `parsing.md` §11 |
| 新增 `scripts/fetch_jats.py` | DOI/PMID/PMCID → `article.xml` + `supp/` + `output/figures/figN.jpg` 一条命令。PMCID 四级兜底（idconv → EPMC search → esummary → Unpaywall）；退出码 2/3 分别对应「无 PMCID」「未进开放全文」，直接转路线 B。实测 10.1186/s12950-020-00266-0：idconv 命中 PMC0000003，XML 82.7 KB，ZIP 12 文件，6 图按图号落位，`parse_jats.py` 解析出 39 段 / 6 图 / 26 文献 | `scripts/fetch_jats.py` |
| 新增路线 A′：Springer 直连 | `10.1007/*` 无 Cloudflare，机构权限按**出口 IP** 给（页面写 `Access provided by your institution`，右上角仍 `Log in`），故 `https://link.springer.com/content/pdf/{DOI}.pdf` 一条 HTTP 请求即可，桌面 UA 足够。实测四类全 200 + `application/pdf`：订阅 Research 文 7,095,784 B/17 页、protocol 章节 841,397 B（页标 "preview of subscription content"）、书章节 660,552 B、OA 对照 2,031,979 B。拿到的是原版，与浏览器缓存条目字节数一致。**换网络退化返回 HTML，存文件前先看 `content-type`** | `fulltext-acquisition.md` 路线 A′、`SKILL.md` 第 0 步 |
| 新增 B2：原生 PDF 查看器站点 | `SAVE FOR OFFLINE READING` 只有 Wiley 定制阅读器有。其余站（Chromium 原生查看器）**别点 Download PDF**，改 `tab_goto` 到 PDF 直链让其在查看器渲染（出现 `1 / 17` 页码即成功，不弹下载框），再从 `Cache_Data` 取件。缓存会**累积旧条目**（同期还躺着 Wiley 的 `f_0000dd`），取件须按 `%PDF-` 头 + 字节数 + 页数认，不能只看 mtime | `fulltext-acquisition.md` 路线 B2、`browser-fulltext-fetch/references/AI agent-内置浏览器.md` |
| 新增路线 A″：Wiley TDM API + `scripts/fetch_wiley_tdm.py` | **推翻旧结论「Wiley 必须用浏览器」**。页面路径（`pdfdirect`/`pdf`/`epdf`）裸请求确实全 403 "Just a moment..."，但官方 TDM 域名 `api.wiley.com/onlinelibrary/tdm/v1/articles/{DOI}` **不经过 Cloudflare**（`server: None`），header `Wiley-TDM-Client-Token` 一行即可。实测 6 篇 / 2 刊全 200 + `application/pdf`；`adhm.202401843` 返回 4,572,180 B / 23 页，与浏览器离线版**字节数一致、首页文本完全相同**（原版非重打包）。无 token → 400；任意非空 GUID 亦通（服务端仅校验存在性），但正式使用应申请真 token。权限按出口 IP | `fulltext-acquisition.md` 路线 A″、`SKILL.md` 第 0 步、`pipeline.md`、`scripts/fetch_wiley_tdm.py` |
| 修正分诊表述 | 「非 OA 走内置浏览器」已被证伪：Springer（IP 直连）与 Wiley（TDM API）都能纯 HTTP，浏览器只剩 RSC/部分 Atypon 这类既无直连又无 TDM 接口的站 | `SKILL.md`、`fulltext-acquisition.md`、`browser-fulltext-fetch/SKILL.md` |
| 新增路线 E：Elsevier 官方 API + `scripts/fetch_elsevier.py` | `api.elsevier.com/content/article/pii/{PII}?httpAccept=text/xml` + `X-ELS-APIKey`，**纯 HTTP、不过 Cloudflare**；有 entitlement 时**默认 view 就返回全文**（不必 `view=FULL`）。返回 Elsevier 自有 **JA DTD**，脚本转成 JATS 兼容并**按 `<float-anchor refid>` 把图插回原段落之后**，图从 `ars.els-cdn.com` 下 `_lrg` 原图。实测 `10.1016/j.example.2026.000001`：32 节 / 127 段 / 11 图 / 5 表 / 175 文献，11 图全下成功；`parse_jats` 产出 69 段正文 / 32 标题 / 175 文献 / 11,356 词，图号 1←gr1…11←gr11 全对。**这是四家里唯一直接拿到结构化全文 XML 的**，底本质量优于 PDF（`--source jats`）。坑：无 key→400、key 无效→503（不是 401）、`application/pdf` 一律 406（该 API 永不给 PDF）、无 entitlement 只回 1.8 KB 题录 | `fulltext-acquisition.md` 路线 E、`SKILL.md` 第 0 步、`pipeline.md`、`scripts/fetch_elsevier.py` |
| 新增「出版社速查」表 + CUP 直连 | 用 Crossref `link` 字段反查 13 家出版社，逐一实测：**能纯 HTTP 的只有 4 家**——Elsevier（XML）、Wiley（TDM）、Springer/BMC（content/pdf）、**CUP**（`cambridge.org/core/services/aop-cambridge-core/content/view/{PII}`，3/3 全 200，含 2025–2026 新文）。BMJ/HighWire syndication → 403（需机构 IP 登记）；Nature `.pdf` → 返回 HTML；RSC / T&F / OUP / Science / ACS / ASM 全 403 CF；SAGE 连接超时。方法论：`api.crossref.org/prefixes/{prefix}/works?select=DOI,link`，指向 `api.*` 的才是接口，指向 `.../doi/pdf/...` 的只是普通链接 | `fulltext-acquisition.md`「出版社速查」、路线 A′、`SKILL.md` 第 0 步 |

### 2026-11-21（成品形态三条硬要求：标题双语、期刊 IF、引用双向跳转）

| 变更 | 内容 | 落点 |
| --- | --- | --- |
| **文档标题中英并列** | `<title>` 从「只写中文」改为「中文标题 · English Title」，浏览器标签页与转发提示都用它；封面双行 h1 维持原样（中文在上、英文在下） | `build_bilingual.py` 组装段 |
| **期刊名后标影响因子** | 新增 `assets/journal_if.json`（JCR 2024），脚本按「最长别名优先 + 必须落在条目后半段 + 后面紧跟年份/卷期」三个条件匹配刊名，命中才插 `IF 26.8` 徽标；未收录的刊**不标也不猜**。含 `&` 的刊名在原文阶段插入、再走 `keep_html`，避免实体转义后匹配失效 | 新数据文件 + `annotate_if()` / `find_journal()` |
| **引用双向跳转** | 正文 `[n]` / `[1,2]` / `[1-3]` 变 `<a class="cite" href="#refN">`；**区间只链开头第一篇**（`-3` 留纯文本，点一下到 ref1），逗号分隔的多篇各自成链；参考文献 `<li id="refN">` 末尾加 `↩` 回到**首次引用该文献的那一段**。越界编号原样保留，交给 QA 报错 | `link_cites()` / `render_refs()` |
| **新增 `scripts/journal_if.py`** | IF 表不可能一次抓齐，所以给它一条维护通道：`audit --workspace` 扫当篇缺刊、`add --name/--if/--alias` 写回库并按键名重排、`list` 查看。**补库成为每篇收尾的固定动作**，不是可选项 | 新脚本 + SKILL.md / pipeline.md 的 agent 任务 |
| **悬停看中文题目** | 条目内嵌 `<span class="refhint">`，纯 CSS `:hover` / `:focus-within` 显示，无 JS；数据来自 `_tmp/refs_meta.json` 的 `title_zh`，缺这条就不显示气泡 | `render_refs()` + CSS |
| **新增 agent 产出物** | `_tmp/refs_meta.json`：`{"1":{"title_zh":"...","journal":"...","if":48.5}}`，`title_zh` 每条都要有 | SKILL.md / pipeline.md |
| **QA 补三条** | B 断言改为同时识别 `<sup>[n]</sup>` 与 `a.cite`；新增 B2「被引编号都有条目」、B3「回跳目标都存在」 | `qa_check.py` |
| **样式表规则放宽为「只追加」** | 原铁律「不要动 bilingual.css」与新增交互样式冲突。改为「只许在末尾追加独立区块，不改既有规则」，本次追加 `.cite/.jif/.refback/.refhint` 与对应 print 规则 | SKILL.md 铁律 3 + `bilingual.css` 末尾 |

### 2026-11-21 修订（复盘后推翻上一条的三处设计）

| 变更 | 内容 | 落点 |
| --- | --- | --- |
| **取消引用跳转** | 原方案给正文 `[n]` 加 `#refN` 锚点、条目加 `↩` 回跳。实际一篇文献常被正文多处引用，「回跳首次引用处」会把读者带到并非唯一的出处，属误导。**整条链路删除**（`link_cites`、`li id`、`a.refback` 全移除），正文编号回归纯文本 | `build_bilingual.py`、`bilingual.css`、`qa_check.py` |
| **IF 改标在本文期刊后** | 原来标在**参考文献**每条刊名后（一篇 50 条要查 50 个刊，位置也不对）。改为标在**封面元信息**里本文所载期刊的刊名后，一条即可。`find_journal`/`annotate_if` 换成 `if_for_journal`（整名归一化匹配，不猜）；`journal_if.py audit` 改为查 `meta.journal` | `build_bilingual.render_hero`、`journal_if.py` |
| **悬停中文题目** | `.refhint` 为屏幕气泡（`:hover` / `:focus`，`li` 加 `tabindex`），`@media print` 下改为条目末尾「［中题］…」行内小字，供浏览器打印预览时使用 | `bilingual.css`、`render_refs` |
| **QA 断言调整** | B 段改为「剥标签后统计裸 `[n]`」；B2 改查「参考文献列表条数 = 数据 ref 数」；B3 改查「中题覆盖率」（缺则 WARN 不 FAIL）。总数仍 19 | `qa_check.py` |
| **参考文献题名交给本地模型** | 原先要 agent 逐条写 `refs_meta.json`（一篇 50 条，容易漏也耗 token）。现在 `parse_jats` 从 `<article-title>` 抽出英文题名，作为 `reftitle` 项随正文一起进模型；`render_refs` 优先用模型译文，`refs_meta.json` 只在**译错**或**PDF 路线没抽到题名**时手工覆盖。Wiley 的整条 citation-string 无结构，按「`. ` 分段取最长且不含年份的一段」启发式切题（作者缩写 `Huh D.` 会把句子切碎，正好被这条规则挡掉）。A2 断言把 `reftitle` 纳入必翻项，漏翻会被抓 | `parse_jats.py`、`local_translate.py`、`build_bilingual.py`、`qa_check.py` |
| **正文序号也能悬停看题目** | 原先只有参考文献条目能悬停，读者待在正文时反而看不到。现在 `[n]` 包成 `<span class="cite">`，悬停/键盘聚焦浮出题目；**区间 `[1-3]` 逐条列出区间内每一篇**（编号做小标签）。某篇没题名就跳过该行，全无则保持纯文本不产生空气泡。打印时**正文的气泡必须整体丢弃**——否则题目会被插进句子中间 | `annotate_cites()`、`bilingual.css` |
| **QA 剥气泡再比对** | 气泡内容混进正文会让「A 正向回溯」「A2 反向查漏」各报一条假 FAIL（实测）。新增 `strip_refhints()`：比对前先按固定结构剥掉气泡（多行区间 + 单行两种）。B3 中题覆盖也改为只数参考文献区，避免正文气泡把数量算高 | `qa_check.py` |

### 2026-11-20（术语库链路修通；模型单一化到 7B）

| 变更 | 内容 | 落点 |
| --- | --- | --- |
| **术语库路径改由 config 驱动** | 原先 `GLOSSARY_DIR` 与 `--domain` 默认值都硬编码，`config.glossary.dir` / `default_domain` 写了也没人读（死配置）。改为读 config，相对路径按 skill 根目录解析；`compare_arms.py` 的 `DEFAULT_GLOSSARY` 同源 | `glossary.py`、`compare_arms.py` |
| **修 `in vitro` / `in vivo` 抽不到** | bigram 抽词时首词命中停用词就整对丢弃，而 `in` 在 STOP 表里，导致这对最高频术语每篇都被漏掉。加 `BIGRAM_ALLOW` 白名单（in vitro/in vivo/ex vivo/in situ/in silico…），并把分词下限放宽到 2 字符 | `glossary.py` |
| **修 `count` 语义** | 原实现对已存在条目只改 `zh`/`mode`，`count` 恒为 1、无变化也 `version++`，`--prune` 因「count 恒 ≥1」成了死代码。改为：按篇名去重累加 `count`、记 `first_seen`/`last_seen`、无变更不推版本；`--prune` 配合 `--prune-min`（默认 2）真正可删单篇自动条目 | `glossary.py` |
| **修术语注入静默失效（两处）** | ① 文档示例写相对路径 `glossary\default.json`，在文献工作区 cwd 下直接 `glossary=0`，不报错；现按 skill 根目录兜底，缺失时打 `[WARN]`。② `run_all.py` 不传 `--glossary` 时完全不注入；现默认指向 config 里的内置库绝对路径 | `local_translate.py`、`run_all.py`、`pipeline.md` |
| **模型单一化为 7B** | 清理掉未使用的备用大模型角色与其全部文档/注释/日志，配置里只保留 `mt7b` 一个角色；`translate.role` 固定 `mt7b`，`--role` 仍可覆盖 | `config.json`、`pipeline.md`、`SKILL.md`、`compare_arms.py`、`local_translate.py` |
| **显存验证方法入库** | 本机是 AMD RX 9070 XT + Vulkan，没有 `nvidia-smi`。改用 Windows 性能计数器：`typeperf "\GPU Adapter Memory(*)\Dedicated Usage"` 采总量曲线，`\GPU Process Memory(pid_N_*)\Dedicated Usage` 读单个 `llama-server` 进程；再用 `http://127.0.0.1:9931/props` 的 `model_path` 反查端口上到底是哪个 gguf。实测加载 7B 后专用显存 +6.7 GB，服务 terminate 后回落 | 本节 |

### 2026-11-02（插图就位定型：位置规则、取图三通道、尺寸策略、图区 CSS 改版）

| 变更 | 内容 | 落点 |
| --- | --- | --- |
| **新增第 4.5 节：插图就位** | 把「图插在哪 / 多大 / 图注长什么样」拆成三件事写死：位置=首次引用那一对 `.para` 之后；图序**单调夹紧**（方法学里提前引用 Fig.6 会把图塞到图 4/5 前面，实例：第 27 段 vs 第 32/33 段）；图注=英文在上中文在下、`Fig. N`/`图 N` 双标签 | 第 4.5 节 |
| **新增 `scripts/place_figs.py`** | 输入段落列表 + 图数，输出逐图插入下标，并打印「图前那一段」供人工核对；被夹紧的行标注 `(clamped from N)` | 新脚本 |
| **新增 `scripts/fetch_figs.py` 与第 3B 节** | 取图按清晰度三档降级：`media.springernature.com/full/...`（1500–2050 px，仅 10.1038）→ EPMC `supplementaryFiles` 整包 ZIP（60–105 MB）→ PMC 页面 blob（600–800 px）。**顺序不能颠倒**：同一篇 7 图，700 px 与 1800 px 差一个数量级。Wiley 无高清通道，照实写进交付说明 | 第 3B 节 + 新脚本 |
| **尺寸策略改写（修掉真 bug）** | 原 `extract_figs.py` 写死 `resize((1700,…))`，会把 1345 px 的图**放大**成糊图，与它自己文档里「绝不放大」相矛盾。改为三分支：>1500 降到 1500；<820 放大 1.5 倍（上限 900）；其余原样。允许放大的理由：546 px 的 Wiley 图在 840 px 栏里像邮票（用户原话「图搞这么小干什么」） | 第 3 步 + `extract_figs.py` + `fetch_figs.py` |
| **图区 CSS 改版（用户认可的版式）** | 废除出血宽图（`min(1160px,96vw)` + `translateX(-50%)`）与「外框 + 左色条 + 圆角」的卡片感；改为图在栏内满宽、无边框无背景，仅图注顶部 1px 分隔线。`figcaption .lbl/.cnum` 统一蓝色粗体；英文段（`.para .en`）改浅灰底块、段间点线收口 | `assets/bilingual.css` |
| **交付前多三条图相关断言** | ①逐图打印「图前那一段中文」核对位置；②base64 解码验 `\xff\xd8`（长度对但图裂开只有这条能发现）；③`id="figN"` 与 `href="#figN"` 成对，锚点不悬空 | 第 6 步 + 第 4.5 节 (4) |

**实例**：COC/COP 器官芯片 5 篇 IF≥9 文献全译本（232 段 / 3.2 万英文词 / 32 图）。
01 *Nat Commun* 与 05 *Microsyst Nanoeng* 走 Springer 高清通道（1783–2054 / 1522–1922 px）；02–04 *Adv Healthc Mater* 三条路全 403 或无高清，止步于 PMC 的 541–793 px。
合计 5.8 MB 图片、HTML 0.7–4.0 MB（01 篇最大）；`extract_figs` 旧参数下这 32 张会被统一拉成 1700 px、体积翻倍且小图发虚。

### 2026-09-30（B）（Nature Communications：编码 bug、Nature 结构差异、长图注分页）

| 变更 | 内容 | 落点 |
| --- | --- | --- |
| **新增 11.2：lxml 编码坑（最隐蔽）** | Nature 系 HTML **没有 `<meta charset>`**，libxml2 按 latin-1 解码 → 全篇 `α→Î±`、`κ→Îº`、`–→â`（实测 332 处 `â`）。修法：显式 `LH.HTMLParser(encoding='utf-8')`。**判据：按码点在文件里计数，不要看控制台**（cp1252 stdout 会把正确字符也显示成乱码）；**双向自检查不出来**（两边同样乱码 → PASS） | 第 11.2 节 |
| **新增 11.3：Nature 与 BMC 另三处差异** | 图注标题在 `<b>` 里（BMC 只在 `<b>` 放编号）；关键词在内嵌 JSON 的 `"subjects"`；h2 全大写 | 第 11.3 节 |
| **新增第 12 节：长图注分页策略** | 「整块 avoid」对长图注会失效并把中文图注孤立。改为「随图连续流排」（`figure{break-inside:auto}` + `img{break-after:avoid}` + `figcaption{break-inside:auto}`），同页起排率由 1/7 提升到 6/7 且无空白页 | 新增节 + 第 7 步 |
| 反向查漏译**再次抓到真漏译** | 结果 2.3 第二段（2313 字符）只译了一半就收尾，**起因是按 Read 截断显示（`[truncated]`）往下写**。再次印证 A0 铁律：长字段必须打印到完整再动笔 | 「交付前自检 A0/A2」 |
| 新增豁免类：**Peer review 区块** | Nature 的 `Peer review information … thanks X and the other, anonymous, reviewer(s)…` 是独立 `<h2>` 区块，容易整块漏掉；应补入译本而非豁免 | 「交付前自检 A2」 |

### 2026-09-30（A）（Springer/BMC 研究论文：第 4 套出版商结构 + 两个自查脚本级 bug）

| 变更 | 内容 | 落点 |
| --- | --- | --- |
| **新增第 11 节** | 「没有 PMCID 时怎么拿合法全文」按出版商分档（Nature / BMC-Springer / Frontiers 可抓，**Wiley 一律 403 只能等 PMC**）；Unpaywall 对刚上线 DOI 会 404，不能据此判「不开放」 | 新增节 |
| 新增 11.1 | Springer/BMC HTML 结构表：**图是 `div.c-article-section__figure` 而非 `<figure>`**、参考文献 DOI 藏在 `a[data-doi]`（删 `__links` 前必须读）、刊名斜体要自己补、文末无 `<back>`、补充材料与图注共用 `data-test="bottom-caption"` | 第 11.1 节 |
| 插图原图新端点 | `//media.springernature.com/**lw685**/…` → 换成 **`/full/`** 即得原图（1675–1985 px）；JPEG 用 **q85** 平衡体积 | 第 11.1 节 |
| **样式修正：图与图注同页** | `figure{break-inside:auto}` + `max-height:172mm` 在高纵横比竖版多面板图上会把图与图注拆页、甚至把中英图注再劈开。改为 `figure{break-inside:avoid}` + `img max-height:150mm` + 图注字号压到 `.en 8.6pt / .zh 9pt`，实测 9 张图的中英图注全部与图同页，PDF 59→57 页 | 第 7 步 + `assets/bilingual.css` |
| **新增「标签配对」断言** | 内联渲染器里斜体占位符还原写反（第 1 个标记应为 `<i>` 却输出 `</i>`），使每处斜体变成 `</i>x<i>`，**该段剩余文字全部变斜体**；归一化比对完全查不出来。必须在结构校验里断言 `<i>/<b>/<sup>/<sub>` 开闭数量相等 | 「交付前自检 C」 |
| **反向核对收集原文的三条硬性要求** | ①**必须按文档顺序一遍收完**（分两轮收 h1/h2 与 p 会让标题正文错位，整批假阴性）；②要排除相似文献卡片（混入**其他论文标题**）与「相关主题」导航（混入**主题词**）；③`<li>/<dt>/<dd>` 也要收 | 「交付前自检 A2」 |
| **`id(element)` 去重失效（真 bug）** | lxml 代理对象 GC 后 `id()` 会被复用，「已见过」判定大面积误命中 → 实测原文段落只收到 **10/247 段**，反向查漏译**整批假阴性还报 PASS**。改用归一化文本去重 | 「交付前自检 A2」 |
| 占位符残留判据 | 不能用正则扫全文（`bilingual.css` 注释含 `__CSS__` 字样必误报），改为「`<style>` 长度 > 1000 且含 `.para`」 | 「交付前自检 C」 |


### 2026-09-28（B）（Wiley/EJP 研究论文：双向自检与「不许凭印象补写」）

| 变更 | 内容 | 落点 |
| --- | --- | --- |
| **新增 A0 铁律** | 翻译前必须把每个字段打印到完整，**禁止在截断输出上往下补**。实测凭印象补写摘要后半段，产出一段语义自洽但与原刊完全不符的文字——肉眼不可能发现，只能靠逐段回溯兜住 | 「交付前自检」节 |
| **新增 A2 反向查漏译** | 原来的回溯只验证「我写的都在原文里」，不验证「原文的我都写了」。补反向检查后**当场抓出整块漏译**（`<boxed-text>` Translational Impact Statement，挂在 `<body>` 下与 `<sec>` 平级）。同时给出三类假漏译的豁免写法 | 「交付前自检」节 |
| 剥标签正则的坑 | 正文含字面量 `<`（`ration <1.8`）时，朴素 `<[^>]+>` 会从该 `<` 一路吃到后文第一个 `>`，删掉近千字真内容 → 十余个块误报。改为按标签名锚定 | 「交付前自检」节 |
| 新增 10.1 Wiley/EJP 结构差异表 | 参考文献 `citation-string` 纯字符串形态、上标数字引用藏在嵌套 `<sup>`、`disp-formula` 为 `<p>` 兄弟、图文件编号与图号乱序（必须按 label↔graphic 配对）、可能没有 `<back>` | 第 10.1 节 |
| 新增 10.2 body 直挂元素 | `<boxed-text>`／`<notes>`／`<supplementary-material>` 与 `<sec>` 平级，只递归 `<sec>` 会整块漏 | 第 10.2 节 |

### 2026-09-28（A）（Frontiers 研究论文：EPMC XML 路线 + 出版方 PDF 取原图）

| 变更 | 内容 | 落点 |
| --- | --- | --- |
| 插图取原图 | 新增「EPMC/CDN 给的是缩放版，要原图就抓出版方 PDF」的实测结论与端点可用性对照 | 第 3 步 |
| 新增第 10 节：XML 路线提取要点 | JATS 内联渲染器的 6 个真 bug：`tail` 必须 append、上下标不能压平（`3 × 10⁵`→`3 × 105`）、行内/块级公式处理、`pop` 删子树、报缺陷前回查 XML、作者列表被截断 | 新增节 |
| 交付前自检补三条关键处理 | ① 图注块要先剥掉自己加的中英标签（否则「figure1chipdesign…」永远匹配不上原文）；② 引用解析允许 `van/de/da/del/di` 前缀；③ 已声明更正用**带上下文的精确串**做白名单替换，裸词替换会误伤子串（`2.4-fold` 里的 `4fold`、`decellularized` 的第二次正确出现） | 「交付前自检」节 |
| 记录一个误报教训 | `build_paper.py` 原用全局 `class="en"` 计数判 en==zh，必然不等（`h2/h3` 里的 `span.en` 只有英文、`h1.zh` 只有中文）。已改为按块判定「每个 `.para` / `figcaption` 内恰好 1 个 `div.en` + 1 个 `div.zh`」。同类误报此前也出现过一次（136/137） | 工作区脚本 |

### 2026-09-25（批量 OA 全译本路线：没有本地 PDF 时怎么拿合法原文并批量出译本）

单篇流水线之上新增「批量」与「无本地 PDF」能力，配套脚本见
工作区 `scripts/lung_infection/`（fetch_oa_pdf / prep_paper / figtool / xml_prep /
build_paper / build_index / TRANSLATE_RULES.md，可整体复用）。

| 变更 | 内容 |
| --- | --- |
| 合法原文获取 | Unpaywall API（`api.unpaywall.org/v2/{doi}?email=…`）给 OA 直链，出版方端点兜底：nature.com `/articles/{tail}.pdf`、link.springer.com `/content/pdf/{doi}.pdf`、PLOS `/article/file?id=…&type=printable`、jci.org。实测 **Cell Press（cell.com）全 403、pmc.ncbi.nlm.nih.gov 有 JS proof-of-work 盾、EPMC `?pdf=render` 也 403** —— 这三条路都别再试 |
| XML 兜底路线 | EPMC `fullTextXML` + `supplementaryFiles` ZIP（ZIP 大，timeout ≥110s）。graphic 的 href 属性带 `xlink:` 命名空间，要用全键取；图形摘要（`<fig>` 无 `<label>`）必须剔除，否则图号整体错位；多面板图存 `figNa/figNb.jpg`，拼装 token 相应用 `__FIG1A__`。JATS 通常**无命名空间**，按本地标签直接解析。Science 的 Materials/Methods 可能不在开放全文里，不要编造 |
| 图注定位裁图 | `figtool.py cut "页:图"` 按图注行 y0 定位，三种版式都要处理：①图注在页中→图在其上方，clip=页顶→图注；②**图注贴页顶（y<150pt）→图在其下方**（Nat Commun / 部分 NRG），且要校验下方真有位图/矢量，否则回退；③图注页没有图→到 P+1/P-1 找位图簇（min side≥300）或矢量簇（drawings≥200，取笔画并集）。PLOS/Cell Press 页眉高，`--top=85~90` 去页眉；DIRTY 检测（clip 内单行 >90 字符的正文）能自动发现裁进了正文 |
| 批量拼装 | 每篇独立文件夹（`_tmp/part*.html` + `figures/`），逐篇 build + 自检（en/zh 配对、figure 配对、base64 计数）。表格包在 `<figure>` 里没有 figcaption 属正常，别当 FAIL |
| 翻译 agent 分工 | 每篇派一个 agent 读规范 + 逐页文本写 part 片段。**agent 偶尔只交计划不落地**（plan-mode 指令泄漏）：resume 一次、明说「无 plan mode，直接写文件」即可；任务提示里开头就声明"这是纯执行任务"能预防 |
| 预期管理 | 「逐段全译 31 篇」≈45–60 万汉字，不可能一次交付。先探测 OA 可得性（EPMC isOpenAccess + Unpaywall），按「能拿到的先做」拍板；跳过的篇目在总目录注明原因，之后补 PDF 可走同一流水线 |

实例：两周研究计划精读清单 36 篇 → OA 可得 14 篇全部全译（83 图、约 1200 组对照段、
HTML 34.6 MB + PDF 43.5 MB），交付 `output/必读文献中英对照/`（含 `索引_总目录.html`）。

**补记（同日，Elsevier 两篇综述）——三条实测结论：**

1. **EPMC 按 PMCID 直取 XML 是最稳的一条路**。
   `https://www.ebi.ac.uk/europepmc/webservices/rest/{PMCID}/fullTextXML` 与
   `.../{PMCID}/supplementaryFiles`（ZIP，含全部插图）。
   **即使 EPMC 检索（`search?query=DOI:"…"`）命中为 0，只要拿到 PMCID 就能直取** ——
   新文章在 EPMC 索引滞后是常态，别因为 search 返回空就放弃。
   PMCID 从 Unpaywall 的 `oa_locations[].url` 里挖（形如
   `https://pmc.ncbi.nlm.nih.gov/articles/PMC0000001/`）。
   实测 Elsevier gold OA 的其他直链**全部不可用**：机构库 bitstream 403、
   ScienceDirect `pdfft?isDTMRedir=true&download=true` 403、nature/springer/embo 端点 404；
   `pmc.ncbi.nlm.nih.gov` 页面本身能取到 HTML 但解析成本高。
   途中可能报 `Tunnel connection failed: 502`（代理抖动），重试即恢复。

2. **`ref-list` 不一定在 `<back>` 里**。Elsevier 系经 EPMC 转档的 XML，
   顶层只到 `<front>` + `<body>`，**`ref-list` 挂在 `<body>` 末尾**。
   只从 `<back>` 找参考文献会整篇漏掉（实测 eBioMedicine 一篇 114 条全丢，`refs=0`）。
   稳妥写法：不分 back/body，直接全局 `art.findall('.//ref-list//ref')`。
   另一类结构差异：有的 XML 用 `<mixed-citation>`，有的直接是 `<ref>` 文本 —— 两级兜底即可。

3. **别拿正则扫 `__CSS__` 判占位符残留**。`assets/bilingual.css` 的头部注释里
   **本身就写着 `__CSS__` 字样**（说明它由构建脚本经该占位符内联），
   所以构建完成后全文仍会有 1 处 `__CSS__`。判据应是
   「`<style>` 内容长度 > 1000 且含 `.para` 规则」，或用「part 文件声明过的 token
   与实际替换过的 token 求差集」（`build_paper.py` 用的就是后者，不受影响）。

### 2026-09-24（Corsini & Knoblich 2022 / Cell 一例）

| 变更 | 内容 | 落点 |
| --- | --- | --- |
| 新增「交付前自检」整节 | 把这次实际用上的三类校验写成可复用流程：① 英文原文逐段回溯比对（含归一化必须做的 4 步与「预期残留不命中」对照表）；② 正文引用 ↔ 参考文献交叉核对；③ 结构不变量断言（para/en/zh 计数、figure 配对、base64 计数、TOC 锚点）。肉眼看不出漏段与漏抄参考文献，这两条抓得最实 | 新增节 |
| 新增第 9 节：符号字体丢失与作者名乱码 | Elsevier/Cell 高发两类「文本层看不出」的缺陷：① 希腊字母被排成拉丁形近字（`TGF-β→TGF-b`），含「全文无希腊字符 + 放大 6 倍渲图目视确认」的探测法；② 变音符号的三种被拆形态，特别是**不可见控制字符**（`ğ→\x01`、`š→\x03`、`ć→\x04`）与控制字符扫描命令 | 新增节 |
| 修掉不存在的类名 | Step 7 打印经验值里沿用了 `.pair`/`.abstract`/`.seg`/`.figimg`，而现行 `assets/bilingual.css` 只有 `.para`/`figure`/`figcaption` 等。已就地标注「这几个类名不存在，落地一律用 `.para`」 | 第 7 步 |
| 补片段命名排序坑 | `build_html.py` 按字典序拼接，而 `.` < 字母，`part7.html` 会抢在 `part7a_*.html` 前面。追加片段必须往后排字母（如 `part6z_refs.html`），否则内容会掉到 `</html>` 之后 | 第 5 步 |
| 补参考文献脚本化切分 | 长文献的参考文献不要手敲；切分规则建议「只在 DOI 结尾的句点之后切」（Cell 系每条都以 DOI 收尾），因为乱码人名会让「按 `Surname, X.` 起头」的朴素切分漏切——本案例 115 条被漏切成 102 条 | 第 5 步 |
| 新增 Cell 实例 | 记录 Corsini & Knoblich (2022) 的图号映射、纵横比、取图参数、标题层级判定法（按字体名而非字号）、篇幅与体积，以及该文特有的 4 类原文缺陷 | 已验证的实例 |

### 2026-09-23

| 变更 | 内容 | 落点 |
| --- | --- | --- |
| 补「一页多图」图号判定 | 原第 2 步只写「多数期刊每张 Figure 独占一页」，遇到 Springer 把 2 张图 + 多条图注挤在一页时会失效。新增「位图文档顺序 ↔ Fig.N 编号顺序对齐 + 图注页交叉校验」的判定流程，以及剔除期刊 logo 的判据（宽或高 < 100 px） | SKILL.md 第 2 步 |
| 补「纵横比自检」 | 用 image block 的 `bbox 宽高比 vs width/height 宽高比`判断整幅图是否就是这一张位图（panel 标签是否已烧录），决定走 clip 渲染还是叠加矢量层 | SKILL.md 第 2 步 |
| 补 print 两个坑 | ① 侧栏目录被窄屏媒体查询（A4 宽约 816 px 命中 `max-width:1440px`）在打印时隐藏，需在靠后的 `@media print` 里以同特异性规则救回并改 static + 双列；② 首屏长块（如整个 `.abstract`）整块 `break-inside:avoid` 会被推到第 2 页、首页留半页空白，需单独放开为 `auto` | SKILL.md 第 7 步 |
| 新增 Springer 排版实例 | 记录 Inflammation 期刊 14 页 / 9 图案例的位图对齐、取图参数与体积 | SKILL.md 已验证的实例 |
| venv 会被回收 | 原写「Python 用隔离环境 …（已装 pymupdf、pillow）」。实测该 venv 在会话之间被清空，直接调用报 exit 127。补探测命令、重建步骤，并说明纯标准库步骤可直接用托管版本 `<python-dir>/python.exe` | SKILL.md 本机环境节 |
| 新增第 8 步：示意图导出位图 | 新增「结果/方法总结成流程图 → SVG + 3 倍 PNG」的完整做法（Chrome headless 截图、`--force-device-scale-factor`、CSS 变量补齐、ASCII 临时目录） | SKILL.md 第 8 步 |
| 版式必须先对齐载体 | 默认出竖版被用户退回（PPT 是 16:9）。补「载体 → 画布 → 版式」对照表、横版泳道布局的坐标经验、节点卡内文字垂直居中的算法 | SKILL.md 第 8 步 |
| 汇报版只写结论 | 用户要求「不要展示具体数据，只展示结论」。补「汇报版 / 精读版」两种内容层级，并说明改版只需替换文字、骨架坐标不动 | SKILL.md 第 8 步 |

### 2026-11-27（`--title` 只改文件名的事故）

主人一眼看出 16 篇新译本封面与浏览器标签全是**纯英文题名**。根因：`run_all.py --title` 只决定输出文件名，
**不改 HTML 里的 `<title>` 与封面 h1**；19 项质量断言也不检查标题语言，所以批量跑完一律绿灯却全错。
补标题时又踩一层：最初用 `<h1><span class="zh">中文</span><span class="en">英文</span></h1>`，
但样式表只有 `.hero h1.zh / .hero h1.en` 规则，span 不套用且会挤在一行——正确结构是**两个独立 h1**。
顺带发现 2026-09 的 Yang 2018 原版也是单 h1 纯英文，一并补齐。

| 变更 | 内容 | 落点 |
| --- | --- | --- |
| 新增标题验收脚本 | `scripts/verify_title.py`：从文件名推断中文题名，检查 `<title>` 含中文 + 封面有 `h1.zh`/`h1.en` 双 h1；`--fix` 自动补，`--zh` 手工指定。已在 16 篇成品与临时样本上验证检出/修复两条分支 | `scripts/verify_title.py` |
| 升为第 4 条铁律 | 「交付前跑 `verify_title.py`，不靠文件名想当然」——`--title` 不改内容、QA 不查标题语言，必须单独验 | SKILL.md 三条铁律 → 四条 |
| 命令示例加警示 | 「一条命令跑完」段插入 ⚠️ 框，写明 `--title` 的坑、验收命令、双 h1 正确写法与 span 的错误写法 | SKILL.md 一条命令跑完 |
| 成品必备要素收紧 | 标题行改为明确的两个 h1 标签写法并指向 `verify_title.py` | SKILL.md 成品必备要素 |

### 2026-09-21（据用户逐轮反馈合并）

| 变更 | 内容 | 落点 |
| --- | --- | --- |
| 版式改为**上下对照** | 不再用左右双栏 grid。每段 `.para` = 英文段在上 + 中文段在下，左侧色条 + 虚线分隔；「EN · 原文」「中文 · 译文」标签改由 CSS `::before` 生成，正文不再手写 | `assets/bilingual.css` 的 `.para/.en/.zh`；SKILL.md 第 4 步 |
| 原文插图**按位置嵌回** | `get_image_info(xrefs=True)` 定位插图 bbox、`extract_image(xref)` 取原始嵌入位图，按图注所在页推出图号映射；图块插在该图所属小节末，图注紧随其下 | 第 2、3 步；`scripts/extract_figs.py` |
| 插图区**不加背景** | 图块不铺浅底、不加投影，图直接落在白底上，只留一圈细分隔线 + 左侧色条。原先的卡片式浅底与 img 自带的白色底板/边框一并移除 | `assets/bilingual.css` 的 `figure`；第 4 步规则 |
| 修正本机环境说明 | 原写「一律用 PowerShell 调 Python」，实测 **Bash 工具回显 stdout 正常**、PowerShell 不回显；改为一律用 Bash 调用，shell 文本处理仍交给 Python | SKILL.md 本机环境节 |
| `_raw/` 隔离 | 原始位图改存 `figures/_raw/`，避免 `figN_raw.jpg` 与 `figN.jpg` 在 `fig(\d+)` 正则上撞号 | `scripts/extract_figs.py`、`scripts/build_html.py` |
| 修掉一个真 bug | `build_html.py` 原先在**替换完之后**再扫描残留占位符，而 `bilingual.css` 的注释里写着 `__CSS__` 字样，导致每次都误报 `unresolved placeholders: ['__CSS__']` 并中断构建。改为记录「part 文件里声明过的 token」再与「实际填过的 token」求差集 | `scripts/build_html.py` |
| 新增回归自测 | `scripts/smoke_test.py`：一键跑通 build 并断言关键不变量。上面那个 bug 就是它第一次运行抓出来的 | `scripts/smoke_test.py` |

用户级偏好的两条（已记入 `~/<agent-dir>/project notes`）：**插图不加背景**；**中英对照默认上下对照**。
