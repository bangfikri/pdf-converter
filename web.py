"""Entry point untuk menjalankan Web UI / PWA (FastAPI + Uvicorn)."""

from __future__ import annotations

import sys
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from pdfmulti.web_app import cli_main, create_app

app = None
try:
    app = create_app()
except RuntimeError:
    # Izinkan `python web.py --help` atau pesan instalasi ramah jika fastapi belum terpasang.
    pass

if __name__ == "__main__":
    cli_main()
