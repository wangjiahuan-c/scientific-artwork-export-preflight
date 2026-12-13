---
name: scientific-artwork-export-preflight
description: Reusable scientific artwork normative export and real-file preflight skill for S06. Guides an AI agent to parse technical requirement JSON configs, load Matplotlib make_figure() scripts, export compliant TIFF, PDF, or EPS figures (honoring exact physical size without clipping, DPI, RGB/CMYK/Grayscale color modes, lossless compression, vector retention, TrueType Type 42 font embedding, Unicode/CJK glyph coverage, transparency flattening/preservation, minimum line width, and file size limits), audit the real exported file on disk into preflight.json, and emit a verified Harbor result.json.
---

# Scientific Artwork Normative Export & Real-File Preflight (`S06`)

Use this Skill whenever you must export an existing Matplotlib figure script (`make_figure() -> matplotlib.figure.Figure`) according to a technical requirement JSON file into publication-ready **TIFF**, **PDF**, or **EPS**, and verify the **actual generated file on disk** with a truthful `preflight.json` report and platform-standard `result.json`.

---

## Non-Negotiable Rules (Read First)

1. **Locate Skill Root & Honor All Input Files**: Discover where this Skill is mounted (`SKILL_DIR`, typically `/skills/weekly-skill` or the directory containing this `SKILL.md`). Always inspect `/input/case.json`, `/input/task.md`, `<要求.json>`, and `<作图脚本.py>` before running export. Case-specific instructions override defaults.
2. **Follow the Exact Runtime Script Contract**: Execute the export and preflight pipeline via:
   ```bash
   python3 <SKILL_DIR>/export_artwork.py <要求.json> <作图脚本.py> <输出目录>
   ```
   (Equivalent to `python3 <SKILL_DIR>/scripts/export_artwork.py ...`.) The exported artwork file MUST use the exact `file_name` specified in `<要求.json>`.
3. **Never Distort Physical Size & Never Clip Labels**:
   - NEVER use `bbox_inches='tight'` when exact physical dimensions (`width_mm`, `height_mm`, etc.) are required—doing so alters the canvas size.
   - Set exact figure dimensions and fit all axes, titles, suptitles, rotated ticks, colorbars, and external legends cleanly inside the fixed canvas margins (`scripts/figure_normalizer.py`).
4. **Never Alter Scientific Data or Redesign Scientific Content**: Enter directly from the provided `make_figure()` script. Only normalize export compliance attributes (canvas size, margin fit, font fallback/size bounds, minimum stroke width, transparency flattening when required, color space, compression).
5. **100% Real-File Preflight Truthfulness (`preflight.json`)**:
   - Every `measured` value and `pass` status in `preflight.json` MUST come from reading and parsing the actual generated file on disk (TIFF tags, PDF MediaBox/fonts/streams/ExtGState, EPS DSC/BoundingBox/operators, `os.stat`, and rendered pixel inspection).
   - `all_pass` MUST strictly equal the logical AND of all individual check `pass` booleans.
   - **No Fake External Software Claims**: Never state that the file was verified in Adobe Illustrator, Photoshop, Acrobat, or any other GUI software that was not actually executed.
   - **No Fake Native Resolution Recovery**: If `make_figure()` embeds a low-resolution raster bitmap (`ax.imshow` / `figimage`), NEVER claim that bicubic upsampling or rewriting DPI header tags restored native high-resolution detail. Report true native effective DPI honestly—and if it violates a required minimum DPI, report `pass: false` and `all_pass: false` honestly.
6. **Strict `<输出目录>` Hygiene**: Place ONLY the required deliverables in `<输出目录>` (`<file_name>`, `preflight.json`, and `result.json`, plus any additional file explicitly listed in `case.json["output_contract"]`). Save all preview PNGs, logs, and temporary files under `/app/work/`.

---

## Resource Map (`<SKILL_DIR>`)

- **Entrypoint & Core Scripts**:
  - `export_artwork.py` (root shim) / `scripts/export_artwork.py` — Main CLI matching `export_artwork.py <要求.json> <作图脚本.py> <输出目录>`; runs figure preparation, format export, and real-file preflight inspection.
  - `scripts/inspect_runtime.py` — Phase 0: scans `/input/*`, Python packages, CLI tools (`gs`, `pdffonts`, `pdftoppm`, `pdfinfo`, `mutool`), ICC profiles, and installed fonts.
  - `scripts/spec_parser.py` — Flexible multi-schema JSON requirement parser (units `mm`/`cm`/`in`/`pt`, flat & nested keys, aliases, tolerances).
  - `scripts/figure_normalizer.py` — Loads `make_figure()`, audits & injects Unicode/CJK glyph fallback fonts via `FT2Font`, clamps font sizes & minimum line widths, clears unintended vector rasterization, applies visual-preserving transparency flattening (safely preserving `twinx`/`twiny` overlays), wraps overly wide titles without dropping words, fits all content inside exact fixed physical canvas margins, and audits embedded bitmap native DPI.
  - `scripts/exporters.py` — Format-specific exporters:
    - **TIFF**: direct vector rendering at exact target DPI; RGB / CMYK (ICC or black-preserving GCR) / Grayscale / RGBA; LZW / Deflate / PackBits / uncompressed; exact TIFF DPI tags.
    - **PDF**: vector PDF (`pdf.fonttype = 42` TrueType embedding or explicit outlines); RGB / CMYK / Grayscale via Ghostscript `pdfwrite` with pure-Python `pypdf` stream/XObject fallback; transparency preservation or flattening.
    - **EPS**: EPSF-3.0 vector output (`ps.fonttype = 42`, valid `%%HiResBoundingBox` and `%%EOF`); pre-flattened translucent artists preventing solid-opaque PostScript corruption; RGB / CMYK / Grayscale via Ghostscript `eps2write` with pure-Python PostScript fallback.
  - `scripts/preflight_inspector.py` — Independent real-file preflight auditor and renderer (`Pillow`, `pypdf`, `PyMuPDF`, `pdffonts`, `pdftoppm`, `gs`).
  - `scripts/validate_outputs.py` — Phase 4 gate: checks `<输出目录>` hygiene, independently cross-checks `preflight.json` against the real file on disk, and emits Harbor-compliant `result.json`.
  - `scripts/self_test.py` — Local synthetic regression test suite & package audit.
- **References**:
  - `references/journal_export_specs.md` — TIFF/PDF/EPS technical specification matrix.
  - `references/layout_and_glyph_troubleshooting.md` — Clipping prevention, Unicode/CJK glyph coverage, `twinx` safety, and embedded raster DPI rules.
  - `references/preflight_and_contract.md` — `preflight.json` schema, truthfulness rules, and Harbor output contract.
- **Templates**:
  - `templates/preflight.schema.json` — JSON schema for `preflight.json`.
  - `templates/result.template.json` — Harbor `result.json` template for `S06`.

---

## End-to-End Execution Workflow (Phases 0–4)

### Phase 0 — Discover Runtime, Inputs & Installed Tools
Run once at the start of the task (saving output to `/app/work/`, NOT `/app/output/`):
```bash
python3 <SKILL_DIR>/scripts/inspect_runtime.py \
  --input-dir /input \
  --out /app/work/runtime_report.json
```
Confirm:
- Exact paths to `<要求.json>`, `<作图脚本.py>`, `<输出目录>` (e.g., `/app/output`), and `/input/case.json` (if present).
- Which optional CLI tools (`gs`, `pdffonts`, `pdftoppm`) and fonts (`Liberation Sans`, `DejaVu Sans`, CJK fonts) are available.

### Phase 1 — Inspect Technical Requirements & Plotting Script
Normalize and inspect `<要求.json>`:
```bash
python3 <SKILL_DIR>/scripts/spec_parser.py <要求.json>
```
Read `<作图脚本.py>` quickly to verify it exposes `make_figure()` and note any special features (CJK/Greek/math labels, `twinx`, `fill_between`/`alpha`, `imshow` embedded rasters, external legends, hairlines).

### Phase 2 — Run Normative Export & Real-File Preflight
Run the required contract command (passing `--verify-render /app/work/preview.png` so a verification bitmap is saved safely outside `<输出目录>`):
```bash
python3 <SKILL_DIR>/export_artwork.py \
  <要求.json> \
  <作图脚本.py> \
  <输出目录> \
  --verify-render /app/work/preview.png
```
This writes:
1. `<输出目录>/<file_name>` (exact target TIFF, PDF, or EPS)
2. `<输出目录>/preflight.json` (real-file measurements with `required`, `measured`, `pass`, and `all_pass`)

### Phase 3 — Inspect `preflight.json` & Rendered Preview
1. Read `<输出目录>/preflight.json` completely.
2. If a vision tool is available and `/app/work/preview.png` exists, inspect `/app/work/preview.png` visually to verify zero text clipping, zero missing/tofu glyphs, intact legends/colorbars, and clean visual fidelity.
3. **Decision rule if `all_pass` is `false`**:
   - **Fixable defect** (e.g., an unusual custom key in `<要求.json>` not yet recognized by `spec_parser.py`, or a plotting script quirk causing border ink touch or font fallback issue): inspect the failing check in `preflight.json`, apply a clean, truthful fix (NEVER falsifying measurements or faking DPI!), and re-run Phase 2.
   - **Genuine physical/input impossibility** (e.g., `make_figure()` embeds a 64×64 low-res bitmap that cannot meet `min_dpi: 300` without fake upsampling, or `compression: "none"` + high DPI + large physical size exceeds `max_file_size_mb`): DO NOT cheat or fabricate `all_pass: true`. Keep the truthful `preflight.json` (`all_pass: false`) with exact real measurements and clear failure notes.

### Phase 4 — Cross-Check Truthfulness, Verify Output Hygiene & Emit `result.json`
Run the final gate validator:
```bash
python3 <SKILL_DIR>/scripts/validate_outputs.py \
  --spec-json <要求.json> \
  --output-dir <输出目录> \
  --case-json /input/case.json \
  --write-result \
  --strict
```
(Omit `--case-json /input/case.json` if `/input/case.json` does not exist, or pass `--case-id <ID>` if the task specifies a custom case ID.)

Verify before finishing:
- `validate_outputs.py` prints `"valid": true` with `"errors": []` and `"warnings": []` and exits with code `0`;
- `<输出目录>` contains ONLY `<file_name>`, `preflight.json`, and `result.json` (plus any additional file explicitly mandated by the test prompt);
- If the test prompt specifies additional required keys in `result.json`, merge them cleanly into `<输出目录>/result.json` while keeping all measured values truthful.
