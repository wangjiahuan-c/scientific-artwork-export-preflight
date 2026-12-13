# SUBMISSION — 科研绘图｜S06｜规范导出与文件检查

## 好任务

### 适用对象与场景
本 Skill（`scientific-artwork-export-preflight`）面向科研论文投稿、基金/技术报告交付场景中的**已有 Matplotlib 科研图稿规范导出与真实文件预检**任务。典型痛点包括：
1. **物理尺寸与边缘裁切冲突**：直接使用 `savefig(..., bbox_inches='tight')` 会改变文件物理尺寸导致不满足期刊单/双栏宽高要求；而不调整版面又会导致旋转刻度、长标题、色条标签或图外图例在画布边缘被裁切。
2. **多格式与印前规范差异**：期刊投稿分别要求高分辨率无损位图 **TIFF**（如 300/600 DPI、RGB/CMYK/Grayscale、LZW/Deflate/PackBits/无压缩、无 Alpha 通道）、可编辑矢量 **PDF**（保留矢量图元、TrueType Type 42 字体嵌入、禁用 Type 3 位图字体、RGB/CMYK/Grayscale 色彩空间、按要求展平或保留透明度）及 **EPS**（有效 EPSF-3.0 头与 `HiResBoundingBox`、防止 PostScript 不支持透明度导致半透明误差带变全不透明色块遮挡数据曲线）。
3. **特殊符号、中文缺字与细线失效**：无头 Linux 环境下常因字体缺失、Variable/CFF OpenType 字体在 Type 42 子集化下出现空白字形，导致希腊字母（`α/β/μ/Δ`）、数学上下标（`CO₂`、`kJ·mol⁻¹`、`°C`、`±`、`−`）或中文标签缺失；细线（`< 0.25–0.5 pt`）在印刷中容易断线。
4. **预检报告失真风险**：常见脚本直接把配置参数抄写成“实测结果”，或在低分辨率内嵌位图场景下靠改写 DPI 文件头/插值放大谎称恢复高分辨率，或声称“已验证外部商业软件兼容”。

### 典型输入与期望产出
- **典型输入**：技术要求配置文件（`<要求.json>`，声明 `file_name`、格式、物理尺寸、分辨率、颜色模式、压缩方式、字体、透明度、线宽及文件大小限制等）与提供 `make_figure()` 函数（返回 `matplotlib.figure.Figure`）的 Python 作图脚本（`<作图脚本.py>`），以及 Harbor 环境可选的 `/input/case.json`。
- **期望产出**：在 `<输出目录>` 下按契约输出严格对齐 `file_name` 的目标图稿文件（TIFF/PDF/EPS）、基于真实导出文件实测读取生成的 `preflight.json`（含每项指标的 `required`、`measured`、`pass` 与汇总 `all_pass`），以及符合平台约定的 `result.json`。

### 明确不处理的情况
- 不新增科学数据分析、不修改原始科研数据或重新设计科研图内容，严格从既有 `make_figure()` 入口出发仅做合规化导出与真实检查；
- 在未实际运行外部商业 GUI 软件（如 Adobe Illustrator、Photoshop、Acrobat、CorelDRAW）的情况下，绝不在报告中声称“已验证该软件兼容”；
- 对于脚本内嵌的低分辨率位图（如 `ax.imshow` 低像素数组），绝不通过单纯改写文件头 DPI 标签或插值放大谎称为“恢复原生高分辨率图像细节”；
- 当技术要求本身存在物理冲突或输入素材原生分辨率不足时，绝不篡改实测数据伪造 `all_pass: true`，而是如实报告实测值与失败原因。

### 为什么这个任务值得做
科研图稿在“脚本预览正常”到“期刊印前合规”之间存在大量隐蔽陷阱（物理尺寸偏差、边缘裁切、CMYK 转换失真、EPS 透明度失效、PDF Type 3/Variable/CFF 字体空白字形、细线与文件大小超限）。将这些可工程化的规范导出与独立实测预检逻辑封装成可复用 Skill，既能一次满足多格式严苛印前标准，又能通过真实文件读回校验确保交付结果可审计、零虚报。

---

## 好作品

### 入口与各模块分工
整个 Skill 包采用纯 UTF-8 文本的模块化设计，便于官方 DeepSeek Harness 中的 AI 按固定步骤调用或复用：
- **入口 `SKILL.md`**：包含合法 YAML frontmatter（`name`、`description`）、6 条不可违背红线规则、资源地图及 Phase 0–4 可执行工作流。
- **根目录快捷入口 `export_artwork.py` 与核心引擎 `scripts/export_artwork.py`**：严格遵循题目调用约定 `export_artwork.py <要求.json> <作图脚本.py> <输出目录>`（从 Skill 根目录或 `scripts/` 目录调用效果一致），自动完成规范准备、目标格式导出与真实文件预检，输出 `<file_name>` 与 `preflight.json`，并支持 `--verify-render` 将核验渲染图安全输出到 `/app/work/`（不污染 `<输出目录>`）。
- **模块化支撑脚本（`scripts/`）**：
  1. `inspect_runtime.py`（Phase 0）：探测输入目录、Python 依赖包、命令行工具（`gs`、`pdffonts`、`pdftoppm`、`pdfinfo`、`mutool`）、系统 ICC 配置文件与已安装字体。
  2. `spec_parser.py`（Phase 1）：兼容扁平/嵌套 JSON 结构、多单位换算（`mm`/`cm`/`in`/`pt`）、键名别名、精确尺寸或区间容差、压缩/色彩/字体/透明度/线宽/文件大小归一化解析。
  3. `figure_normalizer.py`（Phase 2a）：以纯 Python SFNT 表头解析优先挑选 **静态 TrueType（`glyf`、无 `CFF`/`fvar`）字体** 规避 Matplotlib Type 42 空白字形坑；逐字符核验 `FT2Font` 字形表并自动补充缺失的希腊/数学/中文回退字体；强制最小/最大字号与全图元最小线宽；对需展平透明度的图稿执行视觉保真级 Alpha 预合成（保护 `twinx`/`twiny` 透明叠加轴不被白底覆盖，并同步展平 `ScalarMappable` 色表与 `AxesImage` Alpha）；对多子图启用 `constrained_layout`（兼容色条防重叠），对超宽标题自动按词换行，并在**固定精确物理画布尺寸**下通过迭代仿射边距收缩彻底消除四边裁切；同时审计所有内嵌位图的真实原生像素尺寸与有效 DPI。
  4. `exporters.py`（Phase 2b）：
     - **TIFF**：直接从矢量 `Figure` 按目标 DPI 渲染（零插值放大），支持 RGB、CMYK（优先系统 ICC `ImageCms` 转换，否则采用纯黑保真 GCR 转换使纯黑文字映射为纯 K `(0,0,0,255)`）、Grayscale（`L`）与显式 RGBA，支持 LZW/Deflate/PackBits/无压缩并写入标准 `ResolutionUnit=2` DPI 标签；
     - **PDF**：矢量导出并嵌入 TrueType Type 42（或显式要求转曲），优先使用 Ghostscript `pdfwrite` 执行 CMYK/Grayscale 转换与 PDF 1.3 透明度兜底展平，无 Ghostscript 时自动降级为纯 Python `pypdf`/`PyPDF2` 内容流与 XObject（含内嵌位图）色彩空间转换；
     - **EPS**：输出带规范 `%%HiResBoundingBox` 与 `%%EOF` 的 EPSF-3.0 矢量图稿（Type 42 嵌入），预展平半透明图元消除 PostScript 不支持透明度告警与色块遮挡，支持 Ghostscript `eps2write` 及纯 Python PostScript 色彩操作符回退转换。
  5. `preflight_inspector.py`（Phase 2c）：独立从磁盘读回实际导出的文件，依次核验文件魔数、TIFF 标签（256/257/259/262/277/282/283/296/338）、PDF `/MediaBox` / 字体字典 / `pdffonts` / 内容流矢量与 `w` 线宽及颜色操作符 / `/ExtGState` & `/SMask` 透明度 / PyMuPDF 文本提取与图片放置有效 DPI（无 `pypdf` 时仍具备纯标准库 `zlib` 解析回退）、EPS DSC 头与边界框 / Type 42 字体 / `setlinewidth`、真实字节大小，并对实际渲染位图执行非空白检测与四边 1 像素边界裁切扫描；生成结构化 `preflight.json`，明确声明 `verified_in_external_gui_software: false` 与 `native_detail_restored_by_resampling: false`。
  6. `validate_outputs.py`（Phase 4）：校验 `<输出目录>` 洁净度、独立重读文件交叉核验 `preflight.json` 真实性（拦截篡改字节数或伪造 `all_pass`），并生成带 SHA-256 校验和的 `result.json`。
  7. `self_test.py`：隔离临时目录内的 15 项本地端到端合成回归与提交包规范自检脚本。
- **领域参考与模板（`references/`、`templates/`）**：`journal_export_specs.md`、`layout_and_glyph_troubleshooting.md`、`preflight_and_contract.md`、`preflight.schema.json`、`result.template.json`。

### 主要步骤、判断规则与跨案例复用方式
面对任意新案例，AI 只需按 `SKILL.md` 的 Phase 0–4 顺序执行：先运行 `inspect_runtime.py` 与 `spec_parser.py` 读取动态配置，再执行 `export_artwork.py <要求.json> <作图脚本.py> <输出目录> --verify-render /app/work/preview.png`，审阅 `preflight.json` 与 `/app/work/preview.png` 后运行 `validate_outputs.py --write-result --strict` 收口。所有路径、文件名、尺寸、格式、色彩与校验阈值全部由 `<要求.json>` 动态驱动，零硬编码案例。

---

## 好效果

### 实际执行过的本地验证
我们未编造任何线上基准分数，仅记录在本机（Windows 11，Python 3.12.13）实际运行并核验的结果：

1. **完整依赖环境 15 项端到端回归测试（`Matplotlib 3.11.2` + `Pillow 13.0.0` + `NumPy 2.5.5` + `pypdf 7.3.1` + `PyMuPDF 2.2` + `fontTools 4.69.1`）**：
   - **Case 1（TIFF RGB LZW 300 DPI + 裁切/符号/细线修复）**：含 0.15 pt 细线、5 pt 小字、42° 旋转长刻度、图外图例、超宽总标题及 `ΔG° (kJ·mol⁻¹)`/`10 μm`/`25 °C`/`CO₂ ± 0.5`/`−10` 特殊符号，实测导出 `88.985 × 65.024 mm`（目标 `89 × 65 mm`）、300 DPI、RGB 无 Alpha、LZW（Tag 259=5），零缺字、零裁切，`all_pass: true`；人工查看渲染预览图确认超宽标题已自动双行折行且无任何遮挡。
   - **Case 2 & 3（TIFF CMYK Deflate 600 DPI / Grayscale PackBits 300 DPI）**：均通过全项预检；并在 **Case 14** 实测确认 CMYK TIFF 中纯黑像素保留为纯 K 通道（`K ≥ 240, C/M/Y ≤ 10`）。
   - **Case 4（PDF 矢量 RGB + Type 42 + 透明度展平 + 中文/双轴 `twinx`）**：通过静态 TrueType 字体筛选规避了 Windows 下 Variable/CFF `Noto Sans SC` 导致的 PDF 空白字形问题，实测嵌入 `ArialMT` + `DejaVuSans` + `SimHei`（全部 `Type0`/`embedded: true`、`has_type3_fonts: false`）、零 PDF 透明度对象、实测 PDF 流最小线宽 `0.5 pt`、零缺字；并人工目检渲染图确认中文字形、`twinx` 蓝线与展平浅绿误差带全部清晰完整。
   - **Case 5 & 6（PDF 矢量 CMYK / Grayscale 保留透明度）**：在无 Ghostscript 本地环境下通过 `pypdf` 流与资源重写分别产出纯 `CMYK` 与纯 `GRAYSCALE`（保留 `/ExtGState` 透明度）矢量 PDF，全项通过。
   - **Case 7 & 8（EPS 矢量 RGB 含半透明色条 / EPS 矢量 CMYK）**：均产出合法 EPSF-3.0（含 `%%HiResBoundingBox` 与 `%%EOF`、Type 42 嵌入、实测最小线宽 `0.5 pt`、零 PostScript 透明度告警、准确物理尺寸与色彩操作符），全项通过。
   - **Case 9 & 10（真实性与能力边界负例验证）**：
     - Case 9（64×64 低分辨率 `ax.imshow` 位图 vs `300 DPI` 要求）：实测原生有效分辨率 `76.50 DPI < 300 DPI`，如实标记 `embedded_raster_native_dpi.pass = false`、`native_detail_restored_by_resampling = false`、`all_pass = false`；
     - Case 10（180×120 mm @ 600 DPI 无压缩 RGB TIFF vs `max_file_size_mb: 1.0`）：如实输出无压缩文件（`> 20 MB`），如实标记 `file_size.pass = false`、`all_pass = false`。
   - **Case 11（嵌套英寸 Schema + 根目录入口 + 污染/篡改拦截）**：通过 `export_artwork.py` 根入口正常运行并生成 `result.json`；`validate_outputs.py` 成功拦截输出目录夹带多余临时文件及人为篡改 `preflight.json` 字节数。
   - **Case 12 & 13（2×2 多面板 + LaTeX 数学公式 + 对数坐标 + 色条 + 高分位图 CMYK PDF）**：借助 `constrained_layout` 消除色条与相邻子图标签碰撞（人工目检渲染图确认四面板零重叠），28/28 标签完整提取，600×600 高分内嵌位图实测 `428.07 DPI ≥ 300 DPI` 且正确转换为 `DeviceCMYK`。
2. **极简依赖环境验证（仅 `Matplotlib` + `Pillow` + `NumPy`，无 `pypdf`/`PyMuPDF`/`Ghostscript`）**：
   - TIFF、PDF（自动切换至纯标准库 `zlib` 解析回退）、EPS 三种格式均正常导出并通过预检（`all_pass=True`）。
3. **提交包合规自检（Case 15）**：
   - 确认提交包 100% 为 UTF-8 纯文本文件（无二进制图片/PDF、无符号链接、无任何账号/Token/API Key），根目录 `SKILL.md` YAML frontmatter 与 `SUBMISSION.md` 三大板块齐全。

### 已知限制与仍可能失败的情况
- **本地未安装 Ghostscript / Poppler 的验证范围限制**：本机未安装 `gs`、`pdffonts`、`pdftoppm`，因此本地实际验证了 `Pillow`、`PyMuPDF`、`pypdf`、EPS DSC 解析及纯 Python PDF/EPS 色彩转换路径；Ghostscript `pdfwrite`/`eps2write`/PDF-1.3 展平/字体转曲及 `pdffonts`/`pdftoppm` 分支已按标准参数编写并集成自动探测，但在本地尚未直接执行 Ghostscript 实测（需依赖 Harbor 容器中已安装的 Ghostscript 运行）。
- **无 `pypdf` 且无 `Ghostscript` 的极端容器限制**：若运行环境同时缺少 `gs`、`pypdf` 与 `PyPDF2`，则纯矢量 PDF 无法自动转写为 CMYK/Grayscale（脚本会如实保留原始 RGB 并由预检如实报 `color_mode` 不通过）。
- **极端复杂手工定位脚本**：对于采用极端自定义硬编码坐标或外部非标准字体的 `make_figure()`，若内容物理宽度在最小允许字号下仍远超固定画布宽度，迭代边距收缩在保护坐标轴不低于画布 25% 占比的前提下可能仍有残余拥挤，此时 `preflight.json` 会如实上报边界裁切状态以供人工或 Agent 进一步排查。
