# Journal & Scientific Artwork Export Technical Reference (`S06`)

This reference documents the exact physical, color, compression, vector, font, and stroke-width rules enforced by `scripts/export_artwork.py`.

---

## 1. Physical Size & Unit Conversions

- `1 inch = 25.4 mm = 2.54 cm = 72 pt`
- Never call `fig.savefig(..., bbox_inches='tight')` when exact physical dimensions (`width_mm`, `height_mm`) are required: `bbox_inches='tight'` changes the exported page/canvas size!
- Instead, set `fig.set_size_inches(width_mm / 25.4, height_mm / 25.4, forward=True)` and run the fixed-canvas iterative margin fitter (`figure_normalizer.fit_layout_inside_fixed_canvas`) so every title, rotated tick label, colorbar, and external legend fits cleanly inside the exact canvas.

| Format | Where Physical Size Is Stored | How `preflight_inspector.py` Measures It |
|---|---|---|
| **TIFF** | Pixel dimensions (`ImageWidth`, `ImageLength`) + resolution tags (`XResolution` #282, `YResolution` #283, `ResolutionUnit` #296) | `width_mm = (px_w / dpi_x) * 25.4`, `height_mm = (px_h / dpi_y) * 25.4` |
| **PDF** | Page `/MediaBox` (in PostScript points, `1 pt = 1/72 in`) | `width_mm = (mediabox.width / 72) * 25.4` |
| **EPS** | `%%HiResBoundingBox` (preferred) or `%%BoundingBox` (in points) | `width_mm = ((urx - llx) / 72) * 25.4` |

---

## 2. TIFF Specifications

- **Resolution (DPI)**: Always render directly from the vector `matplotlib.figure.Figure` at the exact target DPI (`300`, `600`, `1200`). Never render at low DPI and interpolate/upscale, and never rewrite TIFF DPI tags to fake resolution.
- **Color Modes**:
  - `RGB`: 3 channels (`SamplesPerPixel=3`, `PhotometricInterpretation=2`), NO alpha channel. Flatten RGBA Agg output onto opaque white `(255, 255, 255)`.
  - `CMYK`: 4 channels (`SamplesPerPixel=4`, `PhotometricInterpretation=5`), NO alpha channel. Prefer ICC profile transformation (`PIL.ImageCms` sRGB → installed CMYK ICC profile) when present; otherwise use black-preserving GCR conversion where pure black `(0, 0, 0)` maps cleanly to `(0, 0, 0, 255)` (100% K ink, 0% CMY) and pure white `(255, 255, 255)` maps to `(0, 0, 0, 0)`.
  - `GRAYSCALE`: 1 channel (`mode='L'`, `PhotometricInterpretation=1`).
  - `RGBA`: Only when transparency/alpha channel is explicitly requested.
- **Compression (TIFF Tag 259)**:
  - `lzw` → `tiff_lzw` (Tag 259 = `5`, lossless — default choice when lossless compression is requested)
  - `deflate` / `zip` → `tiff_adobe_deflate` (Tag 259 = `8`, lossless)
  - `packbits` → `packbits` (Tag 259 = `32773`, lossless RLE)
  - `none` / `uncompressed` → `raw` (Tag 259 = `1`, uncompressed)
  - Never silently switch to lossy JPEG compression (`6`/`7`) when lossless is required.

---

## 3. PDF Specifications

- **Vector Retention**: Export directly through Matplotlib's PDF backend (`format='pdf'`). Clear unintended `rasterized=True` on vector lines/patches/collections when `preserve_vector` is requested. Keep genuine bitmap images (`AxesImage`) intact without deceptive upsampling.
- **Font Embedding**:
  - Default journal requirement: `matplotlib.rcParams['pdf.fonttype'] = 42` (embeds TrueType Type 42 fonts — editable, searchable, selectable, NO Type 3 bitmapped fonts).
  - If `outline_fonts: true` / `text_as_path: true` is explicitly requested: use Ghostscript `-dNoOutputFonts` (or fallback `pdf.fonttype = 3`) and document truthfully in `preflight.json`.
- **Color Space**:
  - `RGB`: native Matplotlib PDF backend.
  - `CMYK` / `GRAYSCALE`: use Ghostscript `pdfwrite` (`-sColorConversionStrategy=CMYK` / `Gray`, `-dProcessColorModel=/DeviceCMYK` / `/DeviceGray`, `-dEmbedAllFonts=true`, `-dSubsetFonts=true`, `-dAutoRotatePages=/None`). If Ghostscript is absent, fall back to pure-Python `pypdf` content-stream & XObject color-space conversion (`rg`/`RG` → `k`/`K` or `g`/`G`, Form XObjects, and RGB Image XObjects).
- **Transparency**:
  - When `transparency` must be flattened (`false`, `"flatten"`, `"none"`, `"no_alpha"`): apply visual-preserving artist-level alpha pre-compositing BEFORE export so vectors remain 100% crisp with zero `/ExtGState /ca < 1`, `/CA < 1`, `/SMask`, or `/Group /S /Transparency`. Use Ghostscript `-dCompatibilityLevel=1.3` only as a safety net if residual PDF transparency persists.
  - When transparency is explicitly allowed/preserved: do NOT flatten artists, and verify transparency state in `preflight.json`.

---

## 4. EPS Specifications

- **Structure**: Valid `%!PS-Adobe-3.0 EPSF-3.0` header, `%%BoundingBox`, `%%HiResBoundingBox`, and `%%EOF`.
- **Fonts**: `matplotlib.rcParams['ps.fonttype'] = 42`, `ps.useafm = False` so TrueType fonts (including Greek, math symbols, Unicode minus, and CJK) embed cleanly inside the EPS without `UnicodeEncodeError`.
- **Transparency Trap**: PostScript does NOT natively support alpha transparency. Without pre-flattening, Matplotlib warns and turns translucent fills (`alpha=0.25`) into solid opaque blocks that hide curves underneath. Always run visual-preserving artist-level alpha pre-compositing before EPS export so the visual appearance matches the intended translucent tint with zero warnings.
- **Color Space**: Native `RGB`; for `CMYK` / `GRAYSCALE`, use Ghostscript `eps2write` (`-dEPSCrop -sColorConversionStrategy=CMYK|Gray`) with pure-Python PostScript color operator conversion fallback (`setrgbcolor`/`c` → `setcmykcolor`/`ck` or `setgray`/`cg`).

---

## 5. Minimum Line Width (Hairline Prevention)

- Enforce `min_line_width_pt` (typically `0.25 pt` or `0.5 pt`) across ALL visible stroked artists: `Line2D`, marker edges, `Spine`, major/minor tick lines, visible gridlines, stroked `Patch` objects (skipping borderless `edgecolor='none'` patches!), legend frames/handles, `LineCollection`/`PathCollection`/`PolyCollection` with visible edges, and annotation arrows/boxes.
- Measure actual stroke widths directly from exported PDF (`w` + `cm` CTM scale on `S`/`s`/`B` stroke operators) and EPS (`setlinewidth` operators); for raster TIFF, report audited pre-rasterization artist stroke width and rendered pixel width honestly.
