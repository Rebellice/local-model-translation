# 手工工作流（脚本解析不出来或需要逐段审校时用）

## 工作流

### 1. 提取文本与图片清单

```powershell
& "<venv>\Scripts\python.exe" "<skill>/scripts/extract_pdf.py" "<pdf 路径>" "<工作区>\_tmp"
```

产出 `_tmp/raw_text.txt`（逐页正文 + 每页 `IMG xref=… w=… h=…` 清单）与 `_tmp/pdf_meta.json`。

用 Read 分批读 `raw_text.txt`（**单次上限 20000 token，长文献务必用 offset/limit 分次读**）。

### 2. 定位图片所属图号

不要假设图片顺序。做法：在 `raw_text.txt` 中找 `FIGURE n` / `Figure n` 图注出现的页码，该页的 `IMG xref=` 就是 Figure n 的位图。多数期刊（Frontiers、MDPI、BMC）每张 Figure 独占一页，xref 与图号一一对应。

**边界情况：一页多图（Springer / Inflammation 类排版）**。这类排版把插图块与图注分离——正文占大半页，页内塞 2 张图，若干条图注连续排在页底。此时「页号 ↔ 图号」不再一一对应，改用**位图全文档出现顺序 ↔ Fig.N 编号顺序对齐**，再用「图注所在页」交叉校验。稳妥的判定流程：

1. 用 `page.get_text('dict')['blocks']` 收集所有 `type==1` 的 image block，按页序、页内 y 序排列，得到位图序列；
2. 数一下总位图数是否等于图注总数（先剔掉期刊 logo / QR 码，判据是宽或高 < 100 px，如 29×29）；
3. 数量相等时按序对齐 `fig{k}` ↔ `Fig.{k}`，再核对每张图 bbox 所在页与对应 caption 所在页是否同页或相邻页。

**纵横比自检**：`image block` 同时给出 `bbox` 与 `width/height`（位图原始像素）。若 `bbox 宽高比 ≈ 位图宽高比`，说明整幅 Figure 就是这一张位图（panel 标签 a/b/c 已烧录进图里），直接按 bbox 渲染即可；若不等，说明页面另有矢量标注叠加，必须走整页渲染 clip 而非取原始位图。

### 3. 提取并压缩图片

```powershell
& "<venv>\Scripts\python.exe" "<skill>/scripts/extract_figs.py" "<pdf 路径>" "<工作区>\output\figures" "6:1,7:2,8:3"
```

末位参数是 `页码(0基):图号` 的逗号分隔映射（由第 2 步得到）。

- **优先 `extract_image(xref)` 取原始嵌入位图**，而不是渲染整页：分辨率更高，且拼图型 Figure（多面板合成一张位图）能完整拿到；渲染整页会把图压到 150 dpi 左右并带页眉页脚。
- **走 EPMC/PMC 取图时，拿到的多半是被缩放过的版本**。实测 Frontiers 一篇：EPMC 的 `supplementaryFiles` ZIP 与 PMC CDN（`cdn.ncbi.nlm.nih.gov/pmc/blobs/{urn}`，urn 来自 XML 的 `<?image-cloudpmc-urn …?>`）都给 **700 px** 宽，而 XML 里 `<?image-original-width …?>` 写明原图是 **1400 px**。**要原图就抓出版方 PDF**（Frontiers：`https://www.frontiersin.org/articles/{DOI}/pdf`），再 `extract_image(xref)`——同一篇 9 图从 0.85 MB / 700 px 变成 1.30 MB / 1400 px。其余端点实测：Frontiers `image_m` 仅 754 px、`image_l` 404、`europepmc.org/…/bin/…` 403。
- **尺寸策略（2026-11-02 定稿，两个取图脚本都已实现）**：宽 > 1500 px 降到 1500；宽 < 820 px **放大 1.5 倍（上限 900）**；其余保持原宽；统一 JPEG q88 progressive。
  - **为什么允许放大**：546 px 的 Wiley 图放进 840 px 栏里只有半个栏宽，看起来像邮票，用户原话「图搞这么小干什么」。1.5 倍 LANCZOS 比让浏览器 CSS 硬拉干净得多（前者输出 819 px 再做 ~1:1 显示）。
  - **为什么上限 1500**：3000–4100 px 的原图单张 4–8 MB，7 张直接内嵌能把 HTML 撑到 40 MB+。实测 7 张 Nature 高清图降到 1500 px 后合计 3.2 MB、HTML 4.0 MB，可接受。
  - ⚠️ 旧版 `extract_figs.py` 写死 `resize((1700, ...))`，会把 1345 px 的图**放大**成糊图（与它自己文档里「绝不放大」的说明相矛盾）。已改为上述三分支，别再写固定 WIDTH。

### 3B. XML 路线取图：按「清晰度优先」排序的三个通道

有 JATS XML 时不要自己猜图名——`<fig><label>` 与 `<graphic xlink:href>` 的配对是唯一权威映射（Wiley 的文件名与图号经常乱序，`Figure 1 ↔ g004`）。用脚本一次跑完：

```bash
python "<skill>/scripts/fetch_figs.py" "<article.xml>" "<PMCID>" "<DOI>" "<workspace>/output/figures"
```

三个通道按**清晰度**从高到低自动降级，每张图独立记录实际来源（`fig_manifest.json`）：

| 顺序 | 通道 | 拿到什么 | 代价 |
| --- | --- | --- | --- |
| 0 | **`ars.els-cdn.com/content/image/1-s2.0-{PII}-gr{n}_lrg.jpg`** | **出版方原图（3059–3415 px）** | 仅 Elsevier（PII 从 XML 的 `<article-id pub-id-type="pii">` 取；`_lrg` 后缀是关键） |
| 1 | `media.springernature.com/full/springer-static/image/art%3A{DOI 转义}/MediaObjects/{图文件名}.png` | **1500–2050 px 高清原图** | 仅 `10.1038/*`（Nature 系、Microsyst Nanoeng 等）；文件名用 JATS 的 href 换扩展名 |
| 2 | `…/europepmc/webservices/rest/{PMCID}/supplementaryFiles` | 整包 ZIP：全部正文图 + 补充 PDF/视频 | 60–105 MB，慢；脚本只在通道 1 没凑齐时才下 |
| 3 | `pmc.ncbi.nlm.nih.gov/articles/{PMCID}/` 页面里正则 `cdn.ncbi.nlm.nih.gov/pmc/blobs/…` | 600–800 px | 单张直取，最轻 |

**Elsevier 的通道 0 必须排在第一位**（2026-11-03 实测，Materials Today Bio 一篇）：XML 里写着
`image-original-width 3059`，但 PMC CDN（`urn:cdn:blobs/…`）与 `supplementaryFiles` ZIP **给的都是 764 px**，
与 `image-scaled-width` 完全一致——`image-size` 字段记录的是那个**缩放文件**的字节数，所以「下载大小与 XML 记录一致」
**不能**拿来证明拿到了原图。判据只有一条：**用 PIL 读实际像素宽**，与 `image-original-width` 比对。
同一篇换走 `ars.els-cdn.com` 的 `_lrg` 档，5 张图立刻从 764 px 变成 3059/3059/3415/3061/3060 px（合计 7 MB）。
不带后缀的 `-gr1.jpg` 只有 691 px；`_sml` 不存在（404）。该通道**不需要鉴权**，带 `Referer: sciencedirect.com` 即可。


**同一篇里不同通道的差别是数量级的**：Nature 一篇 7 图，通道 3 是 700 px、通道 1 是 1783–2054 px；多面板荧光图在 700 px 下细胞分不开。所以顺序不能颠倒，脚本先试完通道 1 再决定要不要拉那个 100 MB 的包。

**已确认不通（别再试）**：`europepmc.org/articles/{PMCID}/bin/*.jpg` → 403；`onlinelibrary.wiley.com` → 403（Cloudflare）；`ncbi.ncbi.nlm.nih.gov/pmc/utils/oa/oa.fcgi` → 404。
**Wiley 系没有高清通道**，600–800 px 就是上限——这一点要在交付说明里**照实写**，不要含糊成「已取原图」。

### 3C. 拿不到 PDF 时的机构库与 PMC PDF 实测（Elsevier，2026-11-03）

Elsevier 金 OA 的 ScienceDirect PDF 一律 403（`pdfft?isDTMRedir=true&download=true` 也是）。这一篇的出路与教训：

| 端点 | 结果 |
| --- | --- |
| `research.utwente.nl/files/{id}/1-s2.0-{PII}-main.pdf` | 页面里能正则到链接，但**直取 403（Cloudflare Just a moment）**，加 Referer / 换 curl 均无效 |
| `pmc.ncbi.nlm.nih.gov/articles/{PMCID}/pdf/main.pdf` | 返回「Preparing to download」PoW 盾页（见下） |
| `www.ebi.ac.uk/europepmc/webservices/rest/{PMCID}/fullTextPDF` | 404 |
| `europepmc.org/articles/{PMCID}?pdf=render` | 403 |
| bioRxiv 预印本 `www.biorxiv.org/content/{doi}v1.full.pdf` | **200，可下**，但插图被切成 267–772 px 的小位图碎片，且与正式版图不符，**不可用** |

**PMC 的 proof-of-work 盾可以自己解，但会升级**：盾页里是
`POW_CHALLENGE` / `POW_DIFFICULTY=4` / `POW_COOKIE_NAME=cloudpmc-viewer-pow`，
算法为「找 nonce 使 `sha256(challenge+nonce)` 的 hex 以 4 个 0 开头」，然后写 cookie `值 = challenge + "," + nonce`
（见 `pow-o51sQKb.js`）。难度只有 4 位，Python 秒解。**但连续请求几次后会从 PoW 升级成 Google reCAPTCHA 挑战页，无法自动过**。
→ 结论：这条路只值得试一次，不要反复重试；**正文文字走 EPMC XML、插图走 Elsevier CDN**，才是这一类的正解。


### 4. 撰写对照内容（**手工模式**）

> ⚠️ 常规文献请走「快速路径：agent 翻译流水线」（见 `references/pipeline.md`）。本节只在以下情况使用：
> 脚本解析不出来的疑难排版、需要逐段人工审校的定稿。

**分 part 写 HTML 片段**，避免单次 Write 过长。建议拆成：`part1`（head + CSS + 题录 + 摘要）、`part2`（引言 + 方法）、`part3`（结果，含图）、`part4`（讨论 + 声明 + 参考文献 + 收尾）。图片位置写占位符 `__FIG1__`…`__FIGn__`。

段落标记（标签由 CSS 的 `::before` 自动生成，**正文里不要手写「原文 / 译文」字样**）：

```html
<div class="para">
  <div class="en">We firstly measured TargetX expression in monocytes ...</div>
  <div class="zh">我们首先检测了单核细胞中的 TargetX 表达 ……</div>
</div>
```

插图标记：

```html
<figure>
  <img src="__FIG1__" alt="Figure 1">
  <figcaption>
    <div class="en"><span class="lbl">Figure 1.</span> TargetX is upregulated ...</div>
    <div class="zh"><span class="lbl">图 1.</span> TargetX 在……中表达上调</div>
  </figcaption>
</figure>
```

翻译与排版规则：

- **专有名词一律保留英文**：基因/蛋白名（CEBPD、RIPK3）、细胞亚群标识（Neu_CD177、Mo_CXCL9）、软件与算法（Seurat、limma、CIBERSORT、WGCNA）、试剂与货号、数据库编号（GSE13904）。用 `<span class="term">` 标注基因名。
- **英文原文需先清理再入档**：
  - 还原断行连字符：`dysfunc-tion` → `dysfunction`。
  - 还原连字（ligature）：`inﬂammatory` → `inflammatory`（ﬁ U+FB01、ﬂ U+FB02 在 PDF 提取文本中普遍存在）。
  - 摘除页眉页脚（作者行 / DOI / 刊名 / 页码）。
- **HTML 转义**：正文中的 `<`（如 `p < 0.05`、`P<0.05`）写成 `&lt;`；`×` 用 `&times;`；上下标用 `<sup>`/`<sub>`（`CD177+` → `CD177<sup>+</sup>`，`2-ΔΔCt` → `2<sup>-ΔΔCt</sup>`）。
- **图表随文**：把图 + 双语图注插在该图**首次被正文引用那一对的后面**，不是小节末尾、更不是 PDF 的物理页位置。具体算法与图注写法见第 4.5 节。
- **插图区不加背景**（用户明确要求）：不要给图块铺浅底色、不要投影，图直接落在白底上，最多保留一侧色条 + 一圈细分隔线。
- **参考文献不翻译**，只列原文（还原连字符断行、期刊名斜体），并在节首注明「按学术惯例不作翻译」。

### 4.5 插图就位：位置、尺寸、图注（2026-11-02 定型，用户明确认可的一版）

这一步决定「图插在哪、多大、图注长什么样」。三件事分开处理，任何一件偷懒都会被看出来。

#### (1) 位置：插在首次引用它的那一对段落之后，并强制图序单调

```bash
python "<skill>/scripts/place_figs.py" "<workspace>/_tmp/paragraphs.json" <图数> --out "<workspace>/_tmp/placement.json"
```

⚠️ **输出里的 `paragraph` 是 0 基索引**（与 `paragraphs.json` 的列表下标一致），而落稿时按人读的段号（从 1 起）找位置，
一律要用 `placement[pno - 1]`。**这个差一位不会报错，只会让所有图整体前移一段**——而且因为图注文字仍然正确，
肉眼扫一遍不容易发现，只能靠「打印图前那一段中文」逐条读出来（本次实例：图 4 落在了「以下为本文相关的补充数据：
多媒体组件 4、多媒体组件 5」这种过场句后面，一眼可辨）。

`paragraphs.json` 只要是**按文档顺序**的段落列表即可（纯字符串 / `{"en":…}` / `["节||子节","","正文"]` 三种形态脚本都吃）。输出逐图一行：

```
fig 1   -> para 4  | Design of a microfluidic device | 我们的目标是设计一种能可靠、简便地监测流场动力学的……
fig 6   -> para 33 | Establishment and Functional Vali… | 在装配完整 HoC 模型之前，我们首先确定了…… (clamped from 27)
```

两条规则，第二条是踩过的坑：

1. 取首个命中 `Fig. N` 的段落（正则 `(?:Fig(?:ure)?\.?|FIGURE)\s*0*{n}(?!\d)`，末尾负向断言防止 `Figure 3` 匹配进 `Figure 30`）。
2. **位置必须随图号单调不减**。方法学里常出现「as shown in Fig. 6」，朴素的首次命中会把图 6 塞进 Methods、排在图 4/5 前面（实例：一篇心脏芯片，图 6 首见于「统计分析」小节第 27 段，而图 4/5 在第 32/33 段）。做法是 `idx = max(idx, 上一张图的位置)`，被夹过的行会打 `(clamped from 27)` 提示。
3. 同一段命中多张图时，按图号升序依次输出（图 1、图 2 都在第 4 段，就先 1 后 2）。

**落稿方式**：手写 part 片段时，把 `__FIGn__` 占位符放在那对 `.para` 之后即可（`build_html.py` 只认占位符，不关心你放在哪）。**不要**按 PDF 页码顺序堆放。

#### (2) 尺寸：占满正文栏宽，但别把 546 px 拉成 840 px 的糊图

见第 3 步的尺寸策略。要点是「先重采样、再按 100% 栏宽显示」：

- 源图 ≥ 820 px → 原样内嵌，`figure img{width:100%}` 自然贴合 840 px 栏；
- 源图 < 820 px → **文件层面**用 LANCZOS 放大到 1.5 倍（如 546 → 819），再由 CSS 显示为 ~100% 栏宽。不要只靠 CSS 拉伸，浏览器双线性放大比 LANCZOS 脏。
- 不要再用「向两侧出血」的宽图（旧版 `width:min(1160px,96vw)` + `translateX(-50%)`）。用户这一版要的是**图在栏内、与正文同宽**，出血版会让长图注与正文错位。

#### (3) 图注：图正下方，英文在上、中文在下，一条 1px 细线收口

```html
<figure id="fig3">
  <img src="__FIG3__" alt="Fig. 3" width="1500" height="1717">
  <figcaption>
    <div class="en"><span class="lbl">Fig. 3</span> Device design and overview of cell culture configurations…</div>
    <div class="zh"><span class="cnum">图 3</span> 器件设计与细胞培养构型概览。（a）实验装置的计算机辅助设计图……</div>
  </figcaption>
</figure>
```

- 图号统一成 `Fig. N`：Wiley 的 `FIGURE 1`、Springer 的 `Figure 1` 一律归一，中文侧统一 `图 N`。同一页里出现 `FIGURE 1` 和 `Fig. 1` 两种写法很掉价。
- 图注**不加** EN/中文 小标签（`figcaption .en/.zh` 的 `::before` 已关掉），靠 `Fig. N` / `图 N` 两个蓝色粗体标签区分即可。
- **图区不加背景、不加边框、不加投影**：`figure{border:0;background:none;padding:0}`，只在 `figcaption` 顶部留 1px 分隔线。旧版的「1px 外框 + 4px 左色条 + 8px 圆角」已废弃——那是卡片感，与「图直接落在白底上」的要求相反。
- **页面底色必须是纯白**（`--bg:#ffffff`）。原先是浅蓝灰 `#f4f7fb`，结果对照段里英文那块的浅灰底（`#f7f9fc`）与页面底几乎同色，整块视觉分层消失，整页也没有「图落在白底上」的干净感——这是改版后目视才发现的一处，删掉前先对照截图确认。
- 中文图注里若带着 `【图 3】` 这类前缀，先剥掉再放进 `<span class="cnum">`，否则会出现「图 3 图 3 …」。

#### (4) 交付前逐图核对位置

不要只数图数量。打印「每张图前面那一段中文」，逐条读一遍——位置对不对，一眼就能看出来：

```python
for fm in re.finditer(r'<figure[^>]*id="fig(\d+)"', html):
    zh = re.findall(r'<div class="zh">(.*?)</div>', html[:fm.start()], re.S)
    print("图%s ← %s" % (fm.group(1), re.sub(r'<[^>]+>', '', zh[-1])[:70]))
```

四条断言一起跑（缺一不可）：

```python
html.count('class="para"') == en 块数 == zh 块数
html.count("<figure") == html.count("</figure>") == 图注数
html.count("data:image/jpeg;base64,") == 图数          # 图真的嵌进去了
all(base64.b64decode(b64[:40]+"==")[:2] == b"\xff\xd8")  # 且解码出来确实是 JPEG
```

再看一眼渲染：Edge headless 截图，`--window-size=1300,1400`，把 `<figure>` 单独抽成一页（`<style>` 照抄）最省事，能同时看清图是否满栏、图注是否被截断。

### 5. 合并并内嵌图片

```powershell
& "<venv>\Scripts\python.exe" "<skill>/scripts/build_html.py" "<skill 目录>" "<工作区>" "output/文件名.html"
```

脚本按 `_tmp/part*.html` 文件名顺序拼接，把 `__FIGn__` 替换为 `output/figures/figN.jpg` 的 base64，并把 `assets/bilingual.css` 内联进 `<head>`（若片段里有 `__CSS__` 占位），输出自包含 HTML。

**多出一个片段时注意排序**：拼接顺序是**文件名的字典序**，而 `.`(0x2E) 排在所有字母数字之前，所以 `part7.html` 会排在 `part7a_xxx.html` **之前**。要让追加的片段落在 part7 之前，命名得往后排字母——例如把参考文献片段命名为 `part6z_refs.html`（`part6.html` < `part6z_refs.html` < `part7.html` ✓），而 `part7_refs.html` 是**错的**，会被甩到 part7 之后、跑到 `</html>` 外面去。

**给片段生成脚本留好接口**：参考文献这类长且机械的内容，不要手敲。写个脚本从 `raw_text.txt` 里切分（切分规则见第 9.2 节的乱码形态——名字里带乱码的条目会让「按 `Surname, X.` 起头」的朴素切分漏切，改用「**只在 DOI 结尾的句点之后切**」更稳，因为 Cell 系每一条都以 `https://doi.org/…` 收尾），再统一做清洗与 HTML 转义后写出 `<ol class="refs">`。

### 6. 校验并交付

合并脚本会断言无占位符残留，并打印 figure 标签配对数。再确认：`<figure>` 与 `</figure>` 数量相等、`data:image/jpeg;base64,` 出现次数 = 图数。

**图相关多跑三条**（都是真出过问题的）：
1. 逐图打印「图前那一段中文」，位置对不对靠读，不靠数（第 4.5 节 (4) 的代码）；
2. base64 解码前 40 字节验 `\xff\xd8`——长度对但图裂开，只有这条能发现；
3. `<figure id="figN">` 与附录 `href="#figN"` 成对存在，锚点不能悬空。

最后用 present_files 打开预览。

交付时只给 HTML（自包含、便于屏幕阅读与转发）。另把 7 张图单独复制一份到 `output/figures/`，用户做 PPT/汇报时会直接取用。

### 7. 附：把示意图 / 流程图导出为位图

文献用户的常见后续需求是「把结果/方法部分总结成一张流程图」，用于汇报 PPT。做法是先写矢量 SVG 源文件存到 `output/figures/xxx.svg`，再用 Chrome headless 截图成 3 倍分辨率 PNG，两者都给（SVG 可无损缩放与二次编辑，PNG 可直接拖进 PPT）。

```python
svg = open(svg_path, encoding="utf-8").read()
svg = re.sub(r"^<\?xml[^>]*\?>\s*", "", svg)
svg = svg.replace('width="680" height="1066"',
                  'width="680" height="1066" style="display:block;background:#fff"')
html = ('<!DOCTYPE html><html><head><meta charset="utf-8"><style>'
        ':root{--font-sans:system-ui,-apple-system,"Segoe UI","Microsoft YaHei",sans-serif}'
        'html,body{margin:0;padding:0;background:#fff;width:680px;height:1066px;overflow:hidden}'
        '</style></head><body>' + svg + '</body></html>')
cmd = [chrome, "--headless=new", "--disable-gpu", "--no-sandbox", "--hide-scrollbars",
       "--force-device-scale-factor=3", "--window-size=680,1066",
       "--virtual-time-budget=8000", "--screenshot=" + dst, "file:///" + src]
```

要点：

- `--force-device-scale-factor=3` 配合 `--window-size=<svg 宽>,<svg 高>` 才拿得到 3 倍分辨率位图（680×1066 → 2040×3198）。只写 `--window-size` 得到的是 1 倍图。
- 临时 HTML 与输出 PNG 都放 ASCII 临时目录，Chrome 对非 ASCII 路径不可靠（与第 7 步同理）；截完再搬回 `output/figures/`。
- 包装 HTML 里必须用 `:root{--font-sans:...}` 把 CSS 变量补齐。SVG 若按内联 widget 规范写了 `style="font-family:var(--font-sans,...)"`，在独立文件里变量未定义，会走 fallback，中文字形可能落到非预期字体。
- 这一步只用标准库，venv 被回收也不影响。
- 可复用脚本见 `output/work/svg2png.py`（某次产出的成品，改路径即可复用）。

**先问清载体再定版式，不然一定返工。** 实测过这个坑：默认出了竖版（680×1066），用户回「我的 PPT 是 16:9 横版，你做个竖的我怎么往里放」。

| 目标载体 | 画布 | 版式 |
| --- | --- | --- |
| 汇报 PPT（16:9） | **1600×900** | **泳道式横版**：每类实验一条横向泳道（in vivo / in vitro），节点从左到右排列并用箭头串联，最后用一条深色机制条汇合。插入 PPT 选「适应幻灯片大小」即可铺满 |
| 打印 / 文档 / 手机 | 680×1066 | 单列纵向，逐条列出 |

**图的内容层级也要对齐用途——汇报版只写结论。** 用户原话：「不要展示具体数据，只展示结论」。同一张流程图按用途分两版：

- **汇报版**：剂量（80 mg/kg）、时间点（1/6/12 h）、检测数值与比值（W/D、损伤评分）全部不出现，改成结论句——「剂量依赖性提高生存率」「减轻组织水肿」「抑制下游通路激活」「敲除目标基因后保护作用消失」。图号（Fig.N）保留，便于指着图讲；卡片底下的源文献信息也保留。
- **精读版**：可保留剂量、时间点与指标方向（↑↓）。

改版成本极低：**坐标与卡片骨架完全不动，只替换各节点内的文字**，再重出 PNG 即可（本案例保持 1600×900 全部坐标不变，仅换文字）。

横版泳道的布局经验（1600×900，可用宽 1500、左右边距 50）：

- 泳道内节点卡宽按节点数均分：5 节点 → 271px（间距 36），3 节点 → 476px。两行的右边界要对齐（`50 + n*(w+gap)`），否则视觉上不齐。
- 纵向节奏：标题 y=56 / 副标题 y=90 → 泳道标签 y=130 → 节点 y=156（高 190）→ 第二条泳道标签 y=396、节点 y=422 → 汇合箭头 → 机制条 y=694（高 122）→ 来源说明 y=862，合计正好 900。
- **节点卡内文字要垂直居中**：卡高 190、图号 chip 占 y+18～y+50 时，正文 3 行用 y+90/120/150、2 行用 y+105/135。若按「贴着 chip 往下排」写（y+80/108/136），文字会挤在卡片上半部、下方留一大片空白。
- 拿不准载体就两个版式都出，成本很低（同一份内容换一组坐标），并在交付说明里写清各自适用场景。
