"""Tests for inline font style preservation (bold, italic, monospace) and metadata-only TOC/chapters."""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from pdfmulti.config import ConfigManager
from pdfmulti.engine import ConversionEngine
from pdfmulti.epub_builder import validate_epub_structure


def _make_styled_pdf_with_optional_toc(target_path: Path, add_outline: bool = False) -> Path:
    """Create a 3-page PDF with bold, italic, bold-italic, monospace, body 'Bab' text, and optional PDF outline metadata."""
    raw_path = target_path.parent / f"_raw_{target_path.name}"
    w, h = A4
    c = canvas.Canvas(str(raw_path), pagesize=A4)
    c.setTitle("Buku Uji Gaya Font")
    c.setAuthor("Penguji")

    # Page 1: Cover
    c.setFillColorRGB(0.15, 0.25, 0.42)
    c.rect(0, 0, w, h, stroke=0, fill=1)
    c.setFillColorRGB(1, 1, 1)
    c.setFont("Helvetica-Bold", 24)
    c.drawCentredString(w / 2, h * 0.6, "Buku Uji Gaya Font")
    c.showPage()

    # Page 2: Mixed inline font styles + body text that LOOKS like a chapter heading
    c.setFillColorRGB(0, 0, 0)
    c.setFont("Helvetica-Bold", 18)
    c.drawString(72, h - 90, "Bab 1 Dari Teks Bukan Chapter TOC")

    c.setFont("Helvetica", 11)
    c.drawString(72, h - 130, "Ini kata biasa lalu ")
    c.setFont("Helvetica-Bold", 11)
    c.drawString(168, h - 130, "tebal ")
    c.setFont("Helvetica-Oblique", 11)
    c.drawString(202, h - 130, "miring ")
    c.setFont("Helvetica-BoldOblique", 11)
    c.drawString(242, h - 130, "gabungan ")
    c.setFont("Courier", 11)
    c.drawString(305, h - 130, "kode_demo()")
    c.showPage()

    # Page 3: Second page with body heading text
    c.setFont("Helvetica-Bold", 18)
    c.drawString(72, h - 90, "Bab 2 Bagian Teks Lainnya")
    c.setFont("Helvetica", 11)
    c.drawString(72, h - 130, "Isi paragraf lanjutan yang rapi dan menyatu.")
    c.showPage()
    c.save()

    if not add_outline:
        raw_path.replace(target_path)
        return target_path

    # Attach real PDF outline/bookmark metadata via pypdf
    reader = PdfReader(str(raw_path))
    writer = PdfWriter()
    writer.append_pages_from_reader(reader)
    writer.add_metadata({"/Title": "Buku Uji Gaya Font", "/Author": "Penguji"})
    writer.add_outline_item(title="Bagian Metadata Satu", page_number=1)
    writer.add_outline_item(title="Bagian Metadata Dua", page_number=2)
    with open(target_path, "wb") as f:
        writer.write(f)
    raw_path.unlink(missing_ok=True)
    return target_path


class TestFontStylesAndMetadataTOC(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="pdfmulti_style_toc_"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def _make_engine(self, preserve_styles: bool = True) -> ConversionEngine:
        cfg = ConfigManager(
            overrides={
                "general": {
                    "output_dir": str(self.tmp_dir / "out"),
                    "log_dir": str(self.tmp_dir / "logs"),
                },
                "epub": {
                    "preserve_font_styles": preserve_styles,
                    "toc_from_metadata_only": True,
                    "use_headings": False,
                },
                "ocr": {"enabled": False},
            }
        )
        return ConversionEngine(config=cfg)

    def test_preserves_bold_italic_bolditalic_and_monospace(self):
        pdf = _make_styled_pdf_with_optional_toc(self.tmp_dir / "styled.pdf", add_outline=False)
        engine = self._make_engine(preserve_styles=True)
        _doc, results = engine.convert(pdf, formats=["epub"], output_dir=self.tmp_dir / "out")

        res = results[0]
        self.assertTrue(res.success, msg=res.message)
        val = validate_epub_structure(res.output_path)
        self.assertTrue(val["ok"], msg=val)

        with zipfile.ZipFile(res.output_path, "r") as zf:
            content = next(zf.read(n).decode("utf-8") for n in zf.namelist() if n.endswith("content.xhtml"))
            self.assertIn("<strong>", content)
            self.assertIn("<em>", content)
            self.assertIn("<code>", content)
            self.assertIn("kode_demo()", content)
            # Bold+italic wraps both tags
            self.assertTrue("<strong><em>" in content or "<em><strong>" in content)

    def test_disable_font_styles_outputs_plain_text(self):
        pdf = _make_styled_pdf_with_optional_toc(self.tmp_dir / "plain.pdf", add_outline=False)
        engine = self._make_engine(preserve_styles=False)
        _doc, results = engine.convert(pdf, formats=["epub"], output_dir=self.tmp_dir / "out")

        res = results[0]
        self.assertTrue(res.success)
        with zipfile.ZipFile(res.output_path, "r") as zf:
            content = next(zf.read(n).decode("utf-8") for n in zf.namelist() if n.endswith("content.xhtml"))
            self.assertNotIn("<strong>", content)
            self.assertNotIn("<em>", content)
            self.assertNotIn("<code>", content)

    def test_no_chapters_created_from_body_text_when_no_metadata_outline(self):
        pdf = _make_styled_pdf_with_optional_toc(self.tmp_dir / "no_toc.pdf", add_outline=False)
        engine = self._make_engine(preserve_styles=True)
        doc, results = engine.convert(pdf, formats=["epub"], output_dir=self.tmp_dir / "out")

        self.assertEqual(doc.headings, [])
        val = validate_epub_structure(results[0].output_path)
        self.assertTrue(val["ok"], msg=val)
        self.assertEqual(val["toc_labels"], ["Mulai Membaca"])

    def test_chapters_taken_strictly_from_pdf_metadata_outline(self):
        pdf = _make_styled_pdf_with_optional_toc(self.tmp_dir / "with_toc.pdf", add_outline=True)
        engine = self._make_engine(preserve_styles=True)
        doc, results = engine.convert(pdf, formats=["epub"], output_dir=self.tmp_dir / "out")

        self.assertEqual([h.title for h in doc.headings], ["Bagian Metadata Satu", "Bagian Metadata Dua"])
        val = validate_epub_structure(results[0].output_path)
        self.assertTrue(val["ok"], msg=val)
        self.assertEqual(val["toc_labels"], ["Bagian Metadata Satu", "Bagian Metadata Dua"])
        self.assertNotIn("Bab 1 Dari Teks Bukan Chapter TOC", val["toc_labels"])
        self.assertNotIn("Bab 2 Bagian Teks Lainnya", val["toc_labels"])

        with zipfile.ZipFile(results[0].output_path, "r") as zf:
            content = next(zf.read(n).decode("utf-8") for n in zf.namelist() if n.endswith("content.xhtml"))
            self.assertIn('id="chapter-1"', content)
            self.assertIn('id="chapter-2"', content)
            # No body-text h1 heading created
            self.assertNotIn("<h1", content)


    def test_content_toc_only_uses_level_1_headings(self) -> None:
        from pdfmulti.models import BBox, PageData, TextLine
        from pdfmulti.text_extractor import ContinuousFlowBuilder

        builder = ContinuousFlowBuilder(
            use_headings=True,
            continuous_flow=True,
            toc_from_metadata_only=False,
        )
        lines = [
            TextLine(text="Bab 1: Awal", bbox=BBox(10, 10, 200, 30), font_size=18.0, is_bold=True, page_index=0),
            TextLine(text="1.1 Subbab", bbox=BBox(10, 40, 200, 56), font_size=13.0, is_bold=True, page_index=0),
            TextLine(text="1.1.1 Anak Subbab", bbox=BBox(10, 62, 200, 76), font_size=12.0, is_bold=True, page_index=0),
            TextLine(text="Isi paragraf biasa yang cukup panjang untuk pengujian.", bbox=BBox(10, 84, 300, 98), font_size=11.0, page_index=0),
            TextLine(text="Bab 2: Akhir", bbox=BBox(10, 110, 200, 130), font_size=18.0, is_bold=True, page_index=0),
        ]
        page = PageData(page_index=0, width=400, height=600, lines=lines)
        elements, headings, _ = builder.build([page], [lines], body_font_size=11.0, metadata_toc=[])

        self.assertEqual([h.title for h in headings], ["Bab 1: Awal", "Bab 2: Akhir"])
        self.assertTrue(all(h.level == 1 for h in headings))
        heading_els = [e for e in elements if e.kind == "heading"]
        self.assertEqual([e.text for e in heading_els], ["Bab 1: Awal", "Bab 2: Akhir"])


    def test_non_latin_and_garbled_arabic_ocr_excluded_from_toc(self) -> None:
        from pdfmulti.models import BBox, TextLine
        from pdfmulti.text_extractor import _detect_heading_level, is_valid_latin_heading

        # Must reject Unicode Arabic, non-Latin scripts, and garbled OCR Arabic
        rejected = [
            "نِيَّةُ الْمُؤْمِنِ خَيْرٌ مِنْ عَمَلِهِ",
            "Глава 1",
            "第一章 はじめに",
            "Se a JB elb 0S5 8 ) 993 2",
            "S LB s 8 s ey e )",
            "iSl Su Y B g5 Jaally JG GE 4",
            "s & @ Ge A ¢ p e % B 25 Gy",
            "A Bl 3 Al aa SBI",
            "El",
            "GAN eyl JB",
        ]
        for sample in rejected:
            self.assertFalse(is_valid_latin_heading(sample), f"Should reject: {sample!r}")
            line = TextLine(text=sample, bbox=BBox(10, 10, 300, 35), font_size=20.0, is_bold=True, page_index=0)
            self.assertEqual(_detect_heading_level(line, body_font_size=11.0), 0, f"Should not detect heading: {sample!r}")

        # Must keep real Latin chapter headings (including Roman numerals & numbers)
        accepted = [
            "Mukadimah",
            "Selalu Jaga",
            "Niat Baik",
            "Bab 1: Pendahuluan",
            "Bab 12",
            "Chapter IV",
            "Jangan Ujub!",
        ]
        for sample in accepted:
            self.assertTrue(is_valid_latin_heading(sample), f"Should accept: {sample!r}")


if __name__ == "__main__":
    unittest.main()
