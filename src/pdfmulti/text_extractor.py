"""Continuous-flow text assembly with inline style, dialogue formatting, and metadata-only TOC."""

from __future__ import annotations

import re
import statistics
import unicodedata
from typing import Optional

from .models import ContentElement, HeadingEntry, ImageAsset, PageData, TextLine, TextSpan

_CHAPTER_HEADING_RE = re.compile(
    r"^(?:chapter|bab|bagian|part|appendix|lampiran)\s+(?:\d+|[IVXLCDM]+)\b.*$",
    re.IGNORECASE,
)
_NUMBERED_SUBHEADING_RE = re.compile(r"^\d+(?:\.\d+){1,3}\s+\S+.*$")
_SPECIAL_HEADING_RE = re.compile(
    r"^(?:preface|kata pengantar|pendahuluan|introduction|kesimpulan|conclusion|"
    r"daftar pustaka|references|bibliography|glosarium|glossary|epilogue|epilog|prolog|prologue)\s*$",
    re.IGNORECASE,
)
_LIST_ITEM_RE = re.compile(r"^(?:[-•●◦▪*]|\d+[\.\)])\s+\S+")
_SENTENCE_END_RE = re.compile(r"[.!?:\"”’\)\]]\s*$")

# Hanging-indent dialogue turn: e.g. "Aku : Kurihara-san..." or "Nyonya tetangga : ..."
_DIALOGUE_TURN_RE = re.compile(
    r"^([A-Za-zÀ-ÿ][A-Za-zÀ-ÿ0-9.'\-]*(?:\s+[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ0-9.'\-]*){0,3})(?:\s+[:：]\s*|\s*[:：]\s+)(.+)$"
)
_NON_DIALOGUE_LABELS = {
    "catatan",
    "note",
    "notes",
    "warning",
    "peringatan",
    "perhatian",
    "tips",
    "contoh",
    "example",
    "source",
    "sumber",
    "referensi",
    "references",
    "gambar",
    "figure",
    "fig",
    "tabel",
    "table",
    "bab",
    "chapter",
    "bagian",
    "part",
    "lampiran",
    "appendix",
    "http",
    "https",
    "ftp",
    "mailto",
    "pukul",
    "jam",
    "tanggal",
    "date",
    "waktu",
    "time",
    "kesimpulan",
    "ringkasan",
    "summary",
}
_EM_DASH_PARA_RE = re.compile(r"^[—―–]\s*\S+")


def estimate_body_font_size(pages: list[PageData]) -> float:
    """Estimate the dominant body font size across all pages."""
    sizes: list[float] = []
    for page in pages:
        for line in page.lines:
            if len(line.text.strip()) >= 18 and 5.0 <= line.font_size <= 28.0:
                sizes.append(round(line.font_size, 1))
    if not sizes:
        for page in pages:
            for line in page.lines:
                if 5.0 <= line.font_size <= 28.0:
                    sizes.append(round(line.font_size, 1))
    return float(statistics.median(sizes)) if sizes else 11.0


_HEADING_NOISE_CHARS_RE = re.compile(r"[\\{}|^~=<>\@#\$%¢£¥€§¶°×÷_+*\[\]«»;`]")
_HEADING_EDGE_PUNCT = ".,:;!?\"'“”‘’()-–—/"
_MIXED_CASE_WORD_RE = re.compile(r"[a-z][A-Z]")
_LETTER_DIGIT_GLUE_RE = re.compile(r"(?:[A-Za-z]\d|\d[A-Za-z])")
_ALLOWED_ORDINAL_RE = re.compile(r"^\d+(?:st|nd|rd|th)$", re.IGNORECASE)
_ROMAN_NUMERAL_RE = re.compile(r"^[IVXLCDM]+$")


def is_valid_latin_heading(text: str) -> bool:
    """Return True only if ``text`` is clean Latin script suitable for chapter/TOC headings.

    Rejects:
    - Real Unicode Arabic or any other non-Latin script (Cyrillic, CJK, Hebrew, Devanagari, ligatures, etc.)
    - Garbled OCR noise produced when Tesseract (eng+ind) misreads larger-font Arabic text
    """
    s = (text or "").strip()
    if not s or len(s) > 120:
        return False

    alpha_chars = 0
    for ch in s:
        if ch.isalpha():
            if "LATIN" not in unicodedata.name(ch, ""):
                return False
            alpha_chars += 1
    if alpha_chars < 2:
        return False

    if _HEADING_NOISE_CHARS_RE.search(s):
        return False

    raw_tokens = s.split()
    if not raw_tokens:
        return False

    non_space = sum(1 for ch in s if not ch.isspace())
    ascii_letters = sum(1 for ch in s if "a" <= ch.lower() <= "z")
    if non_space == 0 or (ascii_letters / non_space) < 0.55:
        return False

    clean_tokens: list[str] = []
    suspicious_tokens = 0
    for raw in raw_tokens:
        tok = raw.strip(_HEADING_EDGE_PUNCT)
        if not tok:
            suspicious_tokens += 1
            continue
        clean_tokens.append(tok)
        if _LETTER_DIGIT_GLUE_RE.search(tok) and not _ALLOWED_ORDINAL_RE.match(tok):
            return False
        inner = re.sub(r"[-'’]", "", tok)
        if not inner.isalnum():
            return False
        if _MIXED_CASE_WORD_RE.search(tok):
            suspicious_tokens += 1

    if not clean_tokens:
        return False

    if len(clean_tokens) == 1 and len(clean_tokens[0]) <= 2:
        return False

    word_tokens = [
        t for t in clean_tokens
        if not t.isdigit() and not _ROMAN_NUMERAL_RE.match(t)
    ]
    if word_tokens:
        short_tokens = sum(1 for t in word_tokens if len(t) <= 2)
        if len(word_tokens) >= 3 and (short_tokens / len(word_tokens)) >= 0.45:
            return False

        avg_len = sum(len(t) for t in word_tokens) / len(word_tokens)
        if len(word_tokens) >= 3 and avg_len < 3.1:
            return False
        if len(clean_tokens) >= 3 and avg_len < 3.1 and len(word_tokens) >= 2:
            # Guard against short-word OCR fragments paired with a stray digit,
            # while still allowing headings like "Bab 1: Awal" (avg 3.5).
            return False

    if suspicious_tokens >= 1:
        return False

    upper_short = sum(
        1 for t in clean_tokens
        if len(t) <= 3
        and any(c.isupper() for c in t)
        and t.upper() == t
        and not _ROMAN_NUMERAL_RE.match(t)
    )
    if len(clean_tokens) >= 2 and (upper_short / len(clean_tokens)) >= 0.40:
        return False

    def _has_vowel(w: str) -> bool:
        return any(c in "aeiouAEIOU" for c in w)

    alpha_tokens = [t for t in clean_tokens if t.isalpha() and not _ROMAN_NUMERAL_RE.match(t)]
    if len(alpha_tokens) >= 2:
        no_vowel = sum(1 for t in alpha_tokens if not _has_vowel(t))
        if (no_vowel / len(alpha_tokens)) >= 0.35:
            return False
    elif len(alpha_tokens) == 1 and len(alpha_tokens[0]) >= 3 and not _has_vowel(alpha_tokens[0]):
        return False

    if (
        len(clean_tokens) == 2
        and any(len(t) <= 2 for t in clean_tokens)
        and sum(1 for t in clean_tokens if t.isupper() and not _ROMAN_NUMERAL_RE.match(t)) >= 1
    ):
        return False

    return True


def _detect_heading_level(line: TextLine, body_font_size: float) -> int:
    text = line.text.strip()
    if not text or len(text) > 120:
        return 0
    if _LIST_ITEM_RE.match(text):
        return 0
    if not is_valid_latin_heading(text):
        return 0
    if _CHAPTER_HEADING_RE.match(text):
        return 1
    if _SPECIAL_HEADING_RE.match(text):
        return 1
    if _NUMBERED_SUBHEADING_RE.match(text) and (line.is_bold or line.font_size >= body_font_size * 1.05):
        depth = text.split()[0].count(".") + 1
        return min(3, max(2, depth))

    if line.font_size >= body_font_size * 1.45 and len(text) <= 95:
        return 1
    if line.font_size >= body_font_size * 1.22 and len(text) <= 95:
        return 2
    if line.is_bold and line.font_size >= body_font_size * 1.08 and len(text) <= 80 and not _SENTENCE_END_RE.search(text):
        return 2
    return 0


def _match_dialogue_line(text: str) -> Optional[tuple[str, str]]:
    """Detect a speaker-turn line like ``Aku : Kurihara-san, apa kabar?``."""
    stripped = text.strip()
    if not stripped:
        return None
    m = _DIALOGUE_TURN_RE.match(stripped)
    if not m:
        return None
    speaker = re.sub(r"\s+", " ", m.group(1)).strip()
    body = m.group(2).strip()
    if not speaker or not body or len(speaker) > 28:
        return None
    first_word = speaker.split()[0].lower().rstrip(".")
    if first_word in _NON_DIALOGUE_LABELS or speaker.lower() in _NON_DIALOGUE_LABELS:
        return None
    if re.fullmatch(r"\d+", speaker):
        return None
    return speaker, body


def _join_wrapped_text(prev: str, nxt: str) -> str:
    """Join two consecutive lines cleanly, repairing simple hyphenation."""
    prev_s = prev.rstrip()
    nxt_s = nxt.lstrip()
    if not prev_s:
        return nxt_s
    if not nxt_s:
        return prev_s
    if prev_s.endswith("-") and len(prev_s) > 1 and prev_s[-2].isalpha() and nxt_s[0].islower():
        return prev_s[:-1] + nxt_s
    return f"{prev_s} {nxt_s}"


def merge_adjacent_spans(spans: list[TextSpan]) -> list[TextSpan]:
    """Merge adjacent TextSpan objects sharing identical font styles."""
    merged: list[TextSpan] = []
    for sp in spans:
        if not sp.text:
            continue
        if merged and merged[-1].style_key() == sp.style_key():
            prev_t = merged[-1].text
            curr_t = sp.text
            if prev_t.endswith(" ") and curr_t.startswith(" "):
                curr_t = curr_t.lstrip(" ")
            merged[-1].text = prev_t + curr_t
            merged[-1].font_size = max(merged[-1].font_size, sp.font_size)
        else:
            merged.append(
                TextSpan(
                    text=sp.text,
                    font_size=sp.font_size,
                    is_bold=sp.is_bold,
                    is_italic=sp.is_italic,
                    is_monospace=sp.is_monospace,
                    is_superscript=sp.is_superscript,
                    is_subscript=sp.is_subscript,
                )
            )
    return merged


def _line_to_spans(line: TextLine) -> list[TextSpan]:
    if line.spans:
        return [
            TextSpan(
                text=sp.text,
                font_size=sp.font_size,
                is_bold=sp.is_bold,
                is_italic=sp.is_italic,
                is_monospace=sp.is_monospace,
                is_superscript=sp.is_superscript,
                is_subscript=sp.is_subscript,
            )
            for sp in line.spans
            if sp.text
        ]
    return [
        TextSpan(
            text=line.text.strip(),
            font_size=line.font_size,
            is_bold=line.is_bold,
            is_italic=line.is_italic,
        )
    ]


def _strip_dialogue_prefix_from_spans(spans: list[TextSpan], full_text: str, body_text: str) -> list[TextSpan]:
    """Remove the leading ``Speaker : `` prefix while preserving inline styles in the body."""
    if not spans:
        return []
    combined = "".join(sp.text for sp in spans)
    m = _DIALOGUE_TURN_RE.match(combined.strip())
    if not m:
        return [TextSpan(text=body_text, font_size=spans[0].font_size)]
    prefix_len = len(combined) - len(combined.lstrip()) + m.start(2)
    out: list[TextSpan] = []
    consumed = 0
    for sp in spans:
        sp_len = len(sp.text)
        if consumed + sp_len <= prefix_len:
            consumed += sp_len
            continue
        start_in_sp = max(0, prefix_len - consumed)
        remainder = sp.text[start_in_sp:]
        if remainder:
            out.append(
                TextSpan(
                    text=remainder,
                    font_size=sp.font_size,
                    is_bold=sp.is_bold,
                    is_italic=sp.is_italic,
                    is_monospace=sp.is_monospace,
                    is_superscript=sp.is_superscript,
                    is_subscript=sp.is_subscript,
                )
            )
        consumed += sp_len
    return out


def _append_line_spans(acc: list[TextSpan], line_spans: list[TextSpan]) -> None:
    if not line_spans:
        return
    if acc:
        prev_tail = acc[-1].text.rstrip()
        first_head = line_spans[0].text.lstrip()
        if (
            prev_tail.endswith("-")
            and len(prev_tail) > 1
            and prev_tail[-2].isalpha()
            and first_head
            and first_head[0].islower()
        ):
            acc[-1].text = prev_tail[:-1]
            line_spans = [
                TextSpan(
                    text=first_head,
                    font_size=line_spans[0].font_size,
                    is_bold=line_spans[0].is_bold,
                    is_italic=line_spans[0].is_italic,
                    is_monospace=line_spans[0].is_monospace,
                    is_superscript=line_spans[0].is_superscript,
                    is_subscript=line_spans[0].is_subscript,
                ),
                *line_spans[1:],
            ]
        else:
            acc.append(
                TextSpan(
                    text=" ",
                    font_size=acc[-1].font_size,
                    is_bold=acc[-1].is_bold,
                    is_italic=acc[-1].is_italic,
                    is_monospace=acc[-1].is_monospace,
                )
            )
    acc.extend(line_spans)


def _trim_spans(spans: list[TextSpan]) -> list[TextSpan]:
    merged = merge_adjacent_spans(spans)
    while merged and not merged[0].text.strip():
        merged.pop(0)
    while merged and not merged[-1].text.strip():
        merged.pop()
    if merged:
        merged[0].text = merged[0].text.lstrip()
        merged[-1].text = merged[-1].text.rstrip()
    return [sp for sp in merged if sp.text]


class ContinuousFlowBuilder:
    """Builds a continuous reading flow of paragraphs, dialogue turns, inline spans, and images."""

    def __init__(
        self,
        use_headings: bool = False,
        continuous_flow: bool = True,
        toc_from_metadata_only: bool = True,
        format_dialogue: bool = True,
    ):
        self.use_headings = use_headings
        self.continuous_flow = continuous_flow
        self.toc_from_metadata_only = toc_from_metadata_only
        self.format_dialogue = format_dialogue

    def build(
        self,
        pages: list[PageData],
        page_body_lines: list[list[TextLine]],
        body_font_size: float,
        metadata_toc: Optional[list[HeadingEntry]] = None,
    ) -> tuple[list[ContentElement], list[HeadingEntry], list[ImageAsset]]:
        """Assemble pages into a unified flow without page labels or artificial breaks.

        When toc_from_metadata_only=True (default), chapters/TOC entries are taken
        strictly from metadata_toc (PDF outline/bookmarks) and never invented from
        text inside the document.
        """
        elements: list[ContentElement] = []
        detected_headings: list[HeadingEntry] = []
        used_images: list[ImageAsset] = []

        heading_counter = 1
        current_kind = "paragraph"
        current_speaker = ""
        current_para_parts: list[str] = []
        current_para_spans: list[TextSpan] = []
        current_para_page = 0
        pending_merge_across_page = False

        def flush_paragraph() -> None:
            nonlocal current_kind, current_speaker, current_para_parts, current_para_spans, pending_merge_across_page
            if not current_para_parts:
                return
            merged = ""
            for part in current_para_parts:
                merged = _join_wrapped_text(merged, part)
            merged = re.sub(r"\s+", " ", merged).strip()
            if merged:
                elements.append(
                    ContentElement(
                        kind=current_kind,
                        speaker=current_speaker if current_kind == "dialogue" else "",
                        text=merged,
                        page_index=current_para_page,
                        spans=_trim_spans(current_para_spans),
                    )
                )
            current_kind = "paragraph"
            current_speaker = ""
            current_para_parts = []
            current_para_spans = []
            pending_merge_across_page = False

        for page, lines in zip(pages, page_body_lines):
            if page.ocr_failed and page.fallback_image and not lines:
                flush_paragraph()
                used_images.append(page.fallback_image)
                elements.append(
                    ContentElement(
                        kind="image",
                        image=page.fallback_image,
                        page_index=page.page_index,
                        text=page.fallback_image.caption,
                    )
                )
                continue

            # Estimate typical right edge of body lines on this page to detect short
            # paragraph-ending lines inside multi-paragraph speaker monologues.
            body_x1s = [ln.bbox.x1 for ln in lines if len(ln.text.strip()) >= 20]
            page_max_x1 = max(body_x1s) if body_x1s else 0.0

            events: list[tuple[float, int, str, object]] = []
            for ln in lines:
                if ln.text.strip():
                    events.append((ln.bbox.y0, 0, "line", ln))
            for img in page.images:
                y_pos = img.bbox.y0 if img.bbox else page.height * 0.5
                events.append((y_pos, 1, "image", img))
            events.sort(key=lambda item: (item[0], item[1]))

            prev_line: Optional[TextLine] = None
            for _y, _order, kind, obj in events:
                if kind == "image":
                    flush_paragraph()
                    img_asset = obj  # type: ignore[assignment]
                    assert isinstance(img_asset, ImageAsset)
                    used_images.append(img_asset)
                    elements.append(
                        ContentElement(
                            kind="image",
                            image=img_asset,
                            page_index=page.page_index,
                            text=img_asset.caption,
                        )
                    )
                    prev_line = None
                    continue

                line = obj  # type: ignore[assignment]
                assert isinstance(line, TextLine)
                text = line.text.strip()
                if not text:
                    continue

                # Only emit level-1 heading elements for content-based chapter/TOC detection.
                h_level = _detect_heading_level(line, body_font_size) if self.use_headings else 0
                if h_level == 1:
                    flush_paragraph()
                    anchor = f"heading-{heading_counter}"
                    heading_counter += 1
                    elements.append(
                        ContentElement(
                            kind="heading",
                            text=text,
                            level=h_level,
                            element_id=anchor,
                            page_index=page.page_index,
                            is_bold=True,
                            spans=_trim_spans(_line_to_spans(line)),
                        )
                    )
                    if not self.toc_from_metadata_only:
                        detected_headings.append(
                            HeadingEntry(
                                title=text,
                                level=h_level,
                                anchor_id=anchor,
                                page_index=page.page_index,
                            )
                        )
                    prev_line = line
                    continue

                if _LIST_ITEM_RE.match(text):
                    flush_paragraph()
                    elements.append(
                        ContentElement(
                            kind="list_item",
                            text=text,
                            page_index=page.page_index,
                            spans=_trim_spans(_line_to_spans(line)),
                        )
                    )
                    prev_line = line
                    continue

                # Recognize hanging-indent dialogue turns ("Speaker : text").
                dialogue_match = _match_dialogue_line(text) if self.format_dialogue else None
                if dialogue_match is not None:
                    speaker, body_start = dialogue_match
                    flush_paragraph()
                    current_kind = "dialogue"
                    current_speaker = speaker
                    current_para_parts.append(body_start)
                    body_spans = _strip_dialogue_prefix_from_spans(_line_to_spans(line), text, body_start)
                    _append_line_spans(current_para_spans, body_spans)
                    current_para_page = page.page_index
                    prev_line = line
                    continue

                # Narrative interjections beginning with an em-dash always start a new paragraph.
                if self.format_dialogue and _EM_DASH_PARA_RE.match(text):
                    flush_paragraph()
                    current_kind = "paragraph"
                    current_speaker = ""
                    current_para_parts.append(text)
                    _append_line_spans(current_para_spans, _line_to_spans(line))
                    current_para_page = page.page_index
                    prev_line = line
                    continue

                if not current_para_parts:
                    current_para_parts.append(text)
                    _append_line_spans(current_para_spans, _line_to_spans(line))
                    current_para_page = page.page_index
                elif pending_merge_across_page and self.continuous_flow:
                    current_para_parts.append(text)
                    _append_line_spans(current_para_spans, _line_to_spans(line))
                    pending_merge_across_page = False
                elif prev_line is not None:
                    vertical_gap = line.bbox.y0 - prev_line.bbox.y1
                    line_height = max(8.0, prev_line.bbox.height)
                    is_large_gap = vertical_gap > line_height * 0.95
                    prev_ended = bool(_SENTENCE_END_RE.search(prev_line.text.strip()))
                    is_indent_new_para = (
                        line.bbox.x0 - prev_line.bbox.x0 > 14.0
                        and prev_ended
                    )
                    is_short_prev_line_break = (
                        prev_ended
                        and page_max_x1 > 0.0
                        and prev_line.bbox.x1 < page_max_x1 - 45.0
                        and prev_line.bbox.x1 < page_max_x1 * 0.80
                    )
                    if is_large_gap or is_indent_new_para or is_short_prev_line_break:
                        flush_paragraph()
                        current_para_parts.append(text)
                        _append_line_spans(current_para_spans, _line_to_spans(line))
                        current_para_page = page.page_index
                    else:
                        current_para_parts.append(text)
                        _append_line_spans(current_para_spans, _line_to_spans(line))
                else:
                    current_para_parts.append(text)
                    _append_line_spans(current_para_spans, _line_to_spans(line))

                prev_line = line

            if current_para_parts:
                last_text = current_para_parts[-1].rstrip()
                if self.continuous_flow and not _SENTENCE_END_RE.search(last_text):
                    pending_merge_across_page = True
                else:
                    flush_paragraph()

        flush_paragraph()

        final_toc = list(metadata_toc or []) if self.toc_from_metadata_only else (
            list(metadata_toc or []) if metadata_toc else detected_headings
        )
        return elements, final_toc, used_images
