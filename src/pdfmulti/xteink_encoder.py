"""Experimental Xteink XTC, XTCH, and XTCZ binary encoders.

Implements the public community specification for Xteink X4 e-paper devices:
- XTG (1-bit per pixel monochrome bitmap, row-major MSB first)
- XTH (2-bit per pixel 4-level grayscale bitmap, vertical column-major R->L)
- XTC / XTCH container format (little-endian header, metadata, page index, payloads)
- XTCZ wrapper (12-byte XTZ4 header + chunk stream with LZ4 or raw bit-31 flag)

IMPORTANT: Marked experimental because compatibility has NOT been tested on a
physical Xteink e-reader device.
"""

from __future__ import annotations

import hashlib
import logging
import struct
import time
from pathlib import Path
from typing import Callable, Optional

from PIL import Image, ImageOps

from .config import ConfigManager
from .models import ConversionResult, DocumentData

try:
    import lz4.block as lz4_block
except ImportError:  # pragma: no cover
    lz4_block = None


# XTC container header (56 bytes, Little-Endian)
# magic(4s) version(HH=uint16) -> 0x0100, pageCount(uint16), readDir(uint8),
# hasMetadata(uint8), hasThumbnails(uint8), hasChapters(uint8), currentPage(uint32),
# metadataOffset(uint64), indexOffset(uint64), dataOffset(uint64),
# thumbOffset(uint64), chapterOffset(uint64)
_XTC_HEADER_FMT = "<4sHHBBBBIQQQQQ"
_XTC_HEADER_SIZE = struct.calcsize(_XTC_HEADER_FMT)  # 56 bytes
_XTC_METADATA_SIZE = 256
_XTC_INDEX_ENTRY_FMT = "<QIHH"  # offset(uint64), size(uint32), width(uint16), height(uint16)


def _fit_to_canvas(img: Image.Image, target_w: int, target_h: int) -> Image.Image:
    """Resize image preserving aspect ratio centered on white e-paper canvas."""
    gray = ImageOps.grayscale(img)
    gray.thumbnail((target_w, target_h), Image.Resampling.LANCZOS)
    canvas = Image.new("L", (target_w, target_h), color=255)
    ox = (target_w - gray.width) // 2
    oy = (target_h - gray.height) // 2
    canvas.paste(gray, (ox, oy))
    return canvas


def encode_xtg_1bit(img: Image.Image, width: int, height: int, dithering: bool = True) -> bytes:
    """Encode a PIL image to an XTG 1-bit monochrome page (22-byte header + bitmap)."""
    canvas = _fit_to_canvas(img, width, height)
    if dithering:
        mono = canvas.convert("1", dither=Image.Dither.FLOYDSTEINBERG)
    else:
        mono = canvas.point(lambda p: 255 if p >= 128 else 0, mode="1")

    row_bytes = (width + 7) // 8
    pixels = mono.load()
    payload = bytearray(row_bytes * height)

    for y in range(height):
        row_off = y * row_bytes
        for x in range(width):
            if pixels[x, y] != 0:  # white = 1, black = 0
                payload[row_off + (x >> 3)] |= 0x80 >> (x & 7)

    md5_8 = hashlib.md5(payload).digest()[:8]
    header = struct.pack(
        "<4sHHBBI8s",
        b"XTG\x00",
        width,
        height,
        0,  # colorMode = monochrome
        0,  # compression = none
        len(payload),
        md5_8,
    )
    return header + bytes(payload)


def encode_xth_2bit(img: Image.Image, width: int, height: int) -> bytes:
    """Encode a PIL image to an XTH 2-bit 4-level grayscale page (column-major R->L)."""
    canvas = _fit_to_canvas(img, width, height)
    pixels = canvas.load()
    plane_size = (width * height + 7) // 8
    plane1 = bytearray(plane_size)  # Bit1 (command 0x24)
    plane2 = bytearray(plane_size)  # Bit2 (command 0x26)

    # Xteink e-paper LUT mapping: 0=White, 1=Dark Grey, 2=Light Grey, 3=Black
    bit_idx = 0
    for x in range(width - 1, -1, -1):
        for y in range(height):
            lum = pixels[x, y]
            if lum >= 200:
                val = 0  # White (00)
            elif lum >= 135:
                val = 2  # Light Grey (10)
            elif lum >= 70:
                val = 1  # Dark Grey (01)
            else:
                val = 3  # Black (11)

            byte_pos = bit_idx >> 3
            shift = 7 - (bit_idx & 7)
            if (val >> 1) & 1:
                plane1[byte_pos] |= 1 << shift
            if val & 1:
                plane2[byte_pos] |= 1 << shift
            bit_idx += 1

    payload = bytes(plane1) + bytes(plane2)
    md5_8 = hashlib.md5(payload).digest()[:8]
    header = struct.pack(
        "<4sHHBBI8s",
        b"XTH\x00",
        width,
        height,
        0,  # colorMode
        0,  # compression
        len(payload),
        md5_8,
    )
    return header + payload


def _encode_fixed_utf8(text: str, size: int) -> bytes:
    raw = (text or "").encode("utf-8")[: max(0, size - 1)]
    return raw + b"\x00" * (size - len(raw))


def build_xtc_container(
    page_blobs: list[bytes],
    width: int,
    height: int,
    title: str,
    author: str,
    publisher: str,
    language: str,
    magic: bytes = b"XTC\x00",
    reading_direction: int = 0,
) -> bytes:
    """Assemble an XTC or XTCH container binary from XTG/XTH page payloads."""
    page_count = len(page_blobs)
    metadata_offset = _XTC_HEADER_SIZE
    index_offset = metadata_offset + _XTC_METADATA_SIZE
    data_offset = index_offset + page_count * struct.calcsize(_XTC_INDEX_ENTRY_FMT)

    header = struct.pack(
        _XTC_HEADER_FMT,
        magic,
        1,  # version major/minor
        page_count,
        reading_direction,
        1,  # hasMetadata
        0,  # hasThumbnails
        0,  # hasChapters
        0,  # currentPage
        metadata_offset,
        index_offset,
        data_offset,
        0,  # thumbOffset
        0,  # chapterOffset
    )

    metadata = (
        _encode_fixed_utf8(title, 128)
        + _encode_fixed_utf8(author, 64)
        + _encode_fixed_utf8(publisher, 32)
        + _encode_fixed_utf8(language, 16)
        + struct.pack("<IHHQ", int(time.time()), 0, 0, 0)
    )
    assert len(metadata) == _XTC_METADATA_SIZE

    index_buf = bytearray()
    cursor = data_offset
    for blob in page_blobs:
        index_buf.extend(struct.pack(_XTC_INDEX_ENTRY_FMT, cursor, len(blob), width, height))
        cursor += len(blob)

    return header + metadata + bytes(index_buf) + b"".join(page_blobs)


def wrap_xtcz(raw_xtc: bytes, block_size: int = 4096) -> tuple[bytes, bool]:
    """Wrap XTC/XTCH payload into XTZ4 format.

    Returns (xtcz_bytes, used_lz4_compression).
    """
    uncompressed_size = len(raw_xtc)
    out = bytearray(struct.pack("<4sII", b"XTZ4", uncompressed_size, block_size))
    used_lz4 = False

    for start in range(0, uncompressed_size, block_size):
        chunk = raw_xtc[start : start + block_size]
        if lz4_block is not None:
            compressed = lz4_block.compress(chunk, store_size=False)
            if len(compressed) < len(chunk):
                out.extend(struct.pack("<I", len(compressed)))  # bit 31 = 0 -> compressed
                out.extend(compressed)
                used_lz4 = True
                continue
        # Store raw chunk with bit 31 set (per XTCZ specification)
        descriptor = len(chunk) | 0x80000000
        out.extend(struct.pack("<I", descriptor))
        out.extend(chunk)

    return bytes(out), used_lz4


class XteinkEncoder:
    """Modular experimental encoder for Xteink XTC, XTCH, and XTCZ formats."""

    def __init__(self, config: ConfigManager, logger: Optional[logging.Logger] = None):
        self.config = config
        self.logger = logger or logging.getLogger("pdfmulti.xteink_encoder")

    def encode(
        self,
        doc: DocumentData,
        fmt: str,
        output_path: Path | str,
        render_page_fn: Callable[[Path, int, int], Image.Image],
    ) -> ConversionResult:
        fmt_l = fmt.lower()
        if fmt_l not in ("xtc", "xtch", "xtcz"):
            return ConversionResult(
                format_name=fmt_l,
                success=False,
                experimental=True,
                message=f"Format Xteink tidak dikenali: {fmt}",
            )

        out_path = Path(output_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        width = int(self.config.get("xteink", "width", 480))
        height = int(self.config.get("xteink", "height", 800))
        dithering = bool(self.config.get("xteink", "dithering", True))
        render_dpi = int(self.config.get("xteink", "render_dpi", 150))
        block_size = int(self.config.get("xteink", "xtcz_block_size", 4096))
        reading_dir = int(self.config.get("xteink", "reading_direction", 0))

        warnings = [
            f"Format {fmt_l.upper()} bersifat eksperimental dan belum diuji langsung pada perangkat fisik Xteink."
        ]

        try:
            page_blobs: list[bytes] = []
            use_2bit = fmt_l == "xtch"
            for page in doc.pages:
                pil_img = render_page_fn(doc.source_path, page.page_index, render_dpi)
                if use_2bit:
                    page_blobs.append(encode_xth_2bit(pil_img, width, height))
                else:
                    page_blobs.append(encode_xtg_1bit(pil_img, width, height, dithering=dithering))

            magic = b"XTCH" if use_2bit else b"XTC\x00"
            container = build_xtc_container(
                page_blobs=page_blobs,
                width=width,
                height=height,
                title=doc.metadata.title,
                author=doc.metadata.author,
                publisher=doc.metadata.publisher,
                language=doc.metadata.language,
                magic=magic,
                reading_direction=reading_dir,
            )

            if fmt_l == "xtcz":
                payload, used_lz4 = wrap_xtcz(container, block_size=block_size)
                if not used_lz4:
                    warnings.append(
                        "Modul Python 'lz4' tidak terpasang; XTCZ dikemas menggunakan chunk raw XTZ4 valid (bit-31 flag). "
                        "Pasang 'pip install lz4' untuk kompresi lebih kecil."
                    )
            else:
                payload = container

            out_path.write_bytes(payload)
            size_bytes = len(payload)
            msg = f"{fmt_l.upper()} (eksperimental) berhasil dibuat: {out_path.name} ({size_bytes / 1024:.1f} KB)"
            self.logger.info(msg)
            return ConversionResult(
                format_name=fmt_l,
                success=True,
                output_path=out_path,
                file_size_bytes=size_bytes,
                experimental=True,
                message=msg,
                warnings=warnings,
                validation={
                    "magic": payload[:4].decode("latin1"),
                    "page_count": len(page_blobs),
                    "width": width,
                    "height": height,
                },
            )
        except Exception as exc:
            self.logger.error("Gagal membuat %s: %s", fmt_l.upper(), exc)
            return ConversionResult(
                format_name=fmt_l,
                success=False,
                experimental=True,
                message=f"Gagal membuat {fmt_l.upper()}: {exc}",
                warnings=warnings,
            )
