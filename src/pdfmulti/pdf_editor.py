"""Lightweight pre-conversion PDF inspector, page deleter, and cropper (pypdf)."""

import io
import math
import re
from typing import Any

from pypdf import PdfReader, PdfWriter
from pypdf.generic import RectangleObject

from .page_layout import bounded_render_scale

_PT_TO_MM = 25.4 / 72.0


def parse_page_spec(spec: str, total_pages: int) -> set[int]:
    """Parse 1-based page numbers/ranges like ``'1, 3-5, 10'`` into a set within ``1..total_pages``."""
    pages: set[int] = set()
    ranges: list[tuple[int, int]] = []
    if not spec or total_pages <= 0:
        return pages
    for raw_part in re.split(r"[,;\s]+", str(spec).strip()):
        part = raw_part.strip()
        if not part:
            continue
        if "-" in part:
            bounds = part.split("-", 1)
            try:
                start = int(bounds[0].strip())
                end = int(bounds[1].strip())
            except ValueError:
                continue
            if start > end:
                start, end = end, start
            ranges.append((max(1, start), min(total_pages, end)))
        else:
            try:
                p = int(part)
            except ValueError:
                continue
            if 1 <= p <= total_pages:
                pages.add(p)
    # Expand overlapping intervals once, even if the same range appears many times.
    through = 0
    for start, end in sorted(ranges):
        if end > through:
            pages.update(range(max(start, through + 1), end + 1))
            through = end
    return pages


def _clean_meta_value(val: Any) -> str:
    if val is None:
        return ""
    return str(val).strip()


def inspect_pdf_bytes(pdf_bytes: bytes, *, include_layout: bool = False) -> dict[str, Any]:
    """Read PDF metadata, page count, and first page dimensions without modifying the file."""
    reader = PdfReader(io.BytesIO(pdf_bytes))
    encrypted = bool(getattr(reader, "is_encrypted", False))
    if encrypted:
        try:
            reader.decrypt("")
        except Exception:
            pass

    page_count = len(reader.pages)
    meta = reader.metadata or {}

    first_size = None
    if page_count > 0:
        box = reader.pages[0].cropbox or reader.pages[0].mediabox
        w_pt = float(box.width)
        h_pt = float(box.height)
        first_size = {
            "width_pt": round(w_pt, 1),
            "height_pt": round(h_pt, 1),
            "width_mm": round(w_pt * _PT_TO_MM, 1),
            "height_mm": round(h_pt * _PT_TO_MM, 1),
        }

    info = {
        "page_count": page_count,
        "encrypted": encrypted,
        "size_bytes": len(pdf_bytes),
        "first_page_size": first_size,
        "metadata": {
            "title": _clean_meta_value(meta.get("/Title")),
            "author": _clean_meta_value(meta.get("/Author")),
            "subject": _clean_meta_value(meta.get("/Subject")),
            "creator": _clean_meta_value(meta.get("/Creator")),
            "producer": _clean_meta_value(meta.get("/Producer")),
            "creation_date": _clean_meta_value(meta.get("/CreationDate")),
            "mod_date": _clean_meta_value(meta.get("/ModDate")),
        },
    }

    if include_layout:
        sizes = []
        for page in reader.pages:
            box = page.cropbox or page.mediabox
            width, height = float(box.width), float(box.height)
            if not all(math.isfinite(v) and v > 0 for v in (width, height)):
                raise ValueError("Ukuran halaman PDF tidak valid.")
            if page.rotation % 180 == 90:
                width, height = height, width
            sizes.append((width, height))
        info["page_sizes"] = sizes
    return info


def _apply_crop_to_page(
    page: Any,
    crop_unit: str,
    crop_top: float,
    crop_right: float,
    crop_bottom: float,
    crop_left: float,
) -> bool:
    """Apply crop margins to a pypdf page's cropbox and mediabox. Returns True if modified."""
    top = max(0.0, float(crop_top or 0.0))
    right = max(0.0, float(crop_right or 0.0))
    bottom = max(0.0, float(crop_bottom or 0.0))
    left = max(0.0, float(crop_left or 0.0))
    if top == 0.0 and right == 0.0 and bottom == 0.0 and left == 0.0:
        return False

    base_box = page.cropbox or page.mediabox
    llx = float(base_box.left)
    lly = float(base_box.bottom)
    urx = float(base_box.right)
    ury = float(base_box.top)
    width = urx - llx
    height = ury - lly
    if width <= 0 or height <= 0:
        return False

    if str(crop_unit).lower() == "percent":
        dx_left = width * (min(45.0, left) / 100.0)
        dx_right = width * (min(45.0, right) / 100.0)
        dy_bottom = height * (min(45.0, bottom) / 100.0)
        dy_top = height * (min(45.0, top) / 100.0)
    else:
        dx_left = left
        dx_right = right
        dy_bottom = bottom
        dy_top = top

    new_llx = llx + dx_left
    new_lly = lly + dy_bottom
    new_urx = urx - dx_right
    new_ury = ury - dy_top

    # Keep at least 10pt in each dimension to avoid invalid/degenerate pages
    min_dim = min(10.0, width * 0.1, height * 0.1)
    if (new_urx - new_llx) < min_dim or (new_ury - new_lly) < min_dim:
        raise ValueError("Margin crop terlalu besar sehingga menyisakan area halaman kurang dari ukuran minimum.")

    new_box = RectangleObject((new_llx, new_lly, new_urx, new_ury))
    page.mediabox = new_box
    page.cropbox = new_box
    return True


def edit_pdf_bytes(
    pdf_bytes: bytes,
    delete_pages: str = "",
    crop_scope: str = "all",
    crop_pages: str = "",
    crop_unit: str = "percent",
    crop_top: float = 0.0,
    crop_right: float = 0.0,
    crop_bottom: float = 0.0,
    crop_left: float = 0.0,
    visual_margins: bool = False,
) -> tuple[bytes, dict[str, Any]]:
    """Delete pages and/or crop margins in memory, returning ``(edited_pdf_bytes, summary)``."""
    reader = PdfReader(io.BytesIO(pdf_bytes))
    if getattr(reader, "is_encrypted", False):
        try:
            reader.decrypt("")
        except Exception as exc:
            raise ValueError("PDF terenkripsi/berkata sandi dan tidak dapat diedit.") from exc

    total_pages = len(reader.pages)
    if total_pages == 0:
        raise ValueError("PDF tidak memiliki halaman.")

    del_set = parse_page_spec(delete_pages, total_pages)
    if len(del_set) >= total_pages:
        raise ValueError("Tidak dapat menghapus semua halaman PDF. Sisakan minimal 1 halaman.")

    scope = str(crop_scope or "all").strip().lower()
    crop_set = parse_page_spec(crop_pages, total_pages) if scope == "selected" else range(1, total_pages + 1)

    has_crop_margin = any(float(v or 0.0) > 0.0 for v in (crop_top, crop_right, crop_bottom, crop_left))

    writer = PdfWriter()
    if reader.metadata:
        clean_meta = {
            k: str(v)
            for k, v in reader.metadata.items()
            if isinstance(k, str) and k.startswith("/") and v is not None
        }
        if clean_meta:
            writer.add_metadata(clean_meta)

    cropped_count = 0
    for idx in range(total_pages):
        page_num = idx + 1
        if page_num in del_set:
            continue
        page = reader.pages[idx]
        if has_crop_margin and page_num in crop_set:
            # /Rotate turns the page clockwise. Map screen edges back to PDF coordinates.
            margins = (crop_top, crop_right, crop_bottom, crop_left)
            if visual_margins:
                shift = (page.rotation % 360) // 90
                margins = margins[shift:] + margins[:shift]
            if _apply_crop_to_page(page, crop_unit, *margins):
                cropped_count += 1
        writer.add_page(page)

    buf = io.BytesIO()
    writer.write(buf)
    out_bytes = buf.getvalue()
    summary = {
        "original_pages": total_pages,
        "output_pages": total_pages - len(del_set),
        "deleted_count": len(del_set),
        "cropped_count": cropped_count,
        "size_bytes": len(out_bytes),
    }
    return out_bytes, summary


def render_pdf_page_preview_bytes(
    pdf_bytes: bytes,
    page_number: int = 1,
    max_width: int = 900,
) -> tuple[bytes, str, int]:
    """Render a 1-based PDF page to JPEG bytes for visual drag-to-crop preview.

    Tries PyMuPDF first, then pypdfium2, then pdftoppm CLI.
    Returns ``(image_bytes, media_type, page_count)``.
    """
    import shutil
    import subprocess
    import tempfile
    from pathlib import Path

    # 1. PyMuPDF (fastest, crisp)
    try:
        import pymupdf

        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        try:
            page_count = len(doc)
            if page_count == 0:
                raise ValueError("PDF tidak memiliki halaman.")
            idx = max(0, min(page_count - 1, int(page_number) - 1))
            page = doc.load_page(idx)
            w = max(1.0, float(page.rect.width))
            scale = bounded_render_scale(w, page.rect.height, min(2.0, float(max_width) / w), 2_000_000)
            pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
            return pix.tobytes("jpeg", jpg_quality=85), "image/jpeg", page_count
        finally:
            doc.close()
    except ImportError:
        pass

    # 2. pypdfium2 (works when PyMuPDF is absent)
    try:
        import pypdfium2 as pdfium
        from PIL import Image

        pdf = pdfium.PdfDocument(pdf_bytes)
        try:
            page_count = len(pdf)
            if page_count == 0:
                raise ValueError("PDF tidak memiliki halaman.")
            idx = max(0, min(page_count - 1, int(page_number) - 1))
            page = pdf[idx]
            w_pt = max(1.0, float(page.get_width()))
            scale = bounded_render_scale(w_pt, page.get_height(), min(2.0, float(max_width) / w_pt), 2_000_000)
            bitmap = page.render(scale=scale)
            pil_img = bitmap.to_pil()
            if pil_img.mode != "RGB":
                pil_img = pil_img.convert("RGB")
            if pil_img.width > max_width:
                new_h = max(1, int(pil_img.height * (max_width / pil_img.width)))
                pil_img = pil_img.resize((max_width, new_h), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            pil_img.save(buf, format="JPEG", quality=85)
            return buf.getvalue(), "image/jpeg", page_count
        finally:
            pdf.close()
    except ImportError:
        pass

    # 3. pdftoppm CLI fallback
    if shutil.which("pdftoppm"):
        reader = PdfReader(io.BytesIO(pdf_bytes))
        page_count = len(reader.pages)
        if page_count == 0:
            raise ValueError("PDF tidak memiliki halaman.")
        pnum = max(1, min(page_count, int(page_number)))
        with tempfile.TemporaryDirectory() as tmp:
            in_pdf = Path(tmp) / "in.pdf"
            out_prefix = Path(tmp) / "page"
            in_pdf.write_bytes(pdf_bytes)
            subprocess.run(
                ["pdftoppm", "-jpeg", "-jpegopt", "quality=85", "-f", str(pnum), "-l", str(pnum), "-scale-to", str(max_width), str(in_pdf), str(out_prefix)],
                check=True,
                capture_output=True,
                timeout=30,
            )
            matches = sorted(Path(tmp).glob("page*.jpg"))
            if matches:
                return matches[0].read_bytes(), "image/jpeg", page_count

    raise RuntimeError("Backend preview PDF tidak tersedia (install pymupdf, pypdfium2, atau poppler/pdftoppm).")
