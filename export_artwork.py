#!/usr/bin/env python3
"""Root-level CLI shim for `export_artwork.py <要求.json> <作图脚本.py> <输出目录>`.

Delegates to `scripts/export_artwork.py` so the script works identically
whether invoked from the Skill root or from `scripts/`.
"""
from __future__ import annotations

import sys
from pathlib import Path

_SCRIPT_DIR = Path(__file__).resolve().parent / "scripts"
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

from export_artwork import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
