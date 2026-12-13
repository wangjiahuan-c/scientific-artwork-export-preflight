#!/usr/bin/env python3
"""Phase 4 output hygiene validator, preflight cross-checker, and Harbor result.json builder."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

from preflight_inspector import run_preflight  # noqa: E402
from spec_parser import parse_spec  # noqa: E402


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def build_result_json(
    spec: dict[str, Any],
    output_dir: Path,
    preflight: dict[str, Any],
    case_json_path: Path | None = None,
    case_id_override: str | None = None,
) -> dict[str, Any]:
    case_meta: dict[str, Any] = {}
    if case_json_path and case_json_path.exists():
        try:
            case_meta = json.loads(case_json_path.read_text(encoding="utf-8"))
        except Exception:
            case_meta = {}

    case_id = case_id_override or case_meta.get("case_id") or spec.get("case_id") or output_dir.name
    file_name = spec["file_name"]
    art_path = output_dir / file_name
    pre_path = output_dir / "preflight.json"

    limitations = list(preflight.get("summary", {}).get("warnings", []))
    limitations.append(preflight["external_software_compatibility"]["note"])

    return {
        "case_id": str(case_id),
        "topic_id": "S06",
        "status": "completed" if art_path.exists() and pre_path.exists() else "failed",
        "file_name": file_name,
        "format": spec["format"],
        "preflight_file": "preflight.json",
        "all_pass": bool(preflight.get("all_pass", False)),
        "summary": {
            "total_checks": preflight["summary"]["total_checks"],
            "passed_checks": preflight["summary"]["passed_checks"],
            "failed_checks": preflight["summary"]["failed_checks"],
            "all_pass": bool(preflight.get("all_pass", False)),
        },
        "artifacts": {
            "artwork": {
                "path": file_name,
                "bytes": art_path.stat().st_size if art_path.exists() else 0,
                "sha256": _sha256(art_path) if art_path.exists() else None,
            },
            "preflight": {
                "path": "preflight.json",
                "bytes": pre_path.stat().st_size if pre_path.exists() else 0,
                "sha256": _sha256(pre_path) if pre_path.exists() else None,
            },
        },
        "provenance": {
            "skill": "scientific-artwork-export-preflight",
            "script": "export_artwork.py",
            "measurement_tools": preflight.get("measurement_tools", []),
        },
        "limitations": limitations,
    }


def validate_output_directory(
    spec_path: Path,
    output_dir: Path,
    case_json_path: Path | None = None,
    write_result: bool = False,
    case_id_override: str | None = None,
) -> dict[str, Any]:
    spec = parse_spec(spec_path)
    file_name = spec["file_name"]
    art_path = output_dir / file_name
    pre_path = output_dir / "preflight.json"
    res_path = output_dir / "result.json"

    errors: list[str] = []
    warnings: list[str] = []

    if not art_path.exists() or art_path.stat().st_size == 0:
        errors.append(f"Missing or empty exported artwork file: {art_path}")
    if not pre_path.exists() or pre_path.stat().st_size == 0:
        errors.append(f"Missing or empty preflight.json: {pre_path}")

    preflight: dict[str, Any] = {}
    if pre_path.exists():
        try:
            preflight = json.loads(pre_path.read_text(encoding="utf-8"))
        except Exception as exc:
            errors.append(f"Invalid JSON in preflight.json: {exc}")

    # Verify required preflight.json structure: required / measured / pass / all_pass
    if preflight:
        if "all_pass" not in preflight or not isinstance(preflight["all_pass"], bool):
            errors.append("preflight.json missing boolean `all_pass` field.")
        checks = preflight.get("checks")
        if not isinstance(checks, dict) or not checks:
            errors.append("preflight.json missing non-empty `checks` object.")
        else:
            for k, v in checks.items():
                if not isinstance(v, dict):
                    errors.append(f"Check '{k}' must be an object.")
                    continue
                for req_k in ("required", "measured", "pass"):
                    if req_k not in v:
                        errors.append(f"Check '{k}' missing required key '{req_k}'.")
            expected_all_pass = all(bool(v.get("pass")) for v in checks.values() if isinstance(v, dict))
            if preflight.get("all_pass") != expected_all_pass:
                errors.append(
                    f"preflight.json all_pass={preflight.get('all_pass')} is inconsistent with individual checks ({expected_all_pass})."
                )

        # Independent truthfulness cross-check against real file on disk
        if art_path.exists():
            indep = run_preflight(
                file_path=art_path,
                spec=spec,
                spec_path=spec_path,
                plot_script=Path(preflight.get("plot_script", "cross_check")),
            )
            rep_bytes = preflight.get("checks", {}).get("file_size", {}).get("measured", {}).get("bytes")
            real_bytes = indep["checks"]["file_size"]["measured"]["bytes"]
            if rep_bytes is not None and int(rep_bytes) != int(real_bytes):
                errors.append(f"preflight.json reported file bytes={rep_bytes} but real file on disk is {real_bytes} bytes.")
            rep_fmt = preflight.get("checks", {}).get("format", {}).get("measured")
            real_fmt = indep["checks"]["format"]["measured"]
            if rep_fmt and rep_fmt != real_fmt:
                errors.append(f"preflight.json reported format={rep_fmt} but real file header is {real_fmt}.")

    # Optionally write result.json
    if write_result and preflight and not errors:
        res_obj = build_result_json(
            spec=spec,
            output_dir=output_dir,
            preflight=preflight,
            case_json_path=case_json_path,
            case_id_override=case_id_override,
        )
        res_path.write_text(json.dumps(res_obj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # Check output directory hygiene (only allowed deliverable files!)
    allowed_names = {file_name, "preflight.json", "result.json"}
    if case_json_path and case_json_path.exists():
        try:
            cm = json.loads(case_json_path.read_text(encoding="utf-8"))
            oc = cm.get("output_contract")
            if isinstance(oc, list):
                for item in oc:
                    if isinstance(item, str):
                        allowed_names.add(Path(item).name)
                    elif isinstance(item, dict) and item.get("path"):
                        allowed_names.add(Path(item["path"]).name)
            elif isinstance(oc, dict):
                for v in oc.values():
                    if isinstance(v, str):
                        allowed_names.add(Path(v).name)
        except Exception:
            pass

    if output_dir.exists():
        extra_files = sorted(
            p.name for p in output_dir.iterdir() if p.is_file() and p.name not in allowed_names
        )
        if extra_files:
            warnings.append(f"Unexpected extra files in output directory (keep temp/debug files in /app/work): {extra_files}")

    return {
        "valid": len(errors) == 0,
        "all_pass": bool(preflight.get("all_pass", False)) if preflight else False,
        "output_dir": str(output_dir),
        "artwork_file": file_name,
        "result_json_present": res_path.exists(),
        "errors": errors,
        "warnings": warnings,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate S06 outputs and write Harbor-compliant result.json.")
    parser.add_argument("--spec-json", type=Path, required=True, help="Technical requirements JSON")
    parser.add_argument("--output-dir", type=Path, required=True, help="Output directory containing artwork and preflight.json")
    parser.add_argument("--case-json", type=Path, default=None, help="Optional Harbor /input/case.json")
    parser.add_argument("--case-id", type=str, default=None, help="Optional explicit case_id override")
    parser.add_argument("--write-result", action="store_true", help="Generate/update <output_dir>/result.json")
    parser.add_argument("--strict", action="store_true", help="Fail (exit 1) if any error or output-hygiene warning exists")
    args = parser.parse_args(argv)

    report = validate_output_directory(
        spec_path=args.spec_json,
        output_dir=args.output_dir,
        case_json_path=args.case_json,
        write_result=args.write_result,
        case_id_override=args.case_id,
    )
    print(json.dumps(report, indent=2, ensure_ascii=False))
    if not report["valid"]:
        return 1
    if args.strict and report["warnings"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
