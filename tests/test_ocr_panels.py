"""Regression coverage for inline graphics on scanned book pages."""

import io
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import reportlab
from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from pdfmulti import pdf_reader
from pdfmulti.config import ConfigManager
from pdfmulti.engine import ConversionEngine
from pdfmulti.models import BBox, TextLine
from pdfmulti.page_layout import detect_ocr_panels
from pdfmulti.pdf_reader import PDFAnalyzer


def _font(size):
    return ImageFont.truetype(str(Path(reportlab.__file__).parent / "fonts" / "Vera.ttf"), size)


def _mixed_scan():
    scan = Image.new("RGB", (1000, 1500), "white")
    draw = ImageDraw.Draw(scan)
    font = _font(30)
    for y in range(140, 550, 50):
        draw.text((120, y), "Reading a book can inspire new ideas.", font=font, fill="black")
    draw.rectangle((150, 650, 315, 1390), fill="#303030")
    for i, (tone, end) in enumerate(zip((45, 99, 175, 131, 57, 86), (715, 805, 805, 880, 768, 837))):
        y = 690 + i * 110
        draw.polygon(
            [(315, y), (end - 40, y), (end, y + 55), (end - 40, y + 110), (315, y + 110)],
            fill=(tone, tone, tone),
        )
        draw.text((350, y + 30), "PANEL LABEL", fill="white" if tone < 150 else "black", font=font)
    draw.text((485, 1394), "54", font=font, fill="black")
    return scan


class TestOCRPanels(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.config = ConfigManager(overrides={
            "general": {"output_dir": str(self.root), "log_dir": str(self.root)},
            "epub": {"cover_from_first_page": False, "validate_epubcheck": False},
            "ocr": {"dpi": 144, "languages": "eng", "mask_embedded_images": False},
        })

    def _pdf(self, scan, icon=False):
        path = self.root / "scan.pdf"
        pdf = canvas.Canvas(str(path), pagesize=(500, 750))
        pdf.drawImage(ImageReader(scan), 0, 0, 500, 750)
        if icon:
            pdf.drawImage(ImageReader(Image.new("RGB", (32, 32), "orange")), 100, 200, 20, 20)
        pdf.showPage()
        pdf.save()
        return path

    def test_grayscale_ribbons_include_tips_without_footer(self):
        (left, top, right, bottom), = detect_ocr_panels(_mixed_scan())
        self.assertLessEqual(left, 150)
        self.assertTrue(600 < top <= 650)
        self.assertGreater(right, 880)
        self.assertTrue(1390 < bottom <= 1398)

    def test_light_paper_prose_rules_and_icons_stay_out_of_panels(self):
        scan = Image.new("RGB", (1000, 1500), "#f4efd9")
        draw = ImageDraw.Draw(scan)
        draw.rectangle((40, 40, 960, 1460), outline="black", width=5)
        draw.rectangle((100, 80, 150, 130), fill="navy")
        font = _font(22)
        for y in range(150, 1380, 28):
            draw.text((100, y), "Detailed text in a dense paragraph on paper. " * 2, font=font, fill="black")
        self.assertEqual(detect_ocr_panels(scan), [])

    def test_two_colored_diagrams_keep_intervening_prose(self):
        scan = Image.new("RGB", (1000, 1500), "white")
        draw = ImageDraw.Draw(scan)
        for y in (100, 810):
            draw.rectangle((100, y, 900, y + 160), fill="#63ffff")
            draw.rectangle((100, y + 164, 900, y + 330), fill="purple")
        draw.text((100, 600), "An independent paragraph", font=_font(30), fill="black")
        first, second = detect_ocr_panels(scan)
        self.assertTrue(first[1] <= 100 and 430 < first[3] < 600)
        self.assertTrue(640 < second[1] <= 810 and 1140 < second[3])

    def test_both_readers_mask_panel_and_embed_it_once(self):
        pdf = self._pdf(_mixed_scan(), icon=True)
        readers = [PDFAnalyzer.available_backend()]
        if pdf_reader.pdfium and pdf_reader.pdfplumber and pdf_reader.pymupdf:
            readers.append("pdfplumber+pypdfium2")
        for backend in readers:
            analyzer = PDFAnalyzer(self.config)
            line = TextLine("An independent paragraph.", BBox(60, 70, 400, 90), source="ocr")
            with (
                self.subTest(backend=backend),
                patch.object(analyzer, "available_backend", return_value=backend),
                patch.object(analyzer.ocr, "run_on_image", return_value=([line], 96, True)) as ocr,
            ):
                doc = analyzer.analyze(pdf)
                masked = ocr.call_args.kwargs["image"]
                self.assertEqual(masked.crop((150, 650, 880, 1390)).getextrema(), (255, 255))
                self.assertLess(masked.crop((120, 140, 700, 500)).getextrema()[0], 50)
                self.assertEqual(doc.stats["ocr_image_blocks"], 1)
                self.assertEqual(len(doc.images), 1)
                self.assertTrue(300 < doc.images[0].bbox.y0 <= 325)
                with Image.open(io.BytesIO(doc.images[0].data)) as panel:
                    self.assertGreater(panel.getpixel((90, 450))[0], 200)

    def test_full_dark_scan_skips_tesseract(self):
        scan = Image.new("RGB", (1000, 1500), "navy")
        ImageDraw.Draw(scan).text((100, 400), "Keep this layout", fill="white", font=_font(34))
        analyzer = PDFAnalyzer(self.config)
        with patch.object(analyzer.ocr, "run_on_image") as ocr:
            doc = analyzer.analyze(self._pdf(scan))
            ocr.assert_not_called()
        self.assertEqual(doc.stats["ocr_failed_pages"], 0)
        self.assertEqual(doc.stats["ocr_image_blocks"], 1)
        self.assertEqual(len(doc.images), 1)
        self.assertEqual(doc.images[0].bbox, BBox(0, 0, 500, 750))

    def test_ocr_failure_retains_unmasked_original_once(self):
        analyzer = PDFAnalyzer(self.config)
        with patch.object(analyzer.ocr, "run_on_image", return_value=([], 0, False)):
            doc = analyzer.analyze(self._pdf(_mixed_scan()))
        self.assertEqual(doc.stats["ocr_image_blocks"], 0)
        self.assertEqual(len(doc.images), 1)
        self.assertTrue(doc.images[0].is_page_fallback)
        with Image.open(io.BytesIO(doc.images[0].data)) as image:
            self.assertLess(image.getpixel((200, 700))[0], 80)

    def test_panel_with_blank_margins_does_not_trigger_ocr_failure(self):
        scan = Image.new("RGB", (1000, 1500), "white")
        ImageDraw.Draw(scan).rectangle((70, 70, 930, 1430), fill="darkgreen")
        analyzer = PDFAnalyzer(self.config)
        with patch.object(analyzer.ocr, "run_on_image") as ocr:
            doc = analyzer.analyze(self._pdf(scan))
            ocr.assert_not_called()
        self.assertEqual(doc.stats["ocr_failed_pages"], 0)
        self.assertEqual(len(doc.images), 1)

    def test_failed_panel_encoding_leaves_text_visible_to_ocr(self):
        analyzer = PDFAnalyzer(self.config)
        line = TextLine("Read the original.", BBox(60, 70, 400, 90), source="ocr")
        with (
            patch.object(analyzer.image_optimizer, "process_image", return_value=None),
            patch.object(analyzer.ocr, "run_on_image", return_value=([line], 96, True)) as ocr,
        ):
            doc = analyzer.analyze(self._pdf(_mixed_scan()))
            self.assertLess(ocr.call_args.kwargs["image"].getpixel((200, 700))[0], 80)
        self.assertFalse(doc.images)

    def test_disabling_image_extraction_keeps_original_ocr_input(self):
        self.config.set("epub", "extract_images", False)
        analyzer = PDFAnalyzer(self.config)
        line = TextLine("Read this whole page.", BBox(60, 70, 400, 90), source="ocr")
        with patch.object(analyzer.ocr, "run_on_image", return_value=([line], 96, True)) as ocr:
            doc = analyzer.analyze(self._pdf(_mixed_scan()))
            self.assertLess(ocr.call_args.kwargs["image"].getpixel((200, 700))[0], 80)
        self.assertFalse(doc.images)

    def test_real_ocr_epub_contains_searchable_prose_then_one_figure(self):
        self.config.set("ocr", "mask_embedded_images", True)
        engine = ConversionEngine(self.config)
        if not engine.analyzer.ocr.is_available():
            self.skipTest("Tesseract OCR tidak terpasang")
        doc, results = engine.convert(self._pdf(_mixed_scan()), formats=["epub"], output_dir=self.root)
        self.assertTrue(results[0].success, results[0].message)
        self.assertEqual(doc.stats["ocr_failed_pages"], 0)
        with zipfile.ZipFile(results[0].output_path) as archive:
            content = next(archive.read(n).decode() for n in archive.namelist() if n.endswith("content.xhtml"))
        self.assertEqual(content.count("<figure"), 1)
        self.assertLess(content.index("Reading a book"), content.index("<figure"))
        self.assertNotIn("LABEL", content.upper())

    def _digital_pdf(self, *, image_background=False, paper=False, repeat_icon=False):
        path = self.root / "digital-panels.pdf"
        pdf = canvas.Canvas(str(path), pagesize=(500, 750))
        pdf.drawString(60, 660, "The introduction must remain searchable as ordinary text.")
        if image_background:
            pdf.drawImage(ImageReader(Image.new("RGB", (220, 150), "#444480")), 60, 235, 380, 260)
        else:
            for i, shade in enumerate((0.22, 0.58, 0.35)):
                pdf.setFillGray(1 if paper else shade)
                pdf.rect(60, 235 + 85 * i, 380, 84, stroke=0, fill=1)
        pdf.setFillGray(0 if paper else 1)
        for i in range(3):
            pdf.drawString(160, 265 + 85 * i, f"Chart label number {i}")
        if not paper:
            icon = ImageReader(Image.new("RGB", (18, 18), "orange"))
            pdf.drawImage(icon, 78, 270, 50, 50)
            if repeat_icon:
                pdf.drawImage(icon, 78, 110, 25, 25)
        pdf.setFillGray(0)
        pdf.drawString(60, 192, "The next paragraph follows the complete chart.")
        pdf.save()
        return path

    def test_icon_reused_outside_the_diagram_is_preserved(self):
        doc = PDFAnalyzer(self.config).analyze(self._digital_pdf(repeat_icon=True))
        self.assertEqual(len(doc.images), 2)
        self.assertEqual(doc.stats["digital_image_blocks"], 1)
        self.assertGreater(doc.images[1].bbox.y0, doc.images[0].bbox.y1)

    def test_native_vectors_labels_and_icon_become_one_figure_in_both_readers(self):
        pdf = self._digital_pdf()
        backends = [PDFAnalyzer.available_backend()]
        if pdf_reader.pdfium and pdf_reader.pdfplumber and pdf_reader.pymupdf:
            backends.append("pdfplumber+pypdfium2")
        for backend in backends:
            analyzer = PDFAnalyzer(self.config)
            with (
                self.subTest(backend=backend),
                patch.object(analyzer, "available_backend", return_value=backend),
                patch.object(analyzer.ocr, "run_on_image") as ocr,
            ):
                doc = analyzer.analyze(pdf)
                ocr.assert_not_called()
                self.assertEqual(doc.stats["digital_image_blocks"], 1)
                self.assertEqual(len(doc.images), 1)
                self.assertEqual(len(doc.elements), 3)
                self.assertIn("introduction", doc.elements[0].text)
                self.assertEqual(doc.elements[1].kind, "image")
                self.assertIn("next paragraph", doc.elements[2].text)
                self.assertFalse(any("Chart label" in line.text for line in doc.pages[0].lines))
                with Image.open(io.BytesIO(doc.images[0].data)) as chart:
                    self.assertGreater(chart.width, 850)
                    self.assertGreater(chart.height, 600)
                    self.assertGreater(chart.getpixel((105, 490))[0], 190)

    def test_native_labels_composited_over_raster_in_epub(self):
        self.config.set("ocr", "enabled", False)
        engine = ConversionEngine(self.config)
        pdf = self._digital_pdf(image_background=True)
        doc, results = engine.convert(pdf, formats=["epub"], output_dir=self.root)
        self.assertTrue(results[0].success)
        with zipfile.ZipFile(results[0].output_path) as archive:
            content = next(archive.read(n).decode() for n in archive.namelist() if n.endswith("content.xhtml"))
        self.assertEqual(content.count("<figure"), 1)
        self.assertNotIn("Chart label", content)
        self.assertLess(content.index("introduction"), content.index("<figure"))
        self.assertLess(content.index("<figure"), content.index("next paragraph"))
        with Image.open(io.BytesIO(doc.images[0].data)) as chart:
            # White label ink is missing if only the underlying blue bitmap survived.
            self.assertGreater(chart.crop((200, 100, 700, 600)).convert("L").getextrema()[1], 220)

    def test_native_text_survives_white_paper_disabled_images_or_encoding_error(self):
        analyzer = PDFAnalyzer(self.config)
        white = analyzer.analyze(self._digital_pdf(paper=True))
        with patch.object(analyzer.image_optimizer, "process_image", return_value=None):
            failed = analyzer.analyze(self._digital_pdf())
        self.config.set("epub", "extract_images", False)
        disabled = analyzer.analyze(self._digital_pdf())
        for doc in (white, failed, disabled):
            self.assertEqual(doc.stats["digital_image_blocks"], 0)
            self.assertFalse(doc.images)
            self.assertEqual(sum("Chart label" in line.text for line in doc.pages[0].lines), 3)

    def test_searchable_scan_only_flattens_shaded_region(self):
        path = self.root / "searchable.pdf"
        pdf = canvas.Canvas(str(path), pagesize=(500, 750))
        scan = Image.new("RGB", (500, 750), "white")
        ImageDraw.Draw(scan).rectangle((50, 270, 445, 580), fill="navy")
        pdf.drawImage(ImageReader(scan), 0, 0, 500, 750)
        pdf.drawString(65, 645, "Keep this long body paragraph as ordinary searchable text.")
        pdf.setFillGray(1)
        pdf.drawString(85, 280, "Inside shaded box")
        pdf.save()
        doc = PDFAnalyzer(self.config).analyze(path)
        self.assertEqual(len(doc.images), 1)
        self.assertLess(doc.images[0].bbox.height, 400)
        self.assertEqual(len(doc.pages[0].lines), 1)
        self.assertIn("ordinary searchable", doc.pages[0].lines[0].text)

    def test_two_layer_posters_are_saved_once_each(self):
        path = self.root / "posters.pdf"
        pdf = canvas.Canvas(str(path), pagesize=(500, 750))
        for y in (65, 410):
            pdf.drawImage(ImageReader(Image.new("RGB", (100, 80), "gray")), 60, y, 380, 280)
            pdf.drawImage(ImageReader(Image.new("RGB", (90, 70), "navy")), 60, y + 10, 370, 270)
        pdf.save()
        doc = PDFAnalyzer(self.config).analyze(path)
        self.assertEqual(len(doc.images), 2)
        self.assertEqual(doc.stats["ocr_image_blocks"], 2)
        self.assertEqual(doc.stats["ocr_pages"], 0)
