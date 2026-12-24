"""Display page layout detection to preserve stylized title, dark, and bordered pages as images."""

from __future__ import annotations

import math
from typing import Optional

from PIL import Image, ImageChops, ImageFilter, ImageStat

from .models import BBox, TextLine


def bounded_render_scale(width: float, height: float, scale: float, max_pixels: int) -> float:
    """Limit raster allocation before rendering while preserving the aspect ratio."""
    if not all(math.isfinite(x) and x > 0 for x in (width, height, scale)):
        raise ValueError("Ukuran halaman PDF tidak valid.")
    if not max_pixels:
        return scale
    # Allow for rounding up to whole pixels on both axes.
    scale = min(scale, 16384 / max(width, height), math.sqrt(max_pixels / (width * height)))
    if math.ceil(width * scale) * math.ceil(height * scale) > max_pixels:
        scale *= min(math.floor(width * scale) / (width * scale),
                     math.floor(height * scale) / (height * scale))
    if min(width, height) * scale < 1:
        raise ValueError("Proporsi halaman PDF tidak didukung.")
    return scale


def parse_page_selection(spec: Optional[str | list | set | tuple], *, max_entries: Optional[int] = None) -> set[int]:
    """Parse 1-based page selections such as ``"2,3,41,109-111"`` or ``[2, 3, 109]``."""
    if not spec:
        return set()
    tokens: list[str] = []
    if isinstance(spec, str):
        tokens = [t.strip() for t in spec.replace(";", ",").split(",") if t.strip()]
    elif isinstance(spec, (list, set, tuple)):
        for item in spec:
            if isinstance(item, int) and not isinstance(item, bool):
                if item >= 1:
                    tokens.append(str(item))
            elif isinstance(item, str):
                tokens.extend(t.strip() for t in item.replace(";", ",").split(",") if t.strip())
    else:
        return set()

    pages: set[int] = set()
    # Count work before expansion, including repeated or overlapping ranges.
    remaining = max_entries
    for tok in tokens:
        if "-" in tok:
            parts = tok.split("-", 1)
            if len(parts) == 2 and parts[0].strip().isdigit() and parts[1].strip().isdigit():
                a, b = int(parts[0].strip()), int(parts[1].strip())
                lo, hi = min(a, b), max(a, b)
                if hi >= 1:
                    start = max(1, lo)
                    if remaining is not None:
                        remaining -= hi - start + 1
                        if remaining < 0:
                            raise ValueError("Rentang halaman terlalu panjang.")
                    pages.update(range(start, hi + 1))
        elif tok.isdigit():
            val = int(tok)
            if val >= 1:
                if remaining is not None:
                    remaining -= 1
                    if remaining < 0:
                        raise ValueError("Terlalu banyak nomor halaman.")
                pages.add(val)
    return pages


def _longest_dark_run(values: list[int], threshold: int) -> int:
    """Return the length of the longest contiguous run of pixels darker than threshold."""
    best = 0
    current = 0
    for v in values:
        if v < threshold:
            current += 1
            if current > best:
                best = current
        else:
            current = 0
    return best


def is_blank_page(
    pil_img: Image.Image,
    white_threshold: int = 245,
    black_threshold: int = 12,
    max_content_ratio: float = 0.002,
) -> tuple[bool, str]:
    """Return ``(True, reason)`` if a page is effectively blank solid white or solid black."""
    gray = pil_img.convert("L") if pil_img.mode != "L" else pil_img
    thumb = gray.resize((120, 180), Image.Resampling.BILINEAR)
    raw = list(thumb.getdata())
    total = len(raw)
    if total == 0:
        return True, "blank_empty"

    non_white = sum(1 for p in raw if p < white_threshold)
    if (non_white / total) <= max_content_ratio:
        return True, "blank_white"

    non_black = sum(1 for p in raw if p > black_threshold)
    if (non_black / total) <= max_content_ratio:
        return True, "blank_black"

    return False, ""


def is_dark_background(gray_img: Image.Image, threshold: float = 100.0) -> bool:
    """Return True if the page background is predominantly dark/black."""
    thumb = gray_img.resize((120, 180), Image.Resampling.BILINEAR)
    median_val = float(ImageStat.Stat(thumb).median[0])
    return median_val < threshold


def group_graphic_regions(graphics: list[BBox], width: float, height: float) -> list[BBox]:
    """Join nearby painted objects, including adjacent tiles of a single figure."""
    # Bound pairwise work on PDFs containing thousands of individual paths.
    if len(graphics) > 512:
        return []
    gap_x, gap_y = min(14, width * 0.032), min(11, height * 0.017)
    groups: list[BBox] = []
    for graphic in graphics:
        box = graphic.clipped(width, height)
        if box.width < 1 or box.height < 1:
            continue
        i = 0
        while i < len(groups):
            other = groups[i]
            if (box.x1 + gap_x < other.x0 or other.x1 + gap_x < box.x0
                    or box.y1 + gap_y < other.y0 or other.y1 + gap_y < box.y0):
                i += 1
                continue
            box = box.union(groups.pop(i))
            i = 0
        groups.append(box)
    return [box for box in groups if box.width >= width * 0.16 and box.height >= height * 0.05
            and box.width * box.height >= width * height * 0.02]


def panel_label_bounds(box: BBox, lines: list[TextLine]) -> BBox | None:
    """Include nearby axis titles styled like the labels, without absorbing body text."""
    # Allow for fractional differences between a glyph's metrics and the
    # painted edge of its cell, without including the next line of text.
    box = BBox(box.x0 - 0.75, box.y0 - 0.75, box.x1 + 0.75, box.y1 + 0.75)
    inside = [ln for ln in lines if box.contains(ln.bbox)]
    if not inside:
        return None
    fonts = {name for ln in inside for name in ln.font_names}
    bounds = box
    for line in lines:
        label = line.bbox
        if not fonts.intersection(line.font_names):
            continue
        above = (0 <= box.y0 - label.y1 <= 16 and box.x0 <= label.cx <= box.x1
                 and label.width < box.width * 0.6 and line.font_size > 1.15 * inside[0].font_size)
        beside = (0 <= box.x0 - label.x1 <= 16 and box.y0 <= label.cy <= box.y1
                  and label.height > 2 * label.width)
        if above or beside:
            bounds = bounds.union(label)
    return bounds


def shaded_fraction(image: Image.Image, box: tuple[int, int, int, int]) -> float:
    """Estimate background coverage. Thin strokes on white paper occupy few cells."""
    sample = image.resize((576, 576), Image.Resampling.BOX, box=box)
    mask = sample.convert("L").point(lambda v: 255 if v < 230 else 0)
    coverage = mask.resize((96, 96), Image.Resampling.BOX)
    return sum(coverage.histogram()[165:]) / (96 * 96)


def detect_ocr_panels(image: Image.Image) -> list[tuple[int, int, int, int]]:
    """Locate large, connected shaded backgrounds in a scan, in source pixels."""
    # Measure coverage within each cell, not just mean brightness. Black type
    # on white paper should leave most cells below the coverage threshold.
    cols, rows = 96, 144
    preview = image.resize((cols * 6, rows * 6), Image.Resampling.BOX)
    gray = preview.convert("L")
    shaded = gray.point(lambda v: 255 if v < 195 else 0)
    if preview.mode == "RGB":
        red, green, blue = preview.split()
        high = ImageChops.lighter(ImageChops.lighter(red, green), blue)
        low = ImageChops.darker(ImageChops.darker(red, green), blue)
        colorful = ImageChops.subtract(high, low).point(lambda v: 255 if v >= 65 else 0)
        colorful = ImageChops.darker(colorful, gray.point(lambda v: 255 if v < 230 else 0))
        shaded = ImageChops.lighter(shaded, colorful)

    coverage = shaded.resize((cols, rows), Image.Resampling.BOX)
    solid = coverage.point(lambda v: 255 if v >= 165 else 0)
    # Remove narrow lines, then bridge small gaps between bands of one diagram.
    mask = solid.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.MaxFilter(5))
    pixels = mask.load()
    boxes = []
    for y in range(rows):
        for x in range(cols):
            if not pixels[x, y]:
                continue
            pixels[x, y] = 0
            stack = [(x, y)]
            left = right = x
            top = bottom = y
            area = 0
            while stack:
                u, v = stack.pop()
                area += 1
                left, right = min(left, u), max(right, u)
                top, bottom = min(top, v), max(bottom, v)
                for i, j in ((u - 1, v), (u + 1, v), (u, v - 1), (u, v + 1)):
                    if 0 <= i < cols and 0 <= j < rows and pixels[i, j]:
                        pixels[i, j] = 0
                        stack.append((i, j))

            w, h = right - left + 1, bottom - top + 1
            if w < cols * 0.18 or h < rows * 0.06 or area < cols * rows * 0.02:
                continue
            if area < w * h * 0.4:  # Sparse frames around prose.
                continue
            # Refine the vertical edges on the preview so padding doesn't cut
            # into a nearby line of prose or a page number just below a panel.
            band = shaded.crop((left * 6, top * 6, (right + 1) * 6, (bottom + 1) * 6))
            profile = band.resize((1, band.height), Image.Resampling.BOX)
            bounds = profile.point(lambda v: 255 if v >= 20 else 0).getbbox()
            if not bounds:
                continue
            # Include narrow arrow tips removed by the minimum filter.
            box = (
                max(0, (left - 1) * image.width // cols),
                max(0, (top * 6 + bounds[1] - 1) * image.height // preview.height),
                min(image.width, math.ceil((right + 2) * image.width / cols)),
                min(image.height, math.ceil((top * 6 + bounds[3] + 1) * image.height / preview.height)),
            )
            boxes.append(box)
    return boxes


def scan_panel_boxes(
    scan: Image.Image, embedded: list[BBox], width: float, height: float, mask_embedded: bool,
) -> list[tuple[int, int, int, int]]:
    """Combine pixel detection with the original boundaries of layered posters."""
    sx, sy = scan.width / width, scan.height / height
    stacks = []
    if len(embedded) > 1:
        for group in group_graphic_regions(embedded, width, height):
            if group.width * group.height >= width * height * 0.8:
                continue
            # Two almost coextensive images, e.g. a poster and its shadow.
            layers = sum(group.contains(bb) and bb.width * bb.height > group.width * group.height * 0.6
                         for bb in embedded)
            if layers >= 2:
                stacks.append(group)
    boxes = [
        (math.floor(bb.x0 * sx), math.floor(bb.y0 * sy),
         min(scan.width, math.ceil(bb.x1 * sx)), min(scan.height, math.ceil(bb.y1 * sy)))
        for bb in stacks
    ]
    for rect in detect_ocr_panels(scan):
        if rect == (0, 0, scan.width, scan.height):
            return [rect]
        x0, y0, x1, y1 = rect
        panel = BBox(x0 / sx, y0 / sy, x1 / sx, y1 / sy)
        if any(bb.x0 <= panel.cx <= bb.x1 and bb.y0 <= panel.cy <= bb.y1 for bb in stacks):
            continue
        # A larger embedded illustration may also include labels on white.
        if mask_embedded and any(bb.contains(panel) for bb in embedded):
            continue
        boxes.append(rect)
    return boxes


def has_outer_box_border(
    gray_img: Image.Image,
    width: int = 240,
    height: int = 360,
    threshold: int = 160,
    horiz_min_ratio: float = 0.50,
    vert_min_ratio: float = 0.22,
) -> bool:
    """Return True if the page contains a continuous 4-sided rectangular border/box."""
    thumb = gray_img.resize((width, height), Image.Resampling.BILINEAR)
    pixels = thumb.load()
    if pixels is None:
        return False

    min_h_run = int(width * horiz_min_ratio)
    min_v_run = int(height * vert_min_ratio)
    mid_y = height // 2
    mid_x = width // 2

    top_ok = False
    for y in range(mid_y):
        row = [pixels[x, y] for x in range(width)]
        if _longest_dark_run(row, threshold) >= min_h_run:
            top_ok = True
            break

    bottom_ok = False
    for y in range(mid_y, height):
        row = [pixels[x, y] for x in range(width)]
        if _longest_dark_run(row, threshold) >= min_h_run:
            bottom_ok = True
            break

    if not (top_ok and bottom_ok):
        return False

    left_ok = False
    for x in range(mid_x):
        col = [pixels[x, y] for y in range(height)]
        if _longest_dark_run(col, threshold) >= min_v_run:
            left_ok = True
            break

    right_ok = False
    for x in range(mid_x, width):
        col = [pixels[x, y] for y in range(height)]
        if _longest_dark_run(col, threshold) >= min_v_run:
            right_ok = True
            break

    return left_ok and right_ok


def compute_line_centering_ratio(lines: list[TextLine], page_width: float, tolerance_ratio: float = 0.12) -> float:
    """Fraction of text lines centered horizontally around the page midline."""
    if not lines or page_width <= 0:
        return 0.0
    mid_x = page_width / 2.0
    tol = page_width * tolerance_ratio
    centered = sum(1 for ln in lines if abs(ln.bbox.cx - mid_x) <= tol)
    return centered / len(lines)


def should_preserve_page_as_image(
    pil_img: Optional[Image.Image],
    lines: list[TextLine],
    page_width: float,
    page_height: float,
    body_font_size: float,
    page_index: int = 0,
    font_ratio_threshold: float = 1.65,
    max_display_lines: int = 12,
    center_ratio_threshold: float = 0.85,
    min_line_height_ratio: float = 0.025,
) -> tuple[bool, str]:
    """Decide whether a non-cover PDF page should be preserved as a full-page image.

    Detects:
    - Solid dark/stylized background pages (e.g., dramatic quote/back-cover pages)
    - Pages with a full 4-sided decorative/box border design
    - Sparse centered display pages with very large typography (e.g., half-title, title, chapter dividers)
    """
    if page_index == 0:
        return False, ""

    if pil_img is not None:
        gray = pil_img.convert("L") if pil_img.mode != "L" else pil_img
        # Dark backgrounds with normal/small text must still be OCR'd as text;
        # only check 4-sided borders on light/non-dark pages to avoid false positives.
        if not is_dark_background(gray) and has_outer_box_border(gray):
            return True, "bordered_design"

    non_empty_lines = [ln for ln in lines if ln.text.strip()]
    if not non_empty_lines or page_width <= 0 or page_height <= 0:
        return False, ""

    line_count = len(non_empty_lines)
    max_h_ratio = max((ln.bbox.height / page_height for ln in non_empty_lines if ln.bbox.height > 0), default=0.0)
    max_font = max((ln.font_size for ln in non_empty_lines), default=0.0)
    center_ratio = compute_line_centering_ratio(non_empty_lines, page_width)

    is_large_font = (body_font_size > 0 and max_font >= body_font_size * font_ratio_threshold)
    is_tall_line = max_h_ratio >= min_line_height_ratio

    if line_count <= max_display_lines and center_ratio >= center_ratio_threshold and (is_tall_line or is_large_font):
        return True, "large_centered_display"

    if line_count <= (max_display_lines + 3) and body_font_size > 0 and max_font >= body_font_size * (font_ratio_threshold + 0.35):
        return True, "very_large_title_font"

    return False, ""


_NON_LATIN_FONT_HINTS = (
    "kfgqpc",
    "uthman",
    "qcf_",
    "arabic",
    "amiri",
    "scheherazade",
    "lateef",
    "lpmq",
    "traditionalarab",
    "arabtype",
    "simplifiedarab",
    "naskh",
    "nastaliq",
    "me_quran",
    "al_qalam",
    "pdms",
    "hafs",
    "warsh",
    "rizqu",
    "decotype",
    "noto sans arabic",
    "noto naskh",
    "cjk",
    "hiragana",
    "katakana",
    "hangul",
    "devanagari",
    "thai",
    "hebrew",
    "mangal",
    "nirmala",
)


def is_non_latin_line(line: TextLine) -> bool:
    """Return True if a line uses non-Latin scripts (e.g. Arabic, Hebrew, CJK, Devanagari, Thai) or known non-Latin fonts."""
    import unicodedata

    for fname in getattr(line, "font_names", ()) or ():
        fl = fname.lower()
        if any(hint in fl for hint in _NON_LATIN_FONT_HINTS):
            return True

    txt = line.text or ""
    for ch in txt:
        cp = ord(ch)
        if (
            0x0590 <= cp <= 0x05FF  # Hebrew
            or 0x0600 <= cp <= 0x06FF  # Arabic
            or 0x0750 <= cp <= 0x077F  # Arabic Supplement
            or 0x08A0 <= cp <= 0x08FF  # Arabic Extended-A
            or 0x0900 <= cp <= 0x0DFF  # Indic / Devanagari / Bengali / etc.
            or 0x0E00 <= cp <= 0x0E7F  # Thai
            or 0x0400 <= cp <= 0x04FF  # Cyrillic
            or 0x0370 <= cp <= 0x03FF  # Greek
            or 0x3000 <= cp <= 0x30FF  # CJK symbols, Hiragana, Katakana
            or 0x3400 <= cp <= 0x4DBF  # CJK Extension A
            or 0x4E00 <= cp <= 0x9FFF  # CJK Unified Ideographs
            or 0xAC00 <= cp <= 0xD7AF  # Hangul
            or 0xE000 <= cp <= 0xF8FF  # Private Use Area (legacy Quranic fonts)
            or 0xFB50 <= cp <= 0xFDFF  # Arabic Presentation Forms-A
            or 0xFE70 <= cp <= 0xFEFF  # Arabic Presentation Forms-B
        ):
            return True
        if ch.isalpha():
            name = unicodedata.name(ch, "")
            if name and "LATIN" not in name:
                return True
    return False


def is_center_aligned_line(
    line: TextLine,
    page_width: float,
    page_height: float,
    body_left: float,
    body_right: float,
) -> bool:
    """Return True if a line is horizontally centered on the page (excluding full-width body lines and margin page numbers)."""
    import re as _re

    txt = (line.text or "").strip()
    if not txt or page_width <= 0 or page_height <= 0:
        return False

    # Exclude lone page numbers inside top or bottom margin bands.
    if (line.bbox.y0 < page_height * 0.11 or line.bbox.y1 > page_height * 0.89):
        compact = _re.sub(r"[^A-Za-z0-9]", "", txt)
        if compact.isdigit() and len(compact) <= 5:
            return False
        if _re.fullmatch(r"[IVXLCDMivxlcdm]+", compact) and len(compact) <= 6:
            return False

    line_w = line.bbox.width
    body_w = max(1.0, body_right - body_left)

    # Full-width or nearly full-width justified lines are not considered centered display blocks.
    if line_w >= page_width * 0.80 or (body_w >= page_width * 0.50 and line_w >= body_w * 0.88):
        return False

    left_gap = max(0.0, line.bbox.x0)
    right_gap = max(0.0, page_width - line.bbox.x1)
    if min(left_gap, right_gap) < max(6.0, page_width * 0.02):
        return False

    page_center = page_width / 2.0
    body_center = (body_left + body_right) / 2.0
    centered_to_page = abs(line.bbox.cx - page_center) <= max(10.0, page_width * 0.045)
    centered_to_body = abs(line.bbox.cx - body_center) <= max(10.0, page_width * 0.040)
    balanced_gaps = abs(left_gap - right_gap) <= max(16.0, page_width * 0.06)

    return balanced_gaps and (centered_to_page or centered_to_body)


def estimate_body_horizontal_bounds(lines: list[TextLine], page_width: float) -> tuple[float, float]:
    """Estimate typical left/right horizontal bounds of normal body text on a page."""
    wide_lines = [ln for ln in lines if page_width > 0 and ln.bbox.width >= page_width * 0.52]
    if wide_lines:
        left = min(ln.bbox.x0 for ln in wide_lines)
        right = max(ln.bbox.x1 for ln in wide_lines)
        if right > left:
            return left, right
    return page_width * 0.12, page_width * 0.88




def is_garbled_ocr_line(line: TextLine, body_font_size: float = 0.0) -> bool:
    """Return True if an OCR line looks like misread non-Latin script (e.g. Arabic read by eng+ind Tesseract).

    When Tesseract (eng+ind) scans Arabic text on a PDF without a text layer, it emits
    ASCII gibberish with very low per-line confidence (typically 20-58%) and often taller
    bounding boxes, mixed-case/digit-glued tokens, or vowel-less fragments.
    """
    import re as _re

    if getattr(line, "source", "") != "ocr":
        return False

    txt = (line.text or "").strip()
    if not txt:
        return False

    conf = float(getattr(line, "confidence", 100.0))

    # Very low OCR confidence on a scanned page strongly indicates non-Latin script (Arabic, etc.)
    if conf < 62.0:
        return True

    # Borderline confidence (62-75%): confirm with gibberish token heuristics.
    if conf < 75.0:
        tokens = txt.split()
        if not tokens:
            return False
        noise_sym_re = _re.compile(r"[°\]\[\|{}~^%=<>+@$\\/#*]")
        digit_glue_re = _re.compile(r"(?:[A-Za-z]\d|\d[A-Za-z])")
        mixed_case_re = _re.compile(r"[a-z][A-Z]")
        roman_re = _re.compile(r"^[IVXLCDM]+$")
        suspicious = 0
        for tok in tokens:
            core = tok.strip(".,:;!?\"'“”‘’()-–—")
            if not core:
                continue
            if (
                noise_sym_re.search(core)
                or digit_glue_re.search(core)
                or mixed_case_re.search(core)
            ):
                suspicious += 1
                continue
            if core.isalpha() and len(core) >= 2 and not roman_re.match(core):
                if not any(c in "aeiouAEIOU" for c in core):
                    suspicious += 1
                    continue
        if suspicious >= 2 or (len(tokens) <= 4 and suspicious >= 1):
            return True

    return False


def group_lines_for_image_crop(
    lines: list[TextLine],
    page_width: float,
    page_height: float,
    non_latin_as_image: bool = False,
    center_align_as_image: bool = False,
    pad_x: float = 4.0,
    pad_y: float = 3.0,
    body_font_size: float = 0.0,
) -> tuple[list[TextLine], list[tuple[str, tuple[float, float, float, float], list[TextLine]]]]:
    """Partition page lines into kept text lines and grouped (kind, bbox_tuple, lines) blocks to crop as images."""
    if not lines or (not non_latin_as_image and not center_align_as_image):
        return list(lines), []

    body_left, body_right = estimate_body_horizontal_bounds(lines, page_width)
    kept_lines: list[TextLine] = []
    crop_groups: list[tuple[str, list[TextLine]]] = []
    prev_crop_kind: Optional[str] = None

    for ln in sorted(lines, key=lambda l: (l.bbox.y0, l.bbox.x0)):
        kind: Optional[str] = None
        if non_latin_as_image and (is_non_latin_line(ln) or is_garbled_ocr_line(ln, body_font_size=body_font_size)):
            kind = "non_latin"
        elif center_align_as_image and is_center_aligned_line(ln, page_width, page_height, body_left, body_right):
            kind = "center"

        if kind is None:
            kept_lines.append(ln)
            prev_crop_kind = None
            continue

        if crop_groups and prev_crop_kind == kind:
            prev_ln = crop_groups[-1][1][-1]
            v_gap = ln.bbox.y0 - prev_ln.bbox.y1
            max_gap = max(24.0, max(prev_ln.font_size, ln.font_size) * 2.1)
            if v_gap <= max_gap:
                crop_groups[-1][1].append(ln)
                continue

        crop_groups.append((kind, [ln]))
        prev_crop_kind = kind

    merged_blocks: list[tuple[str, tuple[float, float, float, float], list[TextLine]]] = []
    for kind, grp in crop_groups:
        # Use slightly more vertical padding for non-Latin blocks so Arabic harakat/diacritics are never clipped.
        eff_pad_y = max(pad_y, 6.0) if kind == "non_latin" else pad_y
        eff_pad_x = max(pad_x, 5.0) if kind == "non_latin" else pad_x
        x0 = max(0.0, min(l.bbox.x0 for l in grp) - eff_pad_x)
        y0 = max(0.0, min(l.bbox.y0 for l in grp) - eff_pad_y)
        x1 = min(page_width, max(l.bbox.x1 for l in grp) + eff_pad_x)
        y1 = min(page_height, max(l.bbox.y1 for l in grp) + eff_pad_y)
        if x1 > x0 + 2.0 and y1 > y0 + 2.0:
            merged_blocks.append((kind, (x0, y0, x1, y1), grp))
        else:
            kept_lines.extend(grp)

    kept_lines.sort(key=lambda l: (l.bbox.y0, l.bbox.x0))
    return kept_lines, merged_blocks


def expand_crop_box_to_ink(
    gray_img: Image.Image,
    crop_box: tuple[int, int, int, int],
    min_y_limit: int = 0,
    max_y_limit: Optional[int] = None,
    max_expand_y: int = 85,
    max_expand_x: int = 85,
    ink_threshold: int = 215,
    gap_y: int = 6,
    gap_x: int = 8,
    margin_px: int = 6,
) -> tuple[int, int, int, int]:
    """Expand a pixel crop box outward until hitting clean whitespace so Arabic glyphs/harakat are never clipped.

    Stops cleanly before ``min_y_limit`` / ``max_y_limit`` so adjacent kept Latin text lines are not absorbed.
    """
    w, h = gray_img.size
    if w <= 0 or h <= 0:
        return crop_box

    x0, y0, x1, y1 = crop_box
    x0 = max(0, min(w - 1, int(x0)))
    y0 = max(0, min(h - 1, int(y0)))
    x1 = max(x0 + 1, min(w, int(x1)))
    y1 = max(y0 + 1, min(h, int(y1)))

    top_bound = max(0, min(y0, int(min_y_limit)))
    bot_bound = min(h, max(y1, int(max_y_limit) if max_y_limit is not None else h))

    # Fast pixel access via PIL load()
    px = gray_img.load()

    def _row_has_ink(yy: int, lx: int, rx: int) -> bool:
        for xx in range(lx, rx):
            if px[xx, yy] < ink_threshold:
                return True
        return False

    def _col_has_ink(xx: int, ty: int, by: int) -> bool:
        for yy in range(ty, by):
            if px[xx, yy] < ink_threshold:
                return True
        return False

    # Do a couple of small horizontal-then-vertical passes so missed edge letters and
    # descenders/ascenders both pull the box out cleanly.
    for _pass in range(2):
        # Expand LEFT
        left_limit = max(0, x0 - max_expand_x)
        white_run = 0
        last_ink_x = x0
        for xx in range(x0 - 1, left_limit - 1, -1):
            if _col_has_ink(xx, y0, y1):
                last_ink_x = xx
                white_run = 0
            else:
                white_run += 1
                if white_run >= gap_x:
                    break
        x0 = last_ink_x

        # Expand RIGHT
        right_limit = min(w, x1 + max_expand_x)
        white_run = 0
        last_ink_x = x1
        for xx in range(x1, right_limit):
            if _col_has_ink(xx, y0, y1):
                last_ink_x = xx + 1
                white_run = 0
            else:
                white_run += 1
                if white_run >= gap_x:
                    break
        x1 = last_ink_x

        # Expand UP
        up_limit = max(top_bound, y0 - max_expand_y)
        white_run = 0
        last_ink_y = y0
        for yy in range(y0 - 1, up_limit - 1, -1):
            if _row_has_ink(yy, x0, x1):
                last_ink_y = yy
                white_run = 0
            else:
                white_run += 1
                if white_run >= gap_y:
                    break
        y0 = last_ink_y

        # Expand DOWN
        dn_limit = min(bot_bound, y1 + max_expand_y)
        white_run = 0
        last_ink_y = y1
        for yy in range(y1, dn_limit):
            if _row_has_ink(yy, x0, x1):
                last_ink_y = yy + 1
                white_run = 0
            else:
                white_run += 1
                if white_run >= gap_y:
                    break
        y1 = last_ink_y

    # Add breathing margin without crossing neighbor text limits.
    x0 = max(0, x0 - margin_px)
    x1 = min(w, x1 + margin_px)
    y0 = max(top_bound, y0 - margin_px)
    y1 = min(bot_bound, y1 + margin_px)
    return (x0, y0, x1, y1)
