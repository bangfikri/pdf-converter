"""Logging and error-handling utilities."""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Optional


class ConverterError(Exception):
    """Base exception for expected converter errors."""


class PDFReadError(ConverterError):
    """Raised when a PDF cannot be opened, parsed, or is corrupted."""


class BackendUnavailableError(ConverterError):
    """Raised when a required external backend is missing."""


class ConversionCancelledError(ConverterError):
    """Raised when a conversion job is cancelled by the user."""


def setup_logger(
    name: str = "pdfmulti",
    log_dir: Optional[Path | str] = "logs",
    level: str = "INFO",
    log_to_file: bool = True,
) -> logging.Logger:
    """Configure console and optional file logger without duplicate handlers."""
    logger = logging.getLogger(name)
    numeric_level = getattr(logging, level.upper(), logging.INFO)
    logger.setLevel(numeric_level)

    if logger.handlers:
        return logger

    formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    console_handler = logging.StreamHandler()
    console_handler.setLevel(numeric_level)
    console_handler.setFormatter(formatter)
    logger.addHandler(console_handler)

    if log_to_file and log_dir:
        try:
            target_dir = Path(log_dir)
            target_dir.mkdir(parents=True, exist_ok=True)
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            log_file = target_dir / f"pdfmulti_{timestamp}.log"
            file_handler = logging.FileHandler(log_file, encoding="utf-8")
            file_handler.setLevel(numeric_level)
            file_handler.setFormatter(formatter)
            logger.addHandler(file_handler)
        except OSError:
            logger.warning("Tidak dapat membuat file log di %s; melanjutkan dengan log konsol.", log_dir)

    logger.propagate = False
    return logger
