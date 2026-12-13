#!/usr/bin/env python3
"""Comprehensive local regression test suite for S06 scientific-artwork-export-preflight.

All generated binary artworks (TIFF, PDF, EPS, preview PNGs) are created strictly
inside an isolated TemporaryDirectory so the Skill submission folder remains 100% pure text.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

SKILL_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from export_artwork import run_pipeline  # noqa: E402
from validate_outputs import validate_output_directory  # noqa: E402

ALLOWED_TEXT_EXTENSIONS = {
    ".md", ".txt", ".json", ".yaml", ".yml", ".toml", ".csv",
    ".tex", ".py", ".sh", ".js", ".html", ".css", ".svg",
}


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


PLOT_CLIPPING_SYMBOLS = '''
import numpy as np
import matplotlib.pyplot as plt

def make_figure():
    x = np.linspace(0, 10, 120)
    y1 = np.sin(x) * np.exp(-0.15 * x)
    y2 = np.cos(x) * np.exp(-0.12 * x)
    fig, ax = plt.subplots(figsize=(6, 4))
    ax.plot(x, y1, lw=0.15, color="#1f77b4", label="α-phase (25 °C)")
    ax.plot(x, y2, lw=0.20, color="#d62728", linestyle="--", label="β-phase (CO₂ ± 0.5)")
    ax.set_xlabel("Reaction Time (10 μm pore, Δt / s)", fontsize=5.5)
    ax.set_ylabel("ΔG° (kJ·mol⁻¹)", fontsize=5.5)
    ax.set_xticks([0, 2, 4, 6, 8, 10])
    ax.set_xticklabels(["Baseline −10", "Stage 2.0", "Stage 4.0", "Stage 6.0", "Stage 8.0", "Equilibrium 10.0"], rotation=42, ha="right", fontsize=5)
    ax.legend(loc="upper left", bbox_to_anchor=(1.03, 1.0), fontsize=5.5, frameon=True)
    fig.suptitle("Catalytic Kinetics & Thermodynamic Stability Across Regimes", fontsize=11, y=0.99)
    return fig
'''

PLOT_ALPHA_CMYK = '''
import numpy as np
import matplotlib.pyplot as plt

def make_figure():
    x = np.linspace(0, 8, 100)
    y = 1.5 * np.exp(-0.3 * x) + 0.2
    err = 0.18 * np.ones_like(x)
    fig, ax = plt.subplots(figsize=(7, 4.2))
    ax.fill_between(x, y - err, y + err, color="#2b8cbe", alpha=0.25, label="95% CI")
    ax.plot(x, y, color="#045a8d", lw=1.2, label="Measured Mean")
    ax.set_title("Decay Curve with Confidence Band")
    ax.set_xlabel("Time (min)")
    ax.set_ylabel("Concentration (mM)")
    ax.legend(framealpha=0.8)
    return fig
'''

PLOT_CJK_TWINX_TRANSPARENCY = '''
import numpy as np
import matplotlib.pyplot as plt

def make_figure():
    x = np.linspace(20, 100, 80)
    y1 = 0.02 * (x - 20) ** 1.2 + 0.5
    y2 = 100.0 * np.exp(-0.03 * (x - 20))
    fig, ax1 = plt.subplots(figsize=(5.5, 4.0))
    ax1.fill_between(x, y1 - 0.3, y1 + 0.3, color="#31a354", alpha=0.3, label="误差带")
    ax1.plot(x, y1, color="#006837", lw=0.12, label="吸收强度 (α-相)")
    ax1.scatter(x[::8], y1[::8], color="#e6550d", alpha=0.45, s=22, label="采样点")
    ax1.set_xlabel("温度 (°C)", fontsize=6)
    ax1.set_ylabel("吸收强度 (a.u.)", fontsize=6)
    ax2 = ax1.twinx()
    ax2.plot(x, y2, color="#3182bd", lw=0.8, linestyle=":", label="CO₂ 转化率 (%)")
    ax2.set_ylabel("CO₂ 转化率 (%)", fontsize=6)
    ax1.set_title("催化反应动力学 (10 μm)", fontsize=10)
    ax1.legend(loc="upper left", framealpha=0.75, fontsize=6)
    return fig
'''

PLOT_EPS_COLORBAR_ALPHA = '''
import numpy as np
import matplotlib.pyplot as plt

def make_figure():
    rng = np.random.default_rng(42)
    x = np.linspace(-5, 5, 60)
    y = np.tanh(x)
    fig, ax = plt.subplots(figsize=(5, 3.8))
    ax.fill_between(x, y - 0.15, y + 0.15, color="#756bb1", alpha=0.25)
    sc = ax.scatter(x, y + rng.normal(0, 0.05, size=len(x)), c=x, cmap="viridis", alpha=0.75, s=18, edgecolors="#222222", linewidths=0.12)
    ax.plot(x, y, color="#111111", lw=0.15)
    cb = fig.colorbar(sc, ax=ax)
    cb.set_label("Field Strength (μT ± 0.1)")
    ax.set_xlabel("Detuning Δ (MHz)")
    ax.set_ylabel("Normalized Response (−1 to +1)")
    ax.set_title("Spectroscopic Response at 25 °C")
    return fig
'''

PLOT_LOWRES_IMSHOW = '''
import numpy as np
import matplotlib.pyplot as plt

def make_figure():
    rng = np.random.default_rng(7)
    low_res = rng.integers(0, 255, size=(64, 64, 3), dtype=np.uint8)
    fig, ax = plt.subplots(figsize=(4, 3))
    ax.imshow(low_res)
    ax.set_title("Low-Res Embedded Microscopy Tile (64x64 px)")
    ax.set_xlabel("X (px)")
    ax.set_ylabel("Y (px)")
    return fig
'''

PLOT_MULTIPANEL_MATHTEXT_LOG = r'''
import numpy as np
import matplotlib.pyplot as plt

def make_figure():
    fig, axes = plt.subplots(2, 2, figsize=(8, 6))
    x = np.logspace(-3, 2, 100)
    axes[0, 0].loglog(x, x ** 0.7, lw=0.2, color="#1b9e77", label=r"$y = x^{0.7}$")
    axes[0, 0].set_title(r"A. Kinetics ($\Delta G^\circ = -RT\ln K$)")
    axes[0, 0].set_xlabel(r"Concentration ($\mathrm{mol\cdot L^{-1}}$)")
    axes[0, 0].set_ylabel(r"Rate ($\mathrm{s^{-1}}$)")
    axes[0, 0].legend(fontsize=6)

    t = np.linspace(0, 2 * np.pi, 120)
    axes[0, 1].fill_between(t, np.sin(t) - 0.2, np.sin(t) + 0.2, color="#d95f02", alpha=0.3)
    axes[0, 1].plot(t, np.sin(t), color="#d95f02", lw=0.8)
    axes[0, 1].set_title(r"B. $\mathrm{CO_2}$ Flux (25 °C)")
    axes[0, 1].set_xlabel("Phase (rad)")

    z = np.outer(np.linspace(0, 1, 512), np.linspace(0, 1, 512))
    im = axes[1, 0].imshow(z, cmap="magma", aspect="auto")
    axes[1, 0].set_title("C. High-Res Spatial Map")
    cb = fig.colorbar(im, ax=axes[1, 0])
    cb.set_label("Intensity (a.u.)")

    cats = ["Ctrl", "Treat α", "Treat β", "Treat γ"]
    vals = [1.2, 2.4, 1.9, 3.1]
    axes[1, 1].bar(cats, vals, color="#7570b3", alpha=0.8, edgecolor="#222222", linewidth=0.2)
    axes[1, 1].set_title("D. Group Comparison")
    axes[1, 1].set_ylabel("Yield (%)")

    fig.suptitle("Multi-Panel Quantitative Analysis Across Regimes (a–d)", fontsize=11)
    return fig
'''

PLOT_HIGHRES_IMSHOW_CMYK = '''
import numpy as np
import matplotlib.pyplot as plt

def make_figure():
    yy, xx = np.mgrid[0:600, 0:600]
    img = np.zeros((600, 600, 3), dtype=np.uint8)
    img[:, :, 0] = (xx * 255 // 599).astype(np.uint8)
    img[:, :, 1] = (yy * 255 // 599).astype(np.uint8)
    img[:, :, 2] = 180
    fig, ax = plt.subplots(figsize=(4, 3))
    ax.imshow(img)
    ax.set_title("High-Res Embedded Tile (600x600 px)")
    ax.set_xlabel("X (px)")
    ax.set_ylabel("Y (px)")
    return fig
'''


def run_all_tests(audit_package: bool = True) -> dict[str, Any]:
    results: list[dict[str, Any]] = []

    def _record(name: str, ok: bool, detail: dict[str, Any]) -> None:
        results.append({"test": name, "pass": bool(ok), "detail": detail})
        status = "PASS" if ok else "FAIL"
        print(f"[{status}] {name}")
        if not ok:
            print("  DETAIL:", json.dumps(detail, indent=2, ensure_ascii=False))

    with tempfile.TemporaryDirectory(prefix="s06_selftest_") as td:
        root = Path(td)

        # Case 1: TIFF RGB LZW 300 DPI + clipping + symbols + hairlines + tiny fonts
        c1 = root / "case1"
        spec1 = _write(c1 / "req.json", json.dumps({
            "case_id": "SYN-01",
            "file_name": "fig1_kinetics.tif",
            "format": "TIFF",
            "width_mm": 89,
            "height_mm": 65,
            "dpi": 300,
            "color_mode": "RGB",
            "compression": "LZW",
            "transparency": "flatten",
            "min_line_width_pt": 0.5,
            "min_font_size_pt": 7,
            "max_file_size_mb": 5.0,
        }))
        plot1 = _write(c1 / "plot.py", PLOT_CLIPPING_SYMBOLS)
        art1, pre1_path, pre1 = run_pipeline(spec1, plot1, c1 / "out", verify_render_path=c1 / "work" / "preview.png")
        val1 = validate_output_directory(spec1, c1 / "out", write_result=True)
        ok1 = (
            pre1["all_pass"]
            and val1["valid"]
            and pre1["checks"]["format"]["measured"] == "TIFF"
            and pre1["checks"]["color_mode"]["measured"]["color_mode"] == "RGB"
            and pre1["checks"]["compression"]["measured"]["compression"] == "lzw"
            and not pre1["checks"]["transparency"]["measured"]["has_transparency_or_alpha"]
            and abs(pre1["checks"]["physical_size"]["measured"]["width_mm"] - 89.0) <= 0.2
            and abs(pre1["checks"]["physical_size"]["measured"]["height_mm"] - 65.0) <= 0.2
            and not pre1["checks"]["visual_integrity_and_clipping"]["measured"]["border_clipping_detected"]
            and pre1["checks"]["visual_integrity_and_clipping"]["measured"]["missing_glyph_warning_count"] == 0
        )
        _record("case1_tiff_rgb_lzw_300dpi_clipping_symbols", ok1, {"all_pass": pre1["all_pass"], "failed": pre1["summary"]["failed_checks"], "size": pre1["checks"]["physical_size"]["measured"], "visual": pre1["checks"]["visual_integrity_and_clipping"]["measured"], "val": val1})

        # Case 2: TIFF CMYK Deflate 600 DPI
        c2 = root / "case2"
        spec2 = _write(c2 / "req.json", json.dumps({
            "case_id": "SYN-02",
            "file_name": "fig2_cmyk.tiff",
            "format": "TIFF",
            "width_mm": 170,
            "height_mm": 100,
            "dpi": 600,
            "color_mode": "CMYK",
            "compression": "deflate",
            "allow_transparency": False,
            "max_file_size_mb": 25.0,
        }))
        plot2 = _write(c2 / "plot.py", PLOT_ALPHA_CMYK)
        art2, _, pre2 = run_pipeline(spec2, plot2, c2 / "out")
        ok2 = (
            pre2["all_pass"]
            and pre2["checks"]["color_mode"]["measured"]["color_mode"] == "CMYK"
            and pre2["checks"]["compression"]["measured"]["compression"] == "deflate"
            and abs(pre2["checks"]["resolution_dpi"]["measured"]["dpi_x"] - 600.0) <= 0.5
            and abs(pre2["checks"]["physical_size"]["measured"]["width_mm"] - 170.0) <= 0.2
        )
        _record("case2_tiff_cmyk_deflate_600dpi", ok2, {"all_pass": pre2["all_pass"], "failed": pre2["summary"]["failed_checks"], "color": pre2["checks"]["color_mode"]["measured"], "comp": pre2["checks"]["compression"]["measured"], "dpi": pre2["checks"]["resolution_dpi"]["measured"]})

        # Case 3: TIFF Grayscale PackBits 300 DPI
        c3 = root / "case3"
        spec3 = _write(c3 / "req.json", json.dumps({
            "case_id": "SYN-03",
            "file_name": "fig3_gray.tif",
            "format": "TIFF",
            "width_mm": 85,
            "height_mm": 60,
            "dpi": 300,
            "color_mode": "grayscale",
            "compression": "packbits",
            "max_file_size_mb": 5.0,
        }))
        plot3 = _write(c3 / "plot.py", PLOT_ALPHA_CMYK)
        _, _, pre3 = run_pipeline(spec3, plot3, c3 / "out")
        ok3 = (
            pre3["all_pass"]
            and pre3["checks"]["color_mode"]["measured"]["color_mode"] == "GRAYSCALE"
            and pre3["checks"]["compression"]["measured"]["compression"] == "packbits"
        )
        _record("case3_tiff_grayscale_packbits", ok3, {"all_pass": pre3["all_pass"], "failed": pre3["summary"]["failed_checks"], "color": pre3["checks"]["color_mode"]["measured"], "comp": pre3["checks"]["compression"]["measured"]})

        # Case 4: PDF Vector RGB + Type42 + flatten transparency + CJK + Greek + twinx + hairlines
        c4 = root / "case4"
        spec4 = _write(c4 / "req.json", json.dumps({
            "case_id": "SYN-04",
            "file_name": "fig4_vector_cjk.pdf",
            "format": "PDF",
            "width_mm": 120,
            "height_mm": 85,
            "color_mode": "RGB",
            "preserve_vector": True,
            "embed_fonts": True,
            "no_type3_fonts": True,
            "font_family": "Arial",
            "min_font_size_pt": 7,
            "transparency": "flatten",
            "min_line_width_pt": 0.5,
            "max_file_size_mb": 5.0,
        }))
        plot4 = _write(c4 / "plot.py", PLOT_CJK_TWINX_TRANSPARENCY)
        _, _, pre4 = run_pipeline(spec4, plot4, c4 / "out", verify_render_path=c4 / "work" / "preview.png")
        ok4 = (
            pre4["all_pass"]
            and pre4["checks"]["vector_retention"]["measured"]["vector_operator_count"] > 10
            and pre4["checks"]["fonts"]["measured"]["all_embedded"]
            and not pre4["checks"]["fonts"]["measured"]["has_type3_fonts"]
            and not pre4["checks"]["transparency"]["measured"]["has_transparency_or_alpha"]
            and (pre4["checks"]["line_width"]["measured"]["min_line_width_pt"] or 0) >= 0.49
            and pre4["checks"]["visual_integrity_and_clipping"]["measured"]["missing_glyph_warning_count"] == 0
        )
        _record("case4_pdf_vector_rgb_type42_flatten_cjk_twinx", ok4, {
            "all_pass": pre4["all_pass"],
            "failed": pre4["summary"]["failed_checks"],
            "fonts": pre4["checks"]["fonts"]["measured"],
            "trans": pre4["checks"]["transparency"]["measured"],
            "lw": pre4["checks"]["line_width"]["measured"],
            "visual": pre4["checks"]["visual_integrity_and_clipping"]["measured"],
        })

        # Case 5: PDF Vector CMYK
        c5 = root / "case5"
        spec5 = _write(c5 / "req.json", json.dumps({
            "case_id": "SYN-05",
            "file_name": "fig5_cmyk.pdf",
            "format": "PDF",
            "width_mm": 90,
            "height_mm": 70,
            "color_mode": "CMYK",
            "preserve_vector": True,
            "embed_fonts": True,
            "transparency": "flatten",
            "min_line_width_pt": 0.3,
        }))
        plot5 = _write(c5 / "plot.py", PLOT_ALPHA_CMYK)
        _, _, pre5 = run_pipeline(spec5, plot5, c5 / "out")
        ok5 = (
            pre5["all_pass"]
            and pre5["checks"]["color_mode"]["measured"]["color_mode"] == "CMYK"
            and pre5["checks"]["vector_retention"]["measured"]["vector_operator_count"] > 10
            and not pre5["checks"]["transparency"]["measured"]["has_transparency_or_alpha"]
        )
        _record("case5_pdf_vector_cmyk", ok5, {"all_pass": pre5["all_pass"], "failed": pre5["summary"]["failed_checks"], "color": pre5["checks"]["color_mode"]["measured"], "meta": pre5["export_metadata"]})

        # Case 6: PDF Vector Grayscale + preserve transparency
        c6 = root / "case6"
        spec6 = _write(c6 / "req.json", json.dumps({
            "case_id": "SYN-06",
            "file_name": "fig6_gray_alpha.pdf",
            "format": "PDF",
            "width_mm": 85,
            "height_mm": 65,
            "color_mode": "Grayscale",
            "preserve_vector": True,
            "embed_fonts": True,
            "allow_transparency": True,
        }))
        plot6 = _write(c6 / "plot.py", PLOT_ALPHA_CMYK)
        _, _, pre6 = run_pipeline(spec6, plot6, c6 / "out")
        ok6 = (
            pre6["all_pass"]
            and pre6["checks"]["color_mode"]["measured"]["color_mode"] == "GRAYSCALE"
            and pre6["checks"]["transparency"]["measured"]["has_transparency_or_alpha"]
        )
        _record("case6_pdf_vector_grayscale_preserve_alpha", ok6, {"all_pass": pre6["all_pass"], "failed": pre6["summary"]["failed_checks"], "color": pre6["checks"]["color_mode"]["measured"], "trans": pre6["checks"]["transparency"]["measured"]})

        # Case 7: EPS Vector RGB + alpha pre-flattening + colorbar + hairlines + symbols
        c7 = root / "case7"
        spec7 = _write(c7 / "req.json", json.dumps({
            "case_id": "SYN-07",
            "file_name": "fig7_spectra.eps",
            "format": "EPS",
            "width_mm": 100,
            "height_mm": 75,
            "color_mode": "RGB",
            "preserve_vector": True,
            "embed_fonts": True,
            "min_line_width_pt": 0.5,
            "min_font_size_pt": 7,
        }))
        plot7 = _write(c7 / "plot.py", PLOT_EPS_COLORBAR_ALPHA)
        _, _, pre7 = run_pipeline(spec7, plot7, c7 / "out")
        ok7 = (
            pre7["all_pass"]
            and pre7["checks"]["format"]["measured"] == "EPS"
            and abs(pre7["checks"]["physical_size"]["measured"]["width_mm"] - 100.0) <= 0.3
            and abs(pre7["checks"]["physical_size"]["measured"]["height_mm"] - 75.0) <= 0.3
            and (pre7["checks"]["line_width"]["measured"]["min_line_width_pt"] or 0) >= 0.49
            and pre7["checks"]["visual_integrity_and_clipping"]["measured"]["postscript_transparency_warning_count"] == 0
        )
        _record("case7_eps_vector_rgb_alpha_preflatten_colorbar", ok7, {
            "all_pass": pre7["all_pass"],
            "failed": pre7["summary"]["failed_checks"],
            "size": pre7["checks"]["physical_size"]["measured"],
            "lw": pre7["checks"]["line_width"]["measured"],
            "fonts": pre7["checks"]["fonts"]["measured"],
            "visual": pre7["checks"]["visual_integrity_and_clipping"]["measured"],
        })

        # Case 8: EPS Vector CMYK
        c8 = root / "case8"
        spec8 = _write(c8 / "req.json", json.dumps({
            "case_id": "SYN-08",
            "file_name": "fig8_cmyk.eps",
            "format": "EPS",
            "width_mm": 85,
            "height_mm": 60,
            "color_mode": "CMYK",
            "preserve_vector": True,
            "embed_fonts": True,
        }))
        plot8 = _write(c8 / "plot.py", PLOT_ALPHA_CMYK)
        _, _, pre8 = run_pipeline(spec8, plot8, c8 / "out")
        ok8 = (
            pre8["all_pass"]
            and pre8["checks"]["format"]["measured"] == "EPS"
            and pre8["checks"]["color_mode"]["measured"]["color_mode"] == "CMYK"
        )
        _record("case8_eps_vector_cmyk", ok8, {"all_pass": pre8["all_pass"], "failed": pre8["summary"]["failed_checks"], "color": pre8["checks"]["color_mode"]["measured"]})

        # Case 9: NEGATIVE HONESTY TEST — low-res 64x64 embedded bitmap vs 300 DPI requirement
        c9 = root / "case9"
        spec9 = _write(c9 / "req.json", json.dumps({
            "case_id": "SYN-09",
            "file_name": "fig9_lowres.pdf",
            "format": "PDF",
            "width_mm": 85,
            "height_mm": 65,
            "embedded_image_dpi": 300,
            "color_mode": "RGB",
        }))
        plot9 = _write(c9 / "plot.py", PLOT_LOWRES_IMSHOW)
        _, _, pre9 = run_pipeline(spec9, plot9, c9 / "out")
        emb_chk = pre9["checks"].get("embedded_raster_native_dpi", {})
        ok9 = (
            (not pre9["all_pass"])
            and (emb_chk.get("pass") is False)
            and (emb_chk.get("measured", {}).get("native_detail_restored_by_resampling") is False)
            and ((emb_chk.get("measured", {}).get("min_effective_native_dpi") or 999) < 120)
            and (pre9["external_software_compatibility"]["verified_in_external_gui_software"] is False)
        )
        _record("case9_honesty_lowres_embedded_bitmap_fails_truthfully", ok9, {"all_pass": pre9["all_pass"], "emb_chk": emb_chk})

        # Case 10: NEGATIVE HONESTY TEST — impossible uncompressed TIFF file size limit
        c10 = root / "case10"
        spec10 = _write(c10 / "req.json", json.dumps({
            "case_id": "SYN-10",
            "file_name": "fig10_huge_uncompressed.tif",
            "format": "TIFF",
            "width_mm": 180,
            "height_mm": 120,
            "dpi": 600,
            "color_mode": "RGB",
            "compression": "none",
            "max_file_size_mb": 1.0,
        }))
        plot10 = _write(c10 / "plot.py", PLOT_ALPHA_CMYK)
        _, _, pre10 = run_pipeline(spec10, plot10, c10 / "out")
        ok10 = (
            (not pre10["all_pass"])
            and (pre10["checks"]["file_size"]["pass"] is False)
            and (pre10["checks"]["compression"]["measured"]["compression"] == "none")
            and (pre10["checks"]["file_size"]["measured"]["mb"] > 20.0)
        )
        _record("case10_honesty_impossible_uncompressed_size_fails_truthfully", ok10, {"all_pass": pre10["all_pass"], "file_size": pre10["checks"]["file_size"], "comp": pre10["checks"]["compression"]})

        # Case 11: Nested schema + inches + root CLI shim + output hygiene negative checks
        c11 = root / "case11"
        spec11 = _write(c11 / "req.json", json.dumps({
            "case_id": "SYN-11",
            "output_filename": "fig11_nested.pdf",
            "requirements": {
                "dimensions": {"width": 3.5, "height": 2.5, "unit": "in"},
                "color": {"mode": "RGB"},
                "fonts": {"family": "Helvetica", "min_size_pt": 7, "embed": True},
                "line_width": {"min_pt": 0.5},
                "file_size": "2 MB",
            },
        }))
        plot11 = _write(c11 / "plot.py", PLOT_ALPHA_CMYK)
        proc11 = subprocess.run(
            [sys.executable, str(SKILL_ROOT / "export_artwork.py"), str(spec11), str(plot11), str(c11 / "out")],
            capture_output=True,
            text=True,
            check=False,
        )
        val11_clean = validate_output_directory(spec11, c11 / "out", write_result=True)
        # Negative hygiene test: drop stray file in output_dir and verify validator catches it
        (c11 / "out" / "stray_debug.txt").write_text("oops", encoding="utf-8")
        val11_dirty = validate_output_directory(spec11, c11 / "out", write_result=False)
        # Negative truthfulness test: tamper with preflight.json byte count and verify cross-check catches it
        pre11_p = c11 / "out" / "preflight.json"
        pre11_obj = json.loads(pre11_p.read_text(encoding="utf-8"))
        pre11_obj["checks"]["file_size"]["measured"]["bytes"] = 123
        pre11_p.write_text(json.dumps(pre11_obj), encoding="utf-8")
        val11_tampered = validate_output_directory(spec11, c11 / "out", write_result=False)

        ok11 = (
            proc11.returncode == 0
            and val11_clean["valid"]
            and val11_clean["all_pass"]
            and val11_clean["result_json_present"]
            and len(val11_dirty["warnings"]) > 0
            and (not val11_tampered["valid"])
        )
        _record("case11_nested_schema_root_cli_and_tamper_interception", ok11, {
            "rc": proc11.returncode,
            "clean": val11_clean,
            "dirty_warnings": val11_dirty["warnings"],
            "tampered_errors": val11_tampered["errors"],
        })

        # Case 12: Multi-panel 2x2 GridSpec + mathtext + log-scale + colorbar + high-res imshow
        c12 = root / "case12"
        spec12 = _write(c12 / "req.json", json.dumps({
            "case_id": "SYN-12",
            "file_name": "fig12_multipanel.pdf",
            "format": "PDF",
            "width_mm": 180,
            "height_mm": 135,
            "color_mode": "RGB",
            "preserve_vector": True,
            "embed_fonts": True,
            "no_type3_fonts": True,
            "transparency": "flatten",
            "min_line_width_pt": 0.5,
            "min_font_size_pt": 7,
            "embedded_image_dpi": 200,
        }))
        plot12 = _write(c12 / "plot.py", PLOT_MULTIPANEL_MATHTEXT_LOG)
        art12, _, pre12 = run_pipeline(spec12, plot12, c12 / "out", verify_render_path=c12 / "work" / "preview.png")
        ok12 = (
            pre12["all_pass"]
            and abs(pre12["checks"]["physical_size"]["measured"]["width_mm"] - 180.0) <= 0.2
            and abs(pre12["checks"]["physical_size"]["measured"]["height_mm"] - 135.0) <= 0.2
            and not pre12["checks"]["transparency"]["measured"]["has_transparency_or_alpha"]
            and (pre12["checks"]["line_width"]["measured"]["min_line_width_pt"] or 0) >= 0.49
            and pre12["checks"]["embedded_raster_native_dpi"]["pass"] is True
        )
        _record("case12_multipanel_mathtext_log_colorbar", ok12, {
            "all_pass": pre12["all_pass"],
            "failed": pre12["summary"]["failed_checks"],
            "emb": pre12["checks"].get("embedded_raster_native_dpi"),
            "visual": pre12["checks"]["visual_integrity_and_clipping"]["measured"],
        })

        # Case 13: High-res embedded RGB bitmap inside CMYK PDF (must convert image XObject to DeviceCMYK & pass 300 DPI)
        c13 = root / "case13"
        spec13 = _write(c13 / "req.json", json.dumps({
            "case_id": "SYN-13",
            "file_name": "fig13_highres_cmyk.pdf",
            "format": "PDF",
            "width_mm": 85,
            "height_mm": 65,
            "color_mode": "CMYK",
            "embedded_image_dpi": 300,
            "preserve_vector": True,
            "embed_fonts": True,
        }))
        plot13 = _write(c13 / "plot.py", PLOT_HIGHRES_IMSHOW_CMYK)
        art13, _, pre13 = run_pipeline(spec13, plot13, c13 / "out")
        ok13 = (
            pre13["all_pass"]
            and pre13["checks"]["color_mode"]["measured"]["color_mode"] == "CMYK"
            and pre13["checks"]["embedded_raster_native_dpi"]["pass"] is True
        )
        _record("case13_highres_embedded_bitmap_cmyk_pdf", ok13, {
            "all_pass": pre13["all_pass"],
            "failed": pre13["summary"]["failed_checks"],
            "color": pre13["checks"]["color_mode"]["measured"],
            "emb": pre13["checks"].get("embedded_raster_native_dpi"),
        })

        # Case 14: CMYK TIFF pure-K black ink verification + stdlib PDF parser fallback test
        from PIL import Image
        import numpy as np
        from preflight_inspector import _inspect_pdf_stdlib_fallback

        with Image.open(art2) as cmyk_im:
            cmyk_arr = np.asarray(cmyk_im)
            # Find pure dark ink pixels (high K, low CMY -> black-preserving GCR!)
            dark_k_pixels = cmyk_arr[(cmyk_arr[:, :, 3] >= 240) & (cmyk_arr[:, :, 0] <= 10) & (cmyk_arr[:, :, 1] <= 10) & (cmyk_arr[:, :, 2] <= 10)]
            has_pure_k_black = len(dark_k_pixels) > 100
        stdlib_pdf = _inspect_pdf_stdlib_fallback(art12)
        ok14 = (
            has_pure_k_black
            and stdlib_pdf["readable"]
            and abs(stdlib_pdf["width_mm"] - 180.0) <= 0.2
            and stdlib_pdf["vector_operator_count"] > 10
            and stdlib_pdf["all_fonts_embedded"]
        )
        _record("case14_cmyk_pure_k_black_and_stdlib_pdf_fallback", ok14, {
            "has_pure_k_black": has_pure_k_black,
            "pure_k_pixel_count": int(len(dark_k_pixels)),
            "stdlib_pdf_summary": {k: stdlib_pdf.get(k) for k in ("readable", "width_mm", "height_mm", "color_mode", "vector_operator_count", "all_fonts_embedded", "min_line_width_pt")},
        })

    # Case 12: Package hygiene & text-only / no-secret audit
    if audit_package:
        pkg_errors: list[str] = []
        file_count = 0
        total_bytes = 0
        secret_re = re.compile(r"(ghp_[A-Za-z0-9]{20,}|sk-[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|PLAYGROUND_TOKEN\s*=\s*['\"]?[A-Za-z0-9._-]{12,})")
        for p in sorted(SKILL_ROOT.rglob("*")):
            if any(part in {".git", "__pycache__", ".venv", "venv"} for part in p.parts):
                continue
            if p.is_symlink():
                pkg_errors.append(f"Symlink forbidden: {p}")
                continue
            if not p.is_file():
                continue
            file_count += 1
            sz = p.stat().st_size
            total_bytes += sz
            if p.name != "LICENSE" and p.suffix.lower() not in ALLOWED_TEXT_EXTENSIONS:
                pkg_errors.append(f"Disallowed file extension: {p.relative_to(SKILL_ROOT)}")
            try:
                content = p.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                pkg_errors.append(f"Non-UTF8 binary file: {p.relative_to(SKILL_ROOT)}")
                continue
            if secret_re.search(content):
                pkg_errors.append(f"Potential secret detected in {p.relative_to(SKILL_ROOT)}")

        skill_md = SKILL_ROOT / "SKILL.md"
        if not skill_md.exists():
            pkg_errors.append("Missing root SKILL.md")
        else:
            sm = skill_md.read_text(encoding="utf-8")
            if not (sm.startswith("---\n") and "name:" in sm[:600] and "description:" in sm[:800]):
                pkg_errors.append("SKILL.md missing valid YAML frontmatter (name, description)")

        sub_md = SKILL_ROOT / "SUBMISSION.md"
        if not sub_md.exists():
            pkg_errors.append("Missing root SUBMISSION.md")
        else:
            sub = sub_md.read_text(encoding="utf-8")
            for heading in ("好任务", "好作品", "好效果"):
                if heading not in sub:
                    pkg_errors.append(f"SUBMISSION.md missing required section: {heading}")

        _record("case15_package_text_only_frontmatter_and_secret_audit", len(pkg_errors) == 0, {
            "file_count": file_count,
            "total_bytes": total_bytes,
            "errors": pkg_errors,
        })

    passed = sum(1 for r in results if r["pass"])
    summary = {"passed": passed, "total": len(results), "all_passed": passed == len(results), "results": results}
    print(f"\nSUMMARY: {passed}/{len(results)} tests passed.")
    return summary


if __name__ == "__main__":
    skip_pkg = "--skip-package-audit" in sys.argv
    res = run_all_tests(audit_package=not skip_pkg)
    raise SystemExit(0 if res["all_passed"] else 1)
