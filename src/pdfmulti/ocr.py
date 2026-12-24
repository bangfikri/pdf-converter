"""Tesseract OCR backend with image masking, visual row regrouping, noise filtering, and fallback."""

from __future__ import annotations

import logging
import os
import re
import shutil
import statistics
from typing import Optional

from PIL import Image, ImageDraw, ImageOps, ImageStat

from .models import BBox, TextLine

try:
    import pytesseract
    from pytesseract import Output
except ImportError:  # pragma: no cover
    pytesseract = None
    Output = None

_LINE_ART_CHARS = set("|\\/_`~—―=[]{}<>©®°§•·'‘’")
_STRONG_LINE_ART_CHARS = set("|\\_—―[]{}©®°§‘’")
_SPEAKER_AFTER_NOISE_RE = re.compile(
    r"^(.+?)\s+([A-ZÀ-Ý][A-Za-zÀ-ÿ0-9.'\-]*(?:\s+[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ0-9.'\-]*){0,2}\s*[:：]\s*.+)$"
)
_REAL_WORD_4_RE = re.compile(r"[A-Za-zÀ-ÿ]{4,}")
_REAL_WORD_5_RE = re.compile(r"[A-Za-zÀ-ÿ]{5,}")
_DIALOGUE_PREFIX_RE = re.compile(
    r"^[A-Za-zÀ-Ý][A-Za-zÀ-ÿ0-9.'\-]*(?:\s+[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ0-9.'\-]*){0,3}(?:\s+[:：]\s*|\s*[:：]\s+).+"
)
_EM_DASH_WORD_RE = re.compile(r"^[—―–]\s*[A-Za-zÀ-ÿ]{3,}")


def is_diagram_noise_line(text: str) -> bool:
    """Return True if an OCR line is overwhelmingly diagram/icon line-art garbage.

    Protects real sentences, dialogue turns, em-dash narrative interjections,
    and ordinary math equations.
    """
    stripped = text.strip()
    if not stripped:
        return True
    # Protect dialogue turns and em-dash narrative prose.
    if _DIALOGUE_PREFIX_RE.match(stripped) or _EM_DASH_WORD_RE.match(stripped):
        return False
    # Pure separator line like "———" or "======" is not content garbage if kept
    # explicitly, so we allow clean pure em-dash dividers while filtering mixed noise.
    if re.fullmatch(r"[—–―]{3,}", stripped):
        return False

    non_space = [ch for ch in stripped if not ch.isspace()]
    if not non_space:
        return True
    art_count = sum(1 for ch in non_space if ch in _LINE_ART_CHARS)
    strong_art_count = sum(1 for ch in non_space if ch in _STRONG_LINE_ART_CHARS)
    art_ratio = art_count / len(non_space)
    long_words = _REAL_WORD_4_RE.findall(stripped)
    tokens = stripped.split()

    # Protect math formulas that lack strong line-art characters (e.g. "E = 1/2 * m * v^2").
    if strong_art_count == 0 and "=" in stripped and re.search(r"[0-9a-zA-Z]", stripped):
        return False

    # Case 1: Heavy line-art symbol density with fewer than 2 real 4+ letter words.
    if art_count >= 2 and art_ratio >= 0.30 and len(long_words) < 2:
        return True

    # Case 2: Fragmented 1-2 char OCR debris containing diagram characters.
    short_tokens = [tok for tok in tokens if len(tok) <= 2]
    if (
        len(tokens) >= 4
        and len(short_tokens) >= 4
        and (len(short_tokens) / len(tokens)) >= 0.70
        and art_count >= 2
        and not _REAL_WORD_5_RE.search(stripped)
    ):
        return True

    return False


def strip_leading_diagram_noise(text: str) -> str:
    """Strip diagram OCR debris glued immediately before a valid dialogue speaker label.

    Example: ``X © E ] = v = - Kurihara : Ya, kau benar.`` -> ``Kurihara : Ya, kau benar.``
    """
    m = _SPEAKER_AFTER_NOISE_RE.match(text.strip())
    if not m:
        return text
    prefix, rest = m.group(1).strip(), m.group(2).strip()
    non_space = [ch for ch in prefix if not ch.isspace()]
    if not non_space:
        return text
    art_count = sum(1 for ch in non_space if ch in _LINE_ART_CHARS)
    if art_count >= 2 and not _REAL_WORD_4_RE.search(prefix):
        return rest
    return text


def mask_image_regions(
    image: Image.Image,
    exclude_bboxes: list[BBox],
    page_width_pts: float,
    page_height_pts: float,
    padding_px: int = 2,
) -> Image.Image:
    """Return a copy of ``image`` with all ``exclude_bboxes`` painted solid white."""
    if not exclude_bboxes or page_width_pts <= 0 or page_height_pts <= 0:
        return image
    masked = image.copy()
    draw = ImageDraw.Draw(masked)
    img_w, img_h = masked.size
    sx = img_w / float(page_width_pts)
    sy = img_h / float(page_height_pts)
    fill_color = 255 if masked.mode == "L" else (255, 255, 255)
    for bb in exclude_bboxes:
        x0 = max(0, int(bb.x0 * sx) - padding_px)
        y0 = max(0, int(bb.y0 * sy) - padding_px)
        x1 = min(img_w, int(bb.x1 * sx) + padding_px)
        y1 = min(img_h, int(bb.y1 * sy) + padding_px)
        if x1 > x0 and y1 > y0:
            draw.rectangle([x0, y0, x1, y1], fill=fill_color)
    return masked


def group_ocr_words_into_visual_lines(
    words: list[dict],
    img_width: float,
    scale_x: float,
    scale_y: float,
    page_index: int = 0,
    filter_noise: bool = True,
) -> list[TextLine]:
    """Regroup OCR words by visual horizontal row so hanging-indent labels stay aligned.

    Tesseract's default block segmentation (--psm 3) frequently splits a narrow
    left speaker column (e.g. ``Aku``, ``Kurihara``) into separate blocks from
    ``: dialogue text``. Sorting by block or raw ``y0`` then interleaves speaker
    names into the wrong sentence. Grouping by vertical center tolerance and
    sorting left-to-right by ``x0`` restores exact reading order.
    """
    if not words:
        return []

    sorted_words = sorted(words, key=lambda w: ((w["top"] + w["bottom"]) / 2.0, w["left"]))
    rows: list[dict] = []

    for w in sorted_words:
        yc = (w["top"] + w["bottom"]) / 2.0
        h = max(6.0, w["bottom"] - w["top"])
        placed = False
        for row in rows:
            row_yc = row["y_sum"] / row["count"]
            row_h = max(row["h_max"], h)
            if abs(yc - row_yc) <= max(row_h * 0.55, 6.0):
                row["words"].append(w)
                row["y_sum"] += yc
                row["count"] += 1
                row["h_max"] = row_h
                placed = True
                break
        if not placed:
            rows.append({"words": [w], "y_sum": yc, "count": 1, "h_max": h})

    # Detect whether the page looks like a true 2-column prose layout (as opposed to
    # a hanging-indent dialogue layout where right chunks start with ':' / '：').
    gutter_threshold = max(40.0, img_width * 0.08)
    wide_gap_rows = 0
    dialogue_gap_rows = 0
    for row in rows:
        ws = sorted(row["words"], key=lambda t: t["left"])
        for idx in range(len(ws) - 1):
            gap = ws[idx + 1]["left"] - ws[idx]["right"]
            if gap > gutter_threshold:
                wide_gap_rows += 1
                left_count = idx + 1
                right_first = ws[idx + 1]["word"]
                if left_count <= 4 and right_first.startswith((":", "：")):
                    dialogue_gap_rows += 1
                break

    preserve_side_by_side = wide_gap_rows >= 4 and dialogue_gap_rows == 0

    lines: list[TextLine] = []
    for row in rows:
        ws = sorted(row["words"], key=lambda t: t["left"])
        if preserve_side_by_side:
            segments: list[list[dict]] = [[ws[0]]]
            for w in ws[1:]:
                if w["left"] - segments[-1][-1]["right"] > gutter_threshold:
                    segments.append([w])
                else:
                    segments[-1].append(w)
        else:
            segments = [ws]

        for seg in segments:
            text = " ".join(w["word"] for w in seg).strip()
            if not text:
                continue
            if filter_noise:
                text = strip_leading_diagram_noise(text)
                if is_diagram_noise_line(text):
                    continue
            x0 = min(w["left"] for w in seg) * scale_x
            y0 = min(w["top"] for w in seg) * scale_y
            x1 = max(w["right"] for w in seg) * scale_x
            y1 = max(w["bottom"] for w in seg) * scale_y
            line_h = max(6.0, y1 - y0)
            line_conf = statistics.mean(w["conf"] for w in seg)
            lines.append(
                TextLine(
                    text=text,
                    bbox=BBox(x0=x0, y0=y0, x1=x1, y1=y1),
                    font_size=round(line_h * 0.85, 2),
                    source="ocr",
                    confidence=line_conf,
                    page_index=page_index,
                )
            )

    lines.sort(key=lambda ln: (ln.bbox.y0, ln.bbox.x0))
    return lines


class OCREngine:
    """Runs Tesseract OCR on rendered page images with bounding boxes."""

    def __init__(
        self,
        languages: str = "eng+ind",
        min_confidence: float = 40.0,
        psm: int = 3,
        oem: int = 3,
        mask_embedded_images: bool = True,
        filter_diagram_noise: bool = True,
        logger: Optional[logging.Logger] = None,
    ):
        self.languages = languages
        self.min_confidence = min_confidence
        self.psm = psm
        self.oem = oem
        self.mask_embedded_images = mask_embedded_images
        self.filter_diagram_noise = filter_diagram_noise
        self.logger = logger or logging.getLogger("pdfmulti.ocr")

    def is_available(self) -> bool:
        return pytesseract is not None and shutil.which("tesseract") is not None

    def available_languages(self) -> set[str]:
        if not self.is_available():
            return set()
        try:
            return set(pytesseract.get_languages(config=""))
        except Exception:
            return set()

    def resolve_languages(self) -> str:
        """Select requested languages that are actually installed (strictly validated)."""
        safe_lang = self.languages.strip() if re.fullmatch(r"[a-zA-Z]{2,4}(?:\+[a-zA-Z]{2,4})*", self.languages.strip()) else "eng+ind"
        installed = self.available_languages()
        if not installed:
            return safe_lang
        requested = [lang.strip() for lang in safe_lang.split("+") if lang.strip()]
        matched = [lang for lang in requested if lang in installed]
        if matched:
            if len(matched) < len(requested):
                missing = [lang for lang in requested if lang not in installed]
                self.logger.warning(
                    "Bahasa OCR tidak terpasang: %s. Menggunakan: %s",
                    ", ".join(missing),
                    "+".join(matched),
                )
            return "+".join(matched)
        if "eng" in installed:
            self.logger.warning(
                "Bahasa OCR '%s' tidak tersedia; fallback ke 'eng'.",
                safe_lang,
            )
            return "eng"
        fallback = sorted(installed - {"osd"})
        return fallback[0] if fallback else "eng"

    def run_on_image(
        self,
        image: Image.Image,
        page_width_pts: float,
        page_height_pts: float,
        page_index: int = 0,
        exclude_bboxes: Optional[list[BBox]] = None,
    ) -> tuple[list[TextLine], float, bool]:
        """Run OCR and return (lines, avg_confidence, succeeded)."""
        if not self.is_available():
            self.logger.warning("Tesseract OCR tidak tersedia di sistem.")
            return [], 0.0, False

        lang = self.resolve_languages()
        config = f"--psm {self.psm} --oem {self.oem}"
        gray = image if image.mode == "L" else image.convert("L")
        img_w, img_h = gray.size
        if img_w <= 0 or img_h <= 0:
            return [], 0.0, False

        # Invert dark-background pages (white text on dark/black) so Tesseract reads them accurately.
        thumb = gray.resize((120, 180), Image.Resampling.BILINEAR)
        if float(ImageStat.Stat(thumb).median[0]) < 100.0:
            gray = ImageOps.invert(gray)

        if self.mask_embedded_images and exclude_bboxes:
            gray = mask_image_regions(
                gray,
                exclude_bboxes=exclude_bboxes,
                page_width_pts=page_width_pts,
                page_height_pts=page_height_pts,
                padding_px=2,
            )

        scale_x = page_width_pts / float(img_w)
        scale_y = page_height_pts / float(img_h)

        # Prevent Tesseract OpenMP thread oversubscription when multiple PDFs run in parallel.
        os.environ.setdefault("OMP_THREAD_LIMIT", "1")
        ocr_timeout = max(5, int(getattr(self, "timeout_seconds", 60) or 60))

        try:
            data = pytesseract.image_to_data(
                gray,
                lang=lang,
                config=config,
                output_type=Output.DICT,
                timeout=ocr_timeout,
            )
        except RuntimeError as exc:
            self.logger.warning(
                "OCR timeout/gagal (>%ds) pada halaman %d (%s); memakai fallback gambar.",
                ocr_timeout,
                page_index + 1,
                exc,
            )
            return [], 0.0, False
        except Exception as exc:
            self.logger.error("OCR gagal pada halaman %d: %s", page_index + 1, exc)
            return [], 0.0, False

        words: list[dict] = []
        all_confs: list[float] = []
        n_items = len(data.get("text", []))

        for i in range(n_items):
            word = (data["text"][i] or "").strip()
            if not word:
                continue
            try:
                conf = float(data["conf"][i])
            except (ValueError, TypeError):
                conf = -1.0
            if conf >= 0:
                all_confs.append(conf)
            words.append(
                {
                    "word": word,
                    "left": float(data["left"][i]),
                    "top": float(data["top"][i]),
                    "right": float(data["left"][i]) + float(data["width"][i]),
                    "bottom": float(data["top"][i]) + float(data["height"][i]),
                    "conf": max(conf, 0.0),
                }
            )

        if not words:
            return [], 0.0, False

        avg_conf = statistics.mean(all_confs) if all_confs else 0.0
        lines = group_ocr_words_into_visual_lines(
            words=words,
            img_width=float(img_w),
            scale_x=scale_x,
            scale_y=scale_y,
            page_index=page_index,
            filter_noise=self.filter_diagram_noise,
        )

        total_chars = sum(len(ln.text.strip()) for ln in lines)
        succeeded = total_chars >= 10 and avg_conf >= self.min_confidence
        if not succeeded:
            self.logger.warning(
                "Kualitas OCR halaman %d di bawah ambang (chars=%d, conf=%.1f < %.1f).",
                page_index + 1,
                total_chars,
                avg_conf,
                self.min_confidence,
            )
        return lines, avg_conf, succeeded
