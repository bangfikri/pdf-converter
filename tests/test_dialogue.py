"""Regression tests for OCR row regrouping and dialogue formatting."""

from __future__ import annotations

import tempfile
import unittest
import zipfile
from pathlib import Path

from pdfmulti.config import ConfigManager
from pdfmulti.epub_builder import EPUBBuilder
from pdfmulti.models import BBox, DocumentData, DocumentMetadata, PageData, TextLine, TextSpan
from pdfmulti.ocr import (
    group_ocr_words_into_visual_lines,
    is_diagram_noise_line,
    mask_image_regions,
    strip_leading_diagram_noise,
)
from pdfmulti.text_extractor import ContinuousFlowBuilder


class DialogueOCRGroupingTests(unittest.TestCase):
    def test_reorders_split_speaker_column_before_colon_text(self) -> None:
        # Mirrors Tesseract --psm 3 output on scanned hanging-indent dialogue where
        # 'Soal' (y=418) sits 1px higher than left-column 'Aku' (y=419).
        words = [
            {"word": "Aku", "left": 127.0, "top": 215.0, "right": 181.0, "bottom": 238.0, "conf": 95.0},
            {"word": ":", "left": 270.0, "top": 224.0, "right": 274.0, "bottom": 238.0, "conf": 92.0},
            {"word": "Kurihara-san,", "left": 285.0, "top": 215.0, "right": 455.0, "bottom": 241.0, "conf": 96.0},
            {"word": "ber-", "left": 871.0, "top": 215.0, "right": 921.0, "bottom": 238.0, "conf": 94.0},
            {"word": "sedia.", "left": 285.0, "top": 256.0, "right": 346.0, "bottom": 278.0, "conf": 95.0},
            {"word": "Aku", "left": 127.0, "top": 419.0, "right": 181.0, "bottom": 441.0, "conf": 95.0},
            {"word": ":", "left": 270.0, "top": 427.0, "right": 274.0, "bottom": 441.0, "conf": 93.0},
            {"word": "Soal", "left": 288.0, "top": 418.0, "right": 338.0, "bottom": 441.0, "conf": 95.0},
            {"word": "ruangan.", "left": 351.0, "top": 426.0, "right": 452.0, "bottom": 449.0, "conf": 95.0},
        ]
        lines = group_ocr_words_into_visual_lines(
            words=words, img_width=1064.0, scale_x=0.36, scale_y=0.36, page_index=9
        )
        texts = [ln.text for ln in lines]
        self.assertEqual(
            texts,
            [
                "Aku : Kurihara-san, ber-",
                "sedia.",
                "Aku : Soal ruangan.",
            ],
        )

    def test_preserves_true_two_column_prose_gutter(self) -> None:
        words = []
        for idx in range(5):
            y = 100.0 + idx * 30.0
            words.extend(
                [
                    {"word": "Left", "left": 50.0, "top": y, "right": 100.0, "bottom": y + 18.0, "conf": 95.0},
                    {"word": "column", "left": 108.0, "top": y, "right": 180.0, "bottom": y + 18.0, "conf": 95.0},
                    {"word": "prose", "left": 188.0, "top": y, "right": 240.0, "bottom": y + 18.0, "conf": 95.0},
                    {"word": "text", "left": 248.0, "top": y, "right": 290.0, "bottom": y + 18.0, "conf": 95.0},
                    {"word": "here", "left": 298.0, "top": y, "right": 345.0, "bottom": y + 18.0, "conf": 95.0},
                    {"word": "Right", "left": 520.0, "top": y, "right": 575.0, "bottom": y + 18.0, "conf": 95.0},
                    {"word": "side", "left": 583.0, "top": y, "right": 630.0, "bottom": y + 18.0, "conf": 95.0},
                    {"word": "words", "left": 638.0, "top": y, "right": 700.0, "bottom": y + 18.0, "conf": 95.0},
                ]
            )
        lines = group_ocr_words_into_visual_lines(
            words=words, img_width=1000.0, scale_x=1.0, scale_y=1.0, page_index=0
        )
        # 5 rows x 2 separate columns = 10 TextLine objects
        self.assertEqual(len(lines), 10)
        self.assertTrue(all(not ("Left" in ln.text and "Right" in ln.text) for ln in lines))


class DialogueFlowBuilderTests(unittest.TestCase):
    def test_separates_dialogue_turns_repairs_hyphen_and_em_dash(self) -> None:
        page1 = PageData(page_index=0, width=383.0, height=567.0)
        page2 = PageData(page_index=1, width=383.0, height=567.0)

        p1_lines = [
            TextLine(
                text="Berikut percakapanku dengan Kurihara-san:",
                bbox=BBox(60, 48, 280, 60),
                font_size=10.5,
                page_index=0,
            ),
            TextLine(
                text="Aku : Kurihara-san, apa kabar? Terima kasih sudah ber-",
                bbox=BBox(45, 76, 330, 88),
                font_size=10.5,
                page_index=0,
            ),
            TextLine(
                text="sedia meluangkan waktu untukku di tengah kesi-",
                bbox=BBox(102, 91, 330, 103),
                font_size=10.5,
                page_index=0,
            ),
            TextLine(
                text="bukanmu.",
                bbox=BBox(102, 106, 148, 118),
                font_size=10.5,
                page_index=0,
            ),
            TextLine(
                text="Kurihara : Tidak masalah. Kalau sampai repot-repot",
                bbox=BBox(45, 122, 330, 134),
                font_size=10.5,
                page_index=0,
            ),
        ]
        p2_lines = [
            TextLine(
                text="membangun dinding di situ, artinya ruangan ini dibutuhkan.",
                bbox=BBox(102, 48, 330, 60),
                font_size=10.5,
                page_index=1,
            ),
            TextLine(
                text="—Suara Kurihara-san mendadak berubah muram.",
                bbox=BBox(60, 64, 300, 76),
                font_size=10.5,
                page_index=1,
            ),
            TextLine(
                text="Catatan: Ini bukan percakapan dialog.",
                bbox=BBox(60, 90, 260, 102),
                font_size=10.5,
                page_index=1,
            ),
        ]

        builder = ContinuousFlowBuilder(
            use_headings=False,
            continuous_flow=True,
            toc_from_metadata_only=True,
            format_dialogue=True,
        )
        elements, _toc, _imgs = builder.build([page1, page2], [p1_lines, p2_lines], body_font_size=10.5)

        self.assertEqual(len(elements), 5)
        self.assertEqual(elements[0].kind, "paragraph")
        self.assertEqual(elements[1].kind, "dialogue")
        self.assertEqual(elements[1].speaker, "Aku")
        self.assertIn("bersedia meluangkan waktu untukku di tengah kesibukanmu.", elements[1].text)
        self.assertEqual(elements[2].kind, "dialogue")
        self.assertEqual(elements[2].speaker, "Kurihara")
        self.assertIn("repot-repot membangun dinding di situ", elements[2].text)
        self.assertEqual(elements[3].kind, "paragraph")
        self.assertTrue(elements[3].text.startswith("—Suara Kurihara-san"))
        self.assertEqual(elements[4].kind, "paragraph")
        self.assertTrue(elements[4].text.startswith("Catatan:"))

    def test_epub_renders_dialogue_class_and_preserves_inline_styles(self) -> None:
        page = PageData(page_index=0, width=400.0, height=600.0)
        lines = [
            TextLine(
                text="Aku : Apakah ini penting?",
                bbox=BBox(45, 76, 260, 88),
                font_size=11.0,
                page_index=0,
                spans=[
                    TextSpan(text="Aku : ", font_size=11.0, is_bold=True),
                    TextSpan(text="Apakah ini ", font_size=11.0),
                    TextSpan(text="penting", font_size=11.0, is_italic=True),
                    TextSpan(text="?", font_size=11.0),
                ],
            ),
        ]
        builder = ContinuousFlowBuilder(format_dialogue=True)
        elements, toc, imgs = builder.build([page], [lines], body_font_size=11.0)
        doc = DocumentData(
            source_path=Path("sample.pdf"),
            metadata=DocumentMetadata(title="Uji Dialog", language="id"),
            pages=[page],
            elements=elements,
            headings=toc,
            images=imgs,
        )
        cfg = ConfigManager()
        with tempfile.TemporaryDirectory() as td:
            out_epub = Path(td) / "uji_dialog.epub"
            res = EPUBBuilder(cfg).build(doc, out_epub)
            self.assertTrue(res.success)
            with zipfile.ZipFile(out_epub) as zf:
                content = zf.read("EPUB/content.xhtml").decode("utf-8")
                css = zf.read("EPUB/styles/main.css").decode("utf-8")
            self.assertIn('<p class="dialogue"><span class="speaker">Aku</span>: Apakah ini <em>penting</em>?</p>', content)
            self.assertIn("p.dialogue", css)
            self.assertIn("span.speaker", css)



class OCRImageMaskAndNoiseTests(unittest.TestCase):
    def test_masks_embedded_image_bbox_solid_white(self) -> None:
        from PIL import Image, ImageDraw

        img = Image.new("L", (400, 600), color=255)
        draw = ImageDraw.Draw(img)
        # Draw dark diagram box inside bbox (100, 200, 250, 350) in 400x600 pts
        draw.rectangle([100, 200, 250, 350], fill=0)
        # Draw dark text bar outside bbox
        draw.rectangle([50, 50, 200, 70], fill=0)

        masked = mask_image_regions(img, [BBox(100, 200, 250, 350)], 400.0, 600.0, padding_px=2)
        self.assertEqual(masked.getpixel((175, 275)), 255)
        self.assertEqual(masked.getpixel((100, 60)), 0)
        # Original image stays untouched
        self.assertEqual(img.getpixel((175, 275)), 0)

    def test_filters_diagram_noise_and_protects_real_text_and_math(self) -> None:
        self.assertTrue(is_diagram_noise_line("| L_ T L ‘_‘i\\ N1 / A L) N"))
        self.assertTrue(is_diagram_noise_line(". F——— T — f\\"))
        self.assertTrue(is_diagram_noise_line(") | ° 3 , s"))
        self.assertTrue(is_diagram_noise_line(".. l ' 1 ' ' ' 1 L]"))

        self.assertFalse(is_diagram_noise_line("—Suara Kurihara-san mendadak berubah muram."))
        self.assertFalse(is_diagram_noise_line("Kurihara : Ya, kau benar."))
        self.assertFalse(is_diagram_noise_line("E = 1/2 * m * v^2"))
        self.assertEqual(
            strip_leading_diagram_noise("X © E ] = v = - Kurihara : Ya, kau benar."),
            "Kurihara : Ya, kau benar.",
        )


if __name__ == "__main__":
    unittest.main()
