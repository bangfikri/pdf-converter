"""Unit tests for display page (title, dark background, bordered box) and small-icon preservation."""

from __future__ import annotations

import io
import unittest

from PIL import Image, ImageDraw

from pdfmulti.images import ImageOptimizer
from pdfmulti.models import BBox, TextLine
from pdfmulti.page_layout import (
    has_outer_box_border,
    is_dark_background,
    should_preserve_page_as_image,
)


def _make_white_page(width: int = 240, height: int = 360) -> Image.Image:
    return Image.new("RGB", (width, height), color=(255, 255, 255))


def _make_dark_page(width: int = 240, height: int = 360) -> Image.Image:
    return Image.new("RGB", (width, height), color=(10, 10, 10))


def _make_bordered_page(width: int = 240, height: int = 360) -> Image.Image:
    img = _make_white_page(width, height)
    draw = ImageDraw.Draw(img)
    draw.rectangle((24, 30, width - 24, height - 30), outline=(20, 20, 20), width=3)
    return img


def _make_line(text: str, x0: float, y0: float, x1: float, y1: float, font_size: float = 11.0, page_index: int = 1) -> TextLine:
    return TextLine(
        text=text,
        bbox=BBox(x0=x0, y0=y0, x1=x1, y1=y1),
        font_size=font_size,
        page_index=page_index,
    )


class DisplayPageLayoutTests(unittest.TestCase):
    def test_cover_page_is_never_marked_for_body_display_image(self) -> None:
        keep, reason = should_preserve_page_as_image(
            pil_img=_make_dark_page(),
            lines=[],
            page_width=400.0,
            page_height=600.0,
            body_font_size=11.0,
            page_index=0,
        )
        self.assertFalse(keep)
        self.assertEqual(reason, "")

    def test_dark_background_with_normal_small_text_stays_text(self) -> None:
        img = _make_dark_page()
        self.assertTrue(is_dark_background(img.convert("L")))
        keep, reason = should_preserve_page_as_image(
            pil_img=img,
            lines=[_make_line("Gambar berikut menampilkan tata letak suatu rumah.", 60, 280, 340, 291, font_size=11.0)],
            page_width=400.0,
            page_height=600.0,
            body_font_size=11.0,
            page_index=3,
        )
        self.assertFalse(keep)
        self.assertEqual(reason, "")

    def test_dark_background_with_large_centered_text_preserved_as_image(self) -> None:
        img = _make_dark_page()
        self.assertTrue(is_dark_background(img.convert("L")))
        lines = [
            _make_line("JUDUL BESAR", 80, 220, 320, 255, font_size=28.0, page_index=5),
            _make_line("SUBJUDUL", 120, 270, 280, 296, font_size=20.0, page_index=5),
        ]
        keep, reason = should_preserve_page_as_image(
            pil_img=img,
            lines=lines,
            page_width=400.0,
            page_height=600.0,
            body_font_size=11.0,
            page_index=5,
        )
        self.assertTrue(keep)
        self.assertEqual(reason, "large_centered_display")

    def test_four_sided_bordered_page_preserved_as_image(self) -> None:
        img = _make_bordered_page()
        self.assertTrue(has_outer_box_border(img.convert("L")))
        keep, reason = should_preserve_page_as_image(
            pil_img=img,
            lines=[_make_line(f"Baris {i}", 60, 80 + i * 20, 340, 94 + i * 20) for i in range(12)],
            page_width=400.0,
            page_height=600.0,
            body_font_size=11.0,
            page_index=108,
        )
        self.assertTrue(keep)
        self.assertEqual(reason, "bordered_design")

    def test_large_centered_title_page_preserved_as_image(self) -> None:
        lines = [
            _make_line("TEKA-TEKI", 90, 200, 310, 232, font_size=26.0, page_index=1),
            _make_line("RUMAH ANEH", 75, 245, 325, 277, font_size=26.0, page_index=1),
            _make_line("Uketsu", 150, 310, 250, 328, font_size=14.0, page_index=1),
        ]
        keep, reason = should_preserve_page_as_image(
            pil_img=_make_white_page(),
            lines=lines,
            page_width=400.0,
            page_height=600.0,
            body_font_size=11.0,
            page_index=1,
        )
        self.assertTrue(keep)
        self.assertEqual(reason, "large_centered_display")

    def test_very_large_font_digital_title_page_preserved(self) -> None:
        lines = [
            _make_line("JUDUL BUKU BESAR", 40, 120, 280, 152, font_size=28.0, page_index=2),
            _make_line("Subjudul Buku", 40, 170, 180, 186, font_size=14.0, page_index=2),
        ]
        keep, reason = should_preserve_page_as_image(
            pil_img=_make_white_page(),
            lines=lines,
            page_width=400.0,
            page_height=600.0,
            body_font_size=11.0,
            page_index=2,
        )
        self.assertTrue(keep)
        self.assertEqual(reason, "very_large_title_font")

    def test_normal_prose_page_stays_text(self) -> None:
        img = _make_white_page()
        draw = ImageDraw.Draw(img)
        draw.line((30, 35, 210, 35), fill=(40, 40, 40), width=1)
        lines = [
            _make_line(
                f"Aku : Baris dialog normal nomor {i} dalam paragraf cerita.",
                45,
                60 + i * 20,
                355,
                73 + i * 20,
                font_size=11.0,
                page_index=6,
            )
            for i in range(22)
        ]
        keep, reason = should_preserve_page_as_image(
            pil_img=img,
            lines=lines,
            page_width=400.0,
            page_height=600.0,
            body_font_size=11.0,
            page_index=6,
        )
        self.assertFalse(keep)
        self.assertEqual(reason, "")

    def test_small_icon_sized_image_is_preserved_not_dropped(self) -> None:
        opt = ImageOptimizer()
        # Letter/icon-sized 12x12 image should be preserved
        icon = Image.new("RGB", (12, 12), color=(40, 40, 40))
        buf = io.BytesIO()
        icon.save(buf, format="PNG")
        asset = opt.process_bytes(buf.getvalue(), asset_id="icon_1", page_index=1)
        self.assertIsNotNone(asset)
        assert asset is not None
        self.assertEqual((asset.width, asset.height), (12, 12))

        # 2x2 tracking/spacer pixel should still be ignored
        spacer = Image.new("RGB", (2, 2), color=(255, 255, 255))
        sbuf = io.BytesIO()
        spacer.save(sbuf, format="PNG")
        self.assertIsNone(opt.process_bytes(sbuf.getvalue(), asset_id="spacer_1", page_index=1))


from pathlib import Path

class ForcedImagePagesSelectionTests(unittest.TestCase):
    def test_parse_page_selection_variants(self) -> None:
        from pdfmulti.page_layout import parse_page_selection

        self.assertEqual(parse_page_selection(None), set())
        self.assertEqual(parse_page_selection(""), set())
        self.assertEqual(parse_page_selection("2, 3, 41, 109-111"), {2, 3, 41, 109, 110, 111})
        self.assertEqual(parse_page_selection("10-8; 4, abc, 0"), {4, 8, 9, 10})
        self.assertEqual(parse_page_selection([2, 5, "7-9"]), {2, 5, 7, 8, 9})

    def test_config_normalizes_image_only_pages(self) -> None:
        from pdfmulti.config import ConfigManager

        cfg = ConfigManager(overrides={"epub": {"image_only_pages": "3, 5-7, 2"}})
        self.assertEqual(cfg.get("epub", "image_only_pages"), [2, 3, 5, 6, 7])

    def test_cli_accepts_image_pages_flag(self) -> None:
        from pdfmulti.cli import build_parser

        args = build_parser().parse_args(["buku.pdf", "--image-pages", "2,3,41,109-111"])
        self.assertEqual(args.image_pages, "2,3,41,109-111")

    def test_analyzer_skips_text_and_ocr_for_selected_image_pages(self) -> None:
        import tempfile
        from reportlab.pdfgen import canvas
        from pdfmulti.config import ConfigManager
        from pdfmulti.pdf_reader import PDFAnalyzer

        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = Path(tmp) / "sample.pdf"
            c = canvas.Canvas(str(pdf_path), pagesize=(400, 600))
            c.drawString(50, 500, "Halaman 1 cover sample")
            c.showPage()
            c.drawString(50, 500, "Halaman 2 ini harus tetap gambar tanpa diubah jadi teks.")
            c.showPage()
            c.drawString(50, 500, "Halaman 3 ini tetap dikonversi menjadi teks biasa dalam paragraf.")
            c.showPage()
            c.save()

            cfg = ConfigManager(
                overrides={
                    "epub": {
                        "image_only_pages": "2",
                        "preserve_display_pages_as_image": False,
                    }
                }
            )
            doc = PDFAnalyzer(cfg).analyze(pdf_path)
            p2 = doc.pages[1]
            p3 = doc.pages[2]
            self.assertEqual(p2.lines, [])
            self.assertFalse(p2.used_ocr)
            self.assertEqual(len(p2.images), 1)
            self.assertTrue(p2.images[0].is_page_fallback)
            self.assertEqual(doc.stats.get("display_pages_count"), 1)
            self.assertTrue(any("Halaman 3" in ln.text for ln in p3.lines))



    def test_config_normalizes_exclude_pages(self) -> None:
        from pdfmulti.config import ConfigManager

        cfg = ConfigManager(overrides={"epub": {"exclude_pages": "5, 10-12, 2"}})
        self.assertEqual(cfg.get("epub", "exclude_pages"), [2, 5, 10, 11, 12])

    def test_cli_accepts_exclude_pages_flag(self) -> None:
        from pdfmulti.cli import build_parser

        args = build_parser().parse_args(["buku.pdf", "--exclude-pages", "5,218-220"])
        self.assertEqual(args.exclude_pages, "5,218-220")

    def test_analyzer_excludes_selected_pages(self) -> None:
        import tempfile
        from reportlab.pdfgen import canvas
        from pdfmulti.config import ConfigManager
        from pdfmulti.pdf_reader import PDFAnalyzer

        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = Path(tmp) / "exclude_sample.pdf"
            c = canvas.Canvas(str(pdf_path), pagesize=(400, 600))
            c.drawString(50, 500, "Halaman 1 cover sample")
            c.showPage()
            c.drawString(50, 500, "Halaman 2 ini harus dihapus sepenuhnya dari hasil.")
            c.showPage()
            c.drawString(50, 500, "Halaman 3 ini tetap ada dalam hasil ebook.")
            c.showPage()
            c.save()

            cfg = ConfigManager(
                overrides={
                    "epub": {
                        "exclude_pages": "2",
                        "preserve_display_pages_as_image": False,
                    }
                }
            )
            doc = PDFAnalyzer(cfg).analyze(pdf_path)
            self.assertEqual([p.page_index for p in doc.pages], [0, 2])
            self.assertEqual(doc.stats.get("excluded_pages_count"), 1)
            all_text = " ".join(el.text for el in doc.elements if el.text)
            self.assertNotIn("Halaman 2", all_text)
            self.assertIn("Halaman 3", all_text)


class ExternalCoverAndBlankPagesTests(unittest.TestCase):
    def test_is_blank_page_white_black_and_content(self) -> None:
        from pdfmulti.page_layout import is_blank_page

        white = Image.new("RGB", (200, 300), color=(255, 255, 255))
        black = Image.new("RGB", (200, 300), color=(0, 0, 0))
        content = Image.new("RGB", (200, 300), color=(255, 255, 255))
        draw = ImageDraw.Draw(content)
        draw.rectangle((40, 60, 160, 120), fill=(10, 10, 10))

        self.assertEqual(is_blank_page(white), (True, "blank_white"))
        self.assertEqual(is_blank_page(black), (True, "blank_black"))
        self.assertEqual(is_blank_page(content), (False, ""))

    def test_cli_accepts_cover_and_keep_blank_pages(self) -> None:
        from pdfmulti.cli import build_parser

        args = build_parser().parse_args(["buku.pdf", "--cover", "sampul.jpg", "--keep-blank-pages"])
        self.assertEqual(args.cover_image, "sampul.jpg")
        self.assertTrue(args.keep_blank_pages)

    def test_analyzer_loads_external_cover_and_removes_white_black_blanks(self) -> None:
        import tempfile
        from reportlab.pdfgen import canvas
        from pdfmulti.config import ConfigManager
        from pdfmulti.pdf_reader import PDFAnalyzer

        with tempfile.TemporaryDirectory() as tmp:
            cover_path = Path(tmp) / "custom_cover.png"
            # Distinct landscape aspect/size to prove external cover was used
            ext_cover = Image.new("RGB", (320, 480), color=(180, 30, 30))
            ext_cover.save(cover_path, format="PNG")

            pdf_path = Path(tmp) / "blanks_and_cover.pdf"
            c = canvas.Canvas(str(pdf_path), pagesize=(400, 600))
            # Page 1: normal content page (should still be kept when external cover is used)
            c.drawString(50, 500, "Halaman 1 berisi teks pembuka buku yang panjang dan nyata.")
            c.showPage()
            # Page 2: pure white blank page
            c.showPage()
            # Page 3: pure black blank page
            c.setFillColorRGB(0, 0, 0)
            c.rect(0, 0, 400, 600, fill=1, stroke=0)
            c.showPage()
            # Page 4: normal content page
            c.setFillColorRGB(0, 0, 0)
            c.drawString(50, 500, "Halaman 4 berisi paragraf cerita utama yang tetap dipertahankan.")
            c.showPage()
            c.save()

            cfg = ConfigManager(
                overrides={
                    "epub": {
                        "cover_image_path": str(cover_path),
                        "remove_blank_pages": True,
                        "preserve_display_pages_as_image": False,
                    }
                }
            )
            doc = PDFAnalyzer(cfg).analyze(pdf_path)
            self.assertIsNotNone(doc.cover_image)
            assert doc.cover_image is not None
            self.assertEqual((doc.cover_image.width, doc.cover_image.height), (320, 480))
            self.assertEqual([p.page_index for p in doc.pages], [0, 3])
            self.assertEqual(doc.stats.get("blank_pages_count"), 2)

            # With remove_blank_pages=False, blank pages are NOT dropped during extraction
            cfg_keep = ConfigManager(
                overrides={
                    "epub": {
                        "remove_blank_pages": False,
                        "preserve_display_pages_as_image": False,
                    },
                    "ocr": {"enabled": False},
                }
            )
            doc_keep = PDFAnalyzer(cfg_keep).analyze(pdf_path)
            self.assertEqual(len(doc_keep.pages), 4)
            self.assertEqual(doc_keep.stats.get("blank_pages_count"), 0)


if __name__ == "__main__":
    unittest.main()
