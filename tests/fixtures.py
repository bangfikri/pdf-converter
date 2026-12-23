"""Synthetic PDF generators for unit and integration tests."""

from __future__ import annotations

import io
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas


def _make_colored_illustration(path: Path, color: tuple[int, int, int], label: str) -> Path:
    img = Image.new("RGB", (320, 180), color=color)
    draw = ImageDraw.Draw(img)
    draw.rectangle([10, 10, 310, 170], outline=(20, 20, 20), width=4)
    draw.ellipse([110, 40, 210, 140], fill=(245, 245, 245), outline=(30, 30, 30), width=3)
    draw.text((24, 145), label, fill=(255, 255, 255))
    img.save(path, format="PNG")
    return path


def create_digital_sample_pdf(target_path: Path) -> Path:
    """Create a 3-page synthetic digital PDF with cover, chapters, footnotes, page numbers & illustration."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    illus_path = target_path.parent / "_tmp_illus.png"
    _make_colored_illustration(illus_path, (36, 98, 150), "Diagram Sistem")

    w, h = A4
    c = canvas.Canvas(str(target_path), pagesize=A4)
    c.setTitle("Panduan Arsitektur Ebook")
    c.setAuthor("Penulis Penguji")

    # Page 1: Cover page
    c.setFillColorRGB(0.11, 0.24, 0.40)
    c.rect(0, 0, w, h, stroke=0, fill=1)
    c.setFillColorRGB(1, 1, 1)
    c.setFont("Helvetica-Bold", 28)
    c.drawCentredString(w / 2, h * 0.62, "Panduan Arsitektur Ebook")
    c.setFont("Helvetica", 15)
    c.drawCentredString(w / 2, h * 0.54, "Edisi Digital Ringan")
    c.setFont("Helvetica", 11)
    c.drawCentredString(w / 2, h * 0.10, "Page 1")
    c.showPage()

    # Page 2: Chapter 1 with continuation paragraph, footnote, illustration & margin page number
    c.setFillColorRGB(0, 0, 0)
    c.setFont("Helvetica", 10)
    c.drawCentredString(w / 2, h - 32, "ii")  # Roman numeral in top margin

    c.setFont("Helvetica-Bold", 18)
    c.drawString(72, h - 90, "Bab 1 Pendahuluan")

    c.setFont("Helvetica", 11)
    c.drawString(
        72,
        h - 128,
        "Dokumen digital modern membutuhkan alur bacaan yang menyatu tanpa pemisahan halaman1.",
    )
    c.drawString(
        72,
        h - 144,
        "Tabel 1 menunjukkan perbandingan antara tata letak statis dan reflowable untuk pembaca ebook.",
    )
    c.drawString(72, h - 168, "1. Struktur heading harus tetap dipertahankan.")
    c.drawString(72, h - 184, "2. Nomor halaman pada margin wajib dihapus.")

    # Embedded illustration (not full page)
    c.drawImage(ImageReader(str(illus_path)), 120, h - 410, width=280, height=158)

    # Sentence intentionally unfinished to test cross-page continuous flow merging
    c.drawString(
        72,
        h - 460,
        "Ketika pembaca berpindah dari satu bagian menuju bagian berikutnya kalimat ini tetap",
    )

    # Footnote at bottom zone in smaller font
    c.setFont("Helvetica", 8)
    c.drawString(
        72,
        130,
        "1 Alur bacaan menyatu memudahkan adaptasi ukuran huruf di berbagai perangkat e-reader.",
    )

    # Printed page number at bottom margin
    c.setFont("Helvetica", 10)
    c.drawCentredString(w / 2, 34, "2")
    c.showPage()

    # Page 3: Continuation + Chapter 2 + side margin page number + formula
    c.setFont("Helvetica", 11)
    c.drawString(
        72,
        h - 100,
        "menyambung secara alami sebagai satu paragraf utuh yang nyaman dibaca.",
    )
    c.drawString(72, h - 124, "Rumus energi kinetik: E = 1/2 * m * v^2 tetap dijaga utuh.")

    c.setFont("Helvetica-Bold", 18)
    c.drawString(72, h - 180, "Bab 2 Evaluasi Format")
    c.setFont("Helvetica", 11)
    c.drawString(
        72,
        h - 215,
        "Format EPUB 3 menjadi standar utama karena ringan dan mendukung navigasi semantik*.",
    )
    c.setFont("Helvetica", 8)
    c.drawString(72, 125, "* Standar EPUB 3 dikembangkan untuk pembaca modern dan aksesibilitas.")

    # Side margin page number & bottom labeled page marker
    c.setFont("Helvetica", 9)
    c.drawString(w - 42, h / 2, "3")
    c.drawCentredString(w / 2, 34, "Page 3")
    c.showPage()

    c.save()
    if illus_path.exists():
        illus_path.unlink()
    return target_path


def create_scanned_sample_pdf(target_path: Path, text_lines: list[str] | None = None) -> Path:
    """Create a rasterized (no text layer) PDF suitable for testing OCR."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    lines = text_lines or [
        "Chapter 1 Scanned Document",
        "This paragraph is embedded only inside a raster image.",
        "Optical character recognition extracts it into continuous text.",
    ]

    img = Image.new("RGB", (1240, 1754), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    try:
        font_title = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 44)
        font_body = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 34)
    except OSError:
        font_title = ImageFont.load_default()
        font_body = ImageFont.load_default()

    y = 220
    for idx, line in enumerate(lines):
        draw.text((120, y), line, fill=(10, 10, 10), font=font_title if idx == 0 else font_body)
        y += 80 if idx == 0 else 64

    # Printed page number in bottom margin of scanned page
    draw.text((600, 1650), "4", fill=(10, 10, 10), font=font_body)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)

    w, h = A4
    c = canvas.Canvas(str(target_path), pagesize=A4)
    c.setTitle("Scanned OCR Sample")
    c.drawImage(ImageReader(buf), 0, 0, width=w, height=h)
    c.showPage()
    c.save()
    return target_path


def create_corrupted_pdf(target_path: Path) -> Path:
    """Create an intentionally invalid PDF file."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    target_path.write_bytes(b"NOT A REAL PDF FILE %%% CORRUPTED DATA")
    return target_path
