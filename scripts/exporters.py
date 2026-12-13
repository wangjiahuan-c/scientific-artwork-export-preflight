#!/usr/bin/env python3
"""Format-specific normative artwork exporters for TIFF, PDF, and EPS.

Supports:
- TIFF: exact target DPI rendering from vector Figure, RGB / CMYK (ICC or
  black-preserving GCR) / Grayscale / RGBA, lossless LZW / Deflate / PackBits /
  uncompressed, exact ResolutionUnit=2 DPI tags, honest size checks.
- PDF: true vector PDF via matplotlib (Type 42 TrueType or Type 3 / outlines),
  RGB / CMYK / Grayscale (Ghostscript pdfwrite primary + pure-Python pypdf
  content-stream & XObject fallback), transparency preservation or flattening.
- EPS: true vector EPSF-3.0 (Type 42 TrueType, valid HiResBoundingBox),
  RGB / CMYK / Grayscale (Ghostscript eps2write primary + pure-Python PostScript
  color converter fallback), pre-flattened translucent artists.
"""
from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
import tempfile
import warnings
from pathlib import Path
from typing import Any

import numpy as np
from matplotlib.figure import Figure
from PIL import Image

try:
    from PIL import ImageCms
except Exception:  # pragma: no cover
    ImageCms = None

from inspect_runtime import discover_icc_profiles  # noqa: E402
from spec_parser import MM_PER_INCH  # noqa: E402


def find_ghostscript() -> str | None:
    for cand in ("gs", "gswin64c", "gswin32c"):
        p = shutil.which(cand)
        if p:
            return p
    return None


def rgb_array_to_cmyk_black_preserving(rgb: np.ndarray) -> np.ndarray:
    """Convert uint8 RGB (H, W, 3) -> uint8 CMYK (H, W, 4) with clean K-generation.

    Pure black (0, 0, 0) maps cleanly to (0, 0, 0, 255) (100% K, 0% CMY) and
    pure white (255, 255, 255) maps cleanly to (0, 0, 0, 0).
    """
    rf = rgb.astype(np.float32) / 255.0
    r, g, b = rf[:, :, 0], rf[:, :, 1], rf[:, :, 2]
    k = 1.0 - np.maximum(np.maximum(r, g), b)
    denom = np.where(k < 1.0 - 1e-6, 1.0 - k, 1.0)
    c = np.where(k < 1.0 - 1e-6, (1.0 - r - k) / denom, 0.0)
    m = np.where(k < 1.0 - 1e-6, (1.0 - g - k) / denom, 0.0)
    y = np.where(k < 1.0 - 1e-6, (1.0 - b - k) / denom, 0.0)
    cmyk = np.stack([c, m, y, k], axis=-1)
    return np.round(np.clip(cmyk, 0.0, 1.0) * 255.0).astype(np.uint8)


def rgb_tuple_to_cmyk(r: float, g: float, b: float) -> tuple[float, float, float, float]:
    r = max(0.0, min(1.0, r))
    g = max(0.0, min(1.0, g))
    b = max(0.0, min(1.0, b))
    k = 1.0 - max(r, g, b)
    if k >= 1.0 - 1e-6:
        return (0.0, 0.0, 0.0, 1.0)
    inv = 1.0 - k
    return ((1.0 - r - k) / inv, (1.0 - g - k) / inv, (1.0 - b - k) / inv, k)


def rgb_tuple_to_gray(r: float, g: float, b: float) -> float:
    return max(0.0, min(1.0, 0.299 * r + 0.587 * g + 0.114 * b))


def _convert_pil_rgb_to_cmyk(rgb_img: Image.Image) -> tuple[Image.Image, bytes | None, str]:
    """Convert PIL RGB Image to CMYK using ICC profile if available, else black-preserving GCR."""
    profiles = discover_icc_profiles()
    if ImageCms is not None and profiles["cmyk"]:
        cmyk_path = profiles["cmyk"][0]
        try:
            src_prof = ImageCms.createProfile("sRGB")
            dst_prof = ImageCms.getOpenProfile(cmyk_path)
            out = ImageCms.profileToProfile(
                rgb_img,
                src_prof,
                dst_prof,
                renderingIntent=ImageCms.Intent.PERCEPTUAL,
                outputMode="CMYK",
            )
            icc_bytes = Path(cmyk_path).read_bytes()
            return out, icc_bytes, f"icc:{Path(cmyk_path).name}"
        except Exception:
            pass
    cmyk_arr = rgb_array_to_cmyk_black_preserving(np.asarray(rgb_img, dtype=np.uint8))
    return Image.fromarray(cmyk_arr, mode="CMYK"), None, "gcr_black_preserving"


def _pillow_tiff_compression(comp: str | None) -> str:
    mapping = {
        "lzw": "tiff_lzw",
        "deflate": "tiff_adobe_deflate",
        "packbits": "packbits",
        "none": "raw",
        "lossless": "tiff_lzw",
        None: "tiff_lzw",
    }
    return mapping.get(comp, "tiff_lzw")


def export_tiff(fig: Figure, spec: dict[str, Any], out_path: Path) -> dict[str, Any]:
    """Render Figure directly at exact target DPI and write compliant TIFF."""
    target_dpi = float(spec["resolution"]["target_dpi"])
    color_mode = spec["color"]["effective_mode"]
    trans = spec["transparency"]
    comp_req = spec["compression"]["required"]
    max_bytes = spec["file_size"]["max_bytes"]

    w_in, h_in = [float(x) for x in fig.get_size_inches()]
    expected_w_px = int(round(w_in * target_dpi))
    expected_h_px = int(round(h_in * target_dpi))

    # Render directly from vector matplotlib Figure at exact target DPI (zero upsampling!)
    buf = io.BytesIO()
    transparent_bg = bool(trans.get("transparent_background") and not trans.get("must_flatten"))
    facecolor = "none" if transparent_bg else fig.patch.get_facecolor()

    with warnings.catch_warnings(record=True) as save_warns:
        warnings.simplefilter("always")
        fig.savefig(
            buf,
            format="png",
            dpi=target_dpi,
            facecolor=facecolor,
            edgecolor="none",
            transparent=transparent_bg,
        )
    buf.seek(0)
    rendered = Image.open(buf)
    rendered.load()

    # Exact pixel rounding reconciliation (only +/-1 px rounding tolerance from matplotlib Agg floor/ceil)
    if abs(rendered.width - expected_w_px) <= 2 and abs(rendered.height - expected_h_px) <= 2:
        if rendered.size != (expected_w_px, expected_h_px):
            # Pad or crop 1px edge seamlessly instead of resampling
            canvas = Image.new(rendered.mode, (expected_w_px, expected_h_px), (255, 255, 255, 255) if "A" in rendered.mode else (255, 255, 255))
            canvas.paste(rendered, (0, 0))
            rendered = canvas

    icc_bytes: bytes | None = None
    color_method = "direct"

    # Flatten RGBA onto opaque white unless RGBA explicitly preserved
    keep_alpha = (color_mode == "RGBA") or (transparent_bg and color_mode == "RGB")
    if rendered.mode == "RGBA" and not keep_alpha:
        white = Image.new("RGBA", rendered.size, (255, 255, 255, 255))
        flat = Image.alpha_composite(white, rendered).convert("RGB")
    elif rendered.mode != "RGBA" and keep_alpha:
        flat = rendered.convert("RGBA")
    else:
        flat = rendered.convert("RGB") if rendered.mode not in {"RGB", "RGBA", "L", "CMYK"} else rendered

    if color_mode == "CMYK":
        rgb_src = flat.convert("RGB")
        final_img, icc_bytes, color_method = _convert_pil_rgb_to_cmyk(rgb_src)
    elif color_mode == "GRAYSCALE":
        final_img = flat.convert("L")
        color_method = "luminance_l"
    elif color_mode == "RGBA" or keep_alpha:
        final_img = flat.convert("RGBA")
        color_method = "rgba"
    else:
        final_img = flat.convert("RGB")
        color_method = "rgb"

    pil_comp = _pillow_tiff_compression(comp_req)

    def _save_with_comp(comp_name: str) -> None:
        save_kwargs: dict[str, Any] = {
            "format": "TIFF",
            "dpi": (target_dpi, target_dpi),
            "compression": comp_name,
        }
        if icc_bytes and spec["color"].get("embed_icc"):
            save_kwargs["icc_profile"] = icc_bytes
        final_img.save(out_path, **save_kwargs)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    _save_with_comp(pil_comp)

    # If compression was not explicitly locked (or "lossless") and size exceeds limit, try stronger lossless compression
    chosen_comp = pil_comp
    if max_bytes and out_path.stat().st_size > max_bytes and comp_req in {None, "lossless"}:
        for alt_comp in ("tiff_adobe_deflate", "tiff_lzw"):
            if alt_comp == chosen_comp:
                continue
            tmp_path = out_path.with_suffix(".tmp.tif")
            try:
                save_kwargs = {"format": "TIFF", "dpi": (target_dpi, target_dpi), "compression": alt_comp}
                if icc_bytes and spec["color"].get("embed_icc"):
                    save_kwargs["icc_profile"] = icc_bytes
                final_img.save(tmp_path, **save_kwargs)
                if tmp_path.stat().st_size < out_path.stat().st_size:
                    tmp_path.replace(out_path)
                    chosen_comp = alt_comp
                else:
                    tmp_path.unlink(missing_ok=True)
            except Exception:
                tmp_path.unlink(missing_ok=True)

    return {
        "format": "TIFF",
        "path": str(out_path),
        "target_dpi": target_dpi,
        "pixel_size": [final_img.width, final_img.height],
        "color_mode": final_img.mode,
        "color_conversion_method": color_method,
        "compression_used": chosen_comp,
        "save_warnings": [str(w.message) for w in save_warns],
    }


def _rewrite_pdf_stream_colors(data: bytes, target_mode: str) -> bytes:
    """Pure-Python PDF content stream color operator converter (RGB/Gray -> CMYK or Gray).

    Used ONLY as fallback when Ghostscript is not installed in the runtime.
    """
    text = data.decode("latin-1")
    num = r"([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)"

    if target_mode == "CMYK":
        # Replace explicit DeviceRGB / DeviceGray colorspace declarations
        text = re.sub(r"/Device(?:RGB|Gray)\s+(cs|CS)\b", r"/DeviceCMYK \1", text)

        # Convert `r g b rg` -> `c m y k k` and `r g b RG` -> `c m y k K`
        def _repl_rgb(m: re.Match[str]) -> str:
            r, g, b = float(m.group(1)), float(m.group(2)), float(m.group(3))
            c, mm, y, k = rgb_tuple_to_cmyk(r, g, b)
            op = "k" if m.group(4) in {"rg", "sc", "scn"} else "K"
            return f"{c:.5f} {mm:.5f} {y:.5f} {k:.5f} {op}"

        text = re.sub(rf"(?<![\d.]){num}\s+{num}\s+{num}\s+(rg|RG|sc|SC|scn|SCN)\b", _repl_rgb, text)

        # Convert `gray g` -> `0 0 0 (1-gray) k` and `gray G` -> `0 0 0 (1-gray) K`
        def _repl_gray(m: re.Match[str]) -> str:
            gv = max(0.0, min(1.0, float(m.group(1))))
            k = 1.0 - gv
            op = "k" if m.group(2) == "g" else "K"
            return f"0 0 0 {k:.5f} {op}"

        text = re.sub(rf"(?<![\d.]){num}\s+(g|G)(?=\s|$)", _repl_gray, text)
    elif target_mode == "GRAYSCALE":
        text = re.sub(r"/Device(?:RGB|CMYK)\s+(cs|CS)\b", r"/DeviceGray \1", text)

        def _repl_rgb_gray(m: re.Match[str]) -> str:
            r, g, b = float(m.group(1)), float(m.group(2)), float(m.group(3))
            gv = rgb_tuple_to_gray(r, g, b)
            op = "g" if m.group(4) in {"rg", "sc", "scn"} else "G"
            return f"{gv:.5f} {op}"

        text = re.sub(rf"(?<![\d.]){num}\s+{num}\s+{num}\s+(rg|RG|sc|SC|scn|SCN)\b", _repl_rgb_gray, text)

        def _repl_cmyk_gray(m: re.Match[str]) -> str:
            c, mm, y, k = float(m.group(1)), float(m.group(2)), float(m.group(3)), float(m.group(4))
            r = (1.0 - c) * (1.0 - k)
            g = (1.0 - mm) * (1.0 - k)
            b = (1.0 - y) * (1.0 - k)
            gv = rgb_tuple_to_gray(r, g, b)
            op = "g" if m.group(5) == "k" else "G"
            return f"{gv:.5f} {op}"

        text = re.sub(rf"(?<![\d.]){num}\s+{num}\s+{num}\s+{num}\s+(k|K)\b", _repl_cmyk_gray, text)

    return text.encode("latin-1")


def _convert_pdf_color_pure_python(src_pdf: Path, dst_pdf: Path, target_mode: str) -> str:
    """Fallback vector-preserving PDF color space converter using pypdf or PyPDF2."""
    import zlib

    try:
        from pypdf import PdfReader, PdfWriter
        from pypdf.generic import DecodedStreamObject, NameObject
    except Exception:
        from PyPDF2 import PdfReader, PdfWriter  # type: ignore[no-redef]
        from PyPDF2.generic import DecodedStreamObject, NameObject  # type: ignore[no-redef]

    reader = PdfReader(str(src_pdf))
    writer = PdfWriter()
    writer.append(reader)

    visited_xobjs: set[int] = set()

    def _process_resources(resources: Any) -> None:
        if not resources:
            return
        if hasattr(resources, "get_object"):
            resources = resources.get_object()
        xobjs = resources.get("/XObject")
        if not xobjs:
            return
        if hasattr(xobjs, "get_object"):
            xobjs = xobjs.get_object()
        for key in list(xobjs.keys()):
            obj = xobjs[key]
            if hasattr(obj, "get_object"):
                obj = obj.get_object()
            if id(obj) in visited_xobjs:
                continue
            visited_xobjs.add(id(obj))
            subtype = str(obj.get("/Subtype", ""))
            if subtype == "/Form":
                try:
                    raw = obj.get_data()
                    new_data = _rewrite_pdf_stream_colors(raw, target_mode)
                    obj.set_data(new_data)
                except Exception:
                    pass
                _process_resources(obj.get("/Resources"))
            elif subtype == "/Image":
                try:
                    cs = str(obj.get("/ColorSpace", ""))
                    w = int(obj.get("/Width", 0))
                    h = int(obj.get("/Height", 0))
                    bpc = int(obj.get("/BitsPerComponent", 8))
                    if w > 0 and h > 0 and bpc == 8:
                        raw = obj.get_data()
                        if "/DeviceRGB" in cs and len(raw) == w * h * 3:
                            arr = np.frombuffer(raw, dtype=np.uint8).reshape((h, w, 3))
                            if target_mode == "CMYK":
                                out_arr = rgb_array_to_cmyk_black_preserving(arr)
                                obj[NameObject("/ColorSpace")] = NameObject("/DeviceCMYK")
                            else:
                                out_arr = np.asarray(Image.fromarray(arr, mode="RGB").convert("L"), dtype=np.uint8)
                                obj[NameObject("/ColorSpace")] = NameObject("/DeviceGray")
                            obj[NameObject("/Filter")] = NameObject("/FlateDecode")
                            obj._data = zlib.compress(out_arr.tobytes())
                            if "/DecodeParms" in obj:
                                del obj["/DecodeParms"]
                except Exception:
                    pass

    for page in writer.pages:
        contents = page.get_contents()
        if contents is not None:
            raw = contents.get_data()
            new_data = _rewrite_pdf_stream_colors(raw, target_mode)
            new_stream = DecodedStreamObject()
            new_stream.set_data(new_data)
            page[NameObject("/Contents")] = writer._add_object(new_stream)
        _process_resources(page.get("/Resources"))

    with dst_pdf.open("wb") as fh:
        writer.write(fh)
    return "pypdf_stream_rewrite"


def _run_ghostscript(gs_bin: str, args: list[str]) -> tuple[bool, str]:
    proc = subprocess.run([gs_bin, *args], capture_output=True, text=True, timeout=120, check=False)
    combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
    return proc.returncode == 0, combined.strip()


def export_pdf(fig: Figure, spec: dict[str, Any], out_path: Path) -> dict[str, Any]:
    """Export vector PDF with requested font embedding, color space, and transparency handling."""
    color_mode = spec["color"]["effective_mode"]
    trans = spec["transparency"]
    fonts = spec["fonts"]
    target_dpi = float(spec["resolution"]["target_dpi"])

    transparent_bg = bool(trans.get("transparent_background") and not trans.get("must_flatten"))
    facecolor = "none" if transparent_bg else fig.patch.get_facecolor()

    out_path.parent.mkdir(parents=True, exist_ok=True)
    gs_bin = find_ghostscript()
    postprocess_steps: list[str] = []

    with tempfile.TemporaryDirectory(prefix="s06_pdf_") as td:
        stage_pdf = Path(td) / "stage_matplotlib.pdf"
        with warnings.catch_warnings(record=True) as save_warns:
            warnings.simplefilter("always")
            fig.savefig(
                stage_pdf,
                format="pdf",
                dpi=target_dpi,
                facecolor=facecolor,
                edgecolor="none",
                transparent=transparent_bg,
            )

        current_pdf = stage_pdf

        # Optional: convert fonts to outlines if explicitly requested
        if fonts.get("outline_fonts") and gs_bin:
            outlined_pdf = Path(td) / "stage_outlined.pdf"
            ok, msg = _run_ghostscript(
                gs_bin,
                [
                    "-dSAFER",
                    "-dBATCH",
                    "-dNOPAUSE",
                    "-sDEVICE=pdfwrite",
                    "-dNoOutputFonts",
                    "-dCompatibilityLevel=1.4",
                    f"-sOutputFile={outlined_pdf}",
                    str(current_pdf),
                ],
            )
            if ok and outlined_pdf.exists():
                current_pdf = outlined_pdf
                postprocess_steps.append("gs_outline_fonts")
            else:
                postprocess_steps.append(f"gs_outline_failed:{msg[:120]}")

        # Color space conversion (CMYK or Grayscale)
        if color_mode in {"CMYK", "GRAYSCALE"}:
            color_pdf = Path(td) / f"stage_{color_mode.lower()}.pdf"
            converted = False
            if gs_bin:
                strategy = "CMYK" if color_mode == "CMYK" else "Gray"
                pcm = "/DeviceCMYK" if color_mode == "CMYK" else "/DeviceGray"
                compat = "1.3" if trans.get("must_flatten") else "1.4"
                ok, msg = _run_ghostscript(
                    gs_bin,
                    [
                        "-dSAFER",
                        "-dBATCH",
                        "-dNOPAUSE",
                        "-sDEVICE=pdfwrite",
                        f"-sColorConversionStrategy={strategy}",
                        f"-dProcessColorModel={pcm}",
                        "-dEmbedAllFonts=true",
                        "-dSubsetFonts=true",
                        "-dAutoRotatePages=/None",
                        f"-dCompatibilityLevel={compat}",
                        f"-sOutputFile={color_pdf}",
                        str(current_pdf),
                    ],
                )
                if ok and color_pdf.exists() and color_pdf.stat().st_size > 0:
                    current_pdf = color_pdf
                    converted = True
                    postprocess_steps.append(f"gs_pdfwrite_{strategy.lower()}")
                else:
                    postprocess_steps.append(f"gs_color_failed:{msg[:120]}")
            if not converted:
                try:
                    method = _convert_pdf_color_pure_python(current_pdf, color_pdf, color_mode)
                    current_pdf = color_pdf
                    postprocess_steps.append(f"{method}_{color_mode.lower()}")
                except ImportError:
                    postprocess_steps.append(f"color_conversion_unavailable_no_gs_or_pypdf_{color_mode.lower()}")

        # Clean up any leftover transparency artifacts if must_flatten is required
        if trans.get("must_flatten") and gs_bin and not any("gs_pdfwrite" in s for s in postprocess_steps):
            # Check quickly whether any ca<1/CA<1 or SMask exists in current_pdf
            if _pdf_has_residual_transparency(current_pdf):
                flat_pdf = Path(td) / "stage_flat13.pdf"
                ok, _ = _run_ghostscript(
                    gs_bin,
                    [
                        "-dSAFER",
                        "-dBATCH",
                        "-dNOPAUSE",
                        "-sDEVICE=pdfwrite",
                        "-dCompatibilityLevel=1.3",
                        "-dEmbedAllFonts=true",
                        "-dSubsetFonts=true",
                        "-dAutoRotatePages=/None",
                        f"-sOutputFile={flat_pdf}",
                        str(current_pdf),
                    ],
                )
                if ok and flat_pdf.exists() and flat_pdf.stat().st_size > 0:
                    current_pdf = flat_pdf
                    postprocess_steps.append("gs_flatten_pdf13")

        shutil.copy2(current_pdf, out_path)

    return {
        "format": "PDF",
        "path": str(out_path),
        "color_mode_requested": color_mode,
        "postprocess_steps": postprocess_steps,
        "ghostscript_available": bool(gs_bin),
        "save_warnings": [str(w.message) for w in save_warns],
    }


def _pdf_has_residual_transparency(pdf_path: Path) -> bool:
    try:
        try:
            from pypdf import PdfReader
        except Exception:
            from PyPDF2 import PdfReader  # type: ignore[no-redef]

        reader = PdfReader(str(pdf_path))
        for page in reader.pages:
            if page.get("/Group"):
                grp = page.get("/Group").get_object()
                if str(grp.get("/S", "")) == "/Transparency":
                    return True
            res = page.get("/Resources")
            if not res:
                continue
            res = res.get_object()
            egs = res.get("/ExtGState")
            if egs:
                egs = egs.get_object()
                for v in egs.values():
                    d = v.get_object()
                    for k in ("/ca", "/CA"):
                        val = d.get(k)
                        if val is not None and float(val) < 0.999:
                            return True
                    if d.get("/SMask") not in (None, "/None"):
                        return True
            xobjs = res.get("/XObject")
            if xobjs:
                xobjs = xobjs.get_object()
                for v in xobjs.values():
                    d = v.get_object()
                    if d.get("/SMask") not in (None, "/None"):
                        return True
    except Exception:
        return False
    return False


def _convert_eps_color_pure_python(src_eps: Path, dst_eps: Path, target_mode: str) -> str:
    """Fallback PostScript color operator converter for matplotlib EPS output.

    Operates strictly on `setrgbcolor` / `setgray` operators in the drawing body
    (never touches `c` which Matplotlib defines as `curveto` or embedded font dicts).
    """
    text = src_eps.read_bytes().decode("latin-1")
    num = r"([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)"

    body_idx = 0
    for marker in ("%%EndSetup", "%%EndProlog"):
        pos = text.find(marker)
        if pos != -1:
            body_idx = max(body_idx, pos + len(marker))

    head = text[:body_idx]
    body = text[body_idx:]

    if target_mode == "CMYK":
        def _repl_rgb_cmyk(m: re.Match[str]) -> str:
            r, g, b = float(m.group(1)), float(m.group(2)), float(m.group(3))
            c, mm, y, k = rgb_tuple_to_cmyk(r, g, b)
            return f"{c:.5f} {mm:.5f} {y:.5f} {k:.5f} setcmykcolor"

        def _repl_gray_cmyk(m: re.Match[str]) -> str:
            gv = max(0.0, min(1.0, float(m.group(1))))
            return f"0 0 0 {1.0 - gv:.5f} setcmykcolor"

        body = re.sub(rf"(?<![\d.]){num}\s+{num}\s+{num}\s+setrgbcolor\b", _repl_rgb_cmyk, body)
        body = re.sub(rf"(?<![\d.]){num}\s+setgray\b", _repl_gray_cmyk, body)
    elif target_mode == "GRAYSCALE":
        def _repl_rgb_gray(m: re.Match[str]) -> str:
            r, g, b = float(m.group(1)), float(m.group(2)), float(m.group(3))
            gv = rgb_tuple_to_gray(r, g, b)
            return f"{gv:.5f} setgray"

        body = re.sub(rf"(?<![\d.]){num}\s+{num}\s+{num}\s+setrgbcolor\b", _repl_rgb_gray, body)

    dst_eps.write_bytes((head + body).encode("latin-1"))
    return "ps_operator_rewrite"


def export_eps(fig: Figure, spec: dict[str, Any], out_path: Path) -> dict[str, Any]:
    """Export compliant EPSF-3.0 vector file with pre-flattened transparency and color mode."""
    color_mode = spec["color"]["effective_mode"]
    target_dpi = float(spec["resolution"]["target_dpi"])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    gs_bin = find_ghostscript()
    postprocess_steps: list[str] = []

    with tempfile.TemporaryDirectory(prefix="s06_eps_") as td:
        stage_eps = Path(td) / "stage_matplotlib.eps"
        with warnings.catch_warnings(record=True) as save_warns:
            warnings.simplefilter("always")
            fig.savefig(
                stage_eps,
                format="eps",
                dpi=target_dpi,
                facecolor=fig.patch.get_facecolor(),
                edgecolor="none",
            )

        current_eps = stage_eps

        if color_mode in {"CMYK", "GRAYSCALE"}:
            color_eps = Path(td) / f"stage_{color_mode.lower()}.eps"
            converted = False
            if gs_bin:
                strategy = "CMYK" if color_mode == "CMYK" else "Gray"
                pcm = "/DeviceCMYK" if color_mode == "CMYK" else "/DeviceGray"
                ok, msg = _run_ghostscript(
                    gs_bin,
                    [
                        "-dSAFER",
                        "-dBATCH",
                        "-dNOPAUSE",
                        "-dEPSCrop",
                        "-sDEVICE=eps2write",
                        f"-sColorConversionStrategy={strategy}",
                        f"-dProcessColorModel={pcm}",
                        f"-sOutputFile={color_eps}",
                        str(current_eps),
                    ],
                )
                if ok and color_eps.exists() and color_eps.stat().st_size > 0:
                    current_eps = color_eps
                    converted = True
                    postprocess_steps.append(f"gs_eps2write_{strategy.lower()}")
                else:
                    postprocess_steps.append(f"gs_eps_color_failed:{msg[:120]}")
            if not converted:
                method = _convert_eps_color_pure_python(current_eps, color_eps, color_mode)
                current_eps = color_eps
                postprocess_steps.append(f"{method}_{color_mode.lower()}")

        # Ensure strict Adobe EPSF-3.0 DSC %%EOF trailer (Matplotlib 3.x omits %%EOF after showpage)
        eps_bytes = current_eps.read_bytes()
        if b"%%EOF" not in eps_bytes[-512:]:
            if not eps_bytes.endswith(b"\n"):
                eps_bytes += b"\n"
            eps_bytes += b"%%EOF\n"
            current_eps.write_bytes(eps_bytes)

        shutil.copy2(current_eps, out_path)

    return {
        "format": "EPS",
        "path": str(out_path),
        "color_mode_requested": color_mode,
        "postprocess_steps": postprocess_steps,
        "ghostscript_available": bool(gs_bin),
        "save_warnings": [str(w.message) for w in save_warns],
    }


def export_figure(fig: Figure, spec: dict[str, Any], out_path: Path) -> dict[str, Any]:
    fmt = spec["format"]
    if fmt == "TIFF":
        return export_tiff(fig, spec, out_path)
    if fmt == "PDF":
        return export_pdf(fig, spec, out_path)
    if fmt == "EPS":
        return export_eps(fig, spec, out_path)
    raise ValueError(f"Unsupported export format: {fmt}. Expected TIFF, PDF, or EPS.")
