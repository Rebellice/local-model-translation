# 全文获取：五条路线分诊

翻译流水线的第 0 步。目标只有一个：在**有合法阅读权**的前提下，拿到最干净的底本。

一句话分诊：**OA 走 JATS XML；Springer 走 IP 直连；Wiley 走 TDM API；Elsevier 走官方 API 拿全文 XML；剩下既没直连又没接口、只被 Cloudflare 拦的才上内置浏览器。** JATS 是结构化数据，段数/图数/文献数可精确对齐；PDF 只能靠 `parse_pdf.py` 重建结构。所以**能拿 XML 就别拿 PDF，能纯 HTTP 就别开浏览器**。

## 30 秒判断

| 底本情况 | 路线 | 底本 | 流水线参数 |
|---|---|---|---|
| 有 PMCID，EPMC 能取到 fullTextXML（OA） | **A：JATS** | `article.xml` | `--source jats` |
| **Springer Nature（DOI 以 `10.1007/` 开头），本机有机构 IP 权限** | **A′：直连 PDF** | `paper.pdf` | `--source pdf` |
| **Wiley（DOI 以 `10.1002/` 开头），机构有订阅** | **A″：TDM API** | `paper.pdf` | `--source pdf` |
| **Elsevier（DOI 以 `10.1016/` 开头），有 API key + 机构订阅** | **E：官方 API** | `article.xml` | `--source jats` |
| 无 PMCID，但出版方直连可用（Nature / BMC / Frontiers） | **A′：直连 PDF** | `paper.pdf` | `--source pdf` |
| 订阅墙 + Cloudflare 且无任何接口（RSC、部分 Atypon） | **B：内置浏览器** | `paper.pdf` | `--source pdf` |
| 订阅墙 + 无任何权限 | **不抓** | — | 转馆际互借 / 向作者索取 |

判断链（按顺序，命中即停）：

0. **看 DOI 前缀**：`10.1007/` → 试 A′ 直连；`10.1002/` → 试 A″ TDM API；`10.1016/` → 试 E 官方 API。**三者都是纯 HTTP，先试再谈浏览器**，命中即停，不必开浏览器。
1. **DOI → PMCID**。`https://api.unpaywall.org/v2/{DOI}?email=<邮箱>`，在 `oa_locations[].url` 里挖 `PMC\d+`；或 NCBI `esummary` 的 `pmc` 字段。
2. **有 PMCID → 直接试 fullTextXML**（见路线 A）。⚠️ EPMC 的**检索**索引会滞后，`search?query=DOI:"…"` 命中 0 是常态，**只要拿到 PMCID 就能直取**，别因为 search 空就放弃。
3. **XML 返回 HTML 或 404** → 说明这篇没进开放全文，转 A′ / A″ / E / B。
4. 别走 `pmc.ncbi.nlm.nih.gov` 页面：它有 JS proof-of-work 盾，解析成本高且不稳。

## 出版社速查（2026-11-26 实测）

**四家能纯 HTTP，其余全靠浏览器。** 按 DOI 前缀直接定位：

| 出版社 | 前缀 | 专用接口 / 直连路径 | 实测 |
|---|---|---|---|
| **Elsevier / Cell Press / Lancet** | `10.1016` | `api.elsevier.com/content/article/pii/{PII}?httpAccept=text/xml` + `X-ELS-APIKey` | ✅ **全文 XML**（路线 E，最佳底本） |
| **Wiley** | `10.1002` | `api.wiley.com/onlinelibrary/tdm/v1/articles/{DOI}` + `Wiley-TDM-Client-Token` | ✅ PDF（路线 A″） |
| **Springer / BMC** | `10.1007`、`10.1186` | `link.springer.com/content/pdf/{DOI}.pdf` | ✅ PDF（IP 授权，路线 A′） |
| **Cambridge UP** | `10.1017` | `cambridge.org/core/services/aop-cambridge-core/content/view/{PII}` | ✅ PDF（3/3，免 key） |
| BMJ / HighWire | `10.1136` | `syndication.highwire.org/content/doi/{DOI}` | ❌ 403（需机构 IP 登记） |
| Nature | `10.1038` | `nature.com/articles/{id}.pdf` | ❌ 返回 HTML（订阅文） |
| RSC | `10.1039` | 只有普通 PDF 链接 | ❌ 403 Cloudflare |
| Taylor & Francis | `10.1080` | 同上 | ❌ 403 |
| Oxford UP | `10.1093` | 同上 | ❌ 403 |
| Science / AAAS | `10.1126` | 同上 | ❌ 403 |
| ACS | `10.1021` | 同上 | ❌ 403 |
| ASM | `10.1128` | 同上 | ❌ 403 |
| SAGE | `10.1177` | 同上 | ⚠️ 连接超时 |

一句话：**真正「有 API」的只有 Elsevier 与 Wiley；Springer 和 CUP 属于「免 Cloudflare 的直连路径」；其余大社全被 CF 挡在浏览器后面。**

这张表怎么来的（遇到新出版社照此自查）：查 Crossref 的 `link` 字段——

```
https://api.crossref.org/prefixes/{前缀}/works?rows=3&select=DOI,link
```

出版社只要向 Crossref 登记过 TDM 接口，就会出现在 `link` 里。注意区分两类：**指向 `api.*` 的才是接口**（可能免 CF），指向 `.../doi/pdf/...` 的只是普通 PDF 链接，能不能下还得看 CF 与 IP 权限。

## 路线 A：JATS XML（OA）

一条命令（`--outdir` 直接给翻译工作区）：

```bat
"python" ^
  scripts\fetch_jats.py --doi 10.1186/s12950-020-00266-0 --outdir <ws>
```

它依次做四件事：

1. **DOI → PMCID**。先查 NCBI `idconv`（最准，无 key）；未命中再退 EPMC `search`、PubMed `esummary`、Unpaywall（从 `oa_locations[].url` 里挖 `PMC\d+`）。
2. 取 `.../rest/{PMCID}/fullTextXML` → `<ws>/article.xml`。若响应是 HTML 或没有 `<article>`，判定「未进入开放全文」并**退出码 3**。
3. 取 `.../rest/{PMCID}/supplementaryFiles`（ZIP，含全部插图，体积大，默认 timeout 150 s）→ 解压到 `<ws>/supp/`。
4. 按 XML 的 `<fig><label>` ↔ `<graphic xlink:href>` 配对，把图落成 `<ws>/output/figures/figN.jpg` 并写 `fig_manifest.json`（复用 `fetch_figs` 的解析与缩放策略，因此图号不会错位）。

```bat
:: 其它用法
--PMID 00000000          :: 也可从 PMID 进
--pmcid PMC0000003       :: 已知道 PMCID 时最直接
--no-supp                :: 只要正文，跳过 ZIP（网络差时用）
--json                   :: 机器可读摘要
```

退出码：`0` 成功 / `2` 找不到 PMCID（该刊可能不被 PMC 收录）/ `3` 有 PMCID 但未进入开放全文 / `4` 网络问题。**2 和 3 都直接转路线 B。**

接口偶发 5xx 或代理抖动时的手工等价命令：

```bash
curl -L -o article.xml "https://www.ebi.ac.uk/europepmc/webservices/rest/{PMCID}/fullTextXML"
```

- 解析坑（`xlink:` 命名空间、图形摘要必须剔除、`ref-list` 可能挂在 `<body>` 末尾、Science 的 Materials/Methods 常不在开放全文里）见 `parsing.md` 第 10 节与 `history.md`。
- 取图**只认 `<fig><label>` ↔ `<graphic xlink:href>` 配对**，不要按文件名排序（Wiley 转档经常乱序）。

## 路线 A′：出版方直连 PDF（Springer / BMC / CUP，2026-11-26 实测）

**Springer Nature Link 没有 Cloudflare，机构权限按出口 IP 识别**，不靠登录态——文章页会写 `Access provided by your institution`，而右上角仍是 `Log in`，就是这个意思。所以一条 HTTP 请求就够，**不需要浏览器**：

```
https://link.springer.com/content/pdf/{DOI}.pdf        # Springer（10.1007/*）
https://link.springer.com/content/pdf/{DOI}.pdf        # BMC（10.1186/*）同一套路径
```

带普通桌面 UA（`Mozilla/5.0 … Chrome/140`）+ `Accept: application/pdf`，`urllib` 即可。

实测四类全部 200 + `application/pdf`：

| 类型 | DOI | 结果 |
|---|---|---|
| Research 订阅文（无 OA 标记） | `10.1007/s00011-026-02378-4` | 7,095,784 B / 17 页 |
| 书籍 protocol 章节（页标 "preview of subscription content"） | `10.1007/7651_2024_545` | 841,397 B |
| 书章节 | `10.1007/7651_2024_575` | 660,552 B |
| OA 文（对照） | `10.1007/s00011-024-01933-1` | 2,031,979 B |

连明确标注订阅的章节也通，说明本机 IP 权限覆盖 Springer 全站（article / chapter / OA 同一套路径）。

### 剑桥大学出版社（10.1017/\*）也能直连

CUP 的 Atypon core 服务路径不在 Cloudflare 的挑战规则里，**不需要 key、不需要登录**：

```
https://www.cambridge.org/core/services/aop-cambridge-core/content/view/{PII}
```

PII 形如 `S1935789325000692`，两种拿法：Crossref 的 `link` 字段里直接带；或走 `doi.org` 的 302 从 `Location` 抠。

实测 3/3 全部 200 + `application/pdf`，含 2025–2026 新文（`10.1017/dmp.2025.69`、`10.1017/pds.2026.10556`、`10.1017/ilm.2025.10116`）。要点：带 `Referer: https://www.cambridge.org/` 更稳。

要点（通用）：

- **先直连、再浏览器。** 直连是纯 HTTP，可批量化、可脚本化；路线 B 要截图点坐标，慢且易碎。顺序反了就是白花五分钟。
- **换网络即失效。** 离开校园网 / 未连 VPN 后，同一 URL 会返回 `text/html` 登录页或 403。**先看 `content-type` 再存文件**，别把 HTML 存成 `.pdf` 再去问 pymupdf 为什么打不开。
- 直连拿到的是**出版社原版**，字节数与浏览器缓存条目一致（本次 7,095,784 对 7,095,784）。这点与 Wiley 路线 B 的「离线重打包版」不同，哈希可作校验依据。
- 书章节（`/chapter/…`、`/protocol/…`）与期刊文章共用 `/content/pdf/{DOI}.pdf`，不用换写法。
- **Nature（`10.1038/*`）不在此列**：`nature.com/articles/{id}.pdf` 实测返回 `text/html`（订阅文被导回文章页），要走浏览器。
- 校验照旧：`pymupdf` 页数 + 首页文本长度（>1000 字符说明是文字版不是扫描件）。

## 路线 A″：Wiley TDM API（纯 HTTP，绕过 Cloudflare，2026-11-26 实测）

Wiley 的**页面路径**确实被 Cloudflare 挡：`pdfdirect` / `pdf` / `epdf` 三个形态裸请求全是 `403` + `Just a moment...`。但**它家官方 TDM 接口在另一个域名，完全不经过 Cloudflare**（响应头 `server: None`）：

```
GET https://api.wiley.com/onlinelibrary/tdm/v1/articles/{DOI}
header: Wiley-TDM-Client-Token: <token>
```

一条命令：

```bat
set WILEY_TDM_TOKEN=<token>
python scripts\fetch_wiley_tdm.py --doi 10.1002/adhm.202401843 --outdir <ws>
```

2026-11-26 实测六篇、两个期刊，全部 `200 + application/pdf + %PDF-` 头：

| DOI | 期刊 | 结果 |
|---|---|---|
| `10.1002/adhm.202401843` | Adv Healthc Mater | 4,572,180 B / 23 页 |
| `10.1002/adhm.71984` | Adv Healthc Mater | 3,049,493 B / 15 页 |
| `10.1002/adhm.71910` | Adv Healthc Mater | 5,189,495 B |
| `10.1002/adhm.71968` | Adv Healthc Mater | 4,395,080 B |
| `10.1002/adma.75826` | Adv Mater | 8,171,807 B / 35 页 |
| `10.1002/adma.75347`、`75116` | Adv Mater | 4,796,950 B / 4,235,472 B |

关键校验：`adhm.202401843` 的 TDM 版本 **4,572,180 字节**，与此前用内置浏览器「离线保存」拿到的版本**字节数相同、23 页、首页文本一字不差** —— 是出版社原版，不是阅读器重打包。

要点：

- **那六个 403 属于页面路径，不能据此断言「Wiley 必须用浏览器」。** 域名不同，风控策略就不同。
- **权限按出口 IP**，与 `onlinelibrary.wiley.com` 同源。返回 403/404 时，先确认是不是离开了校园网/未连 VPN。
- **token 是唯一的门槛**：无 token 返回 `400`。实测任何非空 GUID 也能通过，说明服务端只做存在性校验；但这是对方实现松散，**正式使用请向机构图书馆或 Wiley 申请 TDM token**，别拿占位值长期跑批量。
- Wiley 条款限定 TDM 用途；在机构订阅范围内做个人研读与翻译属合理使用，**不要转发再分发**。
- 多篇之间留间隔（脚本默认 1.5 s），别并发轰炸。
- 退出码：`0` 成功 / `2` 无权限或 DOI 不存在 / `3` 返回不是 PDF / `4` 网络 / `5` 缺 token。

## 路线 B：内置浏览器（Cloudflare 站点，且没有 TDM 接口）

用 **AI agent 内置浏览器**（`mcp__browser__*` 工具）。它带着本机机构**登录态**（Wiley 那种要登录的站才用得上），且能过 Wiley 的 Cloudflare——这两点是被驱动的 Playwright/Edge 做不到的。

> Springer 走 A′（IP 直连）、Wiley 走 A″（TDM API），**都不必开浏览器**。B 只留给既没有直连、也没有 TDM 接口的 Cloudflare 站（RSC、部分 Atypon），或必须交互登录的站。

1. `browsers_list` 取 `type: "desktop"` 的 `browser_id` → `tabs_new` 打开文章页。
2. 标题停在「请稍候…」属正常，**但这时要停手告知主人、等他点掉验证再继续**；不要刷新、不要连点、不要自己闷头等。
3. 关掉遮挡：Cookie 横幅选拒绝；Wiley 的 AI Companion 侧栏点 `×`。
4. 点绿色 **PDF** 按钮 → 进入 `/doi/epdf/<DOI>`，等页码出现。
5. 点阅读器右上 **「…」** → **不要点 DOWNLOAD**。DOWNLOAD 走 Electron 下载管线，会弹 Windows 原生「另存为」，浏览器操控只能作用于页面视口，够不到系统窗口，必然要人工点一次。改点 **SAVE FOR OFFLINE READING**，全程网页内完成。
6. 从缓存导出：

```python
import shutil, pymupdf
src = r'<local-path>'
shutil.copy2(src, r'<ws>\paper.pdf')
d = pymupdf.open(r'<ws>\paper.pdf'); print(d.page_count, d.metadata.get('title'))
```

认文件：`%PDF-` 开头、`%%EOF` 结尾，大小与菜单里显示的一致。离线版由阅读器重新打包，**哈希与出版社原版不同是正常的**，校验页数和标题即可。

7. 进流水线：`run_all.py --source pdf --input paper.pdf`。
8. 只抓到 PDF 时，参考文献题名要靠 `_tmp/refs_meta.json` 补（见 SKILL.md「agent 要做的事」）。

**详细步骤、坐标、四个已知坑**（Wiley 的 `dom_cua_get_visible_dom` 必报错、PDF 页截图偶发超时、坐标随窗口尺寸变、tab 释放后要重开）见 `browser-fulltext-fetch` skill 的 `references/AI agent-内置浏览器.md`。

### B2：原生 PDF 查看器站点（没有「离线保存」菜单）

`SAVE FOR OFFLINE READING` 是 Wiley **自家定制阅读器**才有的。多数站点（Springer 的 `/content/pdf/`、Atypon 直链）用的是 **Chromium 原生 PDF 查看器**，工具栏只有下载、打印、页码，没有离线按钮。

这时**别点「Download PDF」**——那是原生下载管线，必弹 Windows 另存为。改成**直接导航到 PDF 直链**：

```
tab_goto  https://<host>/content/pdf/<DOI>.pdf
```

PDF 会在查看器里渲染（本次 Springer 显示页码 `1 / 17`），全程不触发下载框，然后照第 6 步从 `Cache_Data` 取件：条目 7,095,784 B、只有一个 `%%EOF`、17 页，与直连拿到的原版字节数相同。

判定信号：截图里出现 `1 / 17` 这类页码控件 = 已在内置查看器渲染，缓存里必有整份文件；若先弹出了「另存为」，说明点错了按钮，请主人取消后改用 `tab_goto`。

缓存会**累积旧条目**（本次同目录下还躺着上一篇 Wiley 的 `f_0000dd`），所以取件不能只看「最近修改」，必须读前 8 字节确认 `%PDF-`，再按字节数与页数对上目标论文。

## 路线 E：Elsevier 官方 API（全文 XML，最佳底本，2026-11-26 打通）

Elsevier 有和 Wiley TDM 平行的官方全文接口，**不过 Cloudflare、不必开浏览器**，而且返回**结构化全文 XML**——对翻译流水线比 PDF 更好，段数/图数/文献数可精确对齐。

```
GET https://api.elsevier.com/content/article/pii/{PII}?httpAccept=text/xml
header: X-ELS-APIKey: <key>
```

一条命令：

```bat
python scripts\fetch_elsevier.py --doi 10.1016/j.example.2026.000001 --outdir <ws>
```

它做四件事：

1. **DOI → PII**：走 `doi.org` 的 302 `Location` 抠（形如 `linkinghub.elsevier.com/retrieve/pii/S0000000000000000`），不需要 key。已知 PII 时用 `--pii` 直给。
2. 取全文 XML。**有 entitlement 时默认 view 就返回全文**，不必加 `view=FULL`。
3. 把 Elsevier 自有 **JA DTD** 转成 JATS 兼容：`section`→`sec`、`para`→`p`、`figure`→`fig`、`table`→`table-wrap`、`bib-reference`→`ref`、`cross-ref`→`xref`。**图按 `<float-anchor refid="figN"/>` 插回原段落之后**，剩下的补到文末。
4. 从 `https://ars.els-cdn.com/content/image/1-s2.0-{PII}-gr{n}_lrg.jpg` 下原图（带 `Referer` 即可，无需鉴权）。

实测 `10.1016/j.example.2026.000001`：32 节 / 127 段 / 11 图 / 5 表 / **175 条文献**，11 张图全部下成功；`parse_jats.py` 承接后产出 69 段正文 / 32 标题 / 11 图 / 5 表 / 175 文献 / 11,356 词，`figures_map` 为 1←gr1 … 11←gr11，图号全对。

**key 从哪来**：`dev.elsevier.com` 注册即得（免费）；或向机构图书馆索取。key 存 `~/.secrets/elsevier.key`，脚本三级 fallback（`--key` > 环境变量 `ELSEVIER_API_KEY` > 该文件）。**不要把 key 写进脚本正文或文档。**

坑：

- **无 key → `400`；key 无效 → `503`**（不是 401，别误判成服务故障）。
- **`httpAccept=application/pdf` 一律 `406`**：这个 API 永远只给 XML，不给 PDF。要 PDF 才需要走浏览器。
- **没有 entitlement 时，同一接口只回 `<coredata>` 题录**（约 1.8 KB，正文零字节）。响应长度就是判据：全文 800 KB 量级，题录不到 2 KB。
- 转档后 `undfig1`（图形摘要，无 `<label>`）会被 `parse_jats` 按既有规则自动跳过，属正常。

边界：key 与机构订阅绑定，离开校园网同样失效；抓下来的 XML 只用于个人研读与翻译。

## 边界

- 只抓**本来就有阅读权**的：OA，或机构订阅覆盖的刊。判定为无权限时不要硬试，转馆际互借或向作者索取。
- 不绕过付费墙、不伪造身份、不高频批量抓取（会封 IP，登录态一起废）。
- 抓下来的 PDF/XML 只用于个人研读与翻译，不再分发。

## 与其它 skill 的分工

| 需求 | 去哪 |
|---|---|
| 只要文件、不做翻译 | `browser-fulltext-fetch`（含脚本路线与内置浏览器路线） |
| 要翻译成中英对照 | 本 skill：拿到底本后进 `run_all.py` |
| 需要 PubMed 检索/综述 | `pubmed-lit-review` / `pubmed-literature-search` |
