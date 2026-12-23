"""Footnote detector, separator, and bidirectional HTML linker."""

from __future__ import annotations

import html
import re
from typing import Optional

from .models import Footnote, TextLine

# Recognizes footnote definitions like:
#   "1 This is a footnote..."
#   "1. Note text..."
#   "[1] Note text..."
#   "* Asterisk note..."
#   "† Dagger note..."
_FOOTNOTE_START_RE = re.compile(
    r"^\s*(?:\[(\d{1,3})\]|(\d{1,3})[\.\):]?|([*†‡§¶]+))\s+(.+)$"
)


class FootnoteProcessor:
    """Separates footnotes from body lines and links inline markers."""

    def __init__(
        self,
        bottom_zone_ratio: float = 0.72,
        max_font_ratio_to_body: float = 0.92,
        link_in_text_markers: bool = True,
    ):
        self.bottom_zone_ratio = bottom_zone_ratio
        self.max_font_ratio_to_body = max_font_ratio_to_body
        self.link_in_text_markers = link_in_text_markers

    def separate_page_footnotes(
        self,
        lines: list[TextLine],
        page_height: float,
        body_font_size: float,
        page_index: int,
        start_counter: int = 1,
    ) -> tuple[list[TextLine], list[Footnote]]:
        """Split lines into (body_lines, detected_footnotes)."""
        if not lines or page_height <= 0:
            return lines, []

        bottom_threshold = page_height * self.bottom_zone_ratio
        max_fn_font = body_font_size * self.max_font_ratio_to_body

        body_lines: list[TextLine] = []
        fn_candidates: list[TextLine] = []
        in_footnote_zone = False

        for line in lines:
            text = line.text.strip()
            if not text:
                continue

            is_bottom = line.bbox.y0 >= bottom_threshold
            is_smaller = line.font_size <= max_fn_font + 0.15
            match = _FOOTNOTE_START_RE.match(text)

            # Avoid misclassifying numbered list items or chapter references as footnotes.
            is_explicit_marker = bool(match and (match.group(1) or match.group(3)))
            is_likely_footnote_start = bool(
                match and is_bottom and (is_smaller or is_explicit_marker)
            )
            if not is_likely_footnote_start and match and is_smaller and line.bbox.y0 >= page_height * 0.58:
                if not re.match(r"^(?:Bab|Chapter|Bagian|Tabel|Gambar)\b", match.group(4), re.IGNORECASE):
                    is_likely_footnote_start = True

            if is_likely_footnote_start:
                in_footnote_zone = True
                fn_candidates.append(line)
            elif in_footnote_zone and is_bottom and is_smaller:
                fn_candidates.append(line)
            else:
                in_footnote_zone = False
                body_lines.append(line)

        if not fn_candidates:
            return lines, []

        footnotes: list[Footnote] = []
        counter = start_counter
        current_marker: Optional[str] = None
        current_parts: list[str] = []

        for line in fn_candidates:
            text = line.text.strip()
            match = _FOOTNOTE_START_RE.match(text)
            if match:
                if current_marker is not None and current_parts:
                    fn_id = f"fn-{counter}"
                    footnotes.append(
                        Footnote(
                            footnote_id=fn_id,
                            marker=current_marker,
                            text=" ".join(current_parts).strip(),
                            page_index=page_index,
                            link_id=f"fnref-{counter}",
                        )
                    )
                    counter += 1
                current_marker = match.group(1) or match.group(2) or match.group(3)
                current_parts = [match.group(4).strip()]
            elif current_marker is not None:
                current_parts.append(text)

        if current_marker is not None and current_parts:
            fn_id = f"fn-{counter}"
            footnotes.append(
                Footnote(
                    footnote_id=fn_id,
                    marker=current_marker,
                    text=" ".join(current_parts).strip(),
                    page_index=page_index,
                    link_id=f"fnref-{counter}",
                )
            )

        return body_lines, footnotes

    def link_footnotes_in_html(
        self,
        escaped_text: str,
        footnotes: list[Footnote],
        used_ids: set[str],
    ) -> str:
        """Convert matching inline markers in already HTML-escaped text into EPUB 3 footnote links.

        Symbol markers (*, †, ‡, §, ¶) only match when directly attached to a word or
        closing punctuation so standalone math operators like '1/2 * m' are never altered.
        """
        if not self.link_in_text_markers or not footnotes:
            return escaped_text

        result = escaped_text
        for fn in footnotes:
            if fn.footnote_id in used_ids:
                continue
            marker = fn.marker.strip()
            href = f"#{fn.footnote_id}"
            anchor = (
                f'<a class="footnote-ref" id="{fn.link_id}" '
                f'epub:type="noteref" role="doc-noteref" href="{href}">'
                f'<sup>{html.escape(marker)}</sup></a>'
            )

            # Try [marker] first
            bracket_pat = re.compile(rf"\[{re.escape(marker)}\]")
            if bracket_pat.search(result):
                result = bracket_pat.sub(anchor, result, count=1)
                used_ids.add(fn.footnote_id)
                continue

            # Try symbol markers (*, †, ‡, §, ¶) attached directly to a word/punctuation
            if re.fullmatch(r"[*†‡§¶]+", marker):
                sym_pat = re.compile(
                    rf"(?<=[A-Za-zÀ-ÿ.,;:!?\)\"”’]){re.escape(marker)}(?=[\s.,;:!?\)”’]|$)"
                )
                if sym_pat.search(result):
                    result = sym_pat.sub(anchor, result, count=1)
                    used_ids.add(fn.footnote_id)
                    continue

            # Try superscript-like trailing digit after word/punctuation
            if marker.isdigit():
                sup_pat = re.compile(
                    rf"(?<=[A-Za-zÀ-ÿ.,;:!?\)\"”’]){re.escape(marker)}(?=[\s.,;:!?\)”’]|$)"
                )
                if sup_pat.search(result):
                    result = sup_pat.sub(anchor, result, count=1)
                    used_ids.add(fn.footnote_id)

        return result
