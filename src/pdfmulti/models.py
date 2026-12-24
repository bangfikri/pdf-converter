"""Data models used across the conversion pipeline."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional


@dataclass
class BBox:
    """Bounding box in PDF point coordinates (x0, y0, x1, y1)."""

    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def width(self) -> float:
        return max(0.0, self.x1 - self.x0)

    @property
    def height(self) -> float:
        return max(0.0, self.y1 - self.y0)

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2.0

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2.0

    def contains(self, other: BBox) -> bool:
        return self.x0 <= other.x0 and self.y0 <= other.y0 and self.x1 >= other.x1 and self.y1 >= other.y1

    def union(self, other: BBox) -> BBox:
        return BBox(min(self.x0, other.x0), min(self.y0, other.y0),
                    max(self.x1, other.x1), max(self.y1, other.y1))

    def clipped(self, width: float, height: float) -> BBox:
        return BBox(max(0, self.x0), max(0, self.y0), min(width, self.x1), min(height, self.y1))


@dataclass
class TextSpan:
    """Inline styled text run preserving font style attributes."""

    text: str
    font_size: float = 11.0
    is_bold: bool = False
    is_italic: bool = False
    is_monospace: bool = False
    is_superscript: bool = False
    is_subscript: bool = False

    def style_key(self) -> tuple[bool, bool, bool, bool, bool]:
        return (
            self.is_bold,
            self.is_italic,
            self.is_monospace,
            self.is_superscript,
            self.is_subscript,
        )


@dataclass
class TextLine:
    """Single visual line of text with position, font hints, and inline spans."""

    text: str
    bbox: BBox
    font_size: float = 11.0
    is_bold: bool = False
    is_italic: bool = False
    source: str = "text_layer"  # "text_layer" | "ocr"
    confidence: float = 100.0
    page_index: int = 0
    spans: list[TextSpan] = field(default_factory=list)
    font_names: list[str] = field(default_factory=list)


@dataclass
class ImageAsset:
    """Extracted and optionally optimized image asset."""

    asset_id: str
    data: bytes
    mime_type: str
    extension: str
    width: int
    height: int
    page_index: int
    bbox: Optional[BBox] = None
    digest: str = ""
    is_cover: bool = False
    is_page_fallback: bool = False
    caption: str = ""
    filename: str = ""


@dataclass
class Footnote:
    """Separated footnote entry linked to an inline marker."""

    footnote_id: str
    marker: str
    text: str
    page_index: int
    link_id: str = ""


@dataclass
class ContentElement:
    """Semantic element in the continuous reading flow."""

    kind: str  # "heading" | "paragraph" | "dialogue" | "image" | "list_item"
    text: str = ""
    speaker: str = ""
    level: int = 0
    element_id: str = ""
    image: Optional[ImageAsset] = None
    page_index: int = 0
    is_bold: bool = False
    is_italic: bool = False
    continues_from_prev: bool = False
    spans: list[TextSpan] = field(default_factory=list)


@dataclass
class HeadingEntry:
    """Chapter/TOC entry (sourced from PDF outline metadata when metadata-only mode is active)."""

    title: str
    level: int
    anchor_id: str
    page_index: int = 0


@dataclass
class PageData:
    """Raw extracted data from a single PDF page."""

    page_index: int
    width: float
    height: float
    lines: list[TextLine] = field(default_factory=list)
    images: list[ImageAsset] = field(default_factory=list)
    used_ocr: bool = False
    ocr_failed: bool = False
    ocr_confidence: float = 100.0
    has_text_layer: bool = False
    fallback_image: Optional[ImageAsset] = None
    removed_page_numbers: list[str] = field(default_factory=list)
    ocr_image_blocks: int = 0
    digital_image_blocks: int = 0

    @property
    def panel_count(self) -> int:
        return self.ocr_image_blocks + self.digital_image_blocks


@dataclass
class DocumentMetadata:
    """Normalized ebook metadata."""

    title: str = "Untitled Document"
    author: str = ""
    language: str = "id"
    publisher: str = ""
    subject: str = ""
    identifier: str = ""


@dataclass
class DocumentData:
    """Complete analyzed PDF document ready for builders/encoders."""

    source_path: Path
    metadata: DocumentMetadata
    pages: list[PageData] = field(default_factory=list)
    cover_image: Optional[ImageAsset] = None
    elements: list[ContentElement] = field(default_factory=list)
    headings: list[HeadingEntry] = field(default_factory=list)
    footnotes: list[Footnote] = field(default_factory=list)
    images: list[ImageAsset] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)
    backend_used: str = ""


@dataclass
class ConversionResult:
    """Outcome of converting a PDF to one target format."""

    format_name: str
    success: bool
    output_path: Optional[Path] = None
    file_size_bytes: int = 0
    experimental: bool = False
    message: str = ""
    warnings: list[str] = field(default_factory=list)
    validation: dict[str, Any] = field(default_factory=dict)
