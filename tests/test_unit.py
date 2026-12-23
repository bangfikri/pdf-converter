"""Unit tests covering page numbers, footnotes, continuous flow, images, and Xteink encoding."""

from __future__ import annotations

import io
import struct
import sys
import unittest
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from pdfmulti.config import ConfigManager
from pdfmulti.footnotes import FootnoteProcessor
from pdfmulti.images import ImageOptimizer
from pdfmulti.models import BBox, PageData, TextLine
from pdfmulti.page_number import PageNumberRemover
from pdfmulti.text_extractor import ContinuousFlowBuilder
from pdfmulti.xteink_encoder import build_xtc_container, encode_xtg_1bit, encode_xth_2bit, wrap_xtcz


class TestConfigManager(unittest.TestCase):
    def test_defaults_and_sanitization(self):
        cfg = ConfigManager(overrides={"epub": {"footnote_font_ratio": 0.2, "image_quality": 200}})
        # Sanitized to safe bounds
        self.assertGreaterEqual(cfg.get("epub", "footnote_font_ratio"), 0.65)
        self.assertLessEqual(cfg.get("epub", "image_quality"), 98)


class TestPageNumberRemover(unittest.TestCase):
    def setUp(self) -> None:
        self.remover = PageNumberRemover()

    def test_removes_arabic_roman_and_labeled_in_margins(self):
        page = PageData(
            page_index=1,
            width=600,
            height=800,
            lines=[
                TextLine("ii", BBox(280, 20, 320, 34), font_size=10),       # top margin roman
                TextLine("14", BBox(280, 760, 320, 775), font_size=10),     # bottom margin arabic
                TextLine("5", BBox(560, 390, 580, 405), font_size=10),      # right margin
                TextLine("3", BBox(15, 390, 30, 405), font_size=10),        # left margin
                TextLine("Page 7", BBox(270, 755, 330, 770), font_size=10), # labeled
                TextLine("Halaman 9", BBox(260, 755, 340, 770), font_size=10),
            ],
        )
        kept = self.remover.filter_page(page, body_font_size=11.0)
        self.assertEqual(len(kept), 0)
        self.assertEqual(len(page.removed_page_numbers), 6)

    def test_protects_chapters_lists_tables_math_and_inline_numbers(self):
        protected = [
            TextLine("Bab 1 Pendahuluan", BBox(70, 50, 280, 68), font_size=16, is_bold=True),
            TextLine("1. Item daftar pertama", BBox(70, 750, 260, 765), font_size=11),
            TextLine("2.1 Subbab penting", BBox(70, 45, 220, 60), font_size=12, is_bold=True),
            TextLine("Tabel 3 Hasil Pengujian", BBox(70, 745, 240, 760), font_size=11),
            TextLine("E = 1/2 * m * v^2", BBox(70, 745, 220, 760), font_size=11),
            TextLine("42", BBox(250, 400, 290, 415), font_size=11),  # center body, not margin
        ]
        page = PageData(page_index=0, width=600, height=800, lines=protected)
        kept = self.remover.filter_page(page, body_font_size=11.0)
        self.assertEqual(len(kept), len(protected))
        self.assertEqual(page.removed_page_numbers, [])


class TestFootnoteProcessor(unittest.TestCase):
    def test_separates_and_links_footnotes(self):
        proc = FootnoteProcessor(bottom_zone_ratio=0.72, max_font_ratio_to_body=0.92)
        lines = [
            TextLine("Ini paragraf utama dengan rujukan1.", BBox(70, 120, 450, 134), font_size=11),
            TextLine("1 Catatan kaki pertama untuk penjelasan.", BBox(70, 650, 420, 660), font_size=8),
            TextLine("* Catatan kaki kedua memakai asterisk.", BBox(70, 670, 420, 680), font_size=8),
        ]
        body, fns = proc.separate_page_footnotes(lines, page_height=800, body_font_size=11.0, page_index=0)
        self.assertEqual(len(body), 1)
        self.assertEqual(len(fns), 2)
        self.assertEqual(fns[0].marker, "1")
        self.assertEqual(fns[1].marker, "*")

        used: set[str] = set()
        linked = proc.link_footnotes_in_html("Kalimat dengan rujukan1.", fns, used)
        self.assertIn("footnote-ref", linked)
        self.assertIn("#fn-1", linked)


class TestContinuousFlowBuilder(unittest.TestCase):
    def test_merges_broken_paragraph_across_pages(self):
        p1 = PageData(
            page_index=0,
            width=600,
            height=800,
            lines=[
                TextLine("Bab 1 Awal", BBox(70, 80, 220, 98), font_size=17, is_bold=True),
                TextLine("Kalimat ini belum selesai karena berpindah", BBox(70, 700, 480, 714), font_size=11),
            ],
        )
        p2 = PageData(
            page_index=1,
            width=600,
            height=800,
            lines=[
                TextLine("ke halaman berikutnya secara alami.", BBox(70, 90, 420, 104), font_size=11),
            ],
        )
        builder = ContinuousFlowBuilder(use_headings=False, continuous_flow=True, toc_from_metadata_only=True)
        elements, headings, _imgs = builder.build([p1, p2], [p1.lines, p2.lines], body_font_size=11.0)
        self.assertEqual(len(headings), 0)  # metadata-only: never fabricate chapters from text
        paragraphs = [e for e in elements if e.kind == "paragraph"]
        self.assertEqual(len(paragraphs), 2)
        self.assertIn("berpindah ke halaman berikutnya", paragraphs[1].text)


class TestImageOptimizer(unittest.TestCase):
    def test_deduplication_and_full_page_detection(self):
        opt = ImageOptimizer(optimize=True, max_width=400, max_height=400, quality=80)
        img = Image.new("RGB", (600, 300), color=(20, 120, 200))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        raw = buf.getvalue()

        a1 = opt.process_bytes(raw, "img1", page_index=0)
        a2 = opt.process_bytes(raw, "img2", page_index=1)
        self.assertIsNotNone(a1)
        self.assertIsNone(a2)  # duplicate skipped
        self.assertLessEqual(a1.width, 400)
        self.assertTrue(opt.is_full_page_image(BBox(0, 0, 595, 842), 595, 842))
        self.assertFalse(opt.is_full_page_image(BBox(100, 200, 320, 340), 595, 842))


class TestXteinkEncoders(unittest.TestCase):
    def test_xtg_xth_xtc_xtcz_binary_headers(self):
        img = Image.new("L", (160, 240), color=180)
        xtg = encode_xtg_1bit(img, 120, 160, dithering=True)
        self.assertEqual(xtg[:4], b"XTG\x00")
        w, h = struct.unpack("<HH", xtg[4:8])
        self.assertEqual((w, h), (120, 160))

        xth = encode_xth_2bit(img, 120, 160)
        self.assertEqual(xth[:4], b"XTH\x00")

        xtc = build_xtc_container([xtg], 120, 160, "Judul", "Penulis", "Pub", "id", magic=b"XTC\x00")
        self.assertEqual(xtc[:4], b"XTC\x00")

        xtch = build_xtc_container([xth], 120, 160, "Judul", "Penulis", "Pub", "id", magic=b"XTCH")
        self.assertEqual(xtch[:4], b"XTCH")

        xtcz, _used_lz4 = wrap_xtcz(xtc, block_size=1024)
        self.assertEqual(xtcz[:4], b"XTZ4")
        uncomp_size, blk_size = struct.unpack("<II", xtcz[4:12])
        self.assertEqual(uncomp_size, len(xtc))
        self.assertEqual(blk_size, 1024)


if __name__ == "__main__":
    unittest.main()
