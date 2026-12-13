#!/usr/bin/env python3
"""Main runtime CLI for S06 scientific artwork normative export and preflight.

Required invocation contract:
    python3 export_artwork.py <要求.json> <作图脚本.py> <输出目录>

Outputs written inside <输出目录>:
    1. <file_name>      Exported TIFF, PDF, or EPS matching <要求.json>
    2. preflight.json   Truthful real-file inspection report with required/measured/pass/all_pass
    3. (optional) result.json if --write-result is passed (or generated via validate_outputs.py)
"""
from __future__ import annotations

import argparse
import json
import sys
import traceback
from pathlib import Path
from typing import Any

# Ensure sibling modules under scripts/ are importable regardless of cwd
_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

from exporters import export_figure  # noqa: E402
from figure_normalizer import prepare_figure  # noqa: E402
from preflight_inspector import run_preflight  # noqa: E402
from spec_parser import parse_spec  # noqa: E402


def run_pipeline(
    spec_path: Path,
    plot_script: Path,
    output_dir: Path,
    verify_render_path: Path | None = None,
) -> tuple[Path, Path, dict[str, Any]]:
    spec_path = spec_path.resolve()
    plot_script = plot_script.resolve()
    output_dir = output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    spec = parse_spec(spec_path)
    out_artwork = output_dir / spec["file_name"]
    out_preflight = output_dir / "preflight.json"

    fig, prep_report = prepare_figure(plot_script, spec)
    export_report = export_figure(fig, spec, out_artwork)

    # Close matplotlib figure cleanly to free memory
    import matplotlib.pyplot as plt

    plt.close(fig)

    preflight = run_preflight(
        file_path=out_artwork,
        spec=spec,
        spec_path=spec_path,
        plot_script=plot_script,
        prep_report=prep_report,
        export_report=export_report,
        verify_render_path=verify_render_path,
    )

    out_preflight.write_text(json.dumps(preflight, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return out_artwork, out_preflight, preflight


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="export_artwork.py",
        description="Export a matplotlib scientific figure according to JSON specs and run real-file preflight checks.",
    )
    parser.add_argument("spec_json", type=Path, help="Path to technical requirement JSON (<要求.json>)")
    parser.add_argument("plot_script", type=Path, help="Path to plotting script defining make_figure() (<作图脚本.py>)")
    parser.add_argument("output_dir", type=Path, help="Target output directory (<输出目录>)")
    parser.add_argument(
        "--verify-render",
        type=Path,
        default=None,
        help="Optional PNG path (outside output_dir, e.g., /app/work/preview.png) to save rendered verification bitmap",
    )
    parser.add_argument(
        "--strict-exit",
        action="store_true",
        help="Return exit code 1 when preflight all_pass is false (default returns 0 once files & preflight.json are written)",
    )
    args = parser.parse_args(argv)

    try:
        out_artwork, out_preflight, preflight = run_pipeline(
            spec_path=args.spec_json,
            plot_script=args.plot_script,
            output_dir=args.output_dir,
            verify_render_path=args.verify_render,
        )
    except Exception as exc:
        err = {
            "status": "error",
            "error": str(exc),
            "traceback": traceback.format_exc(),
        }
        print(json.dumps(err, indent=2, ensure_ascii=False), file=sys.stderr)
        return 2

    summary = {
        "status": "completed",
        "artwork_file": str(out_artwork),
        "preflight_file": str(out_preflight),
        "all_pass": preflight["all_pass"],
        "passed_checks": preflight["summary"]["passed_checks"],
        "total_checks": preflight["summary"]["total_checks"],
        "failed_checks": preflight["summary"]["failed_checks"],
        "warnings": preflight["summary"]["warnings"],
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    if args.strict_exit and not preflight["all_pass"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
