"""Kindle AZW3 encoder using Calibre's ebook-convert backend."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Optional

from .config import ConfigManager
from .models import ConversionResult


class KindleEncoder:
    """Converts the generated EPUB 3 into Kindle AZW3 via Calibre ebook-convert."""

    def __init__(self, config: ConfigManager, logger: Optional[logging.Logger] = None):
        self.config = config
        self.logger = logger or logging.getLogger("pdfmulti.kindle_encoder")
        self.backend_cmd = str(config.get("kindle", "backend", "ebook-convert"))

    @staticmethod
    def _build_clean_env() -> dict[str, str]:
        """Strip active virtualenv variables so Calibre uses the system Python and its packages (e.g. msgpack)."""
        env = os.environ.copy()
        venv_dirs: set[str] = set()
        virtual_env = env.pop("VIRTUAL_ENV", "")
        env.pop("VIRTUAL_ENV_PROMPT", None)
        env.pop("PYTHONPATH", None)
        env.pop("PYTHONHOME", None)
        if virtual_env:
            venv_dirs.add(str(Path(virtual_env).resolve() / "bin"))
        if sys.prefix != sys.base_prefix:
            venv_dirs.add(str(Path(sys.prefix).resolve() / "bin"))

        if venv_dirs and env.get("PATH"):
            kept_paths = []
            for entry in env["PATH"].split(os.pathsep):
                if not entry:
                    continue
                try:
                    if str(Path(entry).resolve()) in venv_dirs:
                        continue
                except Exception:
                    pass
                kept_paths.append(entry)
            env["PATH"] = os.pathsep.join(kept_paths)
        return env

    def is_available(self) -> bool:
        return shutil.which(self.backend_cmd) is not None

    def encode_from_epub(self, epub_path: Path | str, output_path: Path | str) -> ConversionResult:
        out_path = Path(output_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        src = Path(epub_path)

        if not self.is_available():
            msg = (
                f"Backend Kindle '{self.backend_cmd}' (Calibre) tidak ditemukan. "
                "Di CachyOS: sudo pacman -S calibre | Di macOS: brew install --cask calibre"
            )
            self.logger.warning(msg)
            return ConversionResult(
                format_name="azw3",
                success=False,
                output_path=None,
                experimental=False,
                message=msg,
                warnings=["AZW3 memerlukan Calibre (ebook-convert) yang saat ini belum terpasang."],
            )

        if not src.exists():
            return ConversionResult(
                format_name="azw3",
                success=False,
                message=f"File EPUB sumber untuk AZW3 tidak ditemukan: {src}",
            )

        extra_args = list(self.config.get("kindle", "extra_args", []))
        cmd = [self.backend_cmd, str(src), str(out_path), *extra_args]
        self.logger.info("Menjalankan konversi AZW3: %s -> %s", src.name, out_path.name)

        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=240, check=False, env=self._build_clean_env())
        except Exception as exc:
            return ConversionResult(
                format_name="azw3",
                success=False,
                message=f"Gagal menjalankan ebook-convert: {exc}",
            )

        if proc.returncode != 0 or not out_path.exists():
            err_tail = (proc.stderr or proc.stdout or "").strip()[-800:]
            return ConversionResult(
                format_name="azw3",
                success=False,
                message=f"Konversi AZW3 gagal (exit={proc.returncode}). {err_tail}",
            )

        size_bytes = out_path.stat().st_size
        return ConversionResult(
            format_name="azw3",
            success=True,
            output_path=out_path,
            file_size_bytes=size_bytes,
            experimental=False,
            message=f"Kindle AZW3 berhasil dibuat: {out_path.name} ({size_bytes / 1024:.1f} KB)",
        )
