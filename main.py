#!/usr/bin/env python3
"""Entry point for Universal PDF Multi-Format Ebook Converter."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC_DIR = ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from pdfmulti.cli import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
