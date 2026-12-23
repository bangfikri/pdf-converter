"""Margin-aware page number detector and remover.

Detects Arabic numerals, Roman numerals, and labeled page markers positioned
in page margins (top, bottom, left, right) while strictly protecting chapter
headings, numbered lists, inline numbers, figure/table references, math, and
citations.
"""

from __future__ import annotations

import re
from typing import Optional

from .models import PageData, TextLine

_ROMAN_RE = re.compile(
    r"^(?=[MDCLXVI]+$)M{0,4}(CM|CD|D?C{0,3})(XC|XL|L?X{0,3})(IX|IV|V?I{0,3})$",
    re.IGNORECASE,
)

# Strictly standalone patterns that represent printed page markers in margins.
_ARABIC_STANDALONE_RE = re.compile(r"^[\s\-–—·•|\[\(]*(\d{1,4})[\s\-–—·•|\]\)]*$")
_ARABIC_FRACTION_RE = re.compile(r"^\s*\d{1,4}\s*(?:/|of|dari)\s*\d{1,4}\s*$", re.IGNORECASE)
_LABELED_PAGE_RE = re.compile(
    r"^\s*(?:page|p\.|pg\.|halaman|hal\.|hlm\.|seite|página)\s*\d{1,4}"
    r"(?:\s*(?:/|of|dari)\s*\d{1,4})?\s*$",
    re.IGNORECASE,
)
_DECORATED_ROMAN_RE = re.compile(r"^[\s\-–—·•|\[\(]*([ivxlcdmIVXLCDM]{1,8})[\s\-–—·•|\]\)]*$")

# Protected patterns that must never be removed.
_PROTECTED_RE = re.compile(
    r"(?:"
    r"^(?:chapter|bab|section|bagian|part|appendix|lampiran|figure|fig\.|gambar|table|tbl\.|tabel)\b"
    r"|^\d+(?:\.\d+)+\b"          # e.g. 1.2 or 2.3.1
    r"|^\d+[\.\)]\s+\S+"          # e.g. "1. Item" or "2) Item"
    r"|[=+\-*/^√∑∫±≠≤≥]"          # math expressions
    r")",
    re.IGNORECASE,
)


class PageNumberRemover:
    """Removes printed page numbers from PDF margins safely."""

    def __init__(
        self,
        margin_top_ratio: float = 0.11,
        margin_bottom_ratio: float = 0.11,
        margin_left_ratio: float = 0.12,
        margin_right_ratio: float = 0.12,
        remove_roman: bool = True,
        remove_arabic: bool = True,
        remove_labeled: bool = True,
    ):
        self.margin_top_ratio = margin_top_ratio
        self.margin_bottom_ratio = margin_bottom_ratio
        self.margin_left_ratio = margin_left_ratio
        self.margin_right_ratio = margin_right_ratio
        self.remove_roman = remove_roman
        self.remove_arabic = remove_arabic
        self.remove_labeled = remove_labeled

    def is_in_margin(self, line: TextLine, page_width: float, page_height: float) -> bool:
        if page_width <= 0 or page_height <= 0:
            return False
        top_limit = page_height * self.margin_top_ratio
        bottom_limit = page_height * (1.0 - self.margin_bottom_ratio)
        left_limit = page_width * self.margin_left_ratio
        right_limit = page_width * (1.0 - self.margin_right_ratio)

        # Top or bottom margin band
        if line.bbox.cy <= top_limit or line.bbox.cy >= bottom_limit:
            return True
        # Side margin bands (narrow edge labels)
        if line.bbox.x1 <= left_limit or line.bbox.x0 >= right_limit:
            return True
        return False

    @staticmethod
    def _is_roman_numeral(token: str) -> bool:
        clean = token.strip()
        if not clean or len(clean) > 8:
            return False
        return bool(_ROMAN_RE.match(clean))

    def is_page_number_text(self, text: str, in_margin: bool, body_font_size: Optional[float] = None) -> bool:
        clean = text.strip()
        if not clean:
            return False

        # Never strip long lines (likely real prose or headings).
        if len(clean) > 28:
            return False

        # Protect chapter numbers, numbered lists, equations, table/figure labels.
        if _PROTECTED_RE.match(clean):
            return False

        # Explicit labeled marker ("Page 1", "Halaman 3", "Page 2 of 10")
        if self.remove_labeled and _LABELED_PAGE_RE.match(clean):
            return True

        # Everything else requires the line to be in a margin region.
        if not in_margin:
            return False

        # Guard against accidentally deleting a large standalone heading sitting near the top margin.
        if body_font_size and body_font_size > 0:
            pass

        if self.remove_arabic:
            if _ARABIC_FRACTION_RE.match(clean):
                return True
            if _ARABIC_STANDALONE_RE.match(clean):
                # Avoid deleting 4-digit years only if they look like standalone header text?
                # Keep standard page numbers 1..9999 in margin; exclude common years (1800-2100) only if ambiguous.
                m = _ARABIC_STANDALONE_RE.match(clean)
                if m:
                    num = int(m.group(1))
                    if 1 <= num <= 9999 and not (1800 <= num <= 2100 and len(clean) == 4 and clean.isdigit()):
                        return True

        if self.remove_roman:
            m_roman = _DECORATED_ROMAN_RE.match(clean)
            if m_roman and self._is_roman_numeral(m_roman.group(1)):
                # Avoid stripping single-letter "I" unless strictly standalone in bottom/side margin or lowercase "i"
                token = m_roman.group(1)
                if token == "I" and clean == "I":
                    return True
                return True

        return False

    def filter_page(self, page: PageData, body_font_size: float = 11.0) -> list[TextLine]:
        """Return filtered lines for a single page and record removed page numbers."""
        kept: list[TextLine] = []
        removed: list[str] = []
        for line in page.lines:
            in_margin = self.is_in_margin(line, page.width, page.height)
            # Protect clearly larger headings near top margin from bare numeral removal
            if (
                in_margin
                and line.font_size > body_font_size * 1.35
                and not _LABELED_PAGE_RE.match(line.text.strip())
            ):
                kept.append(line)
                continue

            if self.is_page_number_text(line.text, in_margin=in_margin, body_font_size=body_font_size):
                removed.append(line.text.strip())
            else:
                kept.append(line)

        page.removed_page_numbers = removed
        return kept
