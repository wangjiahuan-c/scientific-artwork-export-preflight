#!/usr/bin/env python3
"""Phase 0 runtime, input, font, and tool discovery for S06 artwork export."""
from __future__ import annotations

import argparse
import importlib
import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any


def _cmd_version(candidates: list[str], args: list[str]) -> dict[str, Any]:
    for name in candidates:
        path = shutil.which(name)
        if not path:
            continue
        try:
            proc = subprocess.run(
                [path, *args],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            out = (proc.stdout or proc.stderr or "").strip().splitlines()
            first = out[0].strip() if out else ""
            return {"available": True, "binary": path, "version": first}
        except Exception as exc:  # pragma: no cover
            return {"available": True, "binary": path, "version": f"error: {exc}"}
    return {"available": False, "binary": None, "version": None}


def _pkg_info(module_names: list[str]) -> dict[str, Any]:
    for mod_name in module_names:
        try:
            mod = importlib.import_module(mod_name)
            ver = getattr(mod, "__version__", None) or getattr(mod, "version", None)
            if callable(ver):
                ver = None
            return {"available": True, "module": mod_name, "version": str(ver) if ver else "installed"}
        except Exception:
            continue
    return {"available": False, "module": module_names[0], "version": None}


def discover_icc_profiles() -> dict[str, list[str]]:
    search_dirs = [
        Path("/usr/share/color/icc"),
        Path("/usr/local/share/color/icc"),
        Path("/usr/share/ghostscript"),
        Path("/usr/share/icc"),
        Path("/Library/ColorSync/Profiles"),
        Path("C:/Windows/System32/spool/drivers/color"),
    ]
    cmyk: list[str] = []
    rgb: list[str] = []
    for root in search_dirs:
        if not root.exists():
            continue
        try:
            for p in root.rglob("*"):
                if not p.is_file():
                    continue
                if p.suffix.lower() not in {".icc", ".icm"}:
                    continue
                low = p.name.lower()
                if any(tok in low for tok in ("cmyk", "swop", "fogra", "coated", "uncoated", "japancolor", "isocoated")):
                    cmyk.append(str(p))
                elif any(tok in low for tok in ("srgb", "rgb", "adobergb")):
                    rgb.append(str(p))
        except Exception:
            continue
    return {"cmyk": sorted(set(cmyk))[:20], "rgb": sorted(set(rgb))[:20]}


def discover_fonts() -> dict[str, Any]:
    try:
        import matplotlib.font_manager as fm

        families = sorted({f.name for f in fm.fontManager.ttflist})
        key_families = [
            "Arial",
            "Helvetica",
            "Liberation Sans",
            "Nimbus Sans",
            "TeX Gyre Heros",
            "DejaVu Sans",
            "Times New Roman",
            "Liberation Serif",
            "DejaVu Serif",
            "Noto Sans CJK SC",
            "Noto Sans SC",
            "WenQuanYi Micro Hei",
            "SimHei",
            "Microsoft YaHei",
            "STIXGeneral",
        ]
        present = {fam: (fam in families) for fam in key_families}
        cjk_candidates = [
            fam
            for fam in families
            if any(
                k in fam.lower()
                for k in ("cjk", "noto sans sc", "han", "wenquanyi", "simhei", "simsun", "yahei", "pingfang", "heiti", "songti", "ukai", "uming", "dengxian", "kaiti", "fangsong", "source han")
            )
        ]
        return {
            "total_ttf_families": len(families),
            "key_families_present": present,
            "cjk_families": cjk_candidates[:30],
        }
    except Exception as exc:
        return {"error": str(exc)}


def scan_inputs(input_dir: Path) -> dict[str, Any]:
    if not input_dir.exists():
        return {"exists": False, "files": [], "json_files": [], "python_files": []}
    files = sorted(
        str(p.relative_to(input_dir)).replace("\\", "/")
        for p in input_dir.rglob("*")
        if p.is_file()
    )
    json_files = [f for f in files if f.lower().endswith(".json")]
    py_files = [f for f in files if f.lower().endswith(".py")]
    case_json = None
    case_path = input_dir / "case.json"
    if case_path.exists():
        try:
            case_json = json.loads(case_path.read_text(encoding="utf-8"))
        except Exception as exc:
            case_json = {"parse_error": str(exc)}
    return {
        "exists": True,
        "files": files,
        "json_files": json_files,
        "python_files": py_files,
        "case_json": case_json,
    }


def collect_runtime_report(input_dir: Path | None = None) -> dict[str, Any]:
    report: dict[str, Any] = {
        "python": {
            "executable": sys.executable,
            "version": platform.python_version(),
            "platform": platform.platform(),
        },
        "python_packages": {
            "matplotlib": _pkg_info(["matplotlib"]),
            "pillow": _pkg_info(["PIL"]),
            "numpy": _pkg_info(["numpy"]),
            "pypdf": _pkg_info(["pypdf", "PyPDF2"]),
            "pymupdf": _pkg_info(["pymupdf", "fitz"]),
            "fonttools": _pkg_info(["fontTools"]),
            "tifffile": _pkg_info(["tifffile"]),
            "pikepdf": _pkg_info(["pikepdf"]),
            "pdfplumber": _pkg_info(["pdfplumber"]),
        },
        "cli_tools": {
            "ghostscript": _cmd_version(["gs", "gswin64c", "gswin32c"], ["--version"]),
            "pdffonts": _cmd_version(["pdffonts"], ["-v"]),
            "pdfinfo": _cmd_version(["pdfinfo"], ["-v"]),
            "pdftoppm": _cmd_version(["pdftoppm"], ["-v"]),
            "mutool": _cmd_version(["mutool"], ["-v"]),
            "tiffinfo": _cmd_version(["tiffinfo"], ["-h"]),
            "identify": _cmd_version(["identify", "magick"], ["-version"]),
        },
        "icc_profiles": discover_icc_profiles(),
        "fonts": discover_fonts(),
        "cwd": os.getcwd(),
    }
    if input_dir is not None:
        report["inputs"] = scan_inputs(input_dir)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Inspect runtime capabilities and inputs for S06 artwork export.")
    parser.add_argument("--input-dir", type=Path, default=Path("/input"), help="Input directory to scan")
    parser.add_argument("--out", type=Path, default=None, help="Optional JSON path to write report")
    args = parser.parse_args(argv)

    report = collect_runtime_report(args.input_dir)
    text = json.dumps(report, indent=2, ensure_ascii=False)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
