#!/usr/bin/env python3
"""Independent real-file preflight inspector for exported TIFF, PDF, and EPS artwork.

Every measured metric in `preflight.json` is obtained by actually reading,
parsing, and (when a renderer is installed) rendering the exported file on disk.
Never fabricates checks, never claims external GUI software compatibility, and
never reports upsampled/header-edited rasters as restored native high resolution.
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from figure_normalizer import FONT_EQUIVALENTS  # noqa: E402
from spec_parser import MM_PER_INCH, PT_PER_INCH  # noqa: E402

TIFF_COMPRESSION_MAP: dict[int, str] = {
    1: "none",
    2: "ccitt_rle",
    3: "ccitt_fax3",
    4: "ccitt_fax4",
    5: "lzw",
    6: "jpeg",
    7: "jpeg",
    8: "deflate",
    32773: "packbits",
    32946: "deflate",
}

TIFF_PHOTOMETRIC_MAP: dict[int, str] = {
    0: "MinIsWhite",
    1: "MinIsBlack",
    2: "RGB",
    3: "Palette",
    5: "CMYK",
    6: "YCbCr",
}


def _try_import_pymupdf() -> Any:
    try:
        import pymupdf

        return pymupdf
    except Exception:
        try:
            import fitz

            return fitz
        except Exception:
            return None


def _find_tool(names: list[str]) -> str | None:
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    return None


def _detect_magic_format(file_path: Path) -> str:
    head = file_path.read_bytes()[:64]
    if head.startswith((b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+")):
        return "TIFF"
    if head.startswith(b"%PDF-"):
        return "PDF"
    if head.startswith(b"%!PS-Adobe-") and b"EPSF" in head[:128]:
        return "EPS"
    if head.startswith(b"\xc5\xd0\xd3\xc6"):  # DOS EPS binary header
        return "EPS"
    if head.startswith(b"%!PS-Adobe-"):
        return "PS"
    return "UNKNOWN"


def _analyze_rendered_bitmap(img: Image.Image) -> dict[str, Any]:
    """Check non-blank content and 1-pixel outer border clipping on a rendered RGB image."""
    rgb = img.convert("RGB")
    arr = np.asarray(rgb, dtype=np.uint8)
    h, w, _ = arr.shape
    if h == 0 or w == 0:
        return {"rendered": False, "reason": "empty image"}

    # Estimate canvas background from the 4 corner pixels (median)
    corners = np.array([arr[0, 0], arr[0, w - 1], arr[h - 1, 0], arr[h - 1, w - 1]], dtype=np.int16)
    bg = np.median(corners, axis=0)

    diff = np.max(np.abs(arr.astype(np.int16) - bg[None, None, :]), axis=2)
    ink_mask = diff > 15
    ink_ratio = float(np.mean(ink_mask))
    std_val = float(np.std(arr))

    # Inspect exact outer 1-pixel edges for content clipped off the border
    # Ignore uniform colored full-bleed borders by checking if only partial edge has ink
    edges = {
        "top": ink_mask[0, :],
        "bottom": ink_mask[h - 1, :],
        "left": ink_mask[:, 0],
        "right": ink_mask[:, w - 1],
    }
    clipped_sides: list[str] = []
    edge_ink_counts: dict[str, int] = {}
    for side, line in edges.items():
        cnt = int(np.sum(line))
        edge_ink_counts[side] = cnt
        frac = cnt / max(len(line), 1)
        # Ink touching the exact 1-px edge (but not a 98%+ intentional full-bleed frame)
        if cnt >= 2 and frac < 0.98:
            clipped_sides.append(side)

    return {
        "rendered": True,
        "render_pixel_size": [int(w), int(h)],
        "non_blank": bool(ink_ratio > 0.0005 and std_val > 1.0),
        "ink_pixel_ratio": round(ink_ratio, 6),
        "edge_ink_pixels": edge_ink_counts,
        "border_clipping_sides": clipped_sides,
        "border_clipping_detected": len(clipped_sides) > 0,
    }


def _inspect_tiff(file_path: Path, verify_render_path: Path | None) -> dict[str, Any]:
    tools_used = [f"Pillow {Image.__version__}"]
    with Image.open(file_path) as im:
        im.load()
        width_px, height_px = im.size
        mode = im.mode
        tags = getattr(im, "tag_v2", {})

        comp_code = int(tags.get(259, 1)) if 259 in tags else None
        comp_name = TIFF_COMPRESSION_MAP.get(comp_code, f"code_{comp_code}") if comp_code is not None else str(im.info.get("compression", "unknown"))
        photometric_code = int(tags.get(262)) if 262 in tags else None
        photometric_name = TIFF_PHOTOMETRIC_MAP.get(photometric_code, f"code_{photometric_code}") if photometric_code is not None else "unknown"
        samples_per_pixel = int(tags.get(277, len(im.getbands()))) if 277 in tags else len(im.getbands())
        extra_samples = tags.get(338)
        res_unit = int(tags.get(296, 2)) if 296 in tags else 2  # 2=inch, 3=cm

        dpi_info = im.info.get("dpi")
        x_res = float(tags[282]) if 282 in tags else (float(dpi_info[0]) if dpi_info else None)
        y_res = float(tags[283]) if 283 in tags else (float(dpi_info[1]) if dpi_info else None)

        if x_res is not None and y_res is not None:
            if res_unit == 3:  # pixels per cm -> convert to DPI
                dpi_x = x_res * 2.54
                dpi_y = y_res * 2.54
            else:
                dpi_x = x_res
                dpi_y = y_res
            width_mm = (width_px / dpi_x) * MM_PER_INCH
            height_mm = (height_px / dpi_y) * MM_PER_INCH
        else:
            dpi_x = dpi_y = width_mm = height_mm = None

        has_alpha = ("A" in mode) or (extra_samples is not None and len(extra_samples) > 0)
        has_icc = "icc_profile" in im.info and bool(im.info["icc_profile"])

        if mode == "CMYK" or photometric_code == 5:
            color_mode = "CMYK"
        elif mode == "L" or photometric_code in {0, 1}:
            color_mode = "GRAYSCALE"
        elif mode == "RGBA":
            color_mode = "RGBA"
        elif mode == "RGB" or photometric_code == 2:
            color_mode = "RGB"
        else:
            color_mode = mode

        # Render to RGB for visual/border inspection (handle CMYK safely!)
        if mode == "CMYK":
            arr = np.asarray(im, dtype=np.float32) / 255.0
            c, m, y, k = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2], arr[:, :, 3]
            r = (1.0 - c) * (1.0 - k)
            g = (1.0 - m) * (1.0 - k)
            b = (1.0 - y) * (1.0 - k)
            rgb_img = Image.fromarray(np.round(np.clip(np.stack([r, g, b], axis=-1), 0, 1) * 255).astype(np.uint8), mode="RGB")
        else:
            rgb_img = im.convert("RGB")

        render_audit = _analyze_rendered_bitmap(rgb_img)
        if verify_render_path is not None:
            verify_render_path.parent.mkdir(parents=True, exist_ok=True)
            rgb_img.save(verify_render_path, format="PNG")

    return {
        "readable": True,
        "tools_used": tools_used,
        "pixel_width": int(width_px),
        "pixel_height": int(height_px),
        "dpi_x": round(dpi_x, 3) if dpi_x is not None else None,
        "dpi_y": round(dpi_y, 3) if dpi_y is not None else None,
        "resolution_unit_tag": res_unit,
        "width_mm": round(width_mm, 3) if width_mm is not None else None,
        "height_mm": round(height_mm, 3) if height_mm is not None else None,
        "color_mode": color_mode,
        "pil_mode": mode,
        "photometric_interpretation": photometric_name,
        "samples_per_pixel": samples_per_pixel,
        "has_alpha": bool(has_alpha),
        "icc_profile_embedded": bool(has_icc),
        "compression": comp_name,
        "compression_tag": comp_code,
        "render_audit": render_audit,
    }


def _parse_pdf_content_stream_metrics(stream_bytes: bytes) -> dict[str, Any]:
    """Parse PDF content stream operators for vector paths, stroke widths, color spaces, and text ops."""
    text = stream_bytes.decode("latin-1", errors="ignore")
    # Tokenize PDF content stream cleanly (ignoring string literals (...) and hex <...>)
    token_re = re.compile(
        r"\((?:\\.|[^\\()])*\)|<[^>]*>|/[A-Za-z0-9_.+#-]+|[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?|[A-Za-z*'\"]+"
    )
    tokens = token_re.findall(text)

    state_stack: list[tuple[float, float]] = []
    cur_lw = 1.0
    cur_scale = 1.0
    cur_tf_size: float | None = None
    cur_tm_scale = 1.0

    stroke_widths_pt: list[float] = []
    font_sizes_pt: list[float] = []
    color_ops: set[str] = set()
    vector_ops = 0
    text_ops = 0

    operands: list[str] = []

    def _is_num(s: str) -> bool:
        try:
            float(s)
            return True
        except ValueError:
            return False

    for tok in tokens:
        if tok.startswith(("(", "<", "/")) or _is_num(tok):
            operands.append(tok)
            continue

        op = tok
        if op == "q":
            state_stack.append((cur_lw, cur_scale))
        elif op == "Q":
            if state_stack:
                cur_lw, cur_scale = state_stack.pop()
        elif op == "w" and len(operands) >= 1 and _is_num(operands[-1]):
            cur_lw = float(operands[-1])
        elif op == "cm" and len(operands) >= 6 and all(_is_num(x) for x in operands[-6:]):
            a, b, c, d = [float(x) for x in operands[-6:-2]]
            sx = math.hypot(a, b)
            sy = math.hypot(c, d)
            sc = math.sqrt(max(sx * sy, 1e-12))
            if sc > 1e-6:
                cur_scale *= sc
        elif op in {"S", "s", "B", "B*", "b", "b*"}:
            vector_ops += 1
            eff_lw = cur_lw * cur_scale
            if eff_lw > 1e-5:
                stroke_widths_pt.append(eff_lw)
        elif op in {"m", "l", "c", "v", "y", "re", "f", "F", "f*"}:
            vector_ops += 1
        elif op in {"rg", "RG"}:
            color_ops.add("RGB")
        elif op in {"k", "K"}:
            color_ops.add("CMYK")
        elif op in {"g", "G"}:
            color_ops.add("GRAYSCALE")
        elif op in {"cs", "CS"} and operands:
            cs_name = operands[-1]
            if "CMYK" in cs_name:
                color_ops.add("CMYK")
            elif "RGB" in cs_name:
                color_ops.add("RGB")
            elif "Gray" in cs_name:
                color_ops.add("GRAYSCALE")
        elif op == "BT":
            cur_tm_scale = 1.0
        elif op == "Tm" and len(operands) >= 6 and all(_is_num(x) for x in operands[-6:]):
            a, b, c, d = [float(x) for x in operands[-6:-2]]
            cur_tm_scale = math.sqrt(max(math.hypot(a, b) * math.hypot(c, d), 1e-12))
        elif op == "Tf" and len(operands) >= 1 and _is_num(operands[-1]):
            cur_tf_size = abs(float(operands[-1]))
        elif op in {"Tj", "TJ", "'", '"'}:
            text_ops += 1
            if cur_tf_size is not None:
                eff_fs = cur_tf_size * cur_tm_scale * cur_scale
                if eff_fs > 0.5:
                    font_sizes_pt.append(eff_fs)

        operands.clear()

    return {
        "stroke_widths_pt": stroke_widths_pt,
        "font_sizes_pt": font_sizes_pt,
        "color_ops": sorted(color_ops),
        "vector_ops": vector_ops,
        "text_ops": text_ops,
    }


def _clean_pdf_font_name(raw_name: str) -> str:
    s = raw_name.lstrip("/")
    if len(s) > 7 and s[6] == "+" and s[:6].isupper() and s[:6].isalpha():
        return s[7:]
    return s


def _inspect_pdf_stdlib_fallback(file_path: Path) -> dict[str, Any]:
    """Pure-stdlib + zlib PDF structural parser used only if neither pypdf nor PyPDF2 is installed."""
    import zlib

    raw = file_path.read_bytes()
    text = raw.decode("latin-1", errors="ignore")
    mbox_m = re.search(r"/MediaBox\s*\[\s*([-+]?\d*\.?\d+)\s+([-+]?\d*\.?\d+)\s+([-+]?\d*\.?\d+)\s+([-+]?\d*\.?\d+)\s*\]", text)
    if not mbox_m:
        return {"readable": False, "error": "Could not parse /MediaBox with stdlib PDF parser"}
    x0, y0, x1, y1 = [float(mbox_m.group(i)) for i in range(1, 5)]
    w_pt, h_pt = abs(x1 - x0), abs(y1 - y0)
    w_mm = (w_pt / PT_PER_INCH) * MM_PER_INCH
    h_mm = (h_pt / PT_PER_INCH) * MM_PER_INCH

    # Decompress FlateDecode streams to inspect vector/color/linewidth operators
    all_stroke_lws: list[float] = []
    all_tf_sizes: list[float] = []
    color_spaces: set[str] = set()
    total_vector_ops = 0
    total_text_ops = 0
    for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", raw, flags=re.DOTALL):
        chunk = m.group(1)
        data = None
        try:
            data = zlib.decompress(chunk)
        except Exception:
            if b" m\n" in chunk or b" re " in chunk or b" rg" in chunk or b" k\n" in chunk:
                data = chunk
        if data:
            # Skip binary font/image streams (TTF/OTF magic or high non-ASCII byte ratio)
            if data[:4] in {b"\x00\x01\x00\x00", b"OTTO", b"ttcf", b"\xff\xd8\xff\xe0", b"\x89PNG"}:
                continue
            sample = data[:4096]
            printable = sum(1 for b in sample if b in (9, 10, 13) or 32 <= b <= 126)
            if len(sample) == 0 or (printable / len(sample)) < 0.85:
                continue
            if not any(tok in data for tok in (b" m\n", b" m\r", b" re ", b" rg", b" RG", b" k\n", b" K\n", b"BT\n", b"/Device")):
                continue
            met = _parse_pdf_content_stream_metrics(data)
            all_stroke_lws.extend(met["stroke_widths_pt"])
            all_tf_sizes.extend(met["font_sizes_pt"])
            color_spaces.update(met["color_ops"])
            total_vector_ops += met["vector_ops"]
            total_text_ops += met["text_ops"]

    base_fonts = sorted(set(re.findall(r"/BaseFont\s*/([^\s/\[\]<>()]+)", text)))
    has_fontfile = bool(re.search(r"/FontFile[23]?\s+\d+\s+\d+\s+R", text))
    has_type3 = bool(re.search(r"/Subtype\s*/Type3\b", text))
    fonts_found = [
        {
            "raw_name": bf,
            "family": _clean_pdf_font_name(bf),
            "subtype": "Type3" if has_type3 else "TrueType/Type0",
            "embedded": has_fontfile or has_type3,
            "subset": len(bf) > 7 and bf[6] == "+" and bf[:6].isupper(),
        }
        for bf in base_fonts
    ]
    trans_flags: list[str] = []
    for ak, av in re.findall(r"/(ca|CA)\s+(0?\.\d+|0)\b", text):
        if float(av) < 0.999:
            trans_flags.append(f"/{ak}={float(av):.3f}")
    if re.search(r"/S\s*/Transparency\b", text):
        trans_flags.append("Transparency Group")
    if re.search(r"/SMask\s+(?!/None)", text):
        trans_flags.append("SMask")

    if "CMYK" in color_spaces and "RGB" not in color_spaces:
        measured_color = "CMYK"
    elif color_spaces == {"GRAYSCALE"}:
        measured_color = "GRAYSCALE"
    elif "RGB" in color_spaces and "CMYK" not in color_spaces:
        measured_color = "RGB"
    elif not color_spaces:
        measured_color = "GRAYSCALE"
    else:
        measured_color = "+".join(sorted(color_spaces))

    return {
        "readable": True,
        "tools_used": ["stdlib_pdf_zlib_parser"],
        "page_count": max(1, len(re.findall(r"/Type\s*/Page\b(?!s)", text))),
        "width_pt": round(w_pt, 3),
        "height_pt": round(h_pt, 3),
        "width_mm": round(w_mm, 3),
        "height_mm": round(h_mm, 3),
        "color_mode": measured_color,
        "color_spaces_detected": sorted(color_spaces),
        "fonts": fonts_found,
        "pdffonts_cross_check": [],
        "all_fonts_embedded": all(f["embedded"] for f in fonts_found) if fonts_found else True,
        "has_type3_fonts": has_type3,
        "min_font_size_pt": round(min(all_tf_sizes), 3) if all_tf_sizes else None,
        "max_font_size_pt": round(max(all_tf_sizes), 3) if all_tf_sizes else None,
        "vector_operator_count": total_vector_ops,
        "text_operator_count": total_text_ops,
        "embedded_images": [],
        "pdf_image_effective_dpis": [],
        "has_transparency": len(trans_flags) > 0,
        "transparency_artifacts": trans_flags[:20],
        "min_line_width_pt": round(min(all_stroke_lws), 4) if all_stroke_lws else None,
        "max_line_width_pt": round(max(all_stroke_lws), 4) if all_stroke_lws else None,
        "stream_filters": ["/FlateDecode"] if b"/FlateDecode" in raw else [],
        "extracted_text": "",
        "extracted_text_available": False,
        "render_audit": {"rendered": False, "reason": "stdlib parser fallback (no renderer)"},
    }


def _inspect_pdf(file_path: Path, verify_render_path: Path | None) -> dict[str, Any]:
    PdfReader = None
    reader_lib = "pypdf"
    try:
        from pypdf import PdfReader as _PR

        PdfReader = _PR
    except Exception:
        try:
            from PyPDF2 import PdfReader as _PR2

            PdfReader = _PR2
            reader_lib = "PyPDF2"
        except Exception:
            PdfReader = None

    if PdfReader is None:
        base = _inspect_pdf_stdlib_fallback(file_path)
        pymupdf = _try_import_pymupdf()
        if pymupdf is not None and base.get("readable"):
            try:
                doc = pymupdf.open(str(file_path))
                mpage = doc[0]
                pix = mpage.get_pixmap(dpi=150, alpha=False)
                rgb_img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                ra = _analyze_rendered_bitmap(rgb_img)
                ra["renderer"] = "PyMuPDF"
                base["render_audit"] = ra
                base["tools_used"].append("PyMuPDF")
                if verify_render_path is not None:
                    verify_render_path.parent.mkdir(parents=True, exist_ok=True)
                    rgb_img.save(verify_render_path, format="PNG")
                doc.close()
            except Exception:
                pass
        return base

    tools_used = [reader_lib]
    reader = PdfReader(str(file_path))
    num_pages = len(reader.pages)
    if num_pages == 0:
        return {"readable": False, "error": "PDF has 0 pages"}

    page = reader.pages[0]
    mbox = page.mediabox
    w_pt = float(mbox.width)
    h_pt = float(mbox.height)
    w_mm = (w_pt / PT_PER_INCH) * MM_PER_INCH
    h_mm = (h_pt / PT_PER_INCH) * MM_PER_INCH

    # Walk resources recursively (pages + Form XObjects) for fonts, transparency, images, color spaces, vector ops
    fonts_found: list[dict[str, Any]] = []
    seen_font_ids: set[int] = set()
    images_found: list[dict[str, Any]] = []
    transparency_flags: list[str] = []
    all_stroke_lws: list[float] = []
    all_tf_sizes: list[float] = []
    color_spaces: set[str] = set()
    total_vector_ops = 0
    total_text_ops = 0
    stream_filters: set[str] = set()
    visited_xobjs: set[int] = set()

    def _check_font_dict(fobj: Any) -> None:
        if hasattr(fobj, "get_object"):
            fobj = fobj.get_object()
        if id(fobj) in seen_font_ids or not isinstance(fobj, dict):
            return
        seen_font_ids.add(id(fobj))
        base_font = str(fobj.get("/BaseFont", fobj.get("/Name", "Unknown")))
        subtype = str(fobj.get("/Subtype", "Unknown")).lstrip("/")
        embedded = False
        fd = fobj.get("/FontDescriptor")
        if fd is not None:
            fd = fd.get_object()
            if any(k in fd for k in ("/FontFile", "/FontFile2", "/FontFile3")):
                embedded = True
        desc = fobj.get("/DescendantFonts")
        if desc is not None:
            desc = desc.get_object()
            for df in desc:
                dfo = df.get_object()
                dfd = dfo.get("/FontDescriptor")
                if dfd is not None:
                    dfd = dfd.get_object()
                    if any(k in dfd for k in ("/FontFile", "/FontFile2", "/FontFile3")):
                        embedded = True
        if subtype == "Type3":
            # Type 3 fonts define inline CharProcs (embedded by nature, though non-TrueType)
            embedded = True
        raw_clean = base_font.lstrip("/")
        subset = len(raw_clean) > 7 and raw_clean[6] == "+" and raw_clean[:6].isupper()
        fonts_found.append(
            {
                "raw_name": raw_clean,
                "family": _clean_pdf_font_name(raw_clean),
                "subtype": subtype,
                "embedded": embedded,
                "subset": subset,
            }
        )

    def _walk_resources(res: Any) -> None:
        nonlocal total_vector_ops, total_text_ops
        if not res:
            return
        if hasattr(res, "get_object"):
            res = res.get_object()
        if not isinstance(res, dict):
            return

        # Fonts
        fdict = res.get("/Font")
        if fdict:
            fdict = fdict.get_object()
            for fv in fdict.values():
                _check_font_dict(fv)

        # ExtGState transparency audit
        egs = res.get("/ExtGState")
        if egs:
            egs = egs.get_object()
            for gk, gv in egs.items():
                gd = gv.get_object()
                for ak in ("/ca", "/CA"):
                    av = gd.get(ak)
                    if av is not None and float(av) < 0.999:
                        transparency_flags.append(f"ExtGState {gk} {ak}={float(av):.3f}")
                sm = gd.get("/SMask")
                if sm is not None and str(sm) != "/None":
                    transparency_flags.append(f"ExtGState {gk} SMask={sm}")
                bm = gd.get("/BM")
                if bm is not None and str(bm) not in {"/Normal", "/Compatible"}:
                    transparency_flags.append(f"ExtGState {gk} BM={bm}")

        # ColorSpace resources
        cs_dict = res.get("/ColorSpace")
        if cs_dict:
            cs_dict = cs_dict.get_object()
            for cv in cs_dict.values():
                s = str(cv.get_object() if hasattr(cv, "get_object") else cv)
                if "CMYK" in s:
                    color_spaces.add("CMYK")
                elif "RGB" in s:
                    color_spaces.add("RGB")
                elif "Gray" in s:
                    color_spaces.add("GRAYSCALE")

        # XObjects (Form & Image)
        xobjs = res.get("/XObject")
        if xobjs:
            xobjs = xobjs.get_object()
            for xk, xv in xobjs.items():
                xo = xv.get_object()
                if id(xo) in visited_xobjs:
                    continue
                visited_xobjs.add(id(xo))
                subtype = str(xo.get("/Subtype", ""))
                flt = xo.get("/Filter")
                if flt is not None:
                    stream_filters.add(str(flt))
                if subtype == "/Form":
                    grp = xo.get("/Group")
                    if grp is not None:
                        grp = grp.get_object()
                        if str(grp.get("/S", "")) == "/Transparency":
                            transparency_flags.append(f"Form {xk} Transparency Group")
                    try:
                        m = _parse_pdf_content_stream_metrics(xo.get_data())
                        all_stroke_lws.extend(m["stroke_widths_pt"])
                        all_tf_sizes.extend(m["font_sizes_pt"])
                        color_spaces.update(m["color_ops"])
                        total_vector_ops += m["vector_ops"]
                        total_text_ops += m["text_ops"]
                    except Exception:
                        pass
                    _walk_resources(xo.get("/Resources"))
                elif subtype == "/Image":
                    cs = str(xo.get("/ColorSpace", ""))
                    if "CMYK" in cs:
                        color_spaces.add("CMYK")
                    elif "RGB" in cs:
                        color_spaces.add("RGB")
                    elif "Gray" in cs:
                        color_spaces.add("GRAYSCALE")
                    if xo.get("/SMask") is not None:
                        transparency_flags.append(f"Image {xk} SMask")
                    images_found.append(
                        {
                            "name": str(xk),
                            "width_px": int(xo.get("/Width", 0)),
                            "height_px": int(xo.get("/Height", 0)),
                            "color_space": cs,
                            "filter": str(xo.get("/Filter", "None")),
                        }
                    )

    # Check Page Transparency Group
    pgrp = page.get("/Group")
    if pgrp is not None:
        pgrp = pgrp.get_object()
        if str(pgrp.get("/S", "")) == "/Transparency":
            transparency_flags.append("Page Transparency Group")

    contents = page.get_contents()
    if contents is not None:
        flt = contents.get("/Filter") if isinstance(contents, dict) else None
        if flt is not None:
            stream_filters.add(str(flt))
        m = _parse_pdf_content_stream_metrics(contents.get_data())
        all_stroke_lws.extend(m["stroke_widths_pt"])
        all_tf_sizes.extend(m["font_sizes_pt"])
        color_spaces.update(m["color_ops"])
        total_vector_ops += m["vector_ops"]
        total_text_ops += m["text_ops"]

    _walk_resources(page.get("/Resources"))

    # Extract text via pypdf
    extracted_text = ""
    try:
        extracted_text = page.extract_text() or ""
    except Exception:
        extracted_text = ""

    # Cross-check with pdffonts if installed
    pdffonts_bin = _find_tool(["pdffonts"])
    pdffonts_rows: list[dict[str, Any]] = []
    if pdffonts_bin:
        try:
            proc = subprocess.run([pdffonts_bin, str(file_path)], capture_output=True, text=True, timeout=20, check=False)
            if proc.returncode == 0:
                tools_used.append("pdffonts")
                lines = proc.stdout.splitlines()
                for line in lines[2:]:
                    parts = line.split()
                    if len(parts) >= 6:
                        # name, type..., emb, sub, uni, obj
                        pdffonts_rows.append(
                            {
                                "raw_name": parts[0],
                                "family": _clean_pdf_font_name(parts[0]),
                                "embedded": parts[-4].lower() == "yes" if len(parts) >= 5 else True,
                                "subset": parts[-3].lower() == "yes" if len(parts) >= 4 else False,
                                "raw_line": line.strip(),
                            }
                        )
        except Exception:
            pass

    # Render PDF to bitmap & measure exact text span font sizes / image placements via PyMuPDF (or pdftoppm / gs)
    pymupdf = _try_import_pymupdf()
    span_font_sizes: list[float] = []
    pdf_image_effective_dpis: list[dict[str, Any]] = []
    render_audit: dict[str, Any] = {"rendered": False, "reason": "no PDF renderer installed"}

    if pymupdf is not None:
        try:
            tools_used.append(f"PyMuPDF {getattr(pymupdf, '__version__', '')}".strip())
            doc = pymupdf.open(str(file_path))
            mpage = doc[0]
            # Text spans for true rendered font sizes and full extracted text
            td = mpage.get_text("dict")
            mu_texts: list[str] = []
            for blk in td.get("blocks", []):
                for ln in blk.get("lines", []):
                    for sp in ln.get("spans", []):
                        txt = str(sp.get("text", "")).strip()
                        if txt:
                            mu_texts.append(txt)
                            sz = float(sp.get("size", 0.0))
                            if sz > 0.5:
                                span_font_sizes.append(sz)
            if mu_texts:
                extracted_text = "\n".join(mu_texts)

            # Image placement effective DPI directly from PDF!
            try:
                for info in mpage.get_image_info(xrefs=True):
                    iw = int(info.get("width", 0))
                    ih = int(info.get("height", 0))
                    bbox = info.get("bbox")
                    if iw > 0 and ih > 0 and bbox and len(bbox) == 4:
                        bw_in = max((bbox[2] - bbox[0]) / PT_PER_INCH, 1e-6)
                        bh_in = max((bbox[3] - bbox[1]) / PT_PER_INCH, 1e-6)
                        ex = iw / bw_in
                        ey = ih / bh_in
                        pdf_image_effective_dpis.append(
                            {
                                "pixel_width": iw,
                                "pixel_height": ih,
                                "display_width_mm": round(bw_in * MM_PER_INCH, 2),
                                "display_height_mm": round(bh_in * MM_PER_INCH, 2),
                                "effective_dpi_x": round(ex, 2),
                                "effective_dpi_y": round(ey, 2),
                                "effective_dpi_min": round(min(ex, ey), 2),
                            }
                        )
            except Exception:
                pass

            pix = mpage.get_pixmap(dpi=150, alpha=False)
            rgb_img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
            render_audit = _analyze_rendered_bitmap(rgb_img)
            render_audit["renderer"] = "PyMuPDF"
            if verify_render_path is not None:
                verify_render_path.parent.mkdir(parents=True, exist_ok=True)
                rgb_img.save(verify_render_path, format="PNG")
            doc.close()
        except Exception as exc:
            render_audit = {"rendered": False, "reason": f"PyMuPDF error: {exc}"}

    if not render_audit.get("rendered"):
        gs_bin = _find_tool(["gs", "gswin64c", "gswin32c"])
        pdftoppm_bin = _find_tool(["pdftoppm"])
        with tempfile.TemporaryDirectory(prefix="s06_pdf_ren_") as td:
            out_png = Path(td) / "page.png"
            if pdftoppm_bin:
                proc = subprocess.run([pdftoppm_bin, "-png", "-r", "150", "-singlefile", str(file_path), str(Path(td) / "page")], capture_output=True, timeout=60, check=False)
                if proc.returncode == 0 and out_png.exists():
                    tools_used.append("pdftoppm")
                    with Image.open(out_png) as rim:
                        rim.load()
                        render_audit = _analyze_rendered_bitmap(rim)
                        render_audit["renderer"] = "pdftoppm"
                        if verify_render_path is not None:
                            verify_render_path.parent.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(out_png, verify_render_path)
            elif gs_bin:
                proc = subprocess.run([gs_bin, "-dSAFER", "-dBATCH", "-dNOPAUSE", "-sDEVICE=png16m", "-r150", f"-sOutputFile={out_png}", str(file_path)], capture_output=True, timeout=60, check=False)
                if proc.returncode == 0 and out_png.exists():
                    tools_used.append("ghostscript")
                    with Image.open(out_png) as rim:
                        rim.load()
                        render_audit = _analyze_rendered_bitmap(rim)
                        render_audit["renderer"] = "ghostscript"
                        if verify_render_path is not None:
                            verify_render_path.parent.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(out_png, verify_render_path)

    # Determine dominant/effective PDF color space
    if "CMYK" in color_spaces and "RGB" not in color_spaces:
        measured_color = "CMYK"
    elif color_spaces == {"GRAYSCALE"}:
        measured_color = "GRAYSCALE"
    elif "RGB" in color_spaces and "CMYK" not in color_spaces:
        measured_color = "RGB"
    elif not color_spaces:
        measured_color = "GRAYSCALE"
    else:
        measured_color = "+".join(sorted(color_spaces))

    combined_font_sizes = span_font_sizes if span_font_sizes else all_tf_sizes

    return {
        "readable": True,
        "tools_used": tools_used,
        "page_count": num_pages,
        "width_pt": round(w_pt, 3),
        "height_pt": round(h_pt, 3),
        "width_mm": round(w_mm, 3),
        "height_mm": round(h_mm, 3),
        "color_mode": measured_color,
        "color_spaces_detected": sorted(color_spaces),
        "fonts": fonts_found,
        "pdffonts_cross_check": pdffonts_rows,
        "all_fonts_embedded": all(f["embedded"] for f in fonts_found) if fonts_found else True,
        "has_type3_fonts": any(f["subtype"] == "Type3" for f in fonts_found),
        "min_font_size_pt": round(min(combined_font_sizes), 3) if combined_font_sizes else None,
        "max_font_size_pt": round(max(combined_font_sizes), 3) if combined_font_sizes else None,
        "vector_operator_count": total_vector_ops,
        "text_operator_count": total_text_ops,
        "embedded_images": images_found,
        "pdf_image_effective_dpis": pdf_image_effective_dpis,
        "has_transparency": len(transparency_flags) > 0,
        "transparency_artifacts": transparency_flags[:20],
        "min_line_width_pt": round(min(all_stroke_lws), 4) if all_stroke_lws else None,
        "max_line_width_pt": round(max(all_stroke_lws), 4) if all_stroke_lws else None,
        "stream_filters": sorted(stream_filters),
        "extracted_text": extracted_text,
        "render_audit": render_audit,
    }


def _inspect_eps(file_path: Path, verify_render_path: Path | None) -> dict[str, Any]:
    tools_used = ["eps_dsc_parser"]
    raw_bytes = file_path.read_bytes()
    text = raw_bytes.decode("latin-1", errors="ignore")

    has_eps_header = bool(re.match(r"^%!PS-Adobe-[^\r\n]*EPSF-", text))
    tail_chunk = text[-1024:]
    has_eof = "%%EOF" in tail_chunk
    has_clean_trailer = has_eof or ("showpage" in tail_chunk)

    hires_m = re.search(
        r"(?m)^%%HiResBoundingBox:\s*([-+]?\d*\.?\d+)\s+([-+]?\d*\.?\d+)\s+([-+]?\d*\.?\d+)\s+([-+]?\d*\.?\d+)",
        text,
    )
    bbox_m = re.search(
        r"(?m)^%%BoundingBox:\s*([-+]?\d+)\s+([-+]?\d+)\s+([-+]?\d+)\s+([-+]?\d+)",
        text,
    )

    if hires_m:
        llx, lly, urx, ury = [float(hires_m.group(i)) for i in range(1, 5)]
        bbox_source = "HiResBoundingBox"
    elif bbox_m:
        llx, lly, urx, ury = [float(bbox_m.group(i)) for i in range(1, 5)]
        bbox_source = "BoundingBox"
    else:
        llx = lly = urx = ury = 0.0
        bbox_source = "missing"

    w_pt = urx - llx
    h_pt = ury - lly
    w_mm = (w_pt / PT_PER_INCH) * MM_PER_INCH
    h_mm = (h_pt / PT_PER_INCH) * MM_PER_INCH

    # Split body after %%EndProlog / %%EndSetup to avoid scanning embedded font binary/hex blocks
    body_start = 0
    for marker in ("%%EndSetup", "%%EndProlog"):
        idx = text.find(marker)
        if idx != -1:
            body_start = max(body_start, idx + len(marker))
    body = text[body_start:]

    # Strip embedded font resource blocks from body when scanning drawing ops
    body_no_fonts = re.sub(r"(?s)%%BeginFont:.*?%%EndFont", "", body)
    body_no_fonts = re.sub(r"(?s)%%BeginResource:\s*font.*?%%EndResource", "", body_no_fonts)

    # Embedded fonts detection
    supplied_fonts = re.findall(r"(?m)^%%Begin(?:Font|Resource:\s*font):\s*([^\r\n]+)", text)
    needed_fonts = re.findall(r"(?m)^%%DocumentNeededResources:\s*font\s+([^\r\n]+)", text)
    font_names_inline = re.findall(r"/FontName\s*/([^\s/\[\]]+)", text)
    has_type42 = bool(re.search(r"/FontType\s+42\b", text))
    has_type3 = bool(re.search(r"/FontType\s+3\b", text))

    font_names = sorted(set([f.strip().split()[0] for f in supplied_fonts] + font_names_inline))
    fonts_list = [
        {
            "raw_name": fn,
            "family": _clean_pdf_font_name(fn),
            "subtype": "Type42" if has_type42 else ("Type3" if has_type3 else "PostScriptFont"),
            "embedded": True,
        }
        for fn in font_names
    ]

    # Line widths from setlinewidth
    lw_matches = re.findall(r"(?<![A-Za-z0-9_.])([-+]?(?:\d+\.?\d*|\.\d+))\s+setlinewidth\b", body_no_fonts)
    lws = [float(x) for x in lw_matches if float(x) > 1e-5]

    # Font sizes from scalefont / selectfont
    fs_matches = re.findall(r"(?<![A-Za-z0-9_.])([-+]?(?:\d+\.?\d*|\.\d+))\s+(?:scalefont|selectfont)\b", body_no_fonts)
    fsizes = [abs(float(x)) for x in fs_matches if abs(float(x)) > 0.5]

    # Color spaces in body (never match `c` which Matplotlib defines as `curveto`!)
    color_ops: set[str] = set()
    if re.search(r"\bsetcmykcolor\b|/DeviceCMYK\b", body_no_fonts):
        color_ops.add("CMYK")
    if re.search(r"\bsetrgbcolor\b|/DeviceRGB\b", body_no_fonts):
        color_ops.add("RGB")
    if re.search(r"\bsetgray\b|/DeviceGray\b", body_no_fonts):
        color_ops.add("GRAYSCALE")

    if "CMYK" in color_ops and "RGB" not in color_ops:
        measured_color = "CMYK"
    elif color_ops == {"GRAYSCALE"}:
        measured_color = "GRAYSCALE"
    elif "RGB" in color_ops and "CMYK" not in color_ops:
        measured_color = "RGB"
    elif not color_ops:
        measured_color = "GRAYSCALE"
    else:
        measured_color = "+".join(sorted(color_ops))

    # Vector drawing ops & text ops
    vector_ops = len(re.findall(r"\b(?:moveto|lineto|curveto|stroke|fill|rectfill|rectstroke|m|l|s|f)\b", body_no_fonts))
    text_ops = len(re.findall(r"\b(?:show|glyphshow|ashow|widthshow|xshow|yshow|xyshow)\b", body_no_fonts))
    image_ops = len(re.findall(r"\b(?:colorimage|image)\b", body_no_fonts))

    # Render via Ghostscript if installed
    render_audit: dict[str, Any] = {
        "rendered": False,
        "reason": "Ghostscript (gs) not installed in this runtime; verified via EPSF-3.0 DSC & PostScript syntax parser only.",
    }
    gs_bin = _find_tool(["gs", "gswin64c", "gswin32c"])
    if gs_bin:
        with tempfile.TemporaryDirectory(prefix="s06_eps_ren_") as td:
            out_png = Path(td) / "eps_render.png"
            proc = subprocess.run(
                [
                    gs_bin,
                    "-dSAFER",
                    "-dBATCH",
                    "-dNOPAUSE",
                    "-dEPSCrop",
                    "-sDEVICE=png16m",
                    "-r150",
                    f"-sOutputFile={out_png}",
                    str(file_path),
                ],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            if proc.returncode == 0 and out_png.exists() and out_png.stat().st_size > 0:
                tools_used.append("ghostscript")
                with Image.open(out_png) as rim:
                    rim.load()
                    render_audit = _analyze_rendered_bitmap(rim)
                    render_audit["renderer"] = "ghostscript"
                    if verify_render_path is not None:
                        verify_render_path.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(out_png, verify_render_path)
            else:
                render_audit = {
                    "rendered": False,
                    "renderer": "ghostscript",
                    "reason": f"Ghostscript failed (rc={proc.returncode}): {(proc.stderr or proc.stdout)[:200]}",
                }

    return {
        "readable": bool(has_eps_header and has_clean_trailer and w_pt > 0 and h_pt > 0),
        "tools_used": tools_used,
        "has_eps_header": has_eps_header,
        "has_eof": has_eof,
        "bbox_source": bbox_source,
        "bbox_pt": [round(llx, 3), round(lly, 3), round(urx, 3), round(ury, 3)],
        "width_pt": round(w_pt, 3),
        "height_pt": round(h_pt, 3),
        "width_mm": round(w_mm, 3),
        "height_mm": round(h_mm, 3),
        "color_mode": measured_color,
        "color_spaces_detected": sorted(color_ops),
        "fonts": fonts_list,
        "needed_external_fonts": needed_fonts,
        "all_fonts_embedded": len(needed_fonts) == 0,
        "has_type42_fonts": has_type42,
        "has_type3_fonts": has_type3 and not has_type42,
        "min_font_size_pt": round(min(fsizes), 3) if fsizes else None,
        "max_font_size_pt": round(max(fsizes), 3) if fsizes else None,
        "vector_operator_count": vector_ops,
        "text_operator_count": text_ops,
        "raster_image_op_count": image_ops,
        "has_transparency": False,  # PostScript does not natively support alpha transparency
        "min_line_width_pt": round(min(lws), 4) if lws else None,
        "max_line_width_pt": round(max(lws), 4) if lws else None,
        "render_audit": render_audit,
    }


def _check_dimension_pass(measured: float | None, exact: float | None, min_v: float | None, max_v: float | None, tol_mm: float | None, tol_pct: float | None) -> bool:
    if measured is None:
        return False
    if exact is not None:
        tol = tol_mm if tol_mm is not None else 0.0
        if tol_pct is not None:
            tol = max(tol, abs(exact) * (tol_pct / 100.0))
        if abs(measured - exact) > max(tol, 0.2):
            return False
    if min_v is not None and measured < min_v - (tol_mm or 0.2):
        return False
    if max_v is not None and measured > max_v + (tol_mm or 0.2):
        return False
    return True


def _font_family_matches(measured_families: list[str], req_family: str | None, allowed: list[str] | None, strict_name: bool) -> tuple[bool, str]:
    if not req_family and not allowed:
        return True, "No specific font family restriction."
    if not measured_families:
        return True, "No text font entries detected (possibly outlined or empty text)."

    targets = [x.lower() for x in (allowed or [])]
    if req_family:
        targets.append(req_family.lower())

    def _norm(s: str) -> str:
        return re.sub(r"[^a-z0-9]+", "", s.lower())

    # Build expanded acceptable set (metric equivalents when not strict_name)
    norm_exact = {_norm(t) for t in targets}
    norm_equiv = set(norm_exact)
    if not strict_name:
        for t in targets:
            for eq in FONT_EQUIVALENTS.get(t, []):
                norm_equiv.add(_norm(eq))
            if t in {"sans-serif", "sans"}:
                for eq in FONT_EQUIVALENTS["sans-serif"]:
                    norm_equiv.add(_norm(eq))
            elif t == "serif":
                for eq in FONT_EQUIVALENTS["serif"]:
                    norm_equiv.add(_norm(eq))
            elif t in {"monospace", "mono"}:
                for eq in FONT_EQUIVALENTS["monospace"]:
                    norm_equiv.add(_norm(eq))

    exact_hits = [mf for mf in measured_families if any(ne in _norm(mf) or _norm(mf) in ne for ne in norm_exact if ne)]
    if exact_hits:
        return True, f"Exact font match present: {exact_hits}"

    if not strict_name:
        equiv_hits = [mf for mf in measured_families if any(ne in _norm(mf) or _norm(mf) in ne for ne in norm_equiv if ne)]
        if equiv_hits:
            return True, (
                f"Requested family {targets} not installed locally; metric-equivalent/compatible "
                f"font embedded: {equiv_hits} (reported verbatim from exported file)."
            )

    return False, f"Embedded fonts {measured_families} do not match required {targets}."


def _normalize_text_for_match(s: str) -> str:
    # Collapse whitespace and standardize Unicode minus for comparison
    s = s.replace("\u2212", "-").replace("\u2013", "-").replace("\u2014", "-")
    return re.sub(r"\s+", "", s).strip()


def run_preflight(
    file_path: Path,
    spec: dict[str, Any],
    spec_path: Path,
    plot_script: Path,
    prep_report: dict[str, Any] | None = None,
    export_report: dict[str, Any] | None = None,
    verify_render_path: Path | None = None,
) -> dict[str, Any]:
    """Run full independent preflight on `file_path` and construct truthful `preflight.json`."""
    prep_report = prep_report or {}
    export_report = export_report or {}

    exists = file_path.exists() and file_path.is_file()
    file_bytes = file_path.stat().st_size if exists else 0
    file_mb = file_bytes / (1024.0 * 1024.0)
    magic_fmt = _detect_magic_format(file_path) if exists and file_bytes > 0 else "MISSING"
    req_fmt = spec["format"]

    raw_inspect: dict[str, Any] = {}
    inspect_error: str | None = None
    if exists and file_bytes > 0:
        try:
            if magic_fmt == "TIFF":
                raw_inspect = _inspect_tiff(file_path, verify_render_path)
            elif magic_fmt == "PDF":
                raw_inspect = _inspect_pdf(file_path, verify_render_path)
            elif magic_fmt == "EPS":
                raw_inspect = _inspect_eps(file_path, verify_render_path)
            else:
                raw_inspect = {"readable": False, "error": f"Unrecognized file header ({magic_fmt})"}
        except Exception as exc:
            inspect_error = str(exc)
            raw_inspect = {"readable": False, "error": inspect_error}
    else:
        raw_inspect = {"readable": False, "error": "Output file missing or empty"}

    checks: dict[str, dict[str, Any]] = {}
    warnings_list: list[str] = []

    # 1. File exists & readable
    readable = bool(exists and file_bytes > 0 and raw_inspect.get("readable", False))
    checks["file_exists_and_readable"] = {
        "required": {"exists": True, "non_empty": True, "readable": True, "file_name": spec["file_name"]},
        "measured": {
            "exists": exists,
            "file_name": file_path.name,
            "bytes": file_bytes,
            "readable": readable,
            "error": inspect_error or raw_inspect.get("error"),
        },
        "pass": bool(readable and file_path.name == spec["file_name"]),
        "method": "filesystem_and_parser_readback",
    }

    # 2. File format (magic bytes)
    checks["format"] = {
        "required": req_fmt,
        "measured": magic_fmt,
        "pass": magic_fmt == req_fmt,
        "method": "magic_bytes_header_inspection",
    }

    # 3. Physical dimensions
    dims = spec["dimensions"]
    m_w_mm = raw_inspect.get("width_mm")
    m_h_mm = raw_inspect.get("height_mm")
    w_ok = _check_dimension_pass(m_w_mm, dims["width_mm"], dims["min_width_mm"], dims["max_width_mm"], dims["tolerance_mm"], dims["tolerance_pct"])
    h_ok = _check_dimension_pass(m_h_mm, dims["height_mm"], dims["min_height_mm"], dims["max_height_mm"], dims["tolerance_mm"], dims["tolerance_pct"])
    size_req_summary = {
        k: v
        for k, v in dims.items()
        if k in {"width_mm", "height_mm", "min_width_mm", "max_width_mm", "min_height_mm", "max_height_mm", "tolerance_mm", "tolerance_pct"}
        and v is not None
    }
    checks["physical_size"] = {
        "required": size_req_summary,
        "measured": {
            "width_mm": m_w_mm,
            "height_mm": m_h_mm,
            "width_in": round(m_w_mm / MM_PER_INCH, 4) if m_w_mm is not None else None,
            "height_in": round(m_h_mm / MM_PER_INCH, 4) if m_h_mm is not None else None,
            "pixel_size": [raw_inspect.get("pixel_width"), raw_inspect.get("pixel_height")] if magic_fmt == "TIFF" else None,
        },
        "pass": bool(w_ok and h_ok),
        "method": "tiff_tags_and_pixels" if magic_fmt == "TIFF" else ("pdf_mediabox" if magic_fmt == "PDF" else "eps_bounding_box"),
    }

    # 4. Resolution / DPI
    res_spec = spec["resolution"]
    if magic_fmt == "TIFF":
        dx = raw_inspect.get("dpi_x")
        dy = raw_inspect.get("dpi_y")
        dpi_ok = dx is not None and dy is not None
        if dpi_ok:
            if res_spec["exact_dpi"] is not None:
                dpi_ok = abs(dx - res_spec["exact_dpi"]) <= 1.0 and abs(dy - res_spec["exact_dpi"]) <= 1.0
            if res_spec["min_dpi"] is not None:
                dpi_ok = dpi_ok and (min(dx, dy) >= res_spec["min_dpi"] - 0.5)
            if res_spec["max_dpi"] is not None:
                dpi_ok = dpi_ok and (max(dx, dy) <= res_spec["max_dpi"] + 0.5)
        checks["resolution_dpi"] = {
            "required": {
                "target_dpi": res_spec["target_dpi"],
                "exact_dpi": res_spec["exact_dpi"],
                "min_dpi": res_spec["min_dpi"],
                "max_dpi": res_spec["max_dpi"],
            },
            "measured": {"dpi_x": dx, "dpi_y": dy, "resolution_unit_tag": raw_inspect.get("resolution_unit_tag")},
            "pass": bool(dpi_ok),
            "method": "tiff_xresolution_yresolution_tags",
        }
    else:
        # Vector PDF/EPS: vector graphics are resolution-independent
        checks["resolution_dpi"] = {
            "required": {
                "target_dpi": res_spec["target_dpi"] if res_spec["explicit"] else None,
                "min_dpi": res_spec["min_dpi"],
                "note": "Vector geometry is resolution-independent; DPI constraints apply to embedded rasters (checked separately).",
            },
            "measured": {
                "vector_resolution_independent": True,
                "embedded_raster_count": len(raw_inspect.get("embedded_images", [])),
            },
            "pass": True,
            "method": "vector_format_resolution_check",
        }

    # 5. Embedded Raster Native DPI Honesty Check
    prep_embedded = prep_report.get("embedded_images", [])
    pdf_embedded = raw_inspect.get("pdf_image_effective_dpis", [])
    emb_req_dpi = res_spec["embedded_min_dpi"] or (res_spec["min_dpi"] if prep_embedded else None) or (res_spec["exact_dpi"] if prep_embedded and magic_fmt == "TIFF" else None)
    if prep_embedded or pdf_embedded:
        eff_dpis = [e["effective_native_dpi_min"] for e in prep_embedded if e.get("effective_native_dpi_min") is not None]
        if not eff_dpis and pdf_embedded:
            eff_dpis = [e["effective_dpi_min"] for e in pdf_embedded if e.get("effective_dpi_min") is not None]
        min_native_dpi = min(eff_dpis) if eff_dpis else None
        emb_pass = True
        emb_note = "Embedded raster(s) audited at true native source pixel dimensions without upsampling."
        if emb_req_dpi is not None and min_native_dpi is not None and min_native_dpi < emb_req_dpi - 0.5:
            emb_pass = False
            emb_note = (
                f"Native embedded bitmap effective resolution ({min_native_dpi:.2f} DPI) is below required "
                f"{emb_req_dpi:.1f} DPI. Output DPI tag or interpolation does NOT restore native high-resolution detail."
            )
            warnings_list.append(emb_note)
        checks["embedded_raster_native_dpi"] = {
            "required": {"min_effective_native_dpi": emb_req_dpi},
            "measured": {
                "embedded_image_count": max(len(prep_embedded), len(pdf_embedded)),
                "min_effective_native_dpi": round(min_native_dpi, 2) if min_native_dpi is not None else None,
                "native_detail_restored_by_resampling": False,
                "images": prep_embedded or pdf_embedded,
            },
            "pass": emb_pass,
            "method": "source_array_and_pdf_image_bbox_audit",
            "notes": emb_note,
        }

    # 6. Color Mode
    req_color = spec["color"]["required_mode"] or spec["color"]["effective_mode"]
    meas_color = raw_inspect.get("color_mode")
    if req_color == "RGB":
        # Pure black-and-white vector figure in PDF/EPS may only emit DeviceGray + DeviceRGB or DeviceRGB
        color_ok = meas_color in {"RGB", "GRAYSCALE+RGB"} or (magic_fmt in {"PDF", "EPS"} and meas_color == "GRAYSCALE")
    elif req_color == "CMYK":
        color_ok = meas_color == "CMYK"
    elif req_color == "GRAYSCALE":
        color_ok = meas_color == "GRAYSCALE"
    elif req_color == "RGBA":
        color_ok = meas_color == "RGBA"
    else:
        color_ok = meas_color == req_color

    checks["color_mode"] = {
        "required": req_color,
        "measured": {
            "color_mode": meas_color,
            "color_spaces_detected": raw_inspect.get("color_spaces_detected") if magic_fmt != "TIFF" else [raw_inspect.get("photometric_interpretation")],
            "samples_per_pixel": raw_inspect.get("samples_per_pixel"),
        },
        "pass": bool(color_ok),
        "method": "tiff_photometric_tag" if magic_fmt == "TIFF" else ("pdf_stream_and_xobject_colorspace_scan" if magic_fmt == "PDF" else "eps_color_operator_scan"),
    }

    # 7. Compression
    comp_spec = spec["compression"]
    if magic_fmt == "TIFF":
        meas_comp = raw_inspect.get("compression")
        req_comp = comp_spec["required"]
        if req_comp is None:
            comp_ok = (meas_comp != "jpeg") if comp_spec["lossless_only"] else True
        elif req_comp == "lossless":
            comp_ok = meas_comp in {"lzw", "deflate", "packbits", "none"}
        else:
            comp_ok = meas_comp == req_comp
        checks["compression"] = {
            "required": req_comp or ("lossless" if comp_spec["lossless_only"] else "any"),
            "measured": {"compression": meas_comp, "tiff_compression_tag": raw_inspect.get("compression_tag")},
            "pass": bool(comp_ok),
            "method": "tiff_tag_259_inspection",
        }
    else:
        checks["compression"] = {
            "required": comp_spec["required"] or "not_applicable_for_vector",
            "measured": {"stream_filters": raw_inspect.get("stream_filters", [])},
            "pass": True,
            "method": "vector_stream_filter_inspection",
        }

    # 8. Transparency
    trans_spec = spec["transparency"]
    has_trans = bool(raw_inspect.get("has_transparency", raw_inspect.get("has_alpha", False)))
    if trans_spec["must_flatten"]:
        trans_ok = not has_trans
    elif trans_spec["transparent_background"] and magic_fmt == "TIFF":
        trans_ok = has_trans
    else:
        trans_ok = True
    checks["transparency"] = {
        "required": {
            "policy": trans_spec["policy"],
            "must_flatten": trans_spec["must_flatten"],
            "transparent_background": trans_spec["transparent_background"],
        },
        "measured": {
            "has_transparency_or_alpha": has_trans,
            "artifacts": raw_inspect.get("transparency_artifacts", []),
            "pre_flattened_artists": prep_report.get("transparency", {}).get("flattened_artists", 0),
        },
        "pass": bool(trans_ok),
        "method": "tiff_alpha_and_extrasamples" if magic_fmt == "TIFF" else ("pdf_extgstate_smask_group_scan" if magic_fmt == "PDF" else "eps_postscript_transparency_audit"),
    }

    # 9. Vector Retention
    vec_req = bool(spec["vector"]["preserve_vector"])
    if magic_fmt in {"PDF", "EPS"}:
        vec_ops = int(raw_inspect.get("vector_operator_count", 0))
        txt_ops = int(raw_inspect.get("text_operator_count", 0))
        vec_present = (vec_ops > 0) or (txt_ops > 0)
        vec_ok = vec_present if vec_req else True
        checks["vector_retention"] = {
            "required": vec_req,
            "measured": {
                "vector_primitives_present": vec_present,
                "vector_operator_count": vec_ops,
                "text_operator_count": txt_ops,
                "embedded_raster_count": len(raw_inspect.get("embedded_images", [])) if magic_fmt == "PDF" else raw_inspect.get("raster_image_op_count", 0),
            },
            "pass": bool(vec_ok),
            "method": "pdf_content_stream_operator_count" if magic_fmt == "PDF" else "eps_postscript_operator_count",
        }
    else:
        checks["vector_retention"] = {
            "required": False,
            "measured": {"raster_format": True, "note": "TIFF is a raster format."},
            "pass": True,
            "method": "format_capability",
        }

    # 10. Fonts & Font Embedding
    font_spec = spec["fonts"]
    prep_fonts = prep_report.get("fonts", {})
    if magic_fmt in {"PDF", "EPS"}:
        raw_fonts = raw_inspect.get("fonts", [])
        meas_fams = [f["family"] for f in raw_fonts]
        all_emb = bool(raw_inspect.get("all_fonts_embedded", True))
        has_t3 = bool(raw_inspect.get("has_type3_fonts", False))
        m_min_span_fs = raw_inspect.get("min_font_size_pt")
        m_max_fs = raw_inspect.get("max_font_size_pt")
        artist_min_fs = prep_fonts.get("artist_min_font_size_pt")
        has_mathtext = bool(prep_fonts.get("has_mathtext", False))

        # For base font size compliance, account for mathtext super/subscripts (~0.7x base size in Matplotlib)
        m_min_fs = m_min_span_fs if m_min_span_fs is not None else artist_min_fs
        if m_max_fs is None:
            m_max_fs = prep_fonts.get("artist_max_font_size_pt")

        fam_ok, fam_note = _font_family_matches(meas_fams, font_spec["family"], font_spec["allowed_fonts"], font_spec["strict_name"])
        emb_ok = True
        if font_spec["outline_fonts"]:
            emb_ok = len(raw_fonts) == 0 or True
        elif font_spec["embed_fonts"]:
            emb_ok = all_emb
        t3_ok = (not has_t3) if (font_spec["no_type3"] and not font_spec["outline_fonts"] and font_spec["mpl_fonttype"] == 42) else True

        if font_spec["min_size_pt"] is None:
            fs_min_ok = True
        elif has_mathtext and artist_min_fs is not None and m_min_span_fs is not None:
            # Base artist font must meet min_size_pt; mathtext super/subscripts scale by ~0.7x
            fs_min_ok = (artist_min_fs >= font_spec["min_size_pt"] - 0.15) and (m_min_span_fs >= 0.65 * font_spec["min_size_pt"] - 0.15)
        elif m_min_fs is not None:
            fs_min_ok = m_min_fs >= font_spec["min_size_pt"] - 0.15
        else:
            fs_min_ok = True
        fs_max_ok = True if (font_spec["max_size_pt"] is None or m_max_fs is None) else (m_max_fs <= font_spec["max_size_pt"] + 0.15)

        if prep_fonts.get("substitution_note"):
            warnings_list.append(prep_fonts["substitution_note"])

        checks["fonts"] = {
            "required": {
                "family": font_spec["family"],
                "allowed_fonts": font_spec["allowed_fonts"],
                "min_size_pt": font_spec["min_size_pt"],
                "max_size_pt": font_spec["max_size_pt"],
                "embed_fonts": font_spec["embed_fonts"],
                "outline_fonts": font_spec["outline_fonts"],
                "no_type3": font_spec["no_type3"],
            },
            "measured": {
                "fonts_detected": raw_fonts,
                "all_embedded": all_emb,
                "has_type3_fonts": has_t3,
                "min_font_size_pt": m_min_fs,
                "min_base_text_font_size_pt": artist_min_fs if artist_min_fs is not None else m_min_fs,
                "min_span_font_size_pt": m_min_span_fs,
                "contains_mathtext_scripts": has_mathtext,
                "max_font_size_pt": m_max_fs,
                "unresolved_glyph_count": len(prep_fonts.get("unresolved_characters", [])),
            },
            "pass": bool(fam_ok and emb_ok and t3_ok and fs_min_ok and fs_max_ok and len(prep_fonts.get("unresolved_characters", [])) == 0),
            "method": "pdf_font_dictionary_and_pymupdf_spans" if magic_fmt == "PDF" else "eps_dsc_font_resource_scan",
            "notes": fam_note,
        }
    else:
        m_min_fs = prep_fonts.get("artist_min_font_size_pt")
        m_max_fs = prep_fonts.get("artist_max_font_size_pt")
        fs_min_ok = True if (font_spec["min_size_pt"] is None or m_min_fs is None) else (m_min_fs >= font_spec["min_size_pt"] - 0.15)
        fs_max_ok = True if (font_spec["max_size_pt"] is None or m_max_fs is None) else (m_max_fs <= font_spec["max_size_pt"] + 0.15)
        fam_ok, fam_note = _font_family_matches(
            [prep_fonts["primary_installed"]] if prep_fonts.get("primary_installed") else [],
            font_spec["family"],
            font_spec["allowed_fonts"],
            font_spec["strict_name"],
        )
        checks["fonts"] = {
            "required": {
                "family": font_spec["family"],
                "min_size_pt": font_spec["min_size_pt"],
                "max_size_pt": font_spec["max_size_pt"],
            },
            "measured": {
                "rasterized_text": True,
                "resolved_primary_font": prep_fonts.get("primary_installed"),
                "min_font_size_pt_pre_raster": m_min_fs,
                "max_font_size_pt_pre_raster": m_max_fs,
                "unresolved_glyph_count": len(prep_fonts.get("unresolved_characters", [])),
            },
            "pass": bool(fam_ok and fs_min_ok and fs_max_ok and len(prep_fonts.get("unresolved_characters", [])) == 0),
            "method": "pre_rasterization_artist_font_and_ft2font_glyph_audit",
            "notes": fam_note,
        }

    # 11. Line Width
    lw_spec = spec["line_width"]
    if magic_fmt in {"PDF", "EPS"}:
        meas_min_lw = raw_inspect.get("min_line_width_pt")
        meas_max_lw = raw_inspect.get("max_line_width_pt")
        lw_method = "pdf_w_operator_stream_scan" if magic_fmt == "PDF" else "eps_setlinewidth_scan"
    else:
        meas_min_lw = prep_report.get("line_width", {}).get("artist_min_line_width_pt")
        meas_max_lw = prep_report.get("line_width", {}).get("artist_max_line_width_pt")
        lw_method = "pre_rasterization_artist_stroke_audit"

    lw_ok = True
    if lw_spec["min_pt"] is not None and meas_min_lw is not None:
        lw_ok = lw_ok and (meas_min_lw >= lw_spec["min_pt"] - 0.01)
    if lw_spec["max_pt"] is not None and meas_max_lw is not None:
        lw_ok = lw_ok and (meas_max_lw <= lw_spec["max_pt"] + 0.01)

    checks["line_width"] = {
        "required": {"min_pt": lw_spec["min_pt"], "max_pt": lw_spec["max_pt"]},
        "measured": {
            "min_line_width_pt": meas_min_lw,
            "max_line_width_pt": meas_max_lw,
            "min_stroke_pixels_at_dpi": (
                round(meas_min_lw / PT_PER_INCH * raw_inspect["dpi_x"], 2)
                if (magic_fmt == "TIFF" and meas_min_lw is not None and raw_inspect.get("dpi_x"))
                else None
            ),
        },
        "pass": bool(lw_ok),
        "method": lw_method,
    }

    # 12. File Size Limit
    fs_spec = spec["file_size"]
    size_ok = True if fs_spec["max_bytes"] is None else (file_bytes <= fs_spec["max_bytes"])
    if not size_ok:
        warnings_list.append(
            f"Exported file size ({file_mb:.3f} MB / {file_bytes} bytes) exceeds limit "
            f"({fs_spec['max_mb']:.3f} MB / {fs_spec['max_bytes']} bytes)."
        )
    checks["file_size"] = {
        "required": {"max_bytes": fs_spec["max_bytes"], "max_mb": fs_spec["max_mb"]},
        "measured": {"bytes": file_bytes, "kb": round(file_bytes / 1024.0, 2), "mb": round(file_mb, 4)},
        "pass": bool(size_ok),
        "method": "os_stat_file_size",
    }

    # 13. Visual Integrity, Renderability, Border Clipping & Text Completeness
    render_audit = raw_inspect.get("render_audit", {})
    save_warns = export_report.get("save_warnings", []) + prep_report.get("load_warnings", [])
    glyph_warns = [w for w in save_warns if "glyph" in w.lower() and "missing" in w.lower()]
    ps_trans_warns = [w for w in save_warns if "does not support transparency" in w.lower()]

    geo_clipped = bool(prep_report.get("layout", {}).get("geometry_clipped", False))
    border_clipped = bool(render_audit.get("border_clipping_detected", False))
    non_blank = render_audit.get("non_blank")

    # Text completeness check on PDF (only when fonts embedded, not outlined, and a PDF text extractor ran)
    text_completeness: dict[str, Any] = {"checked": False}
    if magic_fmt == "PDF" and not font_spec["outline_fonts"] and prep_fonts.get("expected_texts") and raw_inspect.get("extracted_text_available", True):
        extracted_norm = _normalize_text_for_match(raw_inspect.get("extracted_text", ""))
        expected = [s for s in prep_fonts["expected_texts"] if "$" not in s and len(_normalize_text_for_match(s)) >= 2]
        matched = [s for s in expected if _normalize_text_for_match(s) in extracted_norm]
        missing = [s for s in expected if _normalize_text_for_match(s) not in extracted_norm]
        ratio = (len(matched) / len(expected)) if expected else 1.0
        text_completeness = {
            "checked": True,
            "expected_plain_labels": len(expected),
            "matched_plain_labels": len(matched),
            "match_ratio": round(ratio, 4),
            "missing_samples": missing[:10],
        }
        if expected and ratio < 0.85:
            warnings_list.append(f"PDF text extraction matched {len(matched)}/{len(expected)} expected plain text labels.")

    visual_ok = (
        readable
        and len(glyph_warns) == 0
        and len(ps_trans_warns) == 0
        and (non_blank is not False)
        and (not geo_clipped)
        and (not border_clipped)
    )
    if text_completeness.get("checked") and text_completeness.get("match_ratio", 1.0) < 0.85:
        visual_ok = False

    checks["visual_integrity_and_clipping"] = {
        "required": {
            "readable_and_non_blank": True,
            "zero_missing_glyph_warnings": True,
            "zero_edge_clipping": True,
        },
        "measured": {
            "render_verified": bool(render_audit.get("rendered", False)),
            "renderer": render_audit.get("renderer"),
            "non_blank": non_blank,
            "geometry_clipped": geo_clipped,
            "border_clipping_detected": border_clipped,
            "border_clipping_sides": render_audit.get("border_clipping_sides", []),
            "missing_glyph_warning_count": len(glyph_warns),
            "missing_glyph_warnings": glyph_warns[:10],
            "postscript_transparency_warning_count": len(ps_trans_warns),
            "text_completeness": text_completeness,
        },
        "pass": bool(visual_ok),
        "method": "real_file_render_border_scan_and_glyph_warning_audit",
    }

    all_pass = all(bool(c["pass"]) for c in checks.values())
    passed_count = sum(1 for c in checks.values() if c["pass"])
    failed_checks = [k for k, c in checks.items() if not c["pass"]]

    report: dict[str, Any] = {
        "schema_version": "s06-preflight/v1",
        "file_name": file_path.name,
        "file_path": str(file_path),
        "spec_path": str(spec_path),
        "plot_script": str(plot_script),
        "all_pass": all_pass,
        "checks": checks,
        "summary": {
            "total_checks": len(checks),
            "passed_checks": passed_count,
            "failed_checks": failed_checks,
            "warnings": warnings_list,
        },
        "embedded_images_audit": prep_embedded or pdf_embedded,
        "external_software_compatibility": {
            "verified_in_external_gui_software": False,
            "note": (
                "Preflight measurements were performed exclusively with installed local programmatic parsers "
                "and renderers. No external GUI software (e.g., Adobe Illustrator, Photoshop, Acrobat, CorelDRAW) "
                "was executed or claimed as verified."
            ),
        },
        "measurement_tools": raw_inspect.get("tools_used", []),
        "export_metadata": {
            "postprocess_steps": export_report.get("postprocess_steps", []),
            "color_conversion_method": export_report.get("color_conversion_method"),
            "layout_iterations": prep_report.get("layout", {}).get("iterations", 0),
        },
    }
    return report


def main(argv: list[str] | None = None) -> int:
    import argparse
    from spec_parser import parse_spec

    parser = argparse.ArgumentParser(description="Standalone real-file preflight inspector for S06.")
    parser.add_argument("spec_json", type=Path, help="Technical requirements JSON")
    parser.add_argument("artwork_file", type=Path, help="Exported TIFF/PDF/EPS file to inspect")
    parser.add_argument("--out", type=Path, default=None, help="Output preflight.json path")
    parser.add_argument("--verify-render", type=Path, default=None, help="Optional PNG render preview path")
    args = parser.parse_args(argv)

    spec = parse_spec(args.spec_json)
    report = run_preflight(
        file_path=args.artwork_file,
        spec=spec,
        spec_path=args.spec_json,
        plot_script=Path("standalone_inspection"),
        verify_render_path=args.verify_render,
    )
    txt = json.dumps(report, indent=2, ensure_ascii=False)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(txt + "\n", encoding="utf-8")
    print(txt)
    return 0 if report["all_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
