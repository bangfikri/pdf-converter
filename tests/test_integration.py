"""End-to-end integration tests using synthetic digital, scanned, and corrupted PDFs."""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from pdfmulti.config import ConfigManager
from pdfmulti.engine import ConversionEngine
from pdfmulti.epub_builder import validate_epub_structure
from pdfmulti.logger import PDFReadError
from tests.fixtures import create_corrupted_pdf, create_digital_sample_pdf, create_scanned_sample_pdf


class TestIntegrationPipeline(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="pdfmulti_test_"))
        self.config = ConfigManager(
            overrides={
                "general": {"output_dir": str(self.tmp_dir / "out"), "log_dir": str(self.tmp_dir / "logs")},
                "epub": {"footnote_font_ratio": 0.82, "validate_epubcheck": True},
                "ocr": {"enabled": True, "languages": "eng", "dpi": 200, "min_ocr_confidence": 35.0},
                "xteink": {"width": 240, "height": 400, "render_dpi": 96},
            }
        )
        self.engine = ConversionEngine(config=self.config)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_digital_pdf_to_epub_full_quality(self):
        pdf = create_digital_sample_pdf(self.tmp_dir / "digital_sample.pdf")
        doc, results = self.engine.convert(pdf, formats=["epub"], output_dir=self.tmp_dir / "out")

        self.assertEqual(len(results), 1)
        res = results[0]
        self.assertTrue(res.success, msg=f"EPUB gagal: {res.message} / {res.validation}")
        self.assertIsNotNone(res.output_path)
        self.assertTrue(res.output_path.exists())

        val = validate_epub_structure(res.output_path)
        self.assertTrue(val["ok"], msg=f"Validasi struktur gagal: {val}")
        self.assertTrue(val["has_cover"])
        self.assertFalse(val["cover_duplicated_in_content"])
        self.assertFalse(val["page_label_in_toc"])
        # Only one main content XHTML file (plus cover.xhtml / nav.xhtml)
        content_files = [f for f in val["xhtml_files"] if "content" in f.lower()]
        self.assertEqual(len(content_files), 1)

        with zipfile.ZipFile(res.output_path, "r") as zf:
            content_xhtml = next(
                zf.read(n).decode("utf-8") for n in zf.namelist() if n.endswith("content.xhtml")
            )
            css = next(zf.read(n).decode("utf-8") for n in zf.namelist() if n.endswith("main.css"))
            # Continuous flow check & no "Page 1/2/3" labels
            self.assertNotIn("Page 1", content_xhtml)
            self.assertNotIn("Page 3", content_xhtml)
            self.assertIn("berpindah dari satu bagian", content_xhtml)
            self.assertIn("menyambung secara alami", content_xhtml)
            # Footnotes separated & styled smaller (0.82em)
            self.assertIn('class="footnotes"', content_xhtml)
            self.assertIn("0.82em", css)
            # Protected chapter heading, table label, and formula present
            self.assertIn("Bab 1 Pendahuluan", content_xhtml)
            self.assertIn("Tabel 1", content_xhtml)
            self.assertIn("E = 1/2 * m * v^2", content_xhtml)
            # Illustration preserved
            self.assertIn('<figure class="illustration">', content_xhtml)

    def test_scanned_pdf_ocr_extraction(self):
        if not self.engine.analyzer.ocr.is_available():
            self.skipTest("Tesseract OCR tidak terpasang")
        pdf = create_scanned_sample_pdf(self.tmp_dir / "scanned_sample.pdf")
        doc, results = self.engine.convert(pdf, formats=["epub"], output_dir=self.tmp_dir / "out")

        self.assertEqual(doc.stats["ocr_pages"], 1)
        self.assertEqual(doc.stats["ocr_failed_pages"], 0)
        res = results[0]
        self.assertTrue(res.success)
        with zipfile.ZipFile(res.output_path, "r") as zf:
            content = next(zf.read(n).decode("utf-8") for n in zf.namelist() if n.endswith("content.xhtml"))
            self.assertIn("Optical character recognition", content)
            # Full-page scan image should NOT be embedded in content when OCR succeeded
            self.assertNotIn("page_fallback", content)

    def test_ocr_failure_uses_page_image_fallback(self):
        pdf = create_scanned_sample_pdf(self.tmp_dir / "scanned_fail.pdf")
        with patch.object(self.engine.analyzer.ocr, "run_on_image", return_value=([], 0.0, False)):
            doc, results = self.engine.convert(pdf, formats=["epub"], output_dir=self.tmp_dir / "out")
        self.assertEqual(doc.stats["ocr_failed_pages"], 1)
        self.assertTrue(results[0].success)
        with zipfile.ZipFile(results[0].output_path, "r") as zf:
            content = next(zf.read(n).decode("utf-8") for n in zf.namelist() if n.endswith("content.xhtml"))
            self.assertIn("page_fallback_1", content)

    def test_corrupted_pdf_raises_clean_error(self):
        bad_pdf = create_corrupted_pdf(self.tmp_dir / "broken.pdf")
        with self.assertRaises(PDFReadError):
            self.engine.convert(bad_pdf, formats=["epub"], output_dir=self.tmp_dir / "out")

    def test_xteink_and_kindle_backends(self):
        pdf = create_digital_sample_pdf(self.tmp_dir / "multi_sample.pdf")
        _doc, results = self.engine.convert(
            pdf,
            formats=["xtc", "xtch", "xtcz", "azw3"],
            output_dir=self.tmp_dir / "out",
        )
        by_fmt = {r.format_name: r for r in results}

        for fmt, expected_magic in (("xtc", b"XTC\x00"), ("xtch", b"XTCH"), ("xtcz", b"XTZ4")):
            self.assertTrue(by_fmt[fmt].success, msg=f"{fmt} gagal: {by_fmt[fmt].message}")
            self.assertTrue(by_fmt[fmt].experimental)
            self.assertEqual(by_fmt[fmt].output_path.read_bytes()[:4], expected_magic)

        # Kindle AZW3 should succeed if Calibre exists, otherwise return clear diagnostic failure
        if self.engine.kindle_encoder.is_available():
            self.assertTrue(by_fmt["azw3"].success)
        else:
            self.assertFalse(by_fmt["azw3"].success)
            self.assertIn("Calibre", by_fmt["azw3"].message)


if __name__ == "__main__":
    unittest.main()
