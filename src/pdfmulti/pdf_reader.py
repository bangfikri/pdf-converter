"""PDF reader and analyzer supporting PyMuPDF (primary) and pdfplumber/pypdfium2 (fallback)."""

from __future__ import annotations

import io
import logging
import uuid
from pathlib import Path
from typing import Callable, Optional

from PIL import Image

from .config import ConfigManager
from .footnotes import FootnoteProcessor
from .images import ImageOptimizer
from .logger import ConversionCancelledError, PDFReadError
from .models import BBox, DocumentData, DocumentMetadata, Footnote, HeadingEntry, ImageAsset, PageData, TextLine, TextSpan
from .ocr import OCREngine
from .page_layout import bounded_render_scale, expand_crop_box_to_ink, group_lines_for_image_crop, is_blank_page, parse_page_selection, should_preserve_page_as_image
from .page_number import PageNumberRemover
from .text_extractor import ContinuousFlowBuilder, estimate_body_font_size

try:
    import pymupdf
except ImportError:  # pragma: no cover
    pymupdf = None

try:
    import pdfplumber
except ImportError:  # pragma: no cover
    pdfplumber = None

try:
    import pypdfium2 as pdfium
except ImportError:  # pragma: no cover
    pdfium = None

try:
    from pypdf import PdfReader as PyPdfReader
except ImportError:  # pragma: no cover
    PyPdfReader = None


ProgressCallback = Callable[[str, int, int], None]


class PDFAnalyzer:
    """Reads, analyzes, OCRs, cleans, and structures a PDF into DocumentData."""

    def __init__(self, config: ConfigManager, logger: Optional[logging.Logger] = None):
        self.config = config
        self.logger = logger or logging.getLogger("pdfmulti.pdf_reader")
        self._last_excluded_pages_count = 0
        self._last_blank_pages_count = 0

        self.ocr = OCREngine(
            languages=str(config.get("ocr", "languages", "eng+ind")),
            min_confidence=float(config.get("ocr", "min_ocr_confidence", 40.0)),
            psm=int(config.get("ocr", "tesseract_psm", 3)),
            oem=int(config.get("ocr", "tesseract_oem", 3)),
            mask_embedded_images=bool(config.get("ocr", "mask_embedded_images", True)),
            filter_diagram_noise=bool(config.get("ocr", "filter_diagram_noise", True)),
            logger=self.logger,
        )
        self.image_optimizer = ImageOptimizer(
            optimize=bool(config.get("epub", "optimize_images", True)),
            max_width=int(config.get("epub", "image_max_width", 1200)),
            max_height=int(config.get("epub", "image_max_height", 1600)),
            quality=int(config.get("epub", "image_quality", 82)),
            output_format=str(config.get("epub", "image_format", "JPEG")),
            cover_max_width=int(config.get("epub", "cover_max_width", 1200)),
            cover_quality=int(config.get("epub", "cover_quality", 88)),
        )
        self.page_number_remover = PageNumberRemover(
            margin_top_ratio=float(config.get("page_numbers", "margin_top_ratio", 0.11)),
            margin_bottom_ratio=float(config.get("page_numbers", "margin_bottom_ratio", 0.11)),
            margin_left_ratio=float(config.get("page_numbers", "margin_left_ratio", 0.12)),
            margin_right_ratio=float(config.get("page_numbers", "margin_right_ratio", 0.12)),
            remove_roman=bool(config.get("page_numbers", "remove_roman_numerals", True)),
            remove_arabic=bool(config.get("page_numbers", "remove_arabic_numerals", True)),
            remove_labeled=bool(config.get("page_numbers", "remove_labeled_page_markers", True)),
        )
        self.footnote_processor = FootnoteProcessor(
            bottom_zone_ratio=float(config.get("footnotes", "bottom_zone_ratio", 0.72)),
            max_font_ratio_to_body=float(config.get("footnotes", "max_font_ratio_to_body", 0.92)),
            link_in_text_markers=bool(config.get("footnotes", "link_in_text_markers", True)),
        )
        self.flow_builder = ContinuousFlowBuilder(
            use_headings=bool(config.get("epub", "use_headings", False)),
            continuous_flow=bool(config.get("epub", "continuous_flow", True)),
            toc_from_metadata_only=bool(config.get("epub", "toc_from_metadata_only", True)),
            format_dialogue=bool(config.get("epub", "format_dialogue", True)),
        )

    @staticmethod
    def available_backend() -> str:
        if pymupdf is not None:
            return "pymupdf"
        if pdfplumber is not None and pdfium is not None:
            return "pdfplumber+pypdfium2"
        if pdfium is not None:
            return "pypdfium2"
        return "none"

    def analyze(
        self,
        pdf_path: Path | str,
        progress_cb: Optional[ProgressCallback] = None,
        is_cancelled: Optional[Callable[[], bool]] = None,
    ) -> DocumentData:
        path = Path(pdf_path)
        if not path.exists() or not path.is_file():
            raise PDFReadError(f"File PDF tidak ditemukan: {path}")
        if path.stat().st_size == 0:
            raise PDFReadError(f"File PDF kosong atau rusak: {path}")

        self.image_optimizer.reset_deduplication()
        self._last_excluded_pages_count = 0
        self._last_blank_pages_count = 0
        backend = self.available_backend()
        if backend == "none":
            raise PDFReadError(
                "Tidak ada backend pembaca PDF yang tersedia. Pasang PyMuPDF (pip install PyMuPDF) "
                "atau pdfplumber + pypdfium2."
            )

        self.logger.info("Membaca PDF '%s' menggunakan backend: %s", path.name, backend)
        if is_cancelled and is_cancelled():
            raise ConversionCancelledError("Konversi dibatalkan oleh pengguna.")
        if backend == "pymupdf":
            metadata, pages, cover_image, metadata_toc = self._extract_with_pymupdf(
                path, progress_cb, is_cancelled=is_cancelled
            )
        else:
            metadata, pages, cover_image, metadata_toc = self._extract_with_fallback(
                path, progress_cb, is_cancelled=is_cancelled
            )

        if not pages and cover_image is None:
            raise PDFReadError(f"PDF tidak memiliki halaman yang dapat dibaca: {path}")

        # Estimate dominant body font size for smarter page-number, footnote & heading analysis.
        body_font_size = estimate_body_font_size(pages)
        remove_pn = bool(self.config.get("epub", "remove_page_numbers", True))
        separate_fn = bool(self.config.get("epub", "separate_footnotes", True))
        preserve_display = bool(self.config.get("epub", "preserve_display_pages_as_image", True))
        non_latin_as_image = bool(self.config.get("epub", "non_latin_as_image", False))
        center_align_as_image = bool(self.config.get("epub", "center_align_as_image", False))
        display_font_ratio = float(self.config.get("epub", "display_page_font_ratio", 1.65))
        display_dpi = int(self.config.get("epub", "display_page_dpi", 180))
        forced_image_pages = parse_page_selection(self.config.get("epub", "image_only_pages", []))

        page_body_lines: list[list[TextLine]] = []
        all_footnotes: list[Footnote] = []
        removed_pn_count = 0
        display_pages_count = 0
        non_latin_blocks_count = 0
        center_blocks_count = 0
        fn_counter = 1

        for page in pages:
            if is_cancelled and is_cancelled():
                raise ConversionCancelledError("Konversi dibatalkan oleh pengguna.")
            if (page.page_index + 1) in forced_image_pages and not page.lines and page.images:
                display_pages_count += 1
                page_body_lines.append([])
                continue

            if preserve_display and page.page_index > 0 and not page.ocr_failed:
                try:
                    preview_img = self.render_page_image(path, page.page_index, dpi=72)
                except Exception:
                    preview_img = None
                keep_as_img, reason = should_preserve_page_as_image(
                    pil_img=preview_img,
                    lines=page.lines,
                    page_width=page.width,
                    page_height=page.height,
                    body_font_size=body_font_size,
                    page_index=page.page_index,
                    font_ratio_threshold=display_font_ratio,
                )
                if keep_as_img:
                    try:
                        full_img = self.render_page_image(path, page.page_index, dpi=display_dpi)
                        buf = io.BytesIO()
                        full_img.save(buf, format="PNG")
                        display_asset = self.image_optimizer.process_bytes(
                            raw_bytes=buf.getvalue(),
                            asset_id=f"display_page_{page.page_index + 1}",
                            page_index=page.page_index,
                            bbox=BBox(0, 0, page.width, page.height),
                            is_page_fallback=True,
                            deduplicate=False,
                        )
                        if display_asset is not None:
                            page.lines = []
                            page.images = [display_asset]
                            page.fallback_image = None
                            page.ocr_failed = False
                            display_pages_count += 1
                            self.logger.info(
                                "Halaman %d disimpan sebagai gambar (%s).",
                                page.page_index + 1,
                                reason,
                            )
                            page_body_lines.append([])
                            continue
                    except Exception as exc:
                        self.logger.warning(
                            "Gagal merender halaman display %d sebagai gambar: %s",
                            page.page_index + 1,
                            exc,
                        )

            lines = page.lines
            if remove_pn:
                lines = self.page_number_remover.filter_page(page, body_font_size=body_font_size)
                removed_pn_count += len(page.removed_page_numbers)

            if separate_fn and lines:
                body_lines, page_fns = self.footnote_processor.separate_page_footnotes(
                    lines=lines,
                    page_height=page.height,
                    body_font_size=body_font_size,
                    page_index=page.page_index,
                    start_counter=fn_counter,
                )
                fn_counter += len(page_fns)
                all_footnotes.extend(page_fns)
            else:
                body_lines = lines

            if (non_latin_as_image or center_align_as_image) and body_lines and not page.ocr_failed:
                kept_lines, crop_blocks = group_lines_for_image_crop(
                    lines=body_lines,
                    page_width=page.width,
                    page_height=page.height,
                    non_latin_as_image=non_latin_as_image,
                    center_align_as_image=center_align_as_image,
                    body_font_size=body_font_size,
                )
                if crop_blocks:
                    try:
                        rendered_page = self.render_page_image(path, page.page_index, dpi=display_dpi)
                    except Exception as exc:
                        self.logger.warning(
                            "Gagal merender halaman %d untuk crop gambar inline: %s",
                            page.page_index + 1,
                            exc,
                        )
                        rendered_page = None
                    if rendered_page is not None:
                        rendered_gray = rendered_page.convert("L")
                        sx = rendered_page.width / max(1.0, page.width)
                        sy = rendered_page.height / max(1.0, page.height)
                        scale_avg = (sx + sy) / 2.0
                        max_exp_y = max(40, int(38.0 * scale_avg))
                        max_exp_x = max(40, int(38.0 * scale_avg))
                        gap_y_px = max(4, int(3.0 * sy))
                        gap_x_px = max(6, int(4.0 * sx))
                        margin_px = max(5, int(2.5 * scale_avg))
                        new_assets: list[ImageAsset] = []
                        for blk_idx, (kind, (x0, y0, x1, y1), _grp) in enumerate(crop_blocks, start=1):
                            # Bound vertical auto-expansion so it never absorbs adjacent kept Latin lines.
                            above_bottoms = [kl.bbox.y1 for kl in kept_lines if kl.bbox.y1 <= y0 + 2.0]
                            below_tops = [kl.bbox.y0 for kl in kept_lines if kl.bbox.y0 >= y1 - 2.0]
                            min_y_lim = int((max(above_bottoms) + 1.5) * sy) if above_bottoms else 0
                            max_y_lim = int((min(below_tops) - 1.5) * sy) if below_tops else rendered_page.height
                            raw_box = (
                                max(0, int(x0 * sx)),
                                max(0, int(y0 * sy)),
                                min(rendered_page.width, int(x1 * sx)),
                                min(rendered_page.height, int(y1 * sy)),
                            )
                            crop_box = expand_crop_box_to_ink(
                                gray_img=rendered_gray,
                                crop_box=raw_box,
                                min_y_limit=min_y_lim,
                                max_y_limit=max_y_lim,
                                max_expand_y=max_exp_y,
                                max_expand_x=max_exp_x,
                                gap_y=gap_y_px,
                                gap_x=gap_x_px,
                                margin_px=margin_px,
                            )
                            if crop_box[2] - crop_box[0] < 4 or crop_box[3] - crop_box[1] < 4:
                                continue
                            # Update bbox back to PDF points for accurate reading-order sorting.
                            x0 = crop_box[0] / max(0.01, sx)
                            y0 = crop_box[1] / max(0.01, sy)
                            x1 = crop_box[2] / max(0.01, sx)
                            y1 = crop_box[3] / max(0.01, sy)
                            cropped_img = rendered_page.crop(crop_box)
                            buf = io.BytesIO()
                            cropped_img.save(buf, format="PNG")
                            asset = self.image_optimizer.process_bytes(
                                raw_bytes=buf.getvalue(),
                                asset_id=f"{kind}_p{page.page_index + 1}_{blk_idx}",
                                page_index=page.page_index,
                                bbox=BBox(x0, y0, x1, y1),
                                deduplicate=False,
                            )
                            if asset is not None:
                                new_assets.append(asset)
                                if kind == "non_latin":
                                    non_latin_blocks_count += 1
                                else:
                                    center_blocks_count += 1
                        if new_assets:
                            page.images.extend(new_assets)
                            body_lines = kept_lines

            page_body_lines.append(body_lines)

        elements, headings, used_images = self.flow_builder.build(
            pages=pages,
            page_body_lines=page_body_lines,
            body_font_size=body_font_size,
            metadata_toc=metadata_toc,
        )

        # Ensure metadata defaults are sensible
        if not metadata.title or metadata.title.strip().lower() in ("untitled", "untitled document"):
            metadata.title = path.stem.replace("_", " ").replace("-", " ").strip() or "Untitled Document"
        if not metadata.language:
            metadata.language = str(self.config.get("epub", "default_language", "id"))
        if not metadata.publisher:
            metadata.publisher = str(
                self.config.get("epub", "default_publisher", "Universal PDF Multi-Format Ebook Converter")
            )
        if not metadata.identifier:
            metadata.identifier = f"urn:uuid:{uuid.uuid4()}"

        stats = {
            "page_count": len(pages),
            "ocr_pages": sum(1 for p in pages if p.used_ocr),
            "ocr_failed_pages": sum(1 for p in pages if p.ocr_failed),
            "removed_page_numbers": removed_pn_count,
            "footnotes_count": len(all_footnotes),
            "headings_count": len(headings),
            "content_images_count": len(used_images),
            "display_pages_count": display_pages_count,
            "non_latin_image_blocks": non_latin_blocks_count,
            "center_image_blocks": center_blocks_count,
            "excluded_pages_count": self._last_excluded_pages_count,
            "blank_pages_count": self._last_blank_pages_count,
            "body_font_size": round(body_font_size, 2),
        }
        self.logger.info("Analisis selesai: %s", stats)

        return DocumentData(
            source_path=path,
            metadata=metadata,
            pages=pages,
            cover_image=cover_image,
            elements=elements,
            headings=headings,
            footnotes=all_footnotes,
            images=used_images,
            stats=stats,
            backend_used=backend,
        )

    def _render_pymupdf(self, page, dpi: int) -> Image.Image:
        rect = page.rect
        scale = bounded_render_scale(rect.width, rect.height, dpi / 72.0,
                                     self.config.get("general", "max_render_pixels", 0))
        pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
        # Copy RGB directly while the pixmap owns the buffer. Avoid PNG encoding and decoding.
        try:
            return Image.frombytes("RGB", (pix.width, pix.height), pix.samples_mv)
        except TypeError:  # Older Pillow decoders require bytes instead of a memoryview.
            return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)

    def _render_pdfium(self, page, dpi: int) -> Image.Image:
        scale = bounded_render_scale(*page.get_size(), dpi / 72.0,
                                     self.config.get("general", "max_render_pixels", 0))
        return page.render(scale=scale).to_pil().convert("RGB")

    def render_page_image(self, pdf_path: Path | str, page_index: int, dpi: int = 150) -> Image.Image:
        """Render a single PDF page to a PIL Image (used for covers, OCR, and Xteink)."""
        path = Path(pdf_path)
        if pymupdf is not None:
            doc = pymupdf.open(path)
            try:
                page = doc[page_index]
                return self._render_pymupdf(page, dpi)
            finally:
                doc.close()
        if pdfium is not None:
            doc = pdfium.PdfDocument(str(path))
            try:
                page = doc[page_index]
                return self._render_pdfium(page, dpi)
            finally:
                doc.close()
        raise PDFReadError("Backend render halaman PDF tidak tersedia.")

    def _make_forced_image_page(
        self,
        page_index: int,
        width: float,
        height: float,
        rendered_pil_fn: Callable[[int], Image.Image],
    ) -> Optional[PageData]:
        """Render a user-selected page directly as an image without text extraction or OCR."""
        display_dpi = int(self.config.get("epub", "display_page_dpi", 180))
        page_num = page_index + 1
        try:
            full_img = rendered_pil_fn(display_dpi)
            buf = io.BytesIO()
            full_img.save(buf, format="PNG")
            display_asset = self.image_optimizer.process_bytes(
                raw_bytes=buf.getvalue(),
                asset_id=f"image_page_{page_num}",
                page_index=page_index,
                bbox=BBox(0, 0, width, height),
                is_page_fallback=True,
                deduplicate=False,
            )
            if display_asset is None:
                return None
            self.logger.info(
                "Halaman %d disimpan sebagai gambar sesuai pilihan pengguna (tanpa konversi teks/OCR).",
                page_num,
            )
            return PageData(
                page_index=page_index,
                width=width,
                height=height,
                lines=[],
                images=[display_asset],
                used_ocr=False,
                ocr_failed=False,
                ocr_confidence=0.0,
                has_text_layer=False,
            )
        except Exception as exc:
            self.logger.warning("Gagal merender halaman pilihan gambar %d: %s", page_num, exc)
            return None

    def _load_external_cover(self) -> Optional[ImageAsset]:
        """Load an external cover image if configured in ``epub.cover_image_path``."""
        raw_path = str(self.config.get("epub", "cover_image_path", "") or "").strip()
        if not raw_path:
            return None
        cover_path = Path(raw_path).expanduser()
        if not cover_path.exists() or not cover_path.is_file():
            self.logger.warning(
                "File cover eksternal tidak ditemukan: %s (fallback ke halaman pertama PDF).",
                cover_path,
            )
            return None
        try:
            with Image.open(cover_path) as img:
                pil_cover = img.convert("RGB")
            asset = self._make_cover_from_pil(pil_cover)
            if asset is not None:
                self.logger.info("Cover eksternal dimuat dari: %s", cover_path)
            return asset
        except Exception as exc:
            self.logger.warning(
                "Gagal memuat cover eksternal '%s': %s (fallback ke halaman pertama PDF).",
                cover_path,
                exc,
            )
            return None

    def _make_cover_from_pil(self, pil_img: Image.Image) -> Optional[ImageAsset]:
        buf = io.BytesIO()
        pil_img.save(buf, format="PNG")
        return self.image_optimizer.process_bytes(
            raw_bytes=buf.getvalue(),
            asset_id="cover",
            page_index=0,
            is_cover=True,
            deduplicate=False,
        )

    def _maybe_run_ocr(
        self,
        page_index: int,
        width: float,
        height: float,
        rendered_pil_fn: Callable[[int], Image.Image],
        existing_lines: list[TextLine],
        exclude_bboxes: Optional[list[BBox]] = None,
    ) -> tuple[list[TextLine], bool, bool, float, Optional[ImageAsset]]:
        min_chars = int(self.config.get("ocr", "min_text_chars_per_page", 35))
        existing_chars = sum(len(ln.text.strip()) for ln in existing_lines)
        has_text = existing_chars >= min_chars
        if has_text:
            return existing_lines, False, False, 100.0, None

        ocr_enabled = bool(self.config.get("ocr", "enabled", True))
        if not ocr_enabled:
            return existing_lines, False, False, 0.0, None

        ocr_dpi = int(self.config.get("ocr", "dpi", 300))
        try:
            pil_img = rendered_pil_fn(ocr_dpi)
        except Exception as exc:
            self.logger.error("Gagal merender halaman %d untuk OCR: %s", page_index + 1, exc)
            return existing_lines, True, True, 0.0, None

        ocr_lines, avg_conf, succeeded = self.ocr.run_on_image(
            image=pil_img,
            page_width_pts=width,
            page_height_pts=height,
            page_index=page_index,
            exclude_bboxes=exclude_bboxes,
        )
        if succeeded:
            return ocr_lines, True, False, avg_conf, None

        fallback_asset: Optional[ImageAsset] = None
        if bool(self.config.get("ocr", "fallback_render_page_on_failure", True)):
            buf = io.BytesIO()
            pil_img.save(buf, format="PNG")
            fallback_asset = self.image_optimizer.process_bytes(
                raw_bytes=buf.getvalue(),
                asset_id=f"page_fallback_{page_index + 1}",
                page_index=page_index,
                bbox=BBox(0, 0, width, height),
                is_page_fallback=True,
                deduplicate=False,
            )
        return existing_lines, True, True, avg_conf, fallback_asset

    def _extract_with_pymupdf(
        self,
        path: Path,
        progress_cb: Optional[ProgressCallback],
        is_cancelled: Optional[Callable[[], bool]] = None,
    ) -> tuple[DocumentMetadata, list[PageData], Optional[ImageAsset], list[HeadingEntry]]:
        try:
            doc = pymupdf.open(path)
        except Exception as exc:
            raise PDFReadError(f"Tidak dapat membuka PDF (mungkin rusak): {exc}") from exc

        try:
            if doc.is_encrypted and not doc.authenticate(""):
                raise PDFReadError("PDF terenkripsi dan membutuhkan kata sandi.")

            raw_meta = doc.metadata or {}
            metadata = DocumentMetadata(
                title=(raw_meta.get("title") or "").strip(),
                author=(raw_meta.get("author") or "").strip(),
                subject=(raw_meta.get("subject") or "").strip(),
            )
            metadata_toc = self._extract_pymupdf_toc(doc)

            total = len(doc)
            if total == 0:
                raise PDFReadError("PDF tidak memiliki halaman.")

            cover_image: Optional[ImageAsset] = self._load_external_cover()
            used_first_page_cover = False
            if cover_image is None and bool(self.config.get("epub", "cover_from_first_page", True)):
                cover_dpi = int(self.config.get("epub", "cover_dpi", 150))
                pil_cover = self._render_pymupdf(doc[0], cover_dpi)
                cover_image = self._make_cover_from_pil(pil_cover)
                pil_cover.close()
                used_first_page_cover = cover_image is not None

            extract_images = bool(self.config.get("epub", "extract_images", True))
            cover_from_first = bool(self.config.get("epub", "cover_from_first_page", True))
            forced_image_pages = parse_page_selection(self.config.get("epub", "image_only_pages", []))
            excluded_pages = parse_page_selection(self.config.get("epub", "exclude_pages", []))
            pages: list[PageData] = []
            img_counter = 1

            for page_index in range(total):
                if is_cancelled and is_cancelled():
                    raise ConversionCancelledError("Konversi dibatalkan oleh pengguna.")
                if progress_cb:
                    progress_cb("Analisis halaman PDF", page_index + 1, total)

                if (page_index + 1) in excluded_pages:
                    self._last_excluded_pages_count += 1
                    self.logger.info("Halaman %d dihapus/dilewati sesuai pilihan pengguna.", page_index + 1)
                    continue

                page = doc[page_index]
                rect = page.rect
                width, height = float(rect.width), float(rect.height)

                def _render_fast(dpi: int, p=page) -> Image.Image:
                    return self._render_pymupdf(p, dpi)

                if (page_index + 1) in forced_image_pages:
                    if page_index == 0 and used_first_page_cover:
                        self.logger.info("Halaman 1 sudah digunakan sebagai cover gambar; dilewati dari OCR/teks isi.")
                        continue
                    forced_page = self._make_forced_image_page(page_index, width, height, _render_fast)
                    if forced_page is not None:
                        pages.append(forced_page)
                        continue

                # Extract structured text lines with font info
                lines: list[TextLine] = []
                # Embedded images are extracted separately. Avoid duplicating scans in RAM.
                text_dict = page.get_text("dict", flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)
                for block in text_dict.get("blocks", []):
                    if block.get("type") != 0:
                        continue
                    for line_dict in block.get("lines", []):
                        spans = line_dict.get("spans", [])
                        if not spans:
                            continue
                        text = "".join(sp.get("text", "") for sp in spans).strip()
                        if not text:
                            continue
                        bbox_raw = line_dict.get("bbox", (0, 0, 0, 0))
                        font_sizes = [float(sp.get("size", 11.0)) for sp in spans if sp.get("text", "").strip()]
                        max_size = max(font_sizes) if font_sizes else 11.0
                        flags = sum(int(sp.get("flags", 0)) for sp in spans)
                        line_spans: list[TextSpan] = []
                        for sp in spans:
                            sp_text = sp.get("text", "")
                            if not sp_text:
                                continue
                            sp_flags = int(sp.get("flags", 0))
                            sp_font = (sp.get("font") or "").lower()
                            sp_size = round(float(sp.get("size", max_size)), 2)
                            sp_bold = bool(sp_flags & 16) or any(k in sp_font for k in ("bold", "black", "heavy", "semibold", "demibold"))
                            sp_italic = bool(sp_flags & 2) or any(k in sp_font for k in ("italic", "oblique"))
                            sp_mono = bool(sp_flags & 8) or any(k in sp_font for k in ("mono", "courier", "consolas", "menlo"))
                            sp_sup = bool(sp_flags & 1)
                            line_spans.append(
                                TextSpan(
                                    text=sp_text,
                                    font_size=sp_size,
                                    is_bold=sp_bold,
                                    is_italic=sp_italic,
                                    is_monospace=sp_mono,
                                    is_superscript=sp_sup,
                                )
                            )
                        is_bold = any(s.is_bold for s in line_spans if s.text.strip())
                        is_italic = any(s.is_italic for s in line_spans if s.text.strip())
                        line_fonts = sorted({str(sp.get("font") or "").strip() for sp in spans if sp.get("font")})
                        lines.append(
                            TextLine(
                                text=text,
                                bbox=BBox(*map(float, bbox_raw)),
                                font_size=round(max_size, 2),
                                is_bold=is_bold,
                                is_italic=is_italic,
                                source="text_layer",
                                page_index=page_index,
                                spans=line_spans,
                                font_names=line_fonts,
                            )
                        )

                lines.sort(key=lambda ln: (ln.bbox.y0, ln.bbox.x0))
                existing_chars = sum(len(ln.text.strip()) for ln in lines)
                has_text_layer = existing_chars >= int(
                    self.config.get("ocr", "min_text_chars_per_page", 35)
                )

                if (
                    bool(self.config.get("epub", "remove_blank_pages", True))
                    and existing_chars < 5
                    and not (page_index == 0 and used_first_page_cover)
                ):
                    try:
                        blank_preview = _render_fast(72)
                        blank_flag, blank_reason = is_blank_page(blank_preview)
                        if blank_flag:
                            self._last_blank_pages_count += 1
                            self.logger.info("Halaman %d dilewati karena kosong (%s).", page_index + 1, blank_reason)
                            continue
                    except Exception:
                        pass

                def _render(dpi: int, p=page) -> Image.Image:
                    return self._render_pymupdf(p, dpi)

                exclude_bboxes: list[BBox] = []
                for info in page.get_images(full=True):
                    xref = info[0]
                    try:
                        for r in page.get_image_rects(xref):
                            bb = BBox(*map(float, r))
                            if bb.width >= 4 and bb.height >= 4 and not self.image_optimizer.is_full_page_image(bb, width, height):
                                exclude_bboxes.append(bb)
                    except Exception:
                        continue

                if page_index == 0 and total >= 2 and used_first_page_cover and not has_text_layer:
                    self.logger.info("Halaman 1 adalah cover gambar (tanpa text layer); OCR dilewati.")
                    final_lines, used_ocr, ocr_failed, avg_conf, fallback_img = [], False, False, 0.0, None
                else:
                    final_lines, used_ocr, ocr_failed, avg_conf, fallback_img = self._maybe_run_ocr(
                        page_index=page_index,
                        width=width,
                        height=height,
                        rendered_pil_fn=_render,
                        existing_lines=lines,
                        exclude_bboxes=exclude_bboxes,
                    )

                page_images: list[ImageAsset] = []
                # Skip page 0 embedded full-page cover duplicates if page 0 is used as cover
                if extract_images and not ocr_failed:
                    for info in page.get_images(full=True):
                        xref = info[0]
                        try:
                            rects = page.get_image_rects(xref)
                            bbox = BBox(*map(float, rects[0])) if rects else None
                            # Avoid keeping full-page scan images when OCR/text succeeded
                            if self.image_optimizer.is_full_page_image(bbox, width, height):
                                if page_index == 0 and used_first_page_cover:
                                    continue
                                if final_lines:
                                    continue
                            base = doc.extract_image(xref)
                            raw_bytes = base.get("image", b"")
                            asset = self.image_optimizer.process_bytes(
                                raw_bytes=raw_bytes,
                                asset_id=f"img_{img_counter:04d}",
                                page_index=page_index,
                                bbox=bbox,
                                deduplicate=True,
                            )
                            if asset is not None:
                                img_counter += 1
                                page_images.append(asset)
                        except Exception:
                            continue

                pages.append(
                    PageData(
                        page_index=page_index,
                        width=width,
                        height=height,
                        lines=final_lines,
                        images=page_images,
                        used_ocr=used_ocr,
                        ocr_failed=ocr_failed,
                        ocr_confidence=avg_conf,
                        has_text_layer=has_text_layer,
                        fallback_image=fallback_img,
                    )
                )

            return metadata, pages, cover_image, metadata_toc
        finally:
            doc.close()

    def _extract_with_fallback(
        self,
        path: Path,
        progress_cb: Optional[ProgressCallback],
        is_cancelled: Optional[Callable[[], bool]] = None,
    ) -> tuple[DocumentMetadata, list[PageData], Optional[ImageAsset], list[HeadingEntry]]:
        metadata = DocumentMetadata()
        metadata_toc: list[HeadingEntry] = []
        if PyPdfReader is not None:
            try:
                reader = PyPdfReader(str(path))
                if reader.is_encrypted:
                    try:
                        reader.decrypt("")
                    except Exception as exc:
                        raise PDFReadError("PDF terenkripsi dan membutuhkan kata sandi.") from exc
                meta = reader.metadata
                if meta:
                    metadata.title = (meta.get("/Title") or "").strip()
                    metadata.author = (meta.get("/Author") or "").strip()
                    metadata.subject = (meta.get("/Subject") or "").strip()
                metadata_toc = self._extract_pypdf_outline(reader)
            except PDFReadError:
                raise
            except Exception as exc:
                raise PDFReadError(f"Tidak dapat membuka PDF (mungkin rusak): {exc}") from exc

        pdfium_doc = None
        if pdfium is not None:
            try:
                pdfium_doc = pdfium.PdfDocument(str(path))
            except Exception as exc:
                raise PDFReadError(f"Tidak dapat membuka PDF dengan pypdfium2: {exc}") from exc

        plumber_doc = None
        if pdfplumber is not None:
            try:
                plumber_doc = pdfplumber.open(str(path))
            except Exception as exc:
                if pdfium_doc is not None:
                    pdfium_doc.close()
                raise PDFReadError(f"Tidak dapat membuka PDF dengan pdfplumber: {exc}") from exc

        try:
            total = len(plumber_doc.pages) if plumber_doc is not None else len(pdfium_doc)
            if total == 0:
                raise PDFReadError("PDF tidak memiliki halaman.")

            cover_image: Optional[ImageAsset] = self._load_external_cover()
            used_first_page_cover = False
            if cover_image is None and bool(self.config.get("epub", "cover_from_first_page", True)) and pdfium_doc is not None:
                cover_dpi = int(self.config.get("epub", "cover_dpi", 150))
                pil_cover = self._render_pdfium(pdfium_doc[0], cover_dpi)
                cover_image = self._make_cover_from_pil(pil_cover)
                pil_cover.close()
                used_first_page_cover = cover_image is not None

            extract_images = bool(self.config.get("epub", "extract_images", True))
            cover_from_first = bool(self.config.get("epub", "cover_from_first_page", True))
            forced_image_pages = parse_page_selection(self.config.get("epub", "image_only_pages", []))
            excluded_pages = parse_page_selection(self.config.get("epub", "exclude_pages", []))
            pages: list[PageData] = []
            img_counter = 1

            for page_index in range(total):
                if is_cancelled and is_cancelled():
                    raise ConversionCancelledError("Konversi dibatalkan oleh pengguna.")
                if progress_cb:
                    progress_cb("Analisis halaman PDF", page_index + 1, total)

                if (page_index + 1) in excluded_pages:
                    self._last_excluded_pages_count += 1
                    self.logger.info("Halaman %d dihapus/dilewati sesuai pilihan pengguna.", page_index + 1)
                    continue

                def _render_fast(dpi: int, idx: int = page_index) -> Image.Image:
                    if pdfium_doc is None:
                        raise RuntimeError("pypdfium2 tidak tersedia untuk rendering.")
                    return self._render_pdfium(pdfium_doc[idx], dpi)

                if (page_index + 1) in forced_image_pages:
                    if page_index == 0 and used_first_page_cover:
                        self.logger.info("Halaman 1 sudah digunakan sebagai cover gambar; dilewati dari OCR/teks isi.")
                        continue
                    if plumber_doc is not None:
                        pl_page_f = plumber_doc.pages[page_index]
                        wf, hf = float(pl_page_f.width), float(pl_page_f.height)
                    else:
                        wf, hf = map(float, pdfium_doc[page_index].get_size())
                    forced_page = self._make_forced_image_page(page_index, wf, hf, _render_fast)
                    if forced_page is not None:
                        pages.append(forced_page)
                        continue

                lines: list[TextLine] = []
                raw_img_entries: list[dict] = []
                if plumber_doc is not None:
                    pl_page = plumber_doc.pages[page_index]
                    width, height = float(pl_page.width), float(pl_page.height)
                    raw_img_entries = list(pl_page.images or [])
                    lines = self._group_plumber_words_to_lines(pl_page, page_index)
                else:
                    w_pt, h_pt = pdfium_doc[page_index].get_size()
                    width, height = float(w_pt), float(h_pt)

                existing_chars = sum(len(ln.text.strip()) for ln in lines)
                has_text_layer = existing_chars >= int(
                    self.config.get("ocr", "min_text_chars_per_page", 35)
                )

                if (
                    bool(self.config.get("epub", "remove_blank_pages", True))
                    and existing_chars < 5
                    and pdfium_doc is not None
                    and not (page_index == 0 and used_first_page_cover)
                ):
                    try:
                        blank_preview = _render_fast(72)
                        blank_flag, blank_reason = is_blank_page(blank_preview)
                        if blank_flag:
                            self._last_blank_pages_count += 1
                            self.logger.info("Halaman %d dilewati karena kosong (%s).", page_index + 1, blank_reason)
                            continue
                    except Exception:
                        pass

                def _render(dpi: int, idx: int = page_index) -> Image.Image:
                    if pdfium_doc is None:
                        raise RuntimeError("pypdfium2 tidak tersedia untuk rendering.")
                    return self._render_pdfium(pdfium_doc[idx], dpi)

                exclude_bboxes: list[BBox] = []
                for entry in raw_img_entries:
                    bb = BBox(
                        x0=float(entry.get("x0", 0.0)),
                        y0=float(entry.get("top", 0.0)),
                        x1=float(entry.get("x1", 0.0)),
                        y1=float(entry.get("bottom", 0.0)),
                    )
                    if bb.width >= 4 and bb.height >= 4 and not self.image_optimizer.is_full_page_image(bb, width, height):
                        exclude_bboxes.append(bb)

                if page_index == 0 and total >= 2 and used_first_page_cover and not has_text_layer:
                    self.logger.info("Halaman 1 adalah cover gambar (tanpa text layer); OCR dilewati.")
                    final_lines, used_ocr, ocr_failed, avg_conf, fallback_img = [], False, False, 0.0, None
                else:
                    final_lines, used_ocr, ocr_failed, avg_conf, fallback_img = self._maybe_run_ocr(
                        page_index=page_index,
                        width=width,
                        height=height,
                        rendered_pil_fn=_render,
                        existing_lines=lines,
                        exclude_bboxes=exclude_bboxes,
                    )

                page_images: list[ImageAsset] = []
                # Extract cropped inline illustrations safely (skip full-page scans when text exists)
                if extract_images and not ocr_failed and raw_img_entries and pdfium_doc is not None:
                    page_pil = None
                    for entry in raw_img_entries:
                        x0 = float(entry.get("x0", 0.0))
                        top = float(entry.get("top", 0.0))
                        x1 = float(entry.get("x1", 0.0))
                        bottom = float(entry.get("bottom", 0.0))
                        bbox = BBox(x0=x0, y0=top, x1=x1, y1=bottom)
                        if bbox.width < 4 or bbox.height < 4:
                            continue
                        if self.image_optimizer.is_full_page_image(bbox, width, height):
                            if page_index == 0 and used_first_page_cover:
                                continue
                            if final_lines:
                                continue
                        try:
                            if page_pil is None:
                                page_pil = _render(150)
                            sx = page_pil.width / width
                            sy = page_pil.height / height
                            crop_box = (
                                max(0, int(bbox.x0 * sx)),
                                max(0, int(bbox.y0 * sy)),
                                min(page_pil.width, int(bbox.x1 * sx)),
                                min(page_pil.height, int(bbox.y1 * sy)),
                            )
                            if crop_box[2] - crop_box[0] < 4 or crop_box[3] - crop_box[1] < 4:
                                continue
                            cropped = page_pil.crop(crop_box)
                            buf = io.BytesIO()
                            cropped.save(buf, format="PNG")
                            asset = self.image_optimizer.process_bytes(
                                raw_bytes=buf.getvalue(),
                                asset_id=f"img_{img_counter:04d}",
                                page_index=page_index,
                                bbox=bbox,
                                deduplicate=True,
                            )
                            if asset is not None:
                                img_counter += 1
                                page_images.append(asset)
                        except Exception:
                            continue

                pages.append(
                    PageData(
                        page_index=page_index,
                        width=width,
                        height=height,
                        lines=final_lines,
                        images=page_images,
                        used_ocr=used_ocr,
                        ocr_failed=ocr_failed,
                        ocr_confidence=avg_conf,
                        has_text_layer=has_text_layer,
                        fallback_image=fallback_img,
                    )
                )

            return metadata, pages, cover_image, metadata_toc
        finally:
            if plumber_doc is not None:
                plumber_doc.close()
            if pdfium_doc is not None:
                pdfium_doc.close()

    @staticmethod
    def _group_plumber_words_to_lines(pl_page, page_index: int) -> list[TextLine]:
        """Group pdfplumber characters/words into visual lines with font hints."""
        words = pl_page.extract_words(
            use_text_flow=False,
            keep_blank_chars=False,
            extra_attrs=["fontname", "size"],
        )
        if not words:
            return []

        words.sort(key=lambda w: (round(float(w["top"]), 1), float(w["x0"])))
        lines_raw: list[list[dict]] = []
        tolerance = 3.2

        for w in words:
            top = float(w["top"])
            if not lines_raw:
                lines_raw.append([w])
                continue
            prev_top = float(lines_raw[-1][0]["top"])
            if abs(top - prev_top) <= tolerance:
                lines_raw[-1].append(w)
            else:
                lines_raw.append([w])

        lines: list[TextLine] = []
        for group in lines_raw:
            group.sort(key=lambda w: float(w["x0"]))
            text = " ".join(w["text"] for w in group).strip()
            if not text:
                continue
            x0 = min(float(w["x0"]) for w in group)
            top = min(float(w["top"]) for w in group)
            x1 = max(float(w["x1"]) for w in group)
            bottom = max(float(w["bottom"]) for w in group)
            sizes = [float(w.get("size", 11.0)) for w in group if w.get("size")]
            font_size = max(sizes) if sizes else max(8.0, bottom - top)
            line_spans: list[TextSpan] = []
            for idx_w, w in enumerate(group):
                w_text = w["text"]
                w_font = str(w.get("fontname", "")).lower()
                w_size = round(float(w.get("size", font_size)) if w.get("size") else font_size, 2)
                w_bold = any(k in w_font for k in ("bold", "black", "heavy", "semibold", "demibold"))
                w_italic = any(k in w_font for k in ("italic", "oblique"))
                w_mono = any(k in w_font for k in ("mono", "courier", "consolas", "menlo"))
                w_bottom = float(w["bottom"])
                w_sup = bool(w_size < font_size * 0.80 and (bottom - w_bottom) >= font_size * 0.18)
                prefix = " " if idx_w > 0 else ""
                span = TextSpan(
                    text=f"{prefix}{w_text}",
                    font_size=w_size,
                    is_bold=w_bold,
                    is_italic=w_italic,
                    is_monospace=w_mono,
                    is_superscript=w_sup,
                )
                if line_spans and line_spans[-1].style_key() == span.style_key():
                    line_spans[-1].text += span.text
                    line_spans[-1].font_size = max(line_spans[-1].font_size, span.font_size)
                else:
                    line_spans.append(span)

            is_bold = any(s.is_bold for s in line_spans if s.text.strip())
            is_italic = any(s.is_italic for s in line_spans if s.text.strip())
            line_fonts = sorted({str(w.get("fontname") or "").strip() for w in group if w.get("fontname")})
            lines.append(
                TextLine(
                    text=text,
                    bbox=BBox(x0=x0, y0=top, x1=x1, y1=bottom),
                    font_size=round(font_size, 2),
                    is_bold=is_bold,
                    is_italic=is_italic,
                    source="text_layer",
                    page_index=page_index,
                    spans=line_spans,
                    font_names=line_fonts,
                )
            )
        return lines

    @staticmethod
    def _extract_pymupdf_toc(doc) -> list[HeadingEntry]:
        """Extract chapter/TOC entries strictly from PDF outline metadata."""
        entries: list[HeadingEntry] = []
        try:
            raw_toc = doc.get_toc(simple=True) or []
        except Exception:
            return entries
        for idx, item in enumerate(raw_toc, start=1):
            if len(item) < 3:
                continue
            level = max(1, min(6, int(item[0])))
            title = str(item[1]).strip()
            page_num = int(item[2])
            if not title or page_num <= 0:
                continue
            entries.append(
                HeadingEntry(
                    title=title,
                    level=level,
                    anchor_id=f"chapter-{idx}",
                    page_index=max(0, page_num - 1),
                )
            )
        return entries

    @staticmethod
    def _extract_pypdf_outline(reader) -> list[HeadingEntry]:
        """Extract chapter/TOC entries strictly from pypdf outline/bookmark metadata."""
        entries: list[HeadingEntry] = []
        try:
            outline = reader.outline
        except Exception:
            return entries
        if not outline:
            return entries

        def _walk(items, level: int) -> None:
            for item in items:
                if isinstance(item, list):
                    _walk(item, min(6, level + 1))
                    continue
                title = str(getattr(item, "title", "") or "").strip()
                if not title:
                    continue
                try:
                    page_idx = int(reader.get_destination_page_number(item))
                except Exception:
                    page_idx = 0
                if page_idx < 0:
                    page_idx = 0
                entries.append(
                    HeadingEntry(
                        title=title,
                        level=level,
                        anchor_id=f"chapter-{len(entries) + 1}",
                        page_index=page_idx,
                    )
                )

        _walk(outline, 1)
        return entries
