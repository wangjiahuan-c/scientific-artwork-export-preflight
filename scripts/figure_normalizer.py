#!/usr/bin/env python3
"""Matplotlib Figure loader, glyph/font auditor, line-width enforcer,
visual-preserving transparency flattener, embedded-image DPI auditor,
and exact-canvas zero-clipping layout fitter.
"""
from __future__ import annotations

import importlib.util
import inspect
import math
import os
import re
import struct
import sys
import textwrap
import warnings
from pathlib import Path
from typing import Any

# Force headless Agg backend before importing matplotlib anywhere
os.environ.setdefault("MPLBACKEND", "Agg")
import matplotlib  # noqa: E402

matplotlib.use("Agg", force=True)

import matplotlib.colors as mcolors  # noqa: E402
import matplotlib.font_manager as fm  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib.collections import Collection, LineCollection  # noqa: E402
from matplotlib.figure import Figure  # noqa: E402
from matplotlib.ft2font import FT2Font  # noqa: E402
from matplotlib.image import AxesImage, BboxImage, FigureImage  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402
from matplotlib.patches import Patch  # noqa: E402
from matplotlib.text import Annotation, Text  # noqa: E402
from matplotlib.transforms import Bbox  # noqa: E402

from spec_parser import MM_PER_INCH  # noqa: E402

FONT_EQUIVALENTS: dict[str, list[str]] = {
    "arial": [
        "Arial",
        "Liberation Sans",
        "Arimo",
        "Helvetica",
        "Nimbus Sans",
        "TeX Gyre Heros",
        "FreeSans",
        "DejaVu Sans",
        "Noto Sans",
    ],
    "helvetica": [
        "Helvetica",
        "Nimbus Sans",
        "TeX Gyre Heros",
        "Liberation Sans",
        "Arial",
        "Arimo",
        "FreeSans",
        "DejaVu Sans",
        "Noto Sans",
    ],
    "times new roman": [
        "Times New Roman",
        "Liberation Serif",
        "Tinos",
        "Nimbus Roman",
        "TeX Gyre Termes",
        "FreeSerif",
        "DejaVu Serif",
        "Noto Serif",
    ],
    "times": [
        "Times",
        "Times New Roman",
        "Nimbus Roman",
        "TeX Gyre Termes",
        "Liberation Serif",
        "DejaVu Serif",
    ],
    "courier new": [
        "Courier New",
        "Liberation Mono",
        "Cousine",
        "Nimbus Mono PS",
        "TeX Gyre Cursor",
        "DejaVu Sans Mono",
    ],
    "courier": [
        "Courier",
        "Courier New",
        "Nimbus Mono PS",
        "Liberation Mono",
        "DejaVu Sans Mono",
    ],
    "calibri": ["Calibri", "Carlito", "Liberation Sans", "DejaVu Sans"],
    "cambria": ["Cambria", "Caladea", "Liberation Serif", "DejaVu Serif"],
    "sans-serif": ["Liberation Sans", "Arial", "Helvetica", "Nimbus Sans", "DejaVu Sans", "Noto Sans"],
    "serif": ["Liberation Serif", "Times New Roman", "Nimbus Roman", "DejaVu Serif", "Noto Serif"],
    "monospace": ["Liberation Mono", "DejaVu Sans Mono", "Courier New"],
}

UNICODE_CJK_FALLBACKS: list[str] = [
    "DejaVu Sans",
    "Liberation Sans",
    "WenQuanYi Micro Hei",
    "WenQuanYi Zen Hei",
    "SimHei",
    "DengXian",
    "Noto Sans CJK SC",
    "Noto Sans SC",
    "Source Han Sans SC",
    "AR PL UMing CN",
    "Droid Sans Fallback",
    "Microsoft YaHei",
    "SimSun",
    "PingFang SC",
    "Arial Unicode MS",
    "STIXGeneral",
    "DejaVu Serif",
    "Symbola",
]


def _is_static_truetype_ttf(font_path: str) -> bool:
    """Return True iff font_path is a static TrueType (.ttf) font with `glyf` table
    and WITHOUT CFF/CFF2 outlines, variable `fvar` axes, or TTC collection wrapper.

    Matplotlib's Type 42 PDF/EPS subsetter embeds static glyf TrueType cleanly,
    whereas CFF .otf or variable (fvar) fonts can render blank glyphs in PDF/EPS.
    """
    p = Path(font_path)
    if p.suffix.lower() != ".ttf":
        return False
    try:
        with p.open("rb") as fh:
            hdr = fh.read(12)
            if len(hdr) < 12:
                return False
            sfnt_ver = hdr[:4]
            if sfnt_ver not in {b"\x00\x01\x00\x00", b"true"}:
                return False
            num_tables = struct.unpack(">H", hdr[4:6])[0]
            tbl_bytes = fh.read(num_tables * 16)
            tags = {tbl_bytes[i * 16 : i * 16 + 4] for i in range(min(num_tables, len(tbl_bytes) // 16))}
            return (b"glyf" in tags) and (b"CFF " not in tags) and (b"CFF2" not in tags) and (b"fvar" not in tags)
    except Exception:
        return False


class FontIndex:
    """Fast index of installed TTF/OTF fonts and their Unicode codepoint maps."""

    def __init__(self) -> None:
        self.family_to_paths: dict[str, list[str]] = {}
        self.lower_to_canonical: dict[str, str] = {}
        self.family_static_ttf: dict[str, bool] = {}
        self._charmap_cache: dict[str, set[int]] = {}
        for entry in fm.fontManager.ttflist:
            fam = entry.name
            self.family_to_paths.setdefault(fam, []).append(entry.fname)
            self.lower_to_canonical.setdefault(fam.lower(), fam)
        for fam, paths in self.family_to_paths.items():
            # Static TrueType only if ALL/regular faces for this family are static TTF (avoid mixed CFF+VF families!)
            static_flags = [_is_static_truetype_ttf(p) for p in paths]
            self.family_static_ttf[fam] = bool(static_flags) and all(static_flags)

    def has_family(self, name: str) -> str | None:
        return self.lower_to_canonical.get(name.strip().lower())

    def is_pdf_type42_safe(self, family: str) -> bool:
        canon = self.has_family(family)
        return bool(canon and self.family_static_ttf.get(canon, False))

    def charmap(self, family: str) -> set[int]:
        canon = self.has_family(family)
        if not canon:
            return set()
        if canon in self._charmap_cache:
            return self._charmap_cache[canon]
        codes: set[int] = set()
        for path in self.family_to_paths.get(canon, [])[:2]:
            try:
                ft = FT2Font(path)
                codes.update(ft.get_charmap().keys())
            except Exception:
                continue
        self._charmap_cache[canon] = codes
        return codes

    def build_fallback_chain(self, requested_family: str | None, prefer_static_ttf: bool = True) -> tuple[list[str], dict[str, Any]]:
        chain: list[str] = []
        meta: dict[str, Any] = {
            "requested_family": requested_family,
            "exact_match_installed": False,
            "primary_installed": None,
            "metric_equivalent_used": False,
            "substitution_note": None,
        }
        candidates: list[str] = []
        if requested_family:
            req_low = requested_family.strip().lower()
            exact = self.has_family(requested_family)
            if exact:
                candidates.append(exact)
                meta["exact_match_installed"] = True
            for eq in FONT_EQUIVALENTS.get(req_low, []):
                candidates.append(eq)
            if not candidates:
                candidates.append(requested_family)
        else:
            candidates.extend(["DejaVu Sans", "Liberation Sans", "Arial", "Helvetica"])

        candidates.extend(UNICODE_CJK_FALLBACKS)

        # First pass: Type42-safe static TTF fonts; second pass: remaining installed fonts
        seen: set[str] = set()
        if prefer_static_ttf:
            for name in candidates:
                canon = self.has_family(name)
                if canon and canon not in seen and self.is_pdf_type42_safe(canon):
                    chain.append(canon)
                    seen.add(canon)
        for name in candidates:
            canon = self.has_family(name)
            if canon and canon not in seen:
                chain.append(canon)
                seen.add(canon)

        if not chain:
            chain = ["DejaVu Sans"]

        meta["primary_installed"] = chain[0]
        if requested_family and not meta["exact_match_installed"]:
            req_low = requested_family.strip().lower()
            if req_low in {"sans-serif", "serif", "monospace"}:
                meta["exact_match_installed"] = True
            else:
                eq_set = {x.lower() for x in FONT_EQUIVALENTS.get(req_low, [])}
                if chain[0].lower() in eq_set:
                    meta["metric_equivalent_used"] = True
                    meta["substitution_note"] = (
                        f"Requested font '{requested_family}' is not installed in this runtime; "
                        f"using installed metric-compatible/sans-serif substitute '{chain[0]}'."
                    )
                else:
                    meta["substitution_note"] = (
                        f"Requested font '{requested_family}' is not installed in this runtime; "
                        f"falling back to installed font '{chain[0]}'."
                    )
        return chain, meta

    def find_font_for_codepoint(self, codepoint: int, preferred: list[str], prefer_static_ttf: bool = True) -> str | None:
        # Pass 1: static TrueType (.ttf, glyf, non-fvar) from preferred -> CJK fallbacks -> all installed
        if prefer_static_ttf:
            for fam in preferred:
                if self.is_pdf_type42_safe(fam) and codepoint in self.charmap(fam):
                    return fam
            for fam in UNICODE_CJK_FALLBACKS:
                canon = self.has_family(fam)
                if canon and self.is_pdf_type42_safe(canon) and codepoint in self.charmap(canon):
                    return canon
            for fam in self.family_to_paths:
                if self.is_pdf_type42_safe(fam) and codepoint in self.charmap(fam):
                    return fam
        # Pass 2: any installed font as last resort
        for fam in preferred:
            if codepoint in self.charmap(fam):
                return fam
        for fam in UNICODE_CJK_FALLBACKS:
            canon = self.has_family(fam)
            if canon and codepoint in self.charmap(canon):
                return canon
        for fam in self.family_to_paths:
            if codepoint in self.charmap(fam):
                return fam
        return None


def _strip_mathtext_segments(text: str) -> str:
    """Remove balanced $...$ mathtext segments (rendered by matplotlib mathtext engine)."""
    if "$" not in text:
        return text
    # Ignore escaped \$
    out: list[str] = []
    in_math = False
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n and text[i + 1] == "$":
            if not in_math:
                out.append("$")
            i += 2
            continue
        if ch == "$":
            in_math = not in_math
            i += 1
            continue
        if not in_math:
            out.append(ch)
        i += 1
    return "".join(out)


def _visible_in_range_ticklabels(ax: Any, axis: str) -> list[Text]:
    """Return only tick labels whose tick location lies inside the axes data limits."""
    try:
        if axis == "x":
            lo, hi = sorted([float(v) for v in ax.get_xlim()])
            locs = ax.get_xticks()
            labels = ax.get_xticklabels()
        else:
            lo, hi = sorted([float(v) for v in ax.get_ylim()])
            locs = ax.get_yticks()
            labels = ax.get_yticklabels()
        span = max(abs(hi - lo), 1e-9)
        eps = span * 1e-5
        kept: list[Text] = []
        for loc, lbl in zip(locs, labels):
            if (lo - eps) <= float(loc) <= (hi + eps) and lbl.get_visible() and lbl.get_text().strip():
                kept.append(lbl)
        return kept
    except Exception:
        return list(ax.get_xticklabels() if axis == "x" else ax.get_yticklabels())


def _iter_all_texts(fig: Figure, in_range_ticks_only: bool = False) -> list[Text]:
    texts: list[Text] = []
    seen: set[int] = set()

    def _add(t: Any) -> None:
        if isinstance(t, Text) and id(t) not in seen:
            seen.add(id(t))
            texts.append(t)

    for t in fig.texts:
        _add(t)
    for leg in fig.legends:
        for t in leg.get_texts():
            _add(t)
        _add(leg.get_title())

    for ax in fig.get_axes():
        _add(ax.title)
        for attr in ("_left_title", "_right_title"):
            _add(getattr(ax, attr, None))
        _add(ax.xaxis.label)
        _add(ax.yaxis.label)
        _add(ax.xaxis.get_offset_text())
        _add(ax.yaxis.get_offset_text())
        x_ticks = _visible_in_range_ticklabels(ax, "x") if in_range_ticks_only else ax.get_xticklabels()
        y_ticks = _visible_in_range_ticklabels(ax, "y") if in_range_ticks_only else ax.get_yticklabels()
        for t in x_ticks:
            _add(t)
        for t in y_ticks:
            _add(t)
        if hasattr(ax, "zaxis"):
            try:
                _add(ax.zaxis.label)
                for t in ax.get_zticklabels():
                    _add(t)
            except Exception:
                pass
        for t in ax.texts:
            _add(t)
        leg = ax.get_legend()
        if leg is not None:
            for t in leg.get_texts():
                _add(t)
            _add(leg.get_title())
    return texts


def configure_rcparams_for_spec(spec: dict[str, Any], font_index: FontIndex) -> tuple[list[str], dict[str, Any]]:
    font_spec = spec["fonts"]
    chain, font_meta = font_index.build_fallback_chain(font_spec.get("family"))

    mpl_fonttype = int(font_spec.get("mpl_fonttype", 42))
    matplotlib.rcParams["pdf.fonttype"] = mpl_fonttype
    matplotlib.rcParams["ps.fonttype"] = mpl_fonttype
    matplotlib.rcParams["pdf.use14corefonts"] = False
    matplotlib.rcParams["ps.useafm"] = False
    matplotlib.rcParams["svg.fonttype"] = "path" if font_spec.get("outline_fonts") else "none"
    matplotlib.rcParams["axes.unicode_minus"] = True

    req_low = (font_spec.get("family") or "").strip().lower()
    is_serif = any(tok in req_low for tok in ("serif", "times", "cambria", "georgia", "garamond", "palatino")) and "sans" not in req_low
    is_mono = any(tok in req_low for tok in ("mono", "courier", "consolas", "menlo"))

    if is_serif:
        matplotlib.rcParams["font.family"] = ["serif"]
        matplotlib.rcParams["font.serif"] = chain
        matplotlib.rcParams["mathtext.fontset"] = "stix"
    elif is_mono:
        matplotlib.rcParams["font.family"] = ["monospace"]
        matplotlib.rcParams["font.monospace"] = chain
        matplotlib.rcParams["mathtext.fontset"] = "dejavusans"
    else:
        matplotlib.rcParams["font.family"] = ["sans-serif"]
        matplotlib.rcParams["font.sans-serif"] = chain
        matplotlib.rcParams["mathtext.fontset"] = "dejavusans"

    # Also keep secondary lists populated so explicit family='sans-serif' etc. resolves safely
    if not is_serif:
        serif_chain, _ = font_index.build_fallback_chain("serif")
        matplotlib.rcParams["font.serif"] = serif_chain
    if is_serif or is_mono:
        sans_chain, _ = font_index.build_fallback_chain("sans-serif")
        matplotlib.rcParams["font.sans-serif"] = sans_chain

    return chain, font_meta


def load_figure_from_script(script_path: Path) -> Figure:
    """Import <作图脚本.py> and invoke make_figure() -> matplotlib Figure."""
    script_path = script_path.resolve()
    if not script_path.exists():
        raise FileNotFoundError(f"Plotting script not found: {script_path}")

    plt.close("all")
    parent_dir = str(script_path.parent)
    added_sys_path = False
    if parent_dir not in sys.path:
        sys.path.insert(0, parent_dir)
        added_sys_path = True

    try:
        mod_name = f"_s06_plot_script_{abs(hash(str(script_path)))}"
        spec_obj = importlib.util.spec_from_file_location(mod_name, str(script_path))
        if spec_obj is None or spec_obj.loader is None:
            raise RuntimeError(f"Could not create module spec for {script_path}")
        module = importlib.util.module_from_spec(spec_obj)
        sys.modules[mod_name] = module
        spec_obj.loader.exec_module(module)

        fn = getattr(module, "make_figure", None)
        if not callable(fn):
            for alt in ("create_figure", "build_figure", "generate_figure"):
                cand = getattr(module, alt, None)
                if callable(cand):
                    fn = cand
                    break
        if not callable(fn):
            raise AttributeError(f"Plotting script {script_path.name} does not define a callable make_figure() function.")

        sig = inspect.signature(fn)
        req_params = [
            p
            for p in sig.parameters.values()
            if p.default is inspect.Parameter.empty
            and p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
        ]
        if req_params:
            raise TypeError(f"make_figure() requires unexpected positional arguments: {[p.name for p in req_params]}")

        result = fn()
        if isinstance(result, Figure):
            return result
        if isinstance(result, (tuple, list)) and result and isinstance(result[0], Figure):
            return result[0]
        if plt.get_fignums():
            return plt.gcf()
        raise TypeError(f"make_figure() must return a matplotlib.figure.Figure, got {type(result).__name__}")
    finally:
        if added_sys_path and parent_dir in sys.path:
            sys.path.remove(parent_dir)


def _color_to_rgb(color: Any, default: tuple[float, float, float] = (1.0, 1.0, 1.0)) -> tuple[float, float, float]:
    try:
        rgba = mcolors.to_rgba(color)
        if rgba[3] <= 0.0:
            return default
        return (float(rgba[0]), float(rgba[1]), float(rgba[2]))
    except Exception:
        return default


def _blend_rgba_over_bg(
    rgba: tuple[float, float, float, float],
    bg_rgb: tuple[float, float, float],
    extra_alpha: float | None = None,
) -> tuple[float, float, float, float]:
    r, g, b, a = float(rgba[0]), float(rgba[1]), float(rgba[2]), float(rgba[3])
    if extra_alpha is not None:
        a = a * float(extra_alpha)
    a = max(0.0, min(1.0, a))
    if a <= 1e-4:
        return (0.0, 0.0, 0.0, 0.0)
    if a >= 1.0 - 1e-4:
        return (r, g, b, 1.0)
    return (
        a * r + (1.0 - a) * bg_rgb[0],
        a * g + (1.0 - a) * bg_rgb[1],
        a * b + (1.0 - a) * bg_rgb[2],
        1.0,
    )


def _blend_rgba_array_over_bg(
    arr: np.ndarray,
    bg_rgb: tuple[float, float, float],
    extra_alpha: float | None = None,
) -> np.ndarray:
    if arr.size == 0:
        return arr
    out = np.array(arr, dtype=float, copy=True)
    if out.ndim == 1 and out.shape[0] == 4:
        out = out.reshape(1, 4)
    if out.ndim != 2 or out.shape[1] != 4:
        return arr
    a = out[:, 3]
    if extra_alpha is not None:
        a = a * float(extra_alpha)
    a = np.clip(a, 0.0, 1.0)
    visible = a > 1e-4
    bg = np.array(bg_rgb, dtype=float)
    out[visible, :3] = out[visible, :3] * a[visible, None] + bg[None, :] * (1.0 - a[visible, None])
    out[visible, 3] = 1.0
    out[~visible, 3] = 0.0
    return out


def _flatten_cmap_over_bg(cmap: Any, alpha: float, bg_rgb: tuple[float, float, float]) -> Any:
    """Produce an opaque ListedColormap visually equivalent to cmap at given alpha over bg_rgb."""
    try:
        n = getattr(cmap, "N", 256)
        samples = cmap(np.linspace(0.0, 1.0, n))
        blended = _blend_rgba_array_over_bg(samples, bg_rgb, extra_alpha=alpha)
        blended[:, 3] = 1.0
        new_cmap = mcolors.ListedColormap(blended, name=f"{getattr(cmap, 'name', 'cmap')}_flat")
        if hasattr(cmap, "_rgba_bad") and cmap._rgba_bad is not None:
            new_cmap.set_bad(_blend_rgba_over_bg(cmap._rgba_bad, bg_rgb, alpha))
        if hasattr(cmap, "_rgba_under") and cmap._rgba_under is not None:
            new_cmap.set_under(_blend_rgba_over_bg(cmap._rgba_under, bg_rgb, alpha))
        if hasattr(cmap, "_rgba_over") and cmap._rgba_over is not None:
            new_cmap.set_over(_blend_rgba_over_bg(cmap._rgba_over, bg_rgb, alpha))
        return new_cmap
    except Exception:
        return cmap


def flatten_figure_transparency(fig: Figure, bg_color: str = "white") -> dict[str, Any]:
    """Flatten translucent matplotlib artists into visually equivalent opaque colors.

    Preserves 100% vector geometry (no rasterization!) and prevents PostScript/EPS
    solid-opaque corruption as well as PDF /ExtGState ca<1 / SMask violations.
    """
    summary: dict[str, Any] = {
        "flattened_artists": 0,
        "flattened_images": 0,
        "flattened_collections": 0,
        "flattened_patches": 0,
        "flattened_lines": 0,
        "flattened_texts": 0,
    }
    default_bg = _color_to_rgb(bg_color, (1.0, 1.0, 1.0))

    # 1. Figure background patch
    fig_fc = mcolors.to_rgba(fig.patch.get_facecolor())
    if fig_fc[3] < 0.999:
        fig_bg = _blend_rgba_over_bg(fig_fc, default_bg)[:3] if fig_fc[3] > 1e-4 else default_bg
        fig.patch.set_facecolor(fig_bg)
        fig.patch.set_alpha(1.0)
        summary["flattened_artists"] += 1
    else:
        fig_bg = (float(fig_fc[0]), float(fig_fc[1]), float(fig_fc[2]))
        fig.patch.set_alpha(1.0)

    # 2. Identify axes backgrounds (preserving invisible twinx/twiny patches)
    axes_list = fig.get_axes()
    ax_bgs: dict[int, tuple[float, float, float]] = {}
    for ax in axes_list:
        if not ax.patch.get_visible():
            ax_bgs[id(ax)] = fig_bg
            continue
        ax_fc = mcolors.to_rgba(ax.patch.get_facecolor())
        ax_a = ax.patch.get_alpha()
        eff_a = ax_fc[3] * (1.0 if ax_a is None else float(ax_a))
        if eff_a <= 1e-4:
            # Transparent axes patch (e.g. twinx/twiny or intentional overlay) -> make invisible so zero alpha op is emitted
            ax.patch.set_visible(False)
            ax_bgs[id(ax)] = fig_bg
        elif eff_a < 0.999:
            blended = _blend_rgba_over_bg(ax_fc, fig_bg, ax_a)
            ax.patch.set_facecolor(blended[:3])
            ax.patch.set_alpha(1.0)
            ax_bgs[id(ax)] = blended[:3]
            summary["flattened_artists"] += 1
        else:
            ax.patch.set_alpha(1.0)
            ax_bgs[id(ax)] = (float(ax_fc[0]), float(ax_fc[1]), float(ax_fc[2]))

    def _flatten_line(line: Line2D, bg_rgb: tuple[float, float, float]) -> None:
        la = line.get_alpha()
        changed = False
        c_rgba = mcolors.to_rgba(line.get_color())
        if (la is not None and la < 0.999) or (0.0 < c_rgba[3] < 0.999):
            blended = _blend_rgba_over_bg(c_rgba, bg_rgb, la)
            line.set_color(blended[:3] if blended[3] > 0 else "none")
            changed = True
        for getter, setter in (
            (line.get_markerfacecolor, line.set_markerfacecolor),
            (line.get_markeredgecolor, line.set_markeredgecolor),
        ):
            mc = getter()
            if mc is not None and str(mc).lower() not in {"none", "auto"}:
                try:
                    m_rgba = mcolors.to_rgba(mc)
                    if (la is not None and la < 0.999) or (0.0 < m_rgba[3] < 0.999):
                        mb = _blend_rgba_over_bg(m_rgba, bg_rgb, la)
                        setter(mb[:3] if mb[3] > 0 else "none")
                        changed = True
                except Exception:
                    pass
        if la is not None and la < 0.999:
            line.set_alpha(None)
            changed = True
        if changed:
            summary["flattened_lines"] += 1
            summary["flattened_artists"] += 1

    def _flatten_patch(patch: Patch, bg_rgb: tuple[float, float, float]) -> None:
        pa = patch.get_alpha()
        fc = mcolors.to_rgba(patch.get_facecolor())
        ec = mcolors.to_rgba(patch.get_edgecolor())
        changed = False
        if patch.get_fill() and ((pa is not None and pa < 0.999) or (0.0 < fc[3] < 0.999)):
            fb = _blend_rgba_over_bg(fc, bg_rgb, pa)
            if fb[3] > 0:
                patch.set_facecolor(fb[:3])
            else:
                patch.set_facecolor("none")
            changed = True
        if (pa is not None and pa < 0.999) or (0.0 < ec[3] < 0.999):
            eb = _blend_rgba_over_bg(ec, bg_rgb, pa)
            if eb[3] > 0:
                patch.set_edgecolor(eb[:3])
            else:
                patch.set_edgecolor("none")
            changed = True
        if pa is not None and pa < 0.999:
            patch.set_alpha(None)
            changed = True
        if changed:
            summary["flattened_patches"] += 1
            summary["flattened_artists"] += 1

    def _flatten_collection(col: Collection, bg_rgb: tuple[float, float, float]) -> None:
        ca = col.get_alpha()
        has_scalar_alpha = ca is not None and not isinstance(ca, (list, tuple, np.ndarray)) and float(ca) < 0.999
        has_array_alpha = isinstance(ca, (list, tuple, np.ndarray)) and np.any(np.asarray(ca) < 0.999)

        # If colormapped ScalarMappable with alpha, flatten its cmap so attached Colorbar stays matched!
        if col.get_array() is not None and (has_scalar_alpha or has_array_alpha):
            if has_scalar_alpha:
                try:
                    col.set_cmap(_flatten_cmap_over_bg(col.get_cmap(), float(ca), bg_rgb))
                    col.set_alpha(None)
                    col.changed()
                    summary["flattened_collections"] += 1
                    summary["flattened_artists"] += 1
                    return
                except Exception:
                    pass
            try:
                col.update_scalarmappable()
            except Exception:
                pass

        fcs = col.get_facecolors()
        ecs = col.get_edgecolors()
        fc_has_alpha = fcs.size > 0 and np.any((fcs[:, 3] > 1e-4) & (fcs[:, 3] < 0.999))
        ec_has_alpha = ecs.size > 0 and np.any((ecs[:, 3] > 1e-4) & (ecs[:, 3] < 0.999))

        if has_scalar_alpha or has_array_alpha or fc_has_alpha or ec_has_alpha:
            eff_a = float(np.mean(ca)) if has_array_alpha else (float(ca) if has_scalar_alpha else None)
            if fcs.size > 0:
                col.set_facecolors(_blend_rgba_array_over_bg(fcs, bg_rgb, eff_a))
            if ecs.size > 0:
                col.set_edgecolors(_blend_rgba_array_over_bg(ecs, bg_rgb, eff_a))
            if ca is not None:
                col.set_alpha(None)
            summary["flattened_collections"] += 1
            summary["flattened_artists"] += 1

    def _flatten_image(im: Any, bg_rgb: tuple[float, float, float]) -> None:
        ia = im.get_alpha()
        arr = im.get_array()
        has_img_alpha = ia is not None and not isinstance(ia, (list, tuple, np.ndarray)) and float(ia) < 0.999
        if arr is not None:
            np_arr = np.asarray(arr)
            if np_arr.ndim == 3 and np_arr.shape[2] == 4:
                is_uint8 = np.issubdtype(np_arr.dtype, np.integer)
                f = np_arr.astype(float) / 255.0 if is_uint8 else np_arr.astype(float)
                a = np.clip(f[:, :, 3] * (float(ia) if has_img_alpha else 1.0), 0.0, 1.0)
                if np.any(a < 0.999) or has_img_alpha:
                    bg = np.array(bg_rgb, dtype=float)
                    rgb = f[:, :, :3] * a[:, :, None] + bg[None, None, :] * (1.0 - a[:, :, None])
                    rgb = np.clip(rgb, 0.0, 1.0)
                    if is_uint8:
                        rgb = np.round(rgb * 255.0).astype(np.uint8)
                    im.set_data(rgb)
                    im.set_alpha(None)
                    summary["flattened_images"] += 1
                    summary["flattened_artists"] += 1
                    return
        if has_img_alpha:
            try:
                im.set_cmap(_flatten_cmap_over_bg(im.get_cmap(), float(ia), bg_rgb))
                im.set_alpha(None)
                summary["flattened_images"] += 1
                summary["flattened_artists"] += 1
            except Exception:
                im.set_alpha(1.0)

    def _flatten_text(t: Text, bg_rgb: tuple[float, float, float]) -> None:
        ta = t.get_alpha()
        tc = mcolors.to_rgba(t.get_color())
        changed = False
        if (ta is not None and ta < 0.999) or (0.0 < tc[3] < 0.999):
            tb = _blend_rgba_over_bg(tc, bg_rgb, ta)
            t.set_color(tb[:3] if tb[3] > 0 else "none")
            t.set_alpha(None)
            changed = True
        bbox_patch = t.get_bbox_patch()
        if bbox_patch is not None:
            _flatten_patch(bbox_patch, bg_rgb)
        if isinstance(t, Annotation) and getattr(t, "arrow_patch", None) is not None:
            _flatten_patch(t.arrow_patch, bg_rgb)
        if changed:
            summary["flattened_texts"] += 1
            summary["flattened_artists"] += 1

    def _flatten_legend(leg: Any, bg_rgb: tuple[float, float, float]) -> None:
        if leg is None:
            return
        frame = leg.get_frame()
        if frame is not None and frame.get_visible():
            _flatten_patch(frame, bg_rgb)
        handles = getattr(leg, "legend_handles", None) or getattr(leg, "legendHandles", []) or []
        for h in handles:
            if isinstance(h, Line2D):
                _flatten_line(h, bg_rgb)
            elif isinstance(h, Patch):
                _flatten_patch(h, bg_rgb)
            elif isinstance(h, Collection):
                _flatten_collection(h, bg_rgb)
        for t in leg.get_texts():
            _flatten_text(t, bg_rgb)
        _flatten_text(leg.get_title(), bg_rgb)

    for line in fig.lines:
        _flatten_line(line, fig_bg)
    for patch in fig.patches:
        if patch is not fig.patch:
            _flatten_patch(patch, fig_bg)
    for im in fig.images:
        _flatten_image(im, fig_bg)
    for t in fig.texts:
        _flatten_text(t, fig_bg)
    for leg in fig.legends:
        _flatten_legend(leg, fig_bg)

    for ax in axes_list:
        bg_rgb = ax_bgs.get(id(ax), fig_bg)
        for line in ax.lines:
            _flatten_line(line, bg_rgb)
        for patch in ax.patches:
            if patch is not ax.patch:
                _flatten_patch(patch, bg_rgb)
        for col in ax.collections:
            _flatten_collection(col, bg_rgb)
        for im in ax.images:
            _flatten_image(im, bg_rgb)
        for sp in ax.spines.values():
            _flatten_patch(sp, bg_rgb)
        for tick in list(ax.xaxis.get_major_ticks()) + list(ax.xaxis.get_minor_ticks()) + list(ax.yaxis.get_major_ticks()) + list(ax.yaxis.get_minor_ticks()):
            for tl in (tick.tick1line, tick.tick2line, tick.gridline):
                if tl.get_visible():
                    _flatten_line(tl, bg_rgb)
        for t in ax.texts:
            _flatten_text(t, bg_rgb)
        _flatten_text(ax.title, bg_rgb)
        _flatten_text(ax.xaxis.label, bg_rgb)
        _flatten_text(ax.yaxis.label, bg_rgb)
        _flatten_legend(ax.get_legend(), bg_rgb)

    return summary


def enforce_fonts_and_glyphs(
    fig: Figure,
    spec: dict[str, Any],
    font_index: FontIndex,
    base_chain: list[str],
) -> dict[str, Any]:
    """Apply font family, min/max font size, and verify glyph coverage for every text artist."""
    font_spec = spec["fonts"]
    min_pt = font_spec.get("min_size_pt")
    max_pt = font_spec.get("max_size_pt")
    req_family = font_spec.get("family")

    adjusted_sizes = 0
    fallback_additions: list[str] = []
    unresolved_chars: list[dict[str, Any]] = []
    chain = list(base_chain)

    # First draw (silenced) to populate auto tick labels before glyph donor injection
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        fig.canvas.draw()
    texts = _iter_all_texts(fig, in_range_ticks_only=False)

    for t in texts:
        if not t.get_visible():
            continue
        raw_str = t.get_text()
        if req_family:
            t.set_fontfamily(chain)
        else:
            # Ensure artist font exists on system; if artist requested missing font (e.g. Arial on Linux), attach fallback chain
            cur_fams = t.get_fontfamily()
            if isinstance(cur_fams, str):
                cur_fams = [cur_fams]
            if cur_fams and not any(font_index.has_family(f) or f in {"sans-serif", "serif", "monospace"} for f in cur_fams):
                t.set_fontfamily(chain)

        if raw_str and raw_str.strip():
            # Clamp font sizes
            cur_pt = float(t.get_fontsize())
            if min_pt is not None and cur_pt < min_pt:
                t.set_fontsize(min_pt)
                adjusted_sizes += 1
            elif max_pt is not None and cur_pt > max_pt:
                t.set_fontsize(max_pt)
                adjusted_sizes += 1

            # Check every plain-text codepoint against glyph tables
            plain = _strip_mathtext_segments(raw_str)
            cur_list = t.get_fontfamily()
            if isinstance(cur_list, str):
                cur_list = [cur_list]
            resolved_list = []
            for f in cur_list:
                if f in {"sans-serif", "serif", "monospace"}:
                    resolved_list.extend(chain)
                else:
                    canon = font_index.has_family(f)
                    if canon:
                        resolved_list.append(canon)
            if not resolved_list:
                resolved_list = list(chain)

            needed_extra: list[str] = []
            for ch in plain:
                if ch.isspace() or ord(ch) < 32:
                    continue
                cp = ord(ch)
                covered = any(cp in font_index.charmap(f) for f in resolved_list + needed_extra)
                if not covered:
                    donor = font_index.find_font_for_codepoint(cp, chain)
                    if donor:
                        if donor not in resolved_list and donor not in needed_extra:
                            needed_extra.append(donor)
                        if donor not in chain:
                            chain.append(donor)
                            fallback_additions.append(donor)
                    else:
                        unresolved_chars.append({"char": ch, "codepoint": f"U+{cp:04X}", "text_snippet": raw_str[:40]})

            if needed_extra:
                t.set_fontfamily(resolved_list + needed_extra)

    # Update global rcParams with any discovered glyph donor fonts (e.g. CJK / symbol fonts)
    if fallback_additions:
        for key in ("font.sans-serif", "font.serif", "font.monospace"):
            cur = list(matplotlib.rcParams.get(key, []))
            for fam in fallback_additions:
                if fam not in cur:
                    cur.append(fam)
            matplotlib.rcParams[key] = cur

    # Also set tick_params font size if min_pt/max_pt specified so regenerated ticks honor it
    for ax in fig.get_axes():
        for axis_name in ("x", "y"):
            tick_labels = ax.get_xticklabels() if axis_name == "x" else ax.get_yticklabels()
            sizes = [float(t.get_fontsize()) for t in tick_labels if t.get_visible() and t.get_text().strip()]
            if sizes:
                if min_pt is not None and min(sizes) < min_pt:
                    ax.tick_params(axis=axis_name, which="both", labelsize=min_pt)
                elif max_pt is not None and max(sizes) > max_pt:
                    ax.tick_params(axis=axis_name, which="both", labelsize=max_pt)

    # Snapshot all visible in-range non-empty text strings and sizes after normalization
    fig.canvas.draw()
    final_texts = _iter_all_texts(fig, in_range_ticks_only=True)
    visible_strings: list[str] = []
    font_sizes: list[float] = []
    for t in final_texts:
        if t.get_visible():
            s = t.get_text().strip()
            if s:
                visible_strings.append(s)
                font_sizes.append(float(t.get_fontsize()))

    return {
        "chain": chain,
        "adjusted_font_sizes": adjusted_sizes,
        "fallback_fonts_added": fallback_additions,
        "unresolved_characters": unresolved_chars,
        "visible_text_count": len(visible_strings),
        "expected_texts": visible_strings,
        "artist_min_font_size_pt": min(font_sizes) if font_sizes else None,
        "artist_max_font_size_pt": max(font_sizes) if font_sizes else None,
    }


def _edge_is_visible(color: Any) -> bool:
    if color is None:
        return False
    if isinstance(color, str) and color.strip().lower() in {"none", ""}:
        return False
    try:
        rgba = mcolors.to_rgba(color)
        return rgba[3] > 1e-4
    except Exception:
        return True


def enforce_line_widths(fig: Figure, min_lw: float | None, max_lw: float | None = None) -> dict[str, Any]:
    """Enforce minimum/maximum stroke widths on visible artists and report measured artist linewidths."""
    clamped_count = 0
    observed_lws: list[float] = []

    def _clamp(val: float) -> tuple[float, bool]:
        nonlocal clamped_count
        new_val = val
        changed = False
        if min_lw is not None and val > 0 and val < min_lw:
            new_val = min_lw
            changed = True
        if max_lw is not None and new_val > max_lw:
            new_val = max_lw
            changed = True
        if changed:
            clamped_count += 1
        return new_val, changed

    def _handle_line(line: Line2D) -> None:
        if not line.get_visible():
            return
        ls = line.get_linestyle()
        if ls not in {"None", "none", "", " "} and _edge_is_visible(line.get_color()):
            lw = float(line.get_linewidth())
            if lw > 0:
                new_lw, changed = _clamp(lw)
                if changed:
                    line.set_linewidth(new_lw)
                observed_lws.append(new_lw)
        marker = line.get_marker()
        if marker not in {None, "None", "none", "", " "} and _edge_is_visible(line.get_markeredgecolor()):
            mew = float(line.get_markeredgewidth())
            if mew > 0:
                new_mew, changed = _clamp(mew)
                if changed:
                    line.set_markeredgewidth(new_mew)
                observed_lws.append(new_mew)

    def _handle_patch(patch: Patch) -> None:
        if not patch.get_visible():
            return
        if not _edge_is_visible(patch.get_edgecolor()):
            return
        lw = float(patch.get_linewidth())
        if lw > 0:
            new_lw, changed = _clamp(lw)
            if changed:
                patch.set_linewidth(new_lw)
            observed_lws.append(new_lw)

    def _handle_collection(col: Collection) -> None:
        if not col.get_visible():
            return
        lws = col.get_linewidths()
        if lws is None or len(lws) == 0:
            return
        ecs = col.get_edgecolors()
        is_line_col = isinstance(col, LineCollection)
        has_visible_edge = is_line_col or (ecs is not None and len(ecs) > 0 and np.any(ecs[:, 3] > 1e-4))
        if not has_visible_edge:
            return
        new_lws = []
        any_changed = False
        for lw in lws:
            lw_f = float(lw)
            if lw_f > 0:
                nlw, ch = _clamp(lw_f)
                new_lws.append(nlw)
                observed_lws.append(nlw)
                any_changed = any_changed or ch
            else:
                new_lws.append(lw_f)
        if any_changed:
            col.set_linewidths(new_lws)

    for line in fig.lines:
        _handle_line(line)
    for patch in fig.patches:
        if patch is not fig.patch:
            _handle_patch(patch)
    for leg in fig.legends:
        if leg.get_frame() is not None:
            _handle_patch(leg.get_frame())
        for h in getattr(leg, "legend_handles", None) or getattr(leg, "legendHandles", []) or []:
            if isinstance(h, Line2D):
                _handle_line(h)
            elif isinstance(h, Patch):
                _handle_patch(h)
            elif isinstance(h, Collection):
                _handle_collection(h)

    for ax in fig.get_axes():
        for line in ax.lines:
            _handle_line(line)
        for patch in ax.patches:
            if patch is not ax.patch:
                _handle_patch(patch)
        for col in ax.collections:
            _handle_collection(col)
        for sp in ax.spines.values():
            _handle_patch(sp)

        # Ticks & visible gridlines
        for axis_name, axis_obj in (("x", ax.xaxis), ("y", ax.yaxis)):
            for which, ticks in (("major", axis_obj.get_major_ticks()), ("minor", axis_obj.get_minor_ticks())):
                tick_needs_bump = False
                for tick in ticks:
                    for tl in (tick.tick1line, tick.tick2line):
                        if tl.get_visible() and _edge_is_visible(tl.get_color()):
                            lw = float(tl.get_linewidth())
                            if lw > 0:
                                new_lw, ch = _clamp(lw)
                                if ch:
                                    tl.set_linewidth(new_lw)
                                    tick_needs_bump = True
                                observed_lws.append(new_lw)
                    if tick.gridline.get_visible() and _edge_is_visible(tick.gridline.get_color()):
                        glw = float(tick.gridline.get_linewidth())
                        if glw > 0:
                            new_glw, ch = _clamp(glw)
                            if ch:
                                tick.gridline.set_linewidth(new_glw)
                            observed_lws.append(new_glw)
                if tick_needs_bump and min_lw is not None:
                    ax.tick_params(axis=axis_name, which=which, width=min_lw)

        leg = ax.get_legend()
        if leg is not None:
            if leg.get_frame() is not None and leg.get_frame().get_visible():
                _handle_patch(leg.get_frame())
            for h in getattr(leg, "legend_handles", None) or getattr(leg, "legendHandles", []) or []:
                if isinstance(h, Line2D):
                    _handle_line(h)
                elif isinstance(h, Patch):
                    _handle_patch(h)
                elif isinstance(h, Collection):
                    _handle_collection(h)

        for t in ax.texts:
            bp = t.get_bbox_patch()
            if bp is not None:
                _handle_patch(bp)
            if isinstance(t, Annotation) and getattr(t, "arrow_patch", None) is not None:
                _handle_patch(t.arrow_patch)

    return {
        "clamped_artists": clamped_count,
        "artist_min_line_width_pt": round(min(observed_lws), 4) if observed_lws else None,
        "artist_max_line_width_pt": round(max(observed_lws), 4) if observed_lws else None,
        "measured_stroke_count": len(observed_lws),
    }


def enforce_vector_retention(fig: Figure, preserve_vector: bool) -> dict[str, Any]:
    """Clear rasterized=True on vector artists when vector preservation is requested."""
    unrasterized = 0
    if not preserve_vector:
        return {"unrasterized_artists": 0}
    for ax in fig.get_axes():
        for group in (ax.lines, ax.patches, ax.collections, ax.texts):
            for artist in group:
                if getattr(artist, "get_rasterized", None) and artist.get_rasterized():
                    # Keep true bitmap images raster; clear vector artists
                    if not isinstance(artist, (AxesImage, BboxImage, FigureImage)):
                        artist.set_rasterized(False)
                        unrasterized += 1
    return {"unrasterized_artists": unrasterized}


def audit_embedded_images(fig: Figure) -> list[dict[str, Any]]:
    """Measure true native pixel dimensions and effective DPI of all embedded raster images."""
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    dpi = float(fig.dpi)
    records: list[dict[str, Any]] = []

    def _inspect(im: Any, location: str) -> None:
        if not im.get_visible():
            return
        arr = im.get_array()
        if arr is None:
            return
        np_arr = np.asarray(arr)
        if np_arr.ndim < 2:
            return
        src_h, src_w = int(np_arr.shape[0]), int(np_arr.shape[1])
        try:
            bbox_px = im.get_window_extent(renderer)
            disp_w_in = max(float(bbox_px.width) / dpi, 1e-6)
            disp_h_in = max(float(bbox_px.height) / dpi, 1e-6)
            eff_x = src_w / disp_w_in
            eff_y = src_h / disp_h_in
            eff_min = min(eff_x, eff_y)
        except Exception:
            disp_w_in = disp_h_in = 0.0
            eff_x = eff_y = eff_min = 0.0

        records.append(
            {
                "location": location,
                "native_pixel_width": src_w,
                "native_pixel_height": src_h,
                "display_width_mm": round(disp_w_in * MM_PER_INCH, 2),
                "display_height_mm": round(disp_h_in * MM_PER_INCH, 2),
                "effective_native_dpi_x": round(eff_x, 2),
                "effective_native_dpi_y": round(eff_y, 2),
                "effective_native_dpi_min": round(eff_min, 2),
                "upsampled_or_header_faked": False,
            }
        )

    for idx, im in enumerate(fig.images):
        _inspect(im, f"figure.images[{idx}]")
    for ax_idx, ax in enumerate(fig.get_axes()):
        for im_idx, im in enumerate(ax.images):
            _inspect(im, f"axes[{ax_idx}].images[{im_idx}]")
    return records


def resolve_target_dimensions_inches(fig: Figure, spec: dict[str, Any]) -> tuple[float, float, dict[str, Any]]:
    """Compute exact target (width_in, height_in) honoring width/height/min/max specs."""
    dims = spec["dimensions"]
    cur_w_in, cur_h_in = [float(x) for x in fig.get_size_inches()]
    aspect = cur_h_in / max(cur_w_in, 1e-6)

    w_mm = dims.get("width_mm")
    h_mm = dims.get("height_mm")
    min_w = dims.get("min_width_mm")
    max_w = dims.get("max_width_mm")
    min_h = dims.get("min_height_mm")
    max_h = dims.get("max_height_mm")

    if w_mm is not None and h_mm is not None:
        tw_mm, th_mm = float(w_mm), float(h_mm)
    elif w_mm is not None:
        tw_mm = float(w_mm)
        th_mm = tw_mm * aspect
        if max_h is not None and th_mm > max_h:
            th_mm = float(max_h)
        if min_h is not None and th_mm < min_h:
            th_mm = float(min_h)
    elif h_mm is not None:
        th_mm = float(h_mm)
        tw_mm = th_mm / max(aspect, 1e-6)
        if max_w is not None and tw_mm > max_w:
            tw_mm = float(max_w)
        if min_w is not None and tw_mm < min_w:
            tw_mm = float(min_w)
    else:
        tw_mm = cur_w_in * MM_PER_INCH
        th_mm = cur_h_in * MM_PER_INCH
        if max_w is not None and tw_mm > max_w:
            scale = float(max_w) / tw_mm
            tw_mm *= scale
            th_mm *= scale
        if min_w is not None and tw_mm < min_w:
            scale = float(min_w) / tw_mm
            tw_mm *= scale
            th_mm *= scale
        if max_h is not None and th_mm > max_h:
            scale = float(max_h) / th_mm
            tw_mm *= scale
            th_mm *= scale
        if min_h is not None and th_mm < min_h:
            scale = float(min_h) / th_mm
            tw_mm *= scale
            th_mm *= scale

    tw_in = tw_mm / MM_PER_INCH
    th_in = th_mm / MM_PER_INCH
    return tw_in, th_in, {
        "target_width_mm": round(tw_mm, 4),
        "target_height_mm": round(th_mm, 4),
        "target_width_in": round(tw_in, 6),
        "target_height_in": round(th_in, 6),
    }


def _compute_full_content_bbox_inches(fig: Figure) -> Bbox:
    """Measure the exact union bounding box (in inches) of all visible figure content."""
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    dpi = float(fig.dpi)

    boxes: list[Bbox] = []
    try:
        tb = fig.get_tightbbox(renderer)
        if tb is not None and np.all(np.isfinite([tb.x0, tb.y0, tb.x1, tb.y1])) and tb.width > 0 and tb.height > 0:
            boxes.append(tb)
    except Exception:
        pass

    extra_artists: list[Any] = []
    extra_artists.extend(fig.texts)
    extra_artists.extend(fig.legends)
    for ax in fig.get_axes():
        leg = ax.get_legend()
        if leg is not None:
            extra_artists.append(leg)
        extra_artists.append(ax.title)
        extra_artists.append(ax.xaxis.label)
        extra_artists.append(ax.yaxis.label)
        extra_artists.extend(ax.texts)
        extra_artists.extend(ax.get_xticklabels())
        extra_artists.extend(ax.get_yticklabels())

    for art in extra_artists:
        try:
            if not art.get_visible():
                continue
            if isinstance(art, Text) and not art.get_text().strip():
                continue
            bb_px = art.get_window_extent(renderer)
            if bb_px is None or bb_px.width <= 0 or bb_px.height <= 0:
                continue
            bb_in = Bbox.from_extents(bb_px.x0 / dpi, bb_px.y0 / dpi, bb_px.x1 / dpi, bb_px.y1 / dpi)
            if np.all(np.isfinite([bb_in.x0, bb_in.y0, bb_in.x1, bb_in.y1])):
                boxes.append(bb_in)
        except Exception:
            continue

    if not boxes:
        w, h = fig.get_size_inches()
        return Bbox.from_extents(0.0, 0.0, float(w), float(h))
    return Bbox.union(boxes)


def fit_layout_inside_fixed_canvas(fig: Figure, target_w_in: float, target_h_in: float) -> dict[str, Any]:
    """Fit all axes, titles, labels, colorbars, and legends cleanly inside the exact
    fixed figure canvas (target_w_in x target_h_in) without changing physical dimensions.
    """
    fig.set_size_inches(target_w_in, target_h_in, forward=True)
    pad_in = min(0.08, 0.028 * min(target_w_in, target_h_in))  # ~2 mm safe margin

    # Pre-check overly wide titles / suptitles that physically exceed canvas width and wrap cleanly at word boundaries
    max_text_w_in = max(target_w_in - 2.0 * pad_in, 0.5)
    wrapped_titles = 0
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    dpi = float(fig.dpi)
    candidate_titles: list[Text] = list(fig.texts)
    for ax in fig.get_axes():
        candidate_titles.append(ax.title)
    for t in candidate_titles:
        if not t.get_visible():
            continue
        raw_txt = t.get_text()
        if not raw_txt or not raw_txt.strip() or "\n" in raw_txt or "$" in raw_txt:
            continue
        try:
            tbb = t.get_window_extent(renderer)
            tw_actual_in = tbb.width / dpi
            if tw_actual_in > max_text_w_in * 0.98 and len(raw_txt.strip()) >= 12:
                ratio = (max_text_w_in * 0.92) / max(tw_actual_in, 1e-6)
                target_cols = max(12, int(math.floor(len(raw_txt.strip()) * ratio)))
                wrapped = textwrap.fill(raw_txt.strip(), width=target_cols, break_long_words=False, break_on_hyphens=False)
                if wrapped != raw_txt.strip():
                    t.set_text(wrapped)
                    wrapped_titles += 1
        except Exception:
            continue

    # Measure initial tight bbox
    bbox = _compute_full_content_bbox_inches(fig)

    def _overflows(bb: Bbox) -> tuple[float, float, float, float]:
        return (
            max(0.0, pad_in - bb.x0),
            max(0.0, bb.x1 - (target_w_in - pad_in)),
            max(0.0, pad_in - bb.y0),
            max(0.0, bb.y1 - (target_h_in - pad_in)),
        )

    init_ov = _overflows(bbox)
    iterations = 0
    used_tight_layout = False

    # Always resolve inter-subplot collisions on multi-axes figures (preferring constrained_layout for colorbars, else tight_layout)
    axes_list = fig.get_axes()
    visible_fig_texts = [t for t in fig.texts if t.get_visible() and t.get_text().strip()]
    top_fig_texts = [t for t in visible_fig_texts if t.get_position()[1] >= 0.85]
    bottom_fig_texts = [t for t in visible_fig_texts if t.get_position()[1] <= 0.15]

    if fig.get_layout_engine() is None and len(axes_list) >= 1:
        need_layout = (len(axes_list) > 1) or (max(init_ov) > 0.002)
        if need_layout:
            saved_positions = [ax.get_position().frozen() for ax in axes_list]
            applied_cl = False
            if len(axes_list) > 1:
                try:
                    with warnings.catch_warnings():
                        warnings.simplefilter("ignore")
                        fig.set_layout_engine("constrained")
                        fig.canvas.draw()
                        # Freeze positions computed by constrained_layout so subsequent affine check never fights it
                        cl_positions = [ax.get_position().frozen() for ax in axes_list]
                        fig.set_layout_engine(None)
                        for ax, pos in zip(axes_list, cl_positions):
                            ax.set_position(pos)
                    cand_bb = _compute_full_content_bbox_inches(fig)
                    bbox = cand_bb
                    used_tight_layout = True
                    applied_cl = True
                except Exception:
                    try:
                        fig.set_layout_engine(None)
                    except Exception:
                        pass
                    for ax, pos in zip(axes_list, saved_positions):
                        ax.set_position(pos)

            if not applied_cl:
                top_rect = 0.99
                if top_fig_texts:
                    max_lines = max(t.get_text().count("\n") + 1 for t in top_fig_texts)
                    top_rect = max(0.84, 0.99 - 0.065 * max_lines)
                bot_rect = 0.07 if bottom_fig_texts else 0.01
                try:
                    with warnings.catch_warnings():
                        warnings.simplefilter("ignore")
                        fig.tight_layout(pad=0.65, h_pad=1.0, w_pad=1.4, rect=[0.01, bot_rect, 0.99, top_rect])
                    cand_bb = _compute_full_content_bbox_inches(fig)
                    if len(axes_list) > 1 or max(_overflows(cand_bb)) < max(init_ov):
                        bbox = cand_bb
                        used_tight_layout = True
                    else:
                        for ax, pos in zip(axes_list, saved_positions):
                            ax.set_position(pos)
                except Exception:
                    for ax, pos in zip(axes_list, saved_positions):
                        ax.set_position(pos)

    # Iterative affine canvas-inset fitter (works on ANY layout: GridSpec, colorbars, twinx, outside legends, suptitles!)
    ov = _overflows(bbox)
    if max(ov) > 0.002:
        # Freeze any layout engine before manual affine refinement
        try:
            fig.set_layout_engine(None)
        except Exception:
            pass

        for it in range(10):
            ov_l, ov_r, ov_b, ov_t = _overflows(bbox)
            if max(ov_l, ov_r, ov_b, ov_t) <= 0.002:
                break
            iterations = it + 1

            axes_list = fig.get_axes()
            if axes_list:
                positions = [ax.get_position().frozen() for ax in axes_list]
                union_x0 = min(p.x0 for p in positions)
                union_y0 = min(p.y0 for p in positions)
                union_x1 = max(p.x1 for p in positions)
                union_y1 = max(p.y1 for p in positions)
                cur_uw = max(union_x1 - union_x0, 1e-4)
                cur_uh = max(union_y1 - union_y0, 1e-4)

                # Shift/shrink axes union box inward by normalized overflow
                gain = 1.05
                dx_l = (ov_l / target_w_in) * gain
                dx_r = (ov_r / target_w_in) * gain
                dy_b = (ov_b / target_h_in) * gain
                dy_t = (ov_t / target_h_in) * gain

                new_x0 = union_x0 + dx_l
                new_x1 = union_x1 - dx_r
                new_y0 = union_y0 + dy_b
                new_y1 = union_y1 - dy_t

                # Guard against collapsing axes below 25% of canvas
                min_span = 0.25
                if (new_x1 - new_x0) < min_span:
                    mid = 0.5 * (new_x0 + new_x1)
                    new_x0 = max(0.05, mid - 0.5 * min_span)
                    new_x1 = min(0.95, new_x0 + min_span)
                if (new_y1 - new_y0) < min_span:
                    mid = 0.5 * (new_y0 + new_y1)
                    new_y0 = max(0.05, mid - 0.5 * min_span)
                    new_y1 = min(0.95, new_y0 + min_span)

                sx = (new_x1 - new_x0) / cur_uw
                sy = (new_y1 - new_y0) / cur_uh

                for ax, p in zip(axes_list, positions):
                    nx0 = new_x0 + (p.x0 - union_x0) * sx
                    ny0 = new_y0 + (p.y0 - union_y0) * sy
                    nw = p.width * sx
                    nh = p.height * sy
                    ax.set_position([nx0, ny0, nw, nh])

            # Also pull overflowing figure-level texts (e.g., suptitle / footnotes) inward
            renderer = fig.canvas.get_renderer()
            dpi = float(fig.dpi)
            for ft in fig.texts:
                if not ft.get_visible() or not ft.get_text().strip():
                    continue
                try:
                    tbb = ft.get_window_extent(renderer)
                    tx0, ty0 = tbb.x0 / dpi, tbb.y0 / dpi
                    tx1, ty1 = tbb.x1 / dpi, tbb.y1 / dpi
                    x, y = ft.get_position()
                    if tx0 < pad_in:
                        x += (pad_in - tx0) / target_w_in
                    if tx1 > target_w_in - pad_in:
                        x -= (tx1 - (target_w_in - pad_in)) / target_w_in
                    if ty0 < pad_in:
                        y += (pad_in - ty0) / target_h_in
                    if ty1 > target_h_in - pad_in:
                        y -= (ty1 - (target_h_in - pad_in)) / target_h_in
                    ft.set_position((max(0.01, min(0.99, x)), max(0.01, min(0.99, y))))
                except Exception:
                    continue

            # Pull overflowing figure-level legends inward if needed
            for fleg in fig.legends:
                if not fleg.get_visible():
                    continue
                try:
                    lbb = fleg.get_window_extent(renderer)
                    lx0, ly0 = lbb.x0 / dpi, lbb.y0 / dpi
                    lx1, ly1 = lbb.x1 / dpi, lbb.y1 / dpi
                    if lx0 < pad_in or lx1 > target_w_in - pad_in or ly0 < pad_in or ly1 > target_h_in - pad_in:
                        anchor = fleg.get_bbox_to_anchor().transformed(fig.transFigure.inverted())
                        ax0, ay0 = anchor.x0, anchor.y0
                        if lx0 < pad_in:
                            ax0 += (pad_in - lx0) / target_w_in
                        if lx1 > target_w_in - pad_in:
                            ax0 -= (lx1 - (target_w_in - pad_in)) / target_w_in
                        if ly0 < pad_in:
                            ay0 += (pad_in - ly0) / target_h_in
                        if ly1 > target_h_in - pad_in:
                            ay0 -= (ly1 - (target_h_in - pad_in)) / target_h_in
                        fleg.set_bbox_to_anchor((ax0, ay0), transform=fig.transFigure)
                except Exception:
                    continue

            bbox = _compute_full_content_bbox_inches(fig)

    final_ov = _overflows(bbox)
    clipped_any = (
        bbox.x0 < -0.002
        or bbox.y0 < -0.002
        or bbox.x1 > target_w_in + 0.002
        or bbox.y1 > target_h_in + 0.002
    )
    return {
        "fixed_canvas_in": [round(target_w_in, 6), round(target_h_in, 6)],
        "safe_pad_mm": round(pad_in * MM_PER_INCH, 2),
        "used_tight_layout": used_tight_layout,
        "wrapped_overflow_titles": wrapped_titles,
        "iterations": iterations,
        "initial_overflow_mm": [round(x * MM_PER_INCH, 3) for x in init_ov],
        "final_overflow_mm": [round(x * MM_PER_INCH, 3) for x in final_ov],
        "content_bbox_mm": {
            "x0": round(bbox.x0 * MM_PER_INCH, 3),
            "y0": round(bbox.y0 * MM_PER_INCH, 3),
            "x1": round(bbox.x1 * MM_PER_INCH, 3),
            "y1": round(bbox.y1 * MM_PER_INCH, 3),
        },
        "canvas_bbox_mm": {
            "x0": 0.0,
            "y0": 0.0,
            "x1": round(target_w_in * MM_PER_INCH, 3),
            "y1": round(target_h_in * MM_PER_INCH, 3),
        },
        "geometry_clipped": bool(clipped_any),
    }


def prepare_figure(script_path: Path, spec: dict[str, Any]) -> tuple[Figure, dict[str, Any]]:
    """Full end-to-end figure preparation pipeline."""
    font_index = FontIndex()
    base_chain, font_meta = configure_rcparams_for_spec(spec, font_index)

    with warnings.catch_warnings(record=True) as load_warns:
        warnings.simplefilter("always")
        fig = load_figure_from_script(script_path)

    # 1. Target exact physical dimensions
    tw_in, th_in, dim_meta = resolve_target_dimensions_inches(fig, spec)
    fig.set_size_inches(tw_in, th_in, forward=True)

    # 2. Fonts, font sizes & glyph coverage
    font_audit = enforce_fonts_and_glyphs(fig, spec, font_index, base_chain)
    font_audit.update(font_meta)

    # 3. Minimum / maximum line width enforcement
    lw_audit = enforce_line_widths(fig, spec["line_width"].get("min_pt"), spec["line_width"].get("max_pt"))

    # 4. Vector retention
    vec_audit = enforce_vector_retention(fig, bool(spec["vector"].get("preserve_vector")))

    # 5. Transparency handling
    trans = spec["transparency"]
    if trans["must_flatten"]:
        trans_audit = flatten_figure_transparency(fig, bg_color=trans.get("background_color", "white"))
    else:
        if trans.get("transparent_background"):
            fig.patch.set_facecolor("none")
            fig.patch.set_alpha(0.0)
        trans_audit = {"flattened_artists": 0, "policy": trans["policy"]}

    # 6. Fit all artists cleanly inside exact fixed canvas (zero clipping!)
    layout_audit = fit_layout_inside_fixed_canvas(fig, tw_in, th_in)

    # Refresh expected visible text snapshot AFTER final layout so AutoLocator ticks match the final rendered canvas
    fig.canvas.draw()
    final_texts = _iter_all_texts(fig, in_range_ticks_only=True)
    final_strings = [t.get_text().strip() for t in final_texts if t.get_visible() and t.get_text().strip()]
    final_sizes = [float(t.get_fontsize()) for t in final_texts if t.get_visible() and t.get_text().strip()]
    font_audit["visible_text_count"] = len(final_strings)
    font_audit["expected_texts"] = final_strings
    font_audit["has_mathtext"] = any("$" in s for s in final_strings)
    if final_sizes:
        font_audit["artist_min_font_size_pt"] = min(final_sizes)
        font_audit["artist_max_font_size_pt"] = max(final_sizes)

    # 7. Audit embedded raster images at final physical display size
    embedded_images = audit_embedded_images(fig)

    prep_report = {
        "dimensions": dim_meta,
        "fonts": font_audit,
        "line_width": lw_audit,
        "vector": vec_audit,
        "transparency": trans_audit,
        "layout": layout_audit,
        "embedded_images": embedded_images,
        "load_warnings": [str(w.message) for w in load_warns],
    }
    return fig, prep_report
