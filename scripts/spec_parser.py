#!/usr/bin/env python3
"""Flexible technical requirement JSON parser and normalizer for S06.

Handles flat and nested schemas, multiple unit conventions (mm, cm, in, pt),
aliases for color mode / compression / fonts / transparency / line width /
vector retention / file size limits, and preserves raw requirements verbatim.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

MM_PER_INCH = 25.4
PT_PER_INCH = 72.0
MM_PER_PT = MM_PER_INCH / PT_PER_INCH


def _as_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, str):
        m = re.search(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", val.strip())
        if m:
            try:
                return float(m.group(0))
            except ValueError:
                return None
    return None


def _as_bool(val: Any) -> bool | None:
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    if isinstance(val, str):
        s = val.strip().lower()
        if s in {"true", "yes", "y", "1", "on", "required", "require", "enabled", "enable", "preserve", "keep", "allow", "allowed"}:
            return True
        if s in {"false", "no", "n", "0", "off", "none", "disabled", "disable", "disallow", "disallowed", "forbid", "forbidden", "prohibited", "flatten", "flattened", "opaque", "no_alpha"}:
            return False
    return None


def _unit_to_mm(value: float, unit: str | None) -> float:
    u = (unit or "mm").strip().lower()
    if u in {"mm", "millimeter", "millimeters", "millimetre", "millimetres"}:
        return value
    if u in {"cm", "centimeter", "centimeters", "centimetre", "centimetres"}:
        return value * 10.0
    if u in {"in", "inch", "inches", '"'}:
        return value * MM_PER_INCH
    if u in {"pt", "pts", "point", "points"}:
        return value * MM_PER_PT
    return value


def _parse_dimension_string(val: Any, default_unit: str = "mm") -> float | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return _unit_to_mm(float(val), default_unit)
    if isinstance(val, str):
        s = val.strip().lower()
        m = re.match(r"^\s*([-+]?\d*\.?\d+)\s*(mm|cm|in|inch|inches|pt|pts|points?)?\s*$", s)
        if m:
            num = float(m.group(1))
            unit = m.group(2) or default_unit
            return _unit_to_mm(num, unit)
    return None


def _parse_size_bytes(val: Any, default_unit: str = "mb") -> int | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        num = float(val)
        u = default_unit.lower()
    elif isinstance(val, str):
        s = val.strip().lower()
        m = re.match(r"^\s*([-+]?\d*\.?\d+)\s*(gb|mb|mib|kb|kib|b|bytes?)?\s*$", s)
        if not m:
            return None
        num = float(m.group(1))
        u = (m.group(2) or default_unit).lower()
    else:
        return None
    if num <= 0:
        return None
    if u == "gb":
        return int(round(num * 1024 * 1024 * 1024))
    if u in {"mb", "mib"}:
        return int(round(num * 1024 * 1024))
    if u in {"kb", "kib"}:
        return int(round(num * 1024))
    return int(round(num))


def _norm_key(k: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", k.strip().lower()).strip("_")


def _flatten_search_dicts(raw: dict[str, Any]) -> list[dict[str, Any]]:
    """Collect root plus common nested requirement sub-dicts in priority order."""
    containers: list[dict[str, Any]] = [raw]
    for section in (
        "requirements",
        "requirement",
        "spec",
        "specification",
        "export",
        "export_spec",
        "target",
        "output",
        "artwork",
        "figure",
        "settings",
        "constraints",
        "rules",
        "dimensions",
        "physical_size",
        "physical_dimensions",
        "size",
        "page_size",
        "resolution",
        "color",
        "colour",
        "compression",
        "font",
        "fonts",
        "typography",
        "transparency",
        "alpha",
        "line_width",
        "linewidth",
        "stroke",
        "vector",
        "file_size",
        "limits",
    ):
        sub = raw.get(section)
        if isinstance(sub, dict):
            containers.append(sub)
            # One extra level in case of requirements.dimensions etc.
            for sub_k, sub_v in sub.items():
                if isinstance(sub_v, dict):
                    containers.append(sub_v)
    return containers


def _lookup(containers: list[dict[str, Any]], keys: tuple[str, ...]) -> Any:
    wanted = {_norm_key(k) for k in keys}
    for d in containers:
        for k, v in d.items():
            if _norm_key(k) in wanted and v is not None:
                return v
    return None


def _lookup_in_dict(d: Any, keys: tuple[str, ...]) -> Any:
    if not isinstance(d, dict):
        return None
    wanted = {_norm_key(k) for k in keys}
    for k, v in d.items():
        if _norm_key(k) in wanted and v is not None:
            return v
    return None


def normalize_format(val: Any, file_name: str | None = None) -> str:
    if isinstance(val, str) and val.strip():
        s = val.strip().lower().lstrip(".")
        if s in {"tif", "tiff"}:
            return "TIFF"
        if s == "pdf":
            return "PDF"
        if s in {"eps", "epsf", "ps"}:
            return "EPS"
        return s.upper()
    if file_name:
        ext = Path(file_name).suffix.lower().lstrip(".")
        if ext in {"tif", "tiff"}:
            return "TIFF"
        if ext == "pdf":
            return "PDF"
        if ext in {"eps", "epsf", "ps"}:
            return "EPS"
    return "PDF"


def normalize_color_mode(val: Any) -> str | None:
    if val is None:
        return None
    s = str(val).strip().lower().replace("-", "_").replace(" ", "_")
    if not s:
        return None
    if s in {"rgb", "srgb", "devicergb", "rgb_24", "24bit_rgb", "truecolor"}:
        return "RGB"
    if s in {"rgba", "srgba", "rgb_alpha"}:
        return "RGBA"
    if s in {"cmyk", "devicecmyk", "process_cmyk"}:
        return "CMYK"
    if s in {"gray", "grey", "grayscale", "greyscale", "l", "devicegray", "mono", "monochrome", "black_and_white", "bw"}:
        return "GRAYSCALE"
    return s.upper()


def normalize_compression(val: Any) -> str | None:
    if val is None:
        return None
    if isinstance(val, bool):
        return "lzw" if val else "none"
    s = str(val).strip().lower().replace("-", "_").replace(" ", "_")
    if not s:
        return None
    if s in {"lzw", "tiff_lzw"}:
        return "lzw"
    if s in {"deflate", "zip", "adobe_deflate", "tiff_adobe_deflate", "flate", "flatedecode"}:
        return "deflate"
    if s in {"packbits", "rle"}:
        return "packbits"
    if s in {"none", "uncompressed", "raw", "no", "false", "null", "off"}:
        return "none"
    if s in {"lossless", "any_lossless"}:
        return "lossless"
    if s in {"jpeg", "jpg", "tiff_jpeg"}:
        return "jpeg"
    return s


def _extract_dimensions(raw: dict[str, Any], containers: list[dict[str, Any]]) -> dict[str, Any]:
    dim_section = None
    for k in ("dimensions", "physical_size", "physical_dimensions", "size", "page_size"):
        if isinstance(raw.get(k), dict):
            dim_section = raw[k]
            break
    if dim_section is None:
        req = raw.get("requirements") if isinstance(raw.get("requirements"), dict) else {}
        for k in ("dimensions", "physical_size", "physical_dimensions", "size", "page_size"):
            if isinstance(req.get(k), dict):
                dim_section = req[k]
                break

    unit = _lookup_in_dict(dim_section, ("unit", "units")) or _lookup(
        containers, ("dimension_unit", "size_unit", "physical_unit", "unit", "units")
    )
    if isinstance(unit, str):
        unit = unit.strip().lower()
    else:
        unit = None

    width_mm = None
    height_mm = None
    min_width_mm = None
    max_width_mm = None
    min_height_mm = None
    max_height_mm = None

    # Explicit unit-suffixed fields first (highest priority, unambiguous)
    for key, u in (
        ("width_mm", "mm"),
        ("target_width_mm", "mm"),
        ("physical_width_mm", "mm"),
        ("width_cm", "cm"),
        ("width_in", "in"),
        ("width_inch", "in"),
        ("width_inches", "in"),
        ("width_pt", "pt"),
    ):
        v = _lookup(containers, (key,))
        if v is not None:
            width_mm = _parse_dimension_string(v, u)
            if width_mm is not None:
                break

    for key, u in (
        ("height_mm", "mm"),
        ("target_height_mm", "mm"),
        ("physical_height_mm", "mm"),
        ("height_cm", "cm"),
        ("height_in", "in"),
        ("height_inch", "in"),
        ("height_inches", "in"),
        ("height_pt", "pt"),
    ):
        v = _lookup(containers, (key,))
        if v is not None:
            height_mm = _parse_dimension_string(v, u)
            if height_mm is not None:
                break

    # Generic width / height with unit
    if width_mm is None:
        v = _lookup_in_dict(dim_section, ("width", "w"))
        if v is None:
            v = _lookup(containers, ("width", "physical_width", "target_width"))
        if v is not None:
            width_mm = _parse_dimension_string(v, unit or "mm")

    if height_mm is None:
        v = _lookup_in_dict(dim_section, ("height", "h"))
        if v is None:
            v = _lookup(containers, ("height", "physical_height", "target_height"))
        if v is not None:
            height_mm = _parse_dimension_string(v, unit or "mm")

    # Tuple/list or string shorthand like size_mm: [85, 60] or size: "85x60mm"
    if width_mm is None and height_mm is None:
        for key, u in (("size_mm", "mm"), ("dimensions_mm", "mm"), ("physical_size_mm", "mm"), ("size_in", "in"), ("size_inches", "in"), ("size_cm", "cm"), ("size", unit or "mm"), ("physical_size", unit or "mm")):
            v = _lookup(containers, (key,))
            if isinstance(v, (list, tuple)) and len(v) == 2:
                w = _parse_dimension_string(v[0], u)
                h = _parse_dimension_string(v[1], u)
                if w and h:
                    width_mm, height_mm = w, h
                    break
            elif isinstance(v, str):
                m = re.match(
                    r"^\s*(\d*\.?\d+)\s*(mm|cm|in|inch|inches|pt)?\s*[x×*]\s*(\d*\.?\d+)\s*(mm|cm|in|inch|inches|pt)?\s*$",
                    v.strip().lower(),
                )
                if m:
                    u2 = m.group(4) or m.group(2) or u
                    u1 = m.group(2) or u2
                    width_mm = _unit_to_mm(float(m.group(1)), u1)
                    height_mm = _unit_to_mm(float(m.group(3)), u2)
                    break

    # Min/max bounds
    for key, u in (("min_width_mm", "mm"), ("width_min_mm", "mm"), ("min_width_in", "in"), ("min_width", unit or "mm")):
        v = _lookup(containers, (key,))
        if v is not None:
            min_width_mm = _parse_dimension_string(v, u)
            if min_width_mm is not None:
                break
    for key, u in (("max_width_mm", "mm"), ("width_max_mm", "mm"), ("max_width_in", "in"), ("max_width", unit or "mm")):
        v = _lookup(containers, (key,))
        if v is not None:
            max_width_mm = _parse_dimension_string(v, u)
            if max_width_mm is not None:
                break
    for key, u in (("min_height_mm", "mm"), ("height_min_mm", "mm"), ("min_height_in", "in"), ("min_height", unit or "mm")):
        v = _lookup(containers, (key,))
        if v is not None:
            min_height_mm = _parse_dimension_string(v, u)
            if min_height_mm is not None:
                break
    for key, u in (("max_height_mm", "mm"), ("height_max_mm", "mm"), ("max_height_in", "in"), ("max_height", unit or "mm")):
        v = _lookup(containers, (key,))
        if v is not None:
            max_height_mm = _parse_dimension_string(v, u)
            if max_height_mm is not None:
                break

    w_range = _lookup(containers, ("width_range_mm", "width_range"))
    if isinstance(w_range, (list, tuple)) and len(w_range) == 2:
        min_width_mm = min_width_mm or _parse_dimension_string(w_range[0], unit or "mm")
        max_width_mm = max_width_mm or _parse_dimension_string(w_range[1], unit or "mm")
    h_range = _lookup(containers, ("height_range_mm", "height_range"))
    if isinstance(h_range, (list, tuple)) and len(h_range) == 2:
        min_height_mm = min_height_mm or _parse_dimension_string(h_range[0], unit or "mm")
        max_height_mm = max_height_mm or _parse_dimension_string(h_range[1], unit or "mm")

    tol_mm = _parse_dimension_string(
        _lookup(containers, ("size_tolerance_mm", "dimension_tolerance_mm", "tolerance_mm", "physical_tolerance_mm")),
        "mm",
    )
    tol_pct = _as_float(_lookup(containers, ("size_tolerance_pct", "dimension_tolerance_pct", "tolerance_pct", "tolerance_percent")))
    if tol_mm is None and tol_pct is None:
        tol_mm = 1.0  # Default verification tolerance: +-1.0 mm; exporter targets <= 0.05 mm

    return {
        "width_mm": width_mm,
        "height_mm": height_mm,
        "min_width_mm": min_width_mm,
        "max_width_mm": max_width_mm,
        "min_height_mm": min_height_mm,
        "max_height_mm": max_height_mm,
        "tolerance_mm": tol_mm,
        "tolerance_pct": tol_pct,
        "source_unit": unit or "mm",
    }


def _extract_transparency(raw: dict[str, Any], containers: list[dict[str, Any]], fmt: str, color_mode: str | None) -> dict[str, Any]:
    raw_trans = _lookup(containers, ("transparency", "alpha", "transparency_policy", "transparency_mode"))
    allow_trans = _as_bool(_lookup(containers, ("allow_transparency", "alpha_channel", "allow_alpha", "preserve_transparency")))
    flatten_flag = _as_bool(_lookup(containers, ("flatten_transparency", "flatten_alpha", "no_alpha", "no_transparency", "disallow_transparency", "opaque_background")))
    bg = _lookup(containers, ("background", "background_color", "bg_color", "canvas_background"))
    bg_str = str(bg).strip().lower() if isinstance(bg, str) else None

    policy = "unspecified"
    must_flatten = False
    preserve_requested = False
    transparent_bg = False

    if isinstance(raw_trans, dict):
        sub_allow = _as_bool(_lookup_in_dict(raw_trans, ("allow", "allowed", "preserve", "enabled", "alpha_channel")))
        sub_flat = _as_bool(_lookup_in_dict(raw_trans, ("flatten", "flattened", "disallow", "no_alpha", "forbid")))
        sub_mode = _lookup_in_dict(raw_trans, ("mode", "policy", "handling", "requirement"))
        if sub_allow is not None:
            allow_trans = sub_allow
        if sub_flat is not None:
            flatten_flag = sub_flat
        if isinstance(sub_mode, str):
            raw_trans = sub_mode

    if isinstance(raw_trans, bool):
        if raw_trans:
            policy = "preserve"
            preserve_requested = True
            must_flatten = False
        else:
            policy = "flatten"
            must_flatten = True
    elif isinstance(raw_trans, str):
        s = raw_trans.strip().lower().replace("-", "_").replace(" ", "_")
        if s in {"flatten", "flattened", "none", "no", "false", "no_alpha", "opaque", "disallow", "disallowed", "forbid", "forbidden", "prohibited", "remove", "strip"}:
            policy = "flatten"
            must_flatten = True
        elif s in {"preserve", "keep", "allow", "allowed", "true", "yes", "support", "supported"}:
            policy = "preserve"
            preserve_requested = True
            must_flatten = False
        elif s in {"transparent", "transparent_background", "transparent_bg"}:
            policy = "transparent_background"
            preserve_requested = True
            transparent_bg = True
            must_flatten = False

    if flatten_flag is True:
        policy = "flatten"
        must_flatten = True
        preserve_requested = False
    elif allow_trans is False:
        policy = "flatten"
        must_flatten = True
        preserve_requested = False
    elif allow_trans is True and not must_flatten:
        policy = "preserve"
        preserve_requested = True

    if bg_str in {"transparent", "none"}:
        transparent_bg = True
        preserve_requested = True
        must_flatten = False
    elif bg_str in {"white", "#ffffff", "#fff", "opaque"}:
        transparent_bg = False

    # Format/color-mode physical constraints:
    # - EPS PostScript does not natively support alpha transparency -> always pre-flatten visually.
    # - TIFF in RGB/CMYK/GRAYSCALE has no alpha channel -> always flatten onto opaque background.
    if fmt == "EPS":
        if policy == "unspecified":
            policy = "flatten"
        must_flatten = True
    elif fmt == "TIFF" and (color_mode in {None, "RGB", "CMYK", "GRAYSCALE"}) and not transparent_bg:
        if policy == "unspecified":
            policy = "flatten"
        must_flatten = True

    return {
        "policy": policy,
        "must_flatten": must_flatten,
        "preserve_requested": preserve_requested,
        "transparent_background": transparent_bg,
        "background_color": bg_str or ("none" if transparent_bg else "white"),
        "explicit": (raw_trans is not None or allow_trans is not None or flatten_flag is not None or bg_str is not None),
    }


def _extract_fonts(raw: dict[str, Any], containers: list[dict[str, Any]], fmt: str) -> dict[str, Any]:
    font_sec = raw.get("fonts") if isinstance(raw.get("fonts"), dict) else raw.get("font") if isinstance(raw.get("font"), dict) else None
    if font_sec is None and isinstance(raw.get("requirements"), dict):
        req = raw["requirements"]
        font_sec = req.get("fonts") if isinstance(req.get("fonts"), dict) else req.get("font") if isinstance(req.get("font"), dict) else None

    family = (
        _lookup_in_dict(font_sec, ("family", "font_family", "name", "preferred", "preferred_family"))
        or _lookup(containers, ("font_family", "preferred_font", "font_name", "typeface"))
    )
    if family is None and isinstance(raw.get("font"), str):
        family = raw["font"]

    allowed_fonts = _lookup_in_dict(font_sec, ("allowed", "allowed_fonts", "allowed_families", "families")) or _lookup(
        containers, ("allowed_fonts", "allowed_font_families", "font_families")
    )
    if isinstance(allowed_fonts, str):
        allowed_fonts = [x.strip() for x in re.split(r"[,;/]+", allowed_fonts) if x.strip()]
    elif isinstance(allowed_fonts, list):
        allowed_fonts = [str(x).strip() for x in allowed_fonts if str(x).strip()]
    else:
        allowed_fonts = None

    if isinstance(family, list):
        if allowed_fonts is None:
            allowed_fonts = [str(x).strip() for x in family if str(x).strip()]
        family = str(family[0]).strip() if family else None
    elif isinstance(family, str):
        family = family.strip() or None

    min_pt = _as_float(
        _lookup_in_dict(font_sec, ("min_size_pt", "min_pt", "min_size", "size_min_pt", "minimum_pt"))
        or _lookup(containers, ("min_font_size_pt", "font_size_min_pt", "min_font_pt", "min_font_size", "minimum_font_size_pt"))
    )
    max_pt = _as_float(
        _lookup_in_dict(font_sec, ("max_size_pt", "max_pt", "max_size", "size_max_pt", "maximum_pt"))
        or _lookup(containers, ("max_font_size_pt", "font_size_max_pt", "max_font_pt", "max_font_size", "maximum_font_size_pt"))
    )
    f_range = _lookup_in_dict(font_sec, ("size_range_pt", "size_range")) or _lookup(containers, ("font_size_range_pt", "font_size_range"))
    if isinstance(f_range, (list, tuple)) and len(f_range) == 2:
        min_pt = min_pt if min_pt is not None else _as_float(f_range[0])
        max_pt = max_pt if max_pt is not None else _as_float(f_range[1])

    embed_raw = _lookup_in_dict(font_sec, ("embed", "embedded", "embed_fonts", "embedding", "font_embedding"))
    if embed_raw is None:
        embed_raw = _lookup(containers, ("embed_fonts", "font_embedding", "fonts_embedded", "embed_all_fonts"))

    outline_raw = _lookup_in_dict(font_sec, ("outline", "outlines", "outline_fonts", "text_as_path", "convert_to_outlines"))
    if outline_raw is None:
        outline_raw = _lookup(containers, ("outline_fonts", "fonts_to_outlines", "text_as_path", "convert_text_to_paths", "convert_fonts_to_outlines"))

    font_type_raw = _lookup_in_dict(font_sec, ("font_type", "type", "pdf_fonttype", "ps_fonttype")) or _lookup(
        containers, ("font_type", "pdf_fonttype", "ps_fonttype")
    )
    editable_text = _as_bool(
        _lookup_in_dict(font_sec, ("editable", "editable_text", "selectable_text"))
        or _lookup(containers, ("editable_text", "selectable_text", "searchable_text", "preserve_text"))
    )
    no_type3 = _as_bool(
        _lookup_in_dict(font_sec, ("no_type3", "forbid_type3", "disallow_type3"))
        or _lookup(containers, ("no_type3_fonts", "forbid_type3", "disallow_type3_fonts"))
    )
    strict_name = _as_bool(_lookup_in_dict(font_sec, ("strict_name", "strict_family")) or _lookup(containers, ("strict_font_name", "strict_font_family")))

    outline_fonts = _as_bool(outline_raw) is True
    embed_fonts: bool | None = None
    if isinstance(embed_raw, str):
        es = embed_raw.strip().lower()
        if es in {"outline", "outlines", "path", "paths", "curves"}:
            outline_fonts = True
            embed_fonts = False
        elif es in {"embed", "embedded", "subset", "full", "truetype", "type42", "true", "yes", "required", "all"}:
            embed_fonts = True
        elif es in {"none", "false", "no", "not_required"}:
            embed_fonts = False
    elif isinstance(embed_raw, bool):
        embed_fonts = embed_raw

    # Determine matplotlib fonttype (42 = TrueType embedded, 3 = Type3)
    mpl_fonttype = 42
    if font_type_raw is not None:
        fts = str(font_type_raw).strip().lower()
        if fts in {"3", "type3", "type_3"}:
            mpl_fonttype = 3
        elif fts in {"42", "type42", "type_42", "truetype", "ttf", "cid"}:
            mpl_fonttype = 42
            if embed_fonts is None:
                embed_fonts = True
        elif fts in {"outline", "outlines", "path", "paths"}:
            outline_fonts = True

    if outline_fonts:
        embed_fonts = False
    elif fmt in {"PDF", "EPS"} and embed_fonts is None:
        # Default scientific publishing best practice for vector formats: embed TrueType (Type 42)
        embed_fonts = True

    if editable_text is True:
        outline_fonts = False
        mpl_fonttype = 42
        if embed_fonts is None:
            embed_fonts = True
        if no_type3 is None:
            no_type3 = True

    if no_type3 is None and fmt in {"PDF", "EPS"} and mpl_fonttype == 42 and not outline_fonts:
        no_type3 = True

    return {
        "family": family,
        "allowed_fonts": allowed_fonts,
        "min_size_pt": min_pt,
        "max_size_pt": max_pt,
        "embed_fonts": embed_fonts,
        "outline_fonts": outline_fonts,
        "mpl_fonttype": mpl_fonttype,
        "editable_text": editable_text,
        "no_type3": bool(no_type3),
        "strict_name": bool(strict_name),
        "explicit": any(
            x is not None
            for x in (family, allowed_fonts, min_pt, max_pt, embed_raw, outline_raw, font_type_raw, editable_text)
        ),
    }


def parse_spec(spec_path: Path) -> dict[str, Any]:
    raw = json.loads(spec_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Spec JSON must be an object, got {type(raw).__name__}")

    containers = _flatten_search_dicts(raw)

    file_name = _lookup(containers, ("file_name", "filename", "output_file", "output_filename", "target_file", "target_filename"))
    fmt_raw = _lookup(containers, ("format", "file_format", "target_format", "output_format"))
    fmt = normalize_format(fmt_raw, file_name if isinstance(file_name, str) else None)

    if not file_name or not isinstance(file_name, str):
        ext_map = {"TIFF": ".tif", "PDF": ".pdf", "EPS": ".eps"}
        file_name = f"figure{ext_map.get(fmt, '.pdf')}"
    else:
        file_name = Path(file_name).name  # Keep filename clean inside output_dir

    dims = _extract_dimensions(raw, containers)

    # Resolution / DPI
    dpi_val = _as_float(_lookup(containers, ("dpi", "resolution_dpi", "target_dpi", "resolution")))
    min_dpi = _as_float(_lookup(containers, ("min_dpi", "dpi_min", "minimum_dpi", "min_resolution_dpi")))
    max_dpi = _as_float(_lookup(containers, ("max_dpi", "dpi_max", "maximum_dpi", "max_resolution_dpi")))
    dpi_range = _lookup(containers, ("dpi_range", "resolution_range_dpi"))
    if isinstance(dpi_range, (list, tuple)) and len(dpi_range) == 2:
        min_dpi = min_dpi if min_dpi is not None else _as_float(dpi_range[0])
        max_dpi = max_dpi if max_dpi is not None else _as_float(dpi_range[1])

    embedded_min_dpi = _as_float(
        _lookup(
            containers,
            (
                "embedded_image_dpi",
                "min_embedded_dpi",
                "embedded_min_dpi",
                "embedded_raster_dpi",
                "raster_dpi",
                "bitmap_dpi",
                "min_raster_dpi",
                "min_bitmap_dpi",
                "image_min_dpi",
            ),
        )
    )

    if dpi_val is not None:
        target_dpi = dpi_val
    elif min_dpi is not None:
        target_dpi = min_dpi
    elif embedded_min_dpi is not None:
        target_dpi = embedded_min_dpi
    else:
        target_dpi = 300.0

    # Color mode
    color_raw = _lookup(containers, ("color_mode", "color_space", "colorspace", "colour_mode", "colour_space", "color"))
    if isinstance(color_raw, dict):
        color_raw = _lookup_in_dict(color_raw, ("mode", "space", "color_mode", "color_space"))
    color_mode = normalize_color_mode(color_raw)
    effective_color_mode = color_mode or "RGB"
    embed_icc = _as_bool(_lookup(containers, ("embed_icc", "embed_icc_profile", "icc_profile")))

    # Compression
    comp_raw = _lookup(containers, ("compression", "tiff_compression", "compress"))
    if isinstance(comp_raw, dict):
        comp_raw = _lookup_in_dict(comp_raw, ("method", "type", "mode", "algorithm"))
    compression = normalize_compression(comp_raw)
    lossless_only = _as_bool(_lookup(containers, ("lossless", "lossless_compression", "lossless_only")))
    allow_lossy = _as_bool(_lookup(containers, ("allow_lossy", "allow_jpeg_compression")))
    if allow_lossy is False:
        lossless_only = True
    if compression == "lossless":
        lossless_only = True

    # Transparency
    transparency = _extract_transparency(raw, containers, fmt, color_mode)

    # Fonts
    fonts = _extract_fonts(raw, containers, fmt)

    # Vector retention
    vec_raw = _lookup(containers, ("preserve_vector", "vector", "keep_vector", "require_vector", "vector_graphics", "vector_preserved"))
    if isinstance(vec_raw, dict):
        vec_raw = _lookup_in_dict(vec_raw, ("preserve", "required", "keep", "enabled"))
    allow_raster = _as_bool(_lookup(containers, ("allow_rasterization", "allow_raster", "rasterize")))
    if vec_raw is not None:
        preserve_vector = _as_bool(vec_raw)
    elif allow_raster is False:
        preserve_vector = True
    else:
        preserve_vector = fmt in {"PDF", "EPS"}

    # Line width
    lw_sec = raw.get("line_width") if isinstance(raw.get("line_width"), dict) else raw.get("stroke") if isinstance(raw.get("stroke"), dict) else None
    min_lw = _as_float(
        _lookup_in_dict(lw_sec, ("min_pt", "min", "minimum_pt", "min_width_pt"))
        or _lookup(containers, ("min_line_width_pt", "min_linewidth_pt", "min_stroke_pt", "min_stroke_width_pt", "line_width_min_pt", "hairline_min_pt", "minimum_line_width_pt"))
    )
    max_lw = _as_float(
        _lookup_in_dict(lw_sec, ("max_pt", "max", "maximum_pt", "max_width_pt"))
        or _lookup(containers, ("max_line_width_pt", "max_linewidth_pt", "max_stroke_pt", "line_width_max_pt"))
    )

    # File size limit
    max_size_bytes = None
    for key, u in (
        ("max_file_size_bytes", "b"),
        ("max_size_bytes", "b"),
        ("max_bytes", "b"),
        ("max_file_size_kb", "kb"),
        ("max_size_kb", "kb"),
        ("max_kb", "kb"),
        ("max_file_size_mb", "mb"),
        ("max_size_mb", "mb"),
        ("file_size_max_mb", "mb"),
        ("max_mb", "mb"),
        ("file_size_limit", "mb"),
        ("max_file_size", "mb"),
        ("max_size", "mb"),
    ):
        v = _lookup(containers, (key,))
        if isinstance(v, dict):
            v_mb = _lookup_in_dict(v, ("max_mb", "mb", "limit_mb"))
            v_kb = _lookup_in_dict(v, ("max_kb", "kb", "limit_kb"))
            v_b = _lookup_in_dict(v, ("max_bytes", "bytes", "limit_bytes"))
            if v_b is not None:
                max_size_bytes = _parse_size_bytes(v_b, "b")
            elif v_kb is not None:
                max_size_bytes = _parse_size_bytes(v_kb, "kb")
            elif v_mb is not None:
                max_size_bytes = _parse_size_bytes(v_mb, "mb")
            if max_size_bytes:
                break
        elif v is not None:
            parsed = _parse_size_bytes(v, u)
            if parsed:
                max_size_bytes = parsed
                break

    case_id = _lookup(containers, ("case_id", "id", "task_id", "figure_id"))

    return {
        "case_id": str(case_id) if case_id is not None else None,
        "file_name": file_name,
        "format": fmt,
        "format_explicit": fmt_raw is not None,
        "dimensions": dims,
        "resolution": {
            "target_dpi": target_dpi,
            "exact_dpi": dpi_val,
            "min_dpi": min_dpi,
            "max_dpi": max_dpi,
            "embedded_min_dpi": embedded_min_dpi,
            "explicit": any(x is not None for x in (dpi_val, min_dpi, max_dpi, embedded_min_dpi)),
        },
        "color": {
            "required_mode": color_mode,
            "effective_mode": effective_color_mode,
            "embed_icc": bool(embed_icc),
            "explicit": color_mode is not None,
        },
        "compression": {
            "required": compression,
            "lossless_only": bool(lossless_only) if lossless_only is not None else (compression in {"lzw", "deflate", "packbits", "none", "lossless"}),
            "explicit": comp_raw is not None or lossless_only is not None,
        },
        "transparency": transparency,
        "fonts": fonts,
        "vector": {
            "preserve_vector": bool(preserve_vector),
            "explicit": vec_raw is not None or allow_raster is not None,
        },
        "line_width": {
            "min_pt": min_lw,
            "max_pt": max_lw,
            "explicit": min_lw is not None or max_lw is not None,
        },
        "file_size": {
            "max_bytes": max_size_bytes,
            "max_mb": round(max_size_bytes / (1024 * 1024), 6) if max_size_bytes else None,
            "explicit": max_size_bytes is not None,
        },
        "raw_spec": raw,
    }


def main(argv: list[str] | None = None) -> int:
    import sys

    if len(sys.argv if argv is None else argv) < 2:
        print("Usage: spec_parser.py <spec.json>", file=sys.stderr)
        return 2
    p = Path((sys.argv[1:] if argv is None else argv)[0])
    print(json.dumps(parse_spec(p), indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
