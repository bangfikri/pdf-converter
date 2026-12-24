"""Image extraction, deduplication, and EPUB-friendly optimization."""

from __future__ import annotations

import hashlib
import io
from typing import Optional

from PIL import Image

from .models import BBox, ImageAsset


class ImageOptimizer:
    """Optimizes and deduplicates extracted images without bloating EPUBs."""

    def __init__(
        self,
        optimize: bool = True,
        max_width: int = 1200,
        max_height: int = 1600,
        quality: int = 82,
        output_format: str = "JPEG",
        cover_max_width: int = 1200,
        cover_quality: int = 88,
    ):
        self.optimize = optimize
        self.max_width = max_width
        self.max_height = max_height
        self.quality = quality
        self.output_format = output_format.upper() if output_format.upper() in ("JPEG", "PNG", "WEBP") else "JPEG"
        self.cover_max_width = cover_max_width
        self.cover_quality = cover_quality
        self._seen_digests: set[str] = set()

    def reset_deduplication(self) -> None:
        self._seen_digests.clear()

    @staticmethod
    def is_full_page_image(bbox: Optional[BBox], page_width: float, page_height: float, threshold: float = 0.80) -> bool:
        """Return True if an image covers most of a PDF page."""
        if bbox is None or page_width <= 0 or page_height <= 0:
            return False
        area_ratio = (bbox.width * bbox.height) / (page_width * page_height)
        return area_ratio >= threshold

    @staticmethod
    def compute_digest(data: bytes) -> str:
        return hashlib.sha256(data).hexdigest()[:20]

    def process_bytes(
        self,
        raw_bytes: bytes,
        asset_id: str,
        page_index: int,
        bbox: Optional[BBox] = None,
        is_cover: bool = False,
        is_page_fallback: bool = False,
        deduplicate: bool = True,
    ) -> Optional[ImageAsset]:
        """Optimize image bytes and skip duplicates when requested."""
        if not raw_bytes:
            return None

        raw_digest = self.compute_digest(raw_bytes)
        if deduplicate and not is_cover and raw_digest in self._seen_digests:
            return None

        try:
            with Image.open(io.BytesIO(raw_bytes)) as img:
                img.load()
                asset = self.process_image(img, asset_id, page_index, bbox, is_cover, is_page_fallback, deduplicate)
                if asset and deduplicate and not is_cover:
                    self._seen_digests.add(raw_digest)
                return asset
        except Exception:
            return None

    def process_image(
        self,
        img: Image.Image,
        asset_id: str,
        page_index: int,
        bbox: Optional[BBox] = None,
        is_cover: bool = False,
        is_page_fallback: bool = False,
        deduplicate: bool = True,
    ) -> Optional[ImageAsset]:
        """Encode an owned raster directly. Optimization may resize it in place."""
        try:
            width, height = img.size
            # Ignore only 1-3px spacer/hairline artifacts; preserve small letter/icon-sized images
            if not is_cover and (width < 4 or height < 4):
                return None

            has_alpha = img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info)
            max_w = self.cover_max_width if is_cover else self.max_width
            max_h = max(self.max_height, int(max_w * 1.8)) if is_cover else self.max_height
            quality = self.cover_quality if is_cover else self.quality

            if self.optimize and (width > max_w or height > max_h):
                img.thumbnail((max_w, max_h), Image.Resampling.LANCZOS)
                width, height = img.size

            out_fmt = "PNG" if (has_alpha and not is_cover) else self.output_format
            if out_fmt == "JPEG" and img.mode not in ("RGB", "L"):
                bg = Image.new("RGB", img.size, (255, 255, 255))
                if has_alpha:
                    rgba = img.convert("RGBA")
                    bg.paste(rgba, mask=rgba.split()[-1])
                    img = bg
                else:
                    img = img.convert("RGB")

            buf = io.BytesIO()
            save_kwargs: dict = {}
            if out_fmt == "JPEG":
                ext, mime = "jpg", "image/jpeg"
                save_kwargs = {"quality": quality, "optimize": True, "progressive": True}
            elif out_fmt == "WEBP":
                ext, mime = "webp", "image/webp"
                save_kwargs = {"quality": quality, "method": 4}
            else:
                ext, mime = "png", "image/png"
                save_kwargs = {"optimize": True}

            img.save(buf, format=out_fmt, **save_kwargs)
            optimized_bytes = buf.getvalue()
        except Exception:
            return None

        final_digest = self.compute_digest(optimized_bytes)
        if deduplicate and not is_cover and final_digest in self._seen_digests:
            return None

        if deduplicate and not is_cover:
            self._seen_digests.add(final_digest)

        filename = f"images/{asset_id}.{ext}"
        return ImageAsset(
            asset_id=asset_id,
            data=optimized_bytes,
            mime_type=mime,
            extension=ext,
            width=width,
            height=height,
            page_index=page_index,
            bbox=bbox,
            digest=final_digest,
            is_cover=is_cover,
            is_page_fallback=is_page_fallback,
            filename=filename,
        )
