# Scientific Artwork Normative Export & Real-File Preflight (`scientific-artwork-export-preflight`)

A reusable Agent Skill for **Agentic Science Playground challenge `challenge-aa714625` (`S06｜科研绘图·规范导出与文件检查`)**.

## What This Skill Does

Guides an AI agent (or direct CLI user) to export any Matplotlib scientific figure script (`make_figure() -> matplotlib.figure.Figure`) according to a technical requirements JSON specification into compliant **TIFF**, **PDF**, or **EPS** artwork, and then independently audit the **actual generated file on disk** to produce a truthful `preflight.json` and Harbor-compliant `result.json`.

### Key Capabilities

1. **Flexible Requirement Parsing (`scripts/spec_parser.py`)**: Normalizes flat or nested JSON specs across physical units (`mm`, `cm`, `in`, `pt`), exact or min/max dimensions, DPI, embedded raster DPI, RGB/CMYK/Grayscale/RGBA color modes, TIFF compression (`LZW`, `Deflate`/`ZIP`, `PackBits`, `None`), fonts (family, min/max size, TrueType Type 42 embedding vs outlines), transparency flattening vs preservation, minimum/maximum line width, vector retention, and file size limits.
2. **Exact-Canvas Zero-Clipping Preparation (`scripts/figure_normalizer.py`)**:
   - Sets exact target physical dimensions WITHOUT `bbox_inches='tight'` distortion.
   - Iteratively fits all axes, titles, suptitles (word-wrapping overly wide titles cleanly without dropping words), rotated tick labels, colorbars, and external legends inside the fixed canvas margins.
   - Audits every character of every visible text artist against installed font `FT2Font` charmaps to prevent missing Greek, math, subscript/superscript, Unicode minus, and CJK glyphs.
   - Enforces `min_line_width_pt` across lines, spines, ticks, visible gridlines, stroked patches, legend frames/handles, collections, and annotation arrows/boxes.
   - Performs visual-preserving artist-level transparency pre-compositing (keeping `twinx`/`twiny` transparent overlays invisible rather than opaque white, flattening `ScalarMappable` colormaps and `AxesImage` alpha cleanly) so vectors stay 100% crisp and EPS never suffers solid-opaque corruption.
   - Audits true native pixel dimensions and effective DPI of embedded bitmaps (`AxesImage`/`FigureImage`) without deceptive upsampling.
3. **Format-Specific Normative Exporters (`scripts/exporters.py`)**:
   - **TIFF**: Renders directly from vector Matplotlib Figure at exact target DPI; supports RGB, CMYK (ICC profile via `ImageCms` or black-preserving GCR where `(0,0,0) -> (0,0,0,255)` pure K), Grayscale (`L`), RGBA, and lossless `LZW` / `Deflate` / `PackBits` / uncompressed (`raw`) with exact `ResolutionUnit=2` DPI metadata.
   - **PDF**: Vector PDF with embedded TrueType (`pdf.fonttype = 42`), optional font outlining, Ghostscript `pdfwrite` CMYK/Grayscale/PDF-1.3 flattening with pure-Python `pypdf` stream/XObject color-space fallback.
   - **EPS**: Valid EPSF-3.0 vector output (`ps.fonttype = 42`), pre-flattened translucent artists, Ghostscript `eps2write` CMYK/Grayscale conversion with pure-Python PostScript color-operator fallback.
4. **Independent Real-File Preflight (`scripts/preflight_inspector.py`)**:
   - Reads the real file from disk: magic bytes, TIFF tags (`256/257/259/262/277/282/283/296/338`), PDF `/MediaBox`, `/Font` dictionaries & `pdffonts`, content-stream `w`/`cm`/`Tf`/`rg`/`k`/`g`/`ExtGState`/`SMask` operators, PyMuPDF text spans & image placement bboxes, EPS DSC headers & `%%HiResBoundingBox`, and `os.stat` file size.
   - Renders the exported file to pixels (Pillow / PyMuPDF / `pdftoppm` / Ghostscript) for non-blank and 1-pixel border-clipping verification.
   - Never fabricates external GUI software compatibility claims and never claims upsampling or DPI-tag rewriting restored native bitmap resolution.

## Quick Usage

```bash
# Required runtime contract:
python3 export_artwork.py <要求.json> <作图脚本.py> <输出目录>

# Optional verification preview saved safely outside <输出目录>:
python3 scripts/export_artwork.py <要求.json> <作图脚本.py> <输出目录> \
  --verify-render /app/work/preview.png

# Validate outputs, cross-check preflight truthfulness, and emit Harbor result.json:
python3 scripts/validate_outputs.py \
  --spec-json <要求.json> \
  --output-dir <输出目录> \
  --case-json /input/case.json \
  --write-result \
  --strict
```

## Package Layout

```text
.
├── SKILL.md                                   # Skill entry point (YAML frontmatter + Phase 0–4 workflow)
├── SUBMISSION.md                              # Submission report (好任务 / 好作品 / 好效果)
├── GITHUB_URL.txt                             # Public repository reference
├── README.md                                  # Project documentation
├── LICENSE                                    # MIT License
├── export_artwork.py                          # Root-level CLI entrypoint shim
├── scripts/
│   ├── inspect_runtime.py                     # Phase 0 runtime, font, ICC & CLI tool discovery
│   ├── spec_parser.py                         # Multi-schema requirement JSON normalizer
│   ├── figure_normalizer.py                   # Figure sizing, glyph/font, linewidth, alpha & clipping fitter
│   ├── exporters.py                           # TIFF / PDF / EPS exporters (RGB / CMYK / Grayscale)
│   ├── preflight_inspector.py                 # Independent real-file preflight verifier
│   ├── export_artwork.py                      # Main export + preflight CLI
│   ├── validate_outputs.py                    # Output hygiene, cross-check & Harbor result.json builder
│   └── self_test.py                           # 12-case local regression & package audit suite
├── references/
│   ├── journal_export_specs.md                # Format technical reference (TIFF/PDF/EPS)
│   ├── layout_and_glyph_troubleshooting.md    # Clipping, Unicode/CJK glyphs & embedded raster rules
│   └── preflight_and_contract.md              # Preflight schema, honesty rules & output hygiene
└── templates/
    ├── preflight.schema.json                  # Preflight JSON Schema
    └── result.template.json                   # Harbor S06 result.json template
```
