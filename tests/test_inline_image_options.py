"""Unit tests for non_latin_as_image and center_align_as_image layout options."""

import unittest

from pdfmulti.config import ConfigManager
from pdfmulti.models import BBox, TextLine
from PIL import Image, ImageDraw

from pdfmulti.page_layout import (
    expand_crop_box_to_ink,
    group_lines_for_image_crop,
    is_center_aligned_line,
    is_garbled_ocr_line,
    is_non_latin_line,
)


class TestInlineImageOptions(unittest.TestCase):
    def test_config_defaults_unchecked(self):
        cfg = ConfigManager()
        self.assertFalse(cfg.get("epub", "non_latin_as_image", True))
        self.assertFalse(cfg.get("epub", "center_align_as_image", True))

    def test_is_non_latin_line_unicode_and_fonts(self):
        arabic = TextLine(text="أَعُوذُ بِاللَّهِ", bbox=BBox(40, 100, 220, 118))
        pres_a = TextLine(text="ﭓ ﭒ ﭑ", bbox=BBox(78, 113, 219, 130))
        qcf_font = TextLine(
            text="abc",
            bbox=BBox(40, 140, 180, 156),
            font_names=["AOAYTV+QCF_P042"],
        )
        kfgqpc_font = TextLine(
            text="xyz",
            bbox=BBox(40, 160, 180, 176),
            font_names=["AYXWYO+KFGQPCUthmanTahaNaskh"],
        )
        cjk = TextLine(text="日本語テスト", bbox=BBox(40, 180, 180, 196))
        latin = TextLine(
            text="Dzikir pagi dan petang serta dzikir setelah sholat fardhu.",
            bbox=BBox(36, 200, 260, 212),
            font_names=["APNTJO+Ubuntu"],
        )

        self.assertTrue(is_non_latin_line(arabic))
        self.assertTrue(is_non_latin_line(pres_a))
        self.assertTrue(is_non_latin_line(qcf_font))
        self.assertTrue(is_non_latin_line(kfgqpc_font))
        self.assertTrue(is_non_latin_line(cjk))
        self.assertFalse(is_non_latin_line(latin))

    def test_is_center_aligned_line(self):
        page_w, page_h = 297.6, 419.5
        body_l, body_r = 36.8, 260.8

        centered_title = TextLine(text="PETANG", bbox=BBox(98.9, 73.8, 198.7, 98.5), font_size=23.0)
        centered_sub = TextLine(text="Waktu Pagi", bbox=BBox(102.7, 192.3, 194.9, 207.3), font_size=15.0)
        full_body = TextLine(
            text="Sesungguhnya dzikir pagi dan petang merupakan ibadah",
            bbox=BBox(36.8, 163.0, 260.8, 173.0),
            font_size=10.0,
        )
        left_short = TextLine(text="Al-Baqarah: 255", bbox=BBox(36.8, 260.0, 110.0, 270.0), font_size=10.0)
        page_num = TextLine(text="3", bbox=BBox(146.1, 387.3, 151.2, 397.3), font_size=10.0)

        self.assertTrue(is_center_aligned_line(centered_title, page_w, page_h, body_l, body_r))
        self.assertTrue(is_center_aligned_line(centered_sub, page_w, page_h, body_l, body_r))
        self.assertFalse(is_center_aligned_line(full_body, page_w, page_h, body_l, body_r))
        self.assertFalse(is_center_aligned_line(left_short, page_w, page_h, body_l, body_r))
        self.assertFalse(is_center_aligned_line(page_num, page_w, page_h, body_l, body_r))

    def test_group_lines_consecutive_only(self):
        lines = [
            TextLine(text="ﭓ ﭒ ﭑ", bbox=BBox(78, 100, 219, 116), font_names=["AOAYTV+QCF_BSML"]),
            TextLine(text="ﭙ ﭘ ﭗ", bbox=BBox(40, 122, 250, 138), font_names=["ASQSII+QCF_P604"]),
            TextLine(text="Terjemahan bahasa Indonesia.", bbox=BBox(36, 150, 260, 162)),
            TextLine(text="أَعُوذُ بِاللَّهِ", bbox=BBox(50, 172, 240, 188)),
        ]
        kept, blocks = group_lines_for_image_crop(
            lines=lines,
            page_width=297.6,
            page_height=419.5,
            non_latin_as_image=True,
            center_align_as_image=False,
        )
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0].text, "Terjemahan bahasa Indonesia.")
        self.assertEqual(len(blocks), 2)
        self.assertEqual(blocks[0][0], "non_latin")
        self.assertEqual(len(blocks[0][2]), 2)
        self.assertEqual(blocks[1][0], "non_latin")
        self.assertEqual(len(blocks[1][2]), 1)


    def test_is_garbled_ocr_line(self):
        garbled_low_conf = TextLine(
            text="sus U1 UG tet 5h dh Ags vil ya do",
            bbox=BBox(28, 273, 260, 297),
            font_size=20.0,
            source="ocr",
            confidence=32.9,
        )
        garbled_mid_conf = TextLine(
            text="Yall PI (3 obs Cash Kos pl b Opabell VY] Toll Joy",
            bbox=BBox(30, 120, 260, 140),
            font_size=15.0,
            source="ocr",
            confidence=66.0,
        )
        normal_ocr = TextLine(
            text="Syarat masuk surga adalah menjadi seorang mukmin yang bertauhid.",
            bbox=BBox(28, 120, 260, 132),
            font_size=10.2,
            source="ocr",
            confidence=92.5,
        )
        normal_text_layer = TextLine(
            text="sus U1 UG tet 5h dh Ags vil ya do",
            bbox=BBox(28, 273, 260, 297),
            font_size=10.2,
            source="text_layer",
            confidence=30.0,
        )

        self.assertTrue(is_garbled_ocr_line(garbled_low_conf))
        self.assertTrue(is_garbled_ocr_line(garbled_mid_conf))
        self.assertFalse(is_garbled_ocr_line(normal_ocr))
        self.assertFalse(is_garbled_ocr_line(normal_text_layer))


    def test_expand_crop_box_to_ink(self):
        # White canvas with an ink bar extending above & below the initial sloppy box,
        # plus a separate neighbor line above that must NOT be absorbed.
        img = Image.new("L", (200, 160), 255)
        draw = ImageDraw.Draw(img)
        draw.rectangle([20, 10, 180, 22], fill=0)    # neighbor Latin line above
        draw.rectangle([30, 50, 170, 95], fill=0)    # Arabic block with tall glyphs/harakat
        sloppy_box = (40, 62, 160, 78)               # misses top/bottom/sides of the Arabic block

        expanded = expand_crop_box_to_ink(
            img,
            sloppy_box,
            min_y_limit=26,
            max_y_limit=150,
            max_expand_y=40,
            max_expand_x=30,
            gap_y=5,
            gap_x=5,
            margin_px=4,
        )
        self.assertLessEqual(expanded[0], 30)
        self.assertGreaterEqual(expanded[2], 170)
        self.assertLessEqual(expanded[1], 50)
        self.assertGreaterEqual(expanded[1], 26)  # did not cross neighbor line
        self.assertGreaterEqual(expanded[3], 95)


if __name__ == "__main__":
    unittest.main()
