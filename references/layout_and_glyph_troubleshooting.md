# Layout, Clipping, Glyph Coverage & Embedded Raster Audit Playbook (`S06`)

---

## 1. Preventing Edge Clipping While Preserving Exact Physical Dimensions

Common failure modes when exporting Matplotlib scripts to compact journal sizes (e.g., 85 mm or 89 mm single-column width):
- Rotated x-tick labels extend below `y = 0`.
- Long y-axis labels or scientific notation offset text (`1e-5`) extend left of `x = 0`.
- External legends (`bbox_to_anchor=(1.02, 1.0)`) or colorbar labels extend past `x = width`.
- Tall `fig.suptitle(...)` clips at `y = height`.

**Solution implemented in `figure_normalizer.py`**:
1. Set `fig.set_size_inches(target_w_in, target_h_in, forward=True)`.
2. Draw and measure the exact union bounding box (`fig.get_tightbbox(renderer)` unioned with every visible axes title, axis label, tick label, legend, annotation, and figure text).
3. Iteratively map all axes positions affinely inward by the measured overflow on each overflowing edge (while pulling overflowing figure-level texts and legends inward), guarding against collapsing axes below 25% of canvas span.
4. Re-verify AFTER export by rendering the actual exported file to pixels and checking the outer 1-pixel ring on all four edges (`top`, `bottom`, `left`, `right`) for edge-touching ink pixels!

---

## 2. Eliminating Missing Special Symbols & CJK Glyphs

Common missing-glyph traps in headless Linux containers:
- Script or spec requests `"Arial"` or `"Helvetica"` which are not installed on Linux; or a font lacks Greek (`α`, `β`, `γ`, `μ`, `Δ`, `σ`), math/unit symbols (`°`, `±`, `×`, `−` U+2212, `≤`, `≥`, `·`, `⁻¹`, `²`, `₂`), or CJK characters (`温度`, `吸收强度`).
- In Matplotlib, setting `text.set_fontfamily(list)` alone does NOT trigger multi-font per-glyph fallback unless the fallback list is registered in `rcParams['font.sans-serif']` / `'font.serif'` / `'font.monospace'` and the text uses the generic family (`'sans-serif'`, `'serif'`, `'monospace'`) — OR each individual font family list is backed by `rcParams`!
- **Verification rule**: Inspect every character of every visible `Text` artist via `matplotlib.ft2font.FT2Font(font_path).get_charmap()`, verify donor fonts are included in `rcParams`, capture all Matplotlib `UserWarning: Glyph ... missing` warnings during draw & save, and assert `missing_glyph_warning_count == 0`.

---

## 3. Embedded Bitmap / Raster Native Resolution Honesty Rule

When `<作图脚本.py>` embeds a bitmap via `ax.imshow(...)` or `fig.figimage(...)`:
1. Measure its **true native pixel size** `(src_w, src_h)` from `im.get_array()` and its **actual physical display size** `(disp_w_in, disp_h_in)` on the exported figure.
2. Compute true effective native DPI: `min(src_w / disp_w_in, src_h / disp_h_in)`.
3. **NEVER** upsample the array (`scipy.ndimage.zoom`, `PIL.Image.resize`) or alter the output file DPI header and claim that native high-resolution detail was restored.
4. If the requirement specifies a minimum DPI (`embedded_image_dpi` / `min_dpi`) that exceeds the source bitmap's native effective DPI, export the figure cleanly at the requested canvas settings, record `native_detail_restored_by_resampling: false`, set `embedded_raster_native_dpi.pass = false` and `all_pass = false`, and explain the native resolution shortfall honestly in `preflight.json`.

---

## 4. Twin Axes (`twinx` / `twiny`) Transparency Safety

When flattening transparency for EPS or opaque PDF:
- A secondary axes created via `ax.twinx()` has `ax2.patch.get_facecolor() == (..., 0.0)` (fully transparent).
- NEVER turn an alpha=0 overlay `ax2.patch` into opaque white — doing so paints a solid white box over `ax1`!
- Instead, set `ax2.patch.set_visible(False)` so `ax2` emits zero background rectangle and zero transparency operators while `ax1` remains completely visible.
