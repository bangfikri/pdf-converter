"""Test suite extensions for batch folder conversion, per-format folders, metadata naming, and non-deprecated pymupdf."""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from pdfmulti.config import ConfigManager
from pdfmulti.engine import ConversionEngine, discover_pdfs, sanitize_filename
from tests.fixtures import create_corrupted_pdf, create_digital_sample_pdf, create_scanned_sample_pdf


class TestBatchAndNaming(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="pdfmulti_batch_"))
        self.pdf_dir = self.tmp_dir / "pdf"
        self.out_dir = self.tmp_dir / "output"
        self.pdf_dir.mkdir(parents=True, exist_ok=True)
        self.config = ConfigManager(
            overrides={
                "general": {
                    "input_dir": str(self.pdf_dir),
                    "output_dir": str(self.out_dir),
                    "log_dir": str(self.tmp_dir / "logs"),
                    "organize_by_format": True,
                    "use_metadata_title_filename": True,
                },
                "ocr": {"enabled": True, "languages": "eng", "dpi": 180, "min_ocr_confidence": 35.0},
                "xteink": {"width": 200, "height": 320, "render_dpi": 96},
            }
        )
        self.engine = ConversionEngine(config=self.config)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_sanitize_filename_from_metadata(self):
        self.assertEqual(sanitize_filename('Belajar Python: "Edisi/Baru"? *1*'), "Belajar Python Edisi Baru 1")
        self.assertEqual(sanitize_filename("", fallback="Fallback_Buku"), "Fallback_Buku")
        self.assertEqual(sanitize_filename("Untitled", fallback="Buku Asli"), "Buku Asli")
        self.assertLessEqual(len(sanitize_filename("A" * 200)), 120)

    def test_no_deprecated_fitz_import(self):
        src_dir = ROOT / "src" / "pdfmulti"
        for py_file in src_dir.glob("*.py"):
            if py_file.name.startswith("._"):  # macOS AppleDouble metadata
                continue
            content = py_file.read_text(encoding="utf-8")
            self.assertNotIn("import fitz", content, msg=f"Deprecated fitz import found in {py_file}")
            self.assertNotIn("fitz.open", content, msg=f"Deprecated fitz.open found in {py_file}")

    def test_batch_folder_outputs_per_format_with_metadata_title(self):
        # Two valid PDFs with same metadata title + one corrupted PDF to verify resilience
        create_digital_sample_pdf(self.pdf_dir / "raw_file_a.pdf")
        create_digital_sample_pdf(self.pdf_dir / "raw_file_b.pdf")
        create_scanned_sample_pdf(self.pdf_dir / "scan_file.pdf")
        create_corrupted_pdf(self.pdf_dir / "corrupt_file.pdf")

        found = discover_pdfs(self.pdf_dir)
        self.assertEqual(len(found), 4)

        outcomes = self.engine.convert_batch(
            source=self.pdf_dir,
            formats=["epub", "xtc"],
            output_dir=self.out_dir,
        )
        self.assertEqual(len(outcomes), 4)

        # Corrupted file recorded cleanly without stopping batch
        err_items = [o for o in outcomes if o[3] is not None]
        self.assertEqual(len(err_items), 1)
        self.assertEqual(err_items[0][0].name, "corrupt_file.pdf")

        # Per-format subfolders created with metadata-title filenames and duplicate suffix
        epub_files = sorted(p.name for p in (self.out_dir / "epub").glob("*.epub"))
        xtc_files = sorted(p.name for p in (self.out_dir / "xtc").glob("*.xtc"))

        self.assertEqual(
            epub_files,
            [
                "Panduan Arsitektur Ebook (2).epub",
                "Panduan Arsitektur Ebook.epub",
                "Scanned OCR Sample.epub",
            ],
        )
        self.assertEqual(
            xtc_files,
            [
                "Panduan Arsitektur Ebook (2).xtc",
                "Panduan Arsitektur Ebook.xtc",
                "Scanned OCR Sample.xtc",
            ],
        )

    def test_convert_batch_runs_parallel_and_respects_semaphore(self) -> None:
        import threading
        import time
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            for name in ("book_a.pdf", "book_b.pdf", "book_c.pdf", "book_d.pdf"):
                (tmp_dir / name).write_bytes(b"%PDF-1.4\n")

            active = 0
            max_seen = 0
            lock = threading.Lock()
            sem = threading.BoundedSemaphore(2)

            def fake_convert(self_eng, pdf_path, formats, output_dir=None, progress_cb=None, _used_names=None, _used_names_lock=None, is_cancelled=None):
                nonlocal active, max_seen
                with lock:
                    active += 1
                    if active > max_seen:
                        max_seen = active
                try:
                    time.sleep(0.08)
                    return None, []
                finally:
                    with lock:
                        active -= 1

            with patch.object(ConversionEngine, "convert", fake_convert):
                outcomes = self.engine.convert_batch(
                    source=tmp_dir,
                    formats=["epub"],
                    output_dir=tmp_dir / "out",
                    max_workers=4,
                    slot_semaphore=sem,
                )

            self.assertEqual([o[0].name for o in outcomes], ["book_a.pdf", "book_b.pdf", "book_c.pdf", "book_d.pdf"])
            self.assertEqual(max_seen, 2)


if __name__ == "__main__":
    unittest.main()
