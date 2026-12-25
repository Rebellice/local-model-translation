# 解析细节：符号失真 / JATS 结构 / 全文获取 / 长图注分页

## 9. 特殊情况：符号字体丢失与作者名乱码（Elsevier / Cell 系高发）

这两类问题**肉眼扫文本层看不出来**，但会污染译文，必须先探测再清洗。

### 9.1 希腊字母被排成拉丁形近字

实测 Cell 的 PDF 会因符号字体子集缺失，把希腊字母渲染成**看起来就是普通拉丁字母**的形近字。Corsini & Knoblich (2022) 一例：`TGF-β→TGF-b`、`NF-κB→NF-kB`、`α-synuclein→a-synuclein`（共 3 处）。

- **探测**：全文 grep `[\u0370-\u03ff]`，若**一个希腊字符都没有**而文中又必然出现 β/κ/α，就是中招了；再补一轮 `\b[A-Za-z]+-[a-zA-Z]\b`（抓 `TGF-b`）与 `\b[a-zA-Z]-\w+`（抓 `a-synuclein`、`α-synuclein`）。
- **确认**：不要只看文本层——用 `page.search_for("TGF-b")` 拿 bbox，`get_pixmap(clip=…, matrix=Matrix(6,6))` 放大 6 倍导出 PNG，用 Read 亲眼确认印在纸上的到底是 β 还是 b。**印的就是 b** 也算缺陷（字体缺字），不是你的提取问题。
- **处置**：英文原文与中文译文**都按科学规范还原**（`β`/`κ`/`α`）。

### 9.2 非 ASCII 人名的变音符号被拆散

同一个 PDF 里，变音符号会以**三种不同形态**出现，必须全部扫到：

1. **独立字符 + 空格**：`Eichmu¨ ller`、`Ve´ rtesy`、`Gru¨ n`、`Bannier-He´ -laoue¨ t`；
2. **拉丁字母替代**：`Pasxca`（Pașca）、`Sxisxli`（Şişli）；
3. **不可见控制字符**——最阴的一类：土耳其语 `ğ` 被替换成 `\x01`（`Sa\x01grac¸` = Sağraç、`Do\x01gan` = Doğan），斯拉夫语 `š`/`ć` 被换成 `\x03`/`\x04`（`Juda\x03s` = Judaš、`\x03Simi\x04c` = Šimić）。它们在编辑器里**完全不可见**，只会表现为「某个名字少了一个字母」。

- **探测**：`collections.Counter(ch for ch in raw if ord(ch) < 32 and ch not in '\n\r\t')`，逐条打印上下文。
- **其他形态**：`¸`(U+00B8) 表示 ç、`` ` ``(U+0060) 表示 à、`˜`(U+02DC) 表示 ñ、`´`(U+00B4) 表示重音、`¨`(U+00A8) 表示分音符。数字 `1` 有时是 `ł`（`Cz1onka` = Członka）。
- **处置**：建一张替换表逐条还原，**最后再跑一遍控制字符扫描**确认清零。

---

## 10. XML 路线（EPMC JATS）的提取要点

有合法开放全文时，JATS XML 比 PDF 快且没有图注定位问题（流水线见工作区
`scripts/lung_infection/xml_prep*.py`）。但自己写内联渲染器时，下面几条是**踩过的真 bug**：

1. **必须 append `node.tail`**。只 `append(node.text)` 会丢掉所有行内元素之后的文字。
   症状很隐蔽：长段落变短（段落尾段整段消失）、图注只剩 `(A)(B)(C)`
   （`<bold>(A)</bold>` 后面的描述全部丢失）。正确写法：
   `if node.text: out.append(node.text)` → 递归子节点 → `if node.tail: out.append(node.tail)`。
2. **上下标不能压平**。`3 × 10<sup>5</sup>` 压平会变成 **`3 × 105`**——这是会改变科学含义的错值，
   不是排版问题。`O<sub>2</sub>`、`N<sub>2</sub>`、`cm<sup>2</sup>`、`IFN-γ` 同理。
3. **两类公式要分开处理**：`<inline-formula>`（常配 MathML `msub`，如 PaO₂/FiO₂）
   需转成 `<sub>`；`<disp-formula>` 的 MathML（`mfrac`/`msup`）转成可读行内式
   （ε =(2/3)(h/r)²）放 `.formula` 块。只取 `itertext()` 会得到 `ϵ=23(hr)2` 这种垃圾。
4. **不要用「append 占位再 `pop`」的写法建子章节列表**——`pop` 会把整棵子树静默删掉。
   症状：`SEC: 0` 但 `PARA` 正常（其实有 19 节，子章节全没了）。
5. **报「原文著录异常」前必须回查 XML 结构**。旧的扁平化渲染会把 `<italic>` 与多个
   `<pub-id>` 压成一行，造出 `An . in vitro and in vivo study…`、
   `10.1186/example-oa-doi PMC000000000000000` 这类**假异常**；
   XML 里其实是干净的。同一轮怀疑 3 条，核实后**只有 1 条是真缺陷**。
6. **参考文献作者列表可能被转档截断**（EPMC 常只保留前 6 位 + 末位，而出版方原版列全部作者）。
   这属于转档限制，不要当成原文缺陷。

### 10.1 Wiley / EJP 系与 Elsevier 系的五处结构差异（实测）

同样是 JATS，Wiley 系的转档结构与 Elsevier 系差别很大，解析器两种都得吃：

| 差异点 | Elsevier/EPMC 系 | Wiley/EJP 系 |
| --- | --- | --- |
| 参考文献 | `<mixed-citation>` + `person-group/name` 结构化 | `<named-content content-type="citation-string">` 里**一整条纯字符串**（`Barnes PJ, … Eur Respir J. 2015;45(5):1197-1207. doi: …`）。结构化解析器会全部输出 `(无作者) (). . .`，必须加字符串分支 |
| 正文引用 | 作者-年份文本（`(Smith et al., 2019)`） | **上标数字**，且编号藏在嵌套 `<sup>` 里：`<xref ref-type="bibr"><sup>1</sup></xref>`。只取 `xref.text`（是空白）会**整篇丢掉全部引文编号**，正文只剩一堆逗号。要判 `ref-type == 'bibr'` 后递归子节点 |
| 公式 | `<disp-formula>` 常在 `<p>` 内 | `<disp-formula>` 可能是 **`<p>` 的兄弟**（直挂 `<sec>`）；只搜 `<p>` 的子节点会一条都拿不到 |
| 图文件编号 | 一般与图号一致 | **与图号乱序**（实测 `Figure 1 ↔ g004`、`Figure 7 ↔ g001`）。**必须按每个 `<fig>` 的 label↔graphic 配对取图，绝不能按文件名排序**，取完逐图核对内容与图注 |
| 文末 | 有 `<back>` 装声明 | **可能没有 `<back>`**，作者贡献/资助/利益冲突/补充材料/致谢全部以 `<sec>` 排在 `<body>` 里 |

期刊名斜体（字符串型参考文献）：用「缩写词组 + `年份;`」锚定，
`(?:\(?[A-Z][A-Za-z&]*\)?\.?)(?:\s+…)*\s*(?:19|20)\d{2};`，且**保留缩写末尾的句点**。
**不要用 `[A-Z][^;]{0,70}` 这类宽匹配**——它会把标题一起吞进斜体。
书（`Publisher; Year`）与网站题录本就无期刊，命中率不会是 100%，属正常。

### 10.2 `<body>` 直挂子元素不止 `<sec>`

解析正文时**只递归 `<sec>` 会漏掉整块内容**。`<body>` 下还可能有：

- `<boxed-text>`：声明 / 要点框（实测漏过一个「Translational Impact Statement」整段）；
- `<notes notes-type="article-notes">`：投稿 / 修回 / 接收 / 收录日期（history）；
- `<supplementary-material>`：补充材料清单。

凡是要「逐段对照」的译本，这些都必须收进来；日期类信息可放进页头双语呈现。

### 10.3 Elsevier 系：`<fig>` 与 `<table-wrap>` 嵌在 `<p>` 内部

**这是 Elsevier 转档最反直觉的一点**（2026-11-03 实测，Materials Today Bio 一篇 5 图 1 表全部如此）：

```
fig[fig1] <- p[p0065] <- sec[sec6] <- sec[sec2]     ← 图在段落里面
```

后果与处置：

1. **图注会被当成正文混进段落**。内联渲染器若对 `<fig>` 走默认递归分支，整条图注（含「(A) Schematic…」）
   会被拼进该段英文，段长凭空多出 1200 词，而且「反向查漏译」会误判为 PASS（因为文字确实都在）。
   症状：段落总词数异常偏高（本篇 9297 → 剥离后 8084）。→ 渲染器对 `fig` / `table-wrap` 必须 `pass`，不渲染。
2. **图要从段落里剥离出来单独成块**，放在该 `<p>` **之后**；顺序天然等于「首次引用位置」，不需要再算。
3. **一篇文章里 `<fig>` 可能只挂在 `<p>` 里，`body` 的直接子元素全是 `<sec>`**——按 `sec.findall('fig')`
   会一张图都收不到（本篇首次运行 `figs: []`），必须到 `p` 的子树里找。
4. 摘要之外还有一个独立 `<abstract id="abs0015">` 装**图形摘要**（`<fig id="undfig1">`，label 为空），
   取值时要跳过它，否则页头题录会混进图形摘要的文字。

### 10.4 分页与目录的两处小坑（本次实测）

1. **`nav.toc` 用 `<ol>` 会自动编号，与正文手写的「1 引言 / 2 材料与方法」叠成两套序号**。
   正解：`nav.toc ol.toclist{list-style:none;padding-left:0}`，序号写在 `<li>` 文本里。
2. **封面页（题录 + 图形摘要 + 摘要首段）会整屏留白**：`.para{break-inside:avoid}` 让整块摘要（800 字）
   被推到第 2 页。给摘要段单独加 `class="para abs"`，在 `@media print` 里 `break-inside:auto` 即恢复。

### 10.5 没有 JATS XML、只有 PDF 时：从双栏 PDF 重建正文

无 PMCID 的刊（Wiley 的 *Adv. Mater. Technol.* 等）只能从 PDF 取文。**`page.get_text("blocks")`
的返回顺序本身就是正确的阅读顺序**（先左栏到底、再右栏），不需要自己按坐标重排——这一点实测于 Wiley 双栏排版成立，
但**不要**用 `page.get_text()` 的连续文本再按行切段，那样拿不到段落边界。可用的流程：

1. **逐块收集**，用 x0/x1 标栏（`x1-x0 > 420` 判为跨栏 span，否则 `x0 < 300` 为左栏）。
2. **段内去断词**：行尾 `-` 且下一行首字母小写 → 去掉 `-` 直接接上；其余换行 → 空格。
3. **剔除噪声块**（按正则可一次清掉 20% 的块）：页眉 `www.advancedsciencenews.com`、
   页脚 `Adv. Mater. Technol. 20XX, ...`、以及 Wiley 的**下载水印**
   （`2365709x, 2025, 21, Downloaded from …`，竖排、y 跨满整页，最容易被误当成正文）。
4. **合并跨栏／跨页续段**：前块末尾不是 `. ! ? : ; ) ]` → 与后一个 body 块合并，**允许跨页**。
   实测两处典型接缝：p.3 栏末「…easy, low-impact bonding **to**」+ p.4 首行「**PMMA** without heat…」；
   p.6 栏末「…formation of a proper」+ 隔一整页图 + p.8 首行「**endothelial barrier** (Figure 3C)」。
   ⚠️ 合并时必须跳过 heading / figcaption，否则图注会被吸进上一段。
5. **首页元数据单独定角色**：标题块和作者块都不以句号结尾，会被上面那条规则一路吞掉——本篇曾把
   「标题 + 作者 + 摘要 + 单位 + ORCID + DOI」并成一块。用 `(page, y0)` 精确点名这几个块，标为
   `title/authors/abstract/affiliation/copyright/doi`，不参与合并。
6. **参考文献**：从第一个 `^\[\d+\]` 的块起全部标为 `ref`，拼成一整串后按 `\[(\d+)\]` 切分，
   校验编号连续（本篇 1→72 无缺号）。跨块断词（「SLAS Tech-」+「nol.」）在拼接时按「前块以 `-` 结尾则去 `-`」处理。

**图注前缀的双重陷阱**：PDF 的图注文本**自带**「Figure 1.」开头，若再套一层 `<span class="lbl">Figure 1</span>`
就会印成「Figure 1　Figure 1. OoC platform…」。正解是就地把已有的前缀包成 span：
`re.sub(r"^(Figure\s*\d+\.)", r'<span class="lbl">\1</span>', cap)`；中文图注没有编号，另行加 `<span class="cnum">图 N</span>`。
这个错误肉眼扫一遍很容易漏（图注第一眼看着"有编号"就过了），**只有在做「英文块逐块回溯底本」时才会暴露**——
所以那一步校验不能省。

**PDF 底本的正向校验怎么做**：没有 XML 可比时，用 pymupdf 重新抽一遍全文做参考集，
比对不能要求「子串连续命中」（分栏顺序不同会假失败），改用**字符 8-gram 覆盖率**：
底本每块切 8-gram，算有多少能在 PDF 全文的 8-gram 集合里找到，阈值 ≥0.98。
⚠️ 归一化时**必须把 PDF 的连字（ﬁ ﬂ ﬀ ﬃ）替换掉**，否则覆盖率会莫名卡在 0.96 上下去不了——本篇就是被这个卡了一轮。




## 11. 没有 PMCID 时怎么拿合法全文（按出版商分档，2026-09-30 实测）

> 面向流水线的完整分诊（OA → JATS XML、非 OA → 内置浏览器）见 `fulltext-acquisition.md`。本节保留各出版商的端点实测细节。

拿到一个 PMID 后先判断「有没有 PMCID」，没有时按出版商走下面这几条：

| 出版商 | 全文 HTML | 原版 PDF | 脚本可抓？ |
| --- | --- | --- | --- |
| **Nature 系**（Nat Commun、Nat Med…） | `https://www.nature.com/articles/{DOI 后缀}` | `…/articles/{后缀}.pdf` | ✅ 都能直接抓，最好走 |
| **BMC / Springer** | `https://{期刊子域}.biomedcentral.com/articles/{DOI}` | `https://link.springer.com/content/pdf/{DOI}.pdf` | ✅（BMC 站内 `/content/pdf/` 返 HTML 页，要用 link.springer.com） |
| **Frontiers** | 见第 10 节 | `https://www.frontiersin.org/articles/{DOI}/pdf` | ✅ |
| **Wiley**（Adv Sci、CNS Neurosci Ther、EJP 等**金 OA 也是**） | ✗ | ✗ | ❌ **一律 403** |

Wiley 那档，`pdfdirect` / `epdf` / `advanced.` 子域 / 带 `Referer` 全部 403；
连 WebFetch 打开文章页也只能拿到导航（正文 JS 渲染 + 付费墙）。
**唯一可靠的做法是等 PMC 入库**：金 OA 期刊上线后通常数日内入库。
落库前可先试 `https://www.ebi.ac.uk/europepmc/webservices/rest/{PMCID}/fullTextXML`
——EPMC 的**检索**索引会滞后（搜 PMID 命中 0），但**按 PMCID 直取**照样能拿到。

**⚠️ 但「等入库」不适用于不被 PMC 收录的刊**（*Adv. Mater. Technol.* 即属此类：EPMC 按题名检索
hitCount = 0，永远不会有 PMCID）。这时唯一可行的是**真浏览器 + 缓存取件**（2026-11-03 实测，12 页全文完整到手）：

1. 用 `subprocess.Popen([msedge, "--new-window", "https://onlinelibrary.wiley.com/doi/pdfdirect/{DOI}"])`
   正常启动主人的 Edge——**不加任何自动化参数**，Cloudflare 认的是指纹，一旦被驱动就过不去。
2. 真浏览器里 Cloudflare 会自动放行，PDF 在 Edge 内置阅读器中呈现（不一定触发下载，Downloads 可能是空的）。
3. 到 `%LOCALAPPDATA%\Microsoft\Edge\User Data\Default\Cache\Cache_Data\` 下逐条读文件，
   找 `%PDF-` 头 → `rfind(b"%%EOF")` 切出 → `pymupdf.open()` 校验页数与 `metadata["title"]` 是否与目标文献一致。
   本篇切出 3.1 MB / 12 页，标题逐字吻合。
4. **判断成功要看内容，不要看有没有下载文件**：第一次只盯 Downloads 会误判为失败。

> 2026-11-26 更新：**AI 助手内置浏览器更省事**——带机构登录态、能过 Wiley 的 Cloudflare，且**不必点 DOWNLOAD**（会弹 Windows 另存为），用 PDF 阅读器的「SAVE FOR OFFLINE READING」再从缓存导出即可。步骤见 `fulltext-acquisition.md` 路线 B。

同一条路在**机构库**上未必管用：特文特大学 Pure 系统的 `/files/{id}/{name}.pdf` 即使拿到确切文件名，
urllib 与 curl 都是 403（`Just a moment...`），`ws/files` / `ws/portalfiles` / `?download=true` 全是 404/403。
**机构库不能替代真浏览器**。

⚠️ **Unpaywall 对「刚上线几天」的 DOI 常直接返回 404**（比 PubMed 慢好几拍），
不要据此判定「这篇文章不开放」。同批 6 篇里两篇 Wiley 金 OA 在 Unpaywall 都是 404。
判断顺序建议：NCBI `esummary` 拿 `pmc` 字段 → 有则走 EPMC XML；无则按上表试出版方。

### 11.1 Springer Nature / BMC 的 HTML 结构（与 Wiley / Elsevier 都不同）

新脚本 `scripts/lung_infection/springer_prep.py`（用法 `python springer_prep.py <论文目录>`，
目录内需有 `source.html`；需 **lxml**，走 miniconda 的 python）。

| 元素 | 选择器 | 坑 |
| --- | --- | --- |
| 正文 | `div.main-content > section > div.c-article-section[id="SecN-section"]` → `h2` + `div.…__content[id="SecN-content"]` | 子章节是 `h3.c-article__sub-heading` 与 `<p>` **顺序平铺**，不是嵌套 |
| 摘要 / 亮点 | `section[aria-labelledby="Abs1"]`（`h3` = 结构化小标题）／`div#Abs2-content` | 图形摘要是 Abs1 里的一个图，单独取 |
| **图** | **`div.c-article-section__figure[id="figure-N"]`** | **不是 `<figure>`！** 只找 `<figure>` 会**一张图都拿不到**（实测首次 FIG 计数 = 0）。面板标签在 `b.…__figure-caption`，图注正文在 `div.…__figure-description`；图注块里还混着 “Full size image” 按钮文字，要剥掉 |
| 参考文献 | `ol.c-article-references > li`，正文在 `p.…__text` | **DOI 在 `a[data-doi]` 属性里，必须在删 `__links` 之前读**——先删后读会丢光（实测 80 条只剩 1 条） |
| 刊名斜体 | HTML 里**没标**（只标了 `et al` / `in vivo`） | 靠 “Journal Name. 2024;” 形状补。**已有的 `<i>` 要先换占位符再插**，否则出现 `</i>et al<i>` 错位 |
| 文末声明 | 没有 `<back>`，都在 `div.c-article-body` 里按 `<h2>` 标题排 | 缩略语是 `<dl><dt>TERM:</dt><dd>全称</dd>`。用单一字段（如 `p.get('x')`）过滤会**把缩略语块整批滤掉** |
| 补充材料 | `div[data-test="supp-item"]` | 视频说明在 `//*[@data-video-selector]//*[@data-test="bottom-caption"]`；**图的 `figure-content` 也带 `data-test="bottom-caption"`**，不限定祖先会把图注误收进来 |

**插图原图端点（很有用）**：页面 `img src` 指向
`//media.springernature.com/**lw685**/…`（仅 685 px）；
把路径里的 **`/lw685/` 换成 `/full/`**（或 `/original/`、`/lw1200/`）即得原图
（实测 1675–1985 px）。比「抓出版方 PDF 再 `extract_image`」更省事。
转 JPEG 建议 **q85**：q92 时 9 图 9.12 MB，HTML 会到 12 MB 偏重；q85 降到 5.28 MB，
清晰度看不出差别。

### 11.2 ⚠️ lxml 解析 HTML 必须显式指定编码（本流水线最隐蔽的一类 bug）

`springer_prep.py` 用 lxml 解析 `source.html`。**BMC 页面有 `<meta charset="UTF-8">`，
Nature 系页面没有** —— 此时 libxml2 会**按 latin-1 解码 UTF-8 字节**，产物里所有非 ASCII
字符集体变乱码：

| 原字符 | 乱码后 | 码点 |
| --- | --- | --- |
| `α` (U+03B1) | `Î±` | U+00CE U+00B1 |
| `κ` (U+03BA) | `Îº` | U+00CE U+00BA |
| `–` (U+2013) | `â` | U+00E2 |

实测一篇 Nature Communications 的 `_body.json` 里出现 **332 处 `â`、291 处 `Â`**，
而源文件 `source.html` 本身完全干净（`α` 28 个、`κ` 33 个、`–` 159 个）。

**修法**（写进脚本，不要依赖页面声明）：

```python
raw_text = open(src, encoding='utf-8').read()
parser = LH.HTMLParser(encoding='utf-8')
doc = LH.parse(io.StringIO(raw_text), parser=parser).getroot()
```

**两个必须记住的判据**：

1. **不要看控制台输出判断编码是否坏了。** miniconda 的 stdout 是 cp1252，
   即使文件完全正确，`print()` 出 `α` 也会显示成 `Î±`。→ **按码点在文件里计数**：
   `t.count('\u00ce')`（乱码）对比 `t.count('\u03b1')`（正确）。
2. **双向自检查不出这个 bug。** 因为译本与原文两边同样是乱码，归一化后一致 → 照样 PASS。
   → 必须在解析层修掉，并在交付前抽查一次码点计数。

### 11.3 Nature 系与 BMC 的另外三处差异（`springer_prep.py` 两种都吃）

| 差异点 | BMC | Nature 系 |
| --- | --- | --- |
| **图注位置** | `<figcaption><b>Fig. 1</b></figcaption>`（`<b>` 只有编号）+ `div.…__figure-description`（含标题+面板） | `<figcaption><b>Fig. 1: 标题.</b></figcaption>`（`<b>` 里就有标题）+ `div.…__figure-description`（**只有面板 A/B/C…**）。要正则拆 `^(Fig\.?\s*[\w]+)\s*[:.]\s*(.+)$` 取 label 与 title，再 `cap = title + ' ' + desc` |
| **关键词** | `c-article-subject-list` | 在内嵌 JSON 的 `"subjects":"A,B,C"` 里；`c-article-subject-list` 只用于「相关主题」导航（**要排除**，否则抓到别的学科词） |
| **章节标题** | 正常大小写 | h2 为**全大写**（INTRODUCTION / RESULTS / DISCUSSION / METHODS）；译本按正常大小写呈现 |


## 12. 长图注的分页策略（图与双语图注怎么排同页）

「整块 `break-inside:avoid`」这条规则对**短图注**（BMC 型，EN+ZH ≈ 100 mm）效果很好；
但**长图注**（Nature 型，单条 EN ~2000 字符 + ZH ~1100 字符 ≈ 160 mm）会失效：
图（150 mm）+ 图注（160 mm）= 310 mm > A4 可用高（约 265 mm），
Chrome 仍会拆开，且**中文图注被孤零零留在下一页**、上一页留大片空白（实测 7 张图 6 张如此）。

试过的**无效**办法：压图高（150→104→96 mm）＋缩图注字号，只把同页数从 1/7 提到 2/7，
收益很小、代价很大（图缩到 70 mm 宽，多面板图根本看不清）。

**有效办法：对图注超长的刊物改用「随图连续流排」** ——

```css
@media print{
  figure{break-inside:auto;}
  figure img{max-height:128mm;break-inside:avoid;break-after:avoid;margin:0 auto 8px;}
  figcaption{break-inside:auto;}
  figcaption .en,figcaption .zh{break-inside:auto;orphans:2;widows:2;}
}
```

结果：6/7 张图的**中英图注起排同页**，图注跨页连续，没有空白页。

**取舍总结**：短图注 → 整块 `avoid`；长图注 → 连续流排。
实现方式：在该篇 `part1.html` 的 `__CSS__` 之后追加一段 `@media print` 覆盖
（同特异性、位置更靠后即生效），**只影响 PDF，不影响 HTML 浏览版**，
同一技能样式表无需为单篇改动。
