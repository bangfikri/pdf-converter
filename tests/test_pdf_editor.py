"""Unit tests for pre-conversion PDF inspector, page deleter, and cropper."""

import io
import unittest

from pypdf import PdfReader, PdfWriter
from reportlab.pdfgen import canvas

from pdfmulti.pdf_editor import edit_pdf_bytes, inspect_pdf_bytes, parse_page_spec, render_pdf_page_preview_bytes


def _make_sample_pdf(num_pages: int = 4, size=(400, 600)) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=size)
    c.setTitle("Judul Contoh PDF")
    c.setAuthor("Penulis Uji")
    c.setSubject("Uji Edit PDF")
    for i in range(1, num_pages + 1):
        c.drawString(72, 500, f"Halaman {i}")
        c.showPage()
    c.save()
    return buf.getvalue()


class TestPdfEditor(unittest.TestCase):
    def test_parse_page_spec(self):
        self.assertEqual(parse_page_spec("1, 3-5, 10, 99", 10), {1, 3, 4, 5, 10})
        self.assertEqual(parse_page_spec("5-3", 6), {3, 4, 5})
        self.assertEqual(parse_page_spec("", 5), set())

    def test_inspect_pdf_metadata(self):
        raw = _make_sample_pdf(num_pages=4, size=(400, 600))
        info = inspect_pdf_bytes(raw)
        self.assertEqual(info["page_count"], 4)
        self.assertFalse(info["encrypted"])
        self.assertEqual(info["metadata"]["title"], "Judul Contoh PDF")
        self.assertEqual(info["metadata"]["author"], "Penulis Uji")
        self.assertEqual(info["metadata"]["subject"], "Uji Edit PDF")
        self.assertAlmostEqual(info["first_page_size"]["width_pt"], 400.0, places=1)
        self.assertAlmostEqual(info["first_page_size"]["height_pt"], 600.0, places=1)

    def test_visual_crop_matches_rotated_preview(self):
        writer = PdfWriter()
        for rotation in (0, 90, 180, 270):
            page = writer.add_blank_page(width=400, height=600)
            if rotation:
                page.rotate(rotation)
        buf = io.BytesIO()
        writer.write(buf)
        raw = buf.getvalue()
        self.assertNotIn("page_sizes", inspect_pdf_bytes(raw))
        info = inspect_pdf_bytes(raw, include_layout=True)
        self.assertEqual(info["page_sizes"], [(400, 600), (600, 400)] * 2)

        edited, _ = edit_pdf_bytes(raw, crop_top=10, visual_margins=True)
        boxes = [tuple(page.cropbox) for page in PdfReader(io.BytesIO(edited)).pages]
        self.assertEqual(boxes, [(0, 0, 400, 540), (40, 0, 400, 600),
                                 (0, 60, 400, 600), (0, 0, 360, 600)])
        legacy, _ = edit_pdf_bytes(raw, crop_top=10)
        for page in PdfReader(io.BytesIO(legacy)).pages:
            self.assertEqual(tuple(page.cropbox), (0, 0, 400, 540))

    def test_delete_pages_and_crop_all_percent(self):
        raw = _make_sample_pdf(num_pages=4, size=(400, 600))
        edited, summary = edit_pdf_bytes(
            raw,
            delete_pages="1, 4",
            crop_scope="all",
            crop_unit="percent",
            crop_top=10,
            crop_right=5,
            crop_bottom=10,
            crop_left=5,
        )
        self.assertEqual(summary["original_pages"], 4)
        self.assertEqual(summary["output_pages"], 2)
        self.assertEqual(summary["deleted_count"], 2)
        self.assertEqual(summary["cropped_count"], 2)

        reader = PdfReader(io.BytesIO(edited))
        self.assertEqual(len(reader.pages), 2)
        for page in reader.pages:
            self.assertAlmostEqual(float(page.cropbox.width), 360.0, places=1)
            self.assertAlmostEqual(float(page.cropbox.height), 480.0, places=1)

    def test_crop_selected_pages_only_points(self):
        raw = _make_sample_pdf(num_pages=3, size=(400, 600))
        edited, summary = edit_pdf_bytes(
            raw,
            crop_scope="selected",
            crop_pages="2",
            crop_unit="pt",
            crop_top=50,
            crop_right=20,
            crop_bottom=50,
            crop_left=20,
        )
        self.assertEqual(summary["cropped_count"], 1)
        reader = PdfReader(io.BytesIO(edited))
        self.assertEqual(len(reader.pages), 3)
        # Page 1 & 3 unchanged
        self.assertAlmostEqual(float(reader.pages[0].cropbox.width), 400.0, places=1)
        self.assertAlmostEqual(float(reader.pages[2].cropbox.width), 400.0, places=1)
        # Page 2 cropped
        self.assertAlmostEqual(float(reader.pages[1].cropbox.width), 360.0, places=1)
        self.assertAlmostEqual(float(reader.pages[1].cropbox.height), 500.0, places=1)

    def test_delete_all_pages_raises(self):
        raw = _make_sample_pdf(num_pages=2)
        with self.assertRaises(ValueError):
            edit_pdf_bytes(raw, delete_pages="1-2")



    def test_render_pdf_page_preview(self):
        raw = _make_sample_pdf(num_pages=3, size=(400, 600))
        img_bytes, mime, page_count = render_pdf_page_preview_bytes(raw, page_number=2, max_width=400)
        self.assertEqual(page_count, 3)
        self.assertEqual(mime, "image/jpeg")
        self.assertGreater(len(img_bytes), 500)


if __name__ == "__main__":
    unittest.main()
