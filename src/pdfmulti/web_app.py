"""Lightweight FastAPI web server and PWA backend for Universal PDF Multi-Format Ebook Converter."""

import argparse
import asyncio
import hashlib
import io
import json
import logging
import os
import re
import shutil
import socket
import subprocess
import threading
import time
import uuid
import posixpath
import xml.etree.ElementTree as ET
import zipfile
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
import secrets
from typing import Any, Optional

from PIL import Image

from .config import ConfigManager
from .engine import SUPPORTED_FORMATS, ConversionEngine
from .epub_editor import extract_epub_cover, extract_epub_font_settings, update_epub
from .page_layout import parse_page_selection
from .pdf_editor import edit_pdf_bytes, inspect_pdf_bytes, render_pdf_page_preview_bytes
from .logger import setup_logger

STATIC_DIR = Path(__file__).resolve().parent / "web_static"
DEFAULT_JOBS_DIR = Path(__file__).resolve().parents[2] / "output" / "_web_jobs"


def resolve_jobs_dir(jobs_dir: Optional[Any] = None) -> Path:
    """Resolve the active web jobs directory from explicit arg, WEB_JOBS_DIR env, or default."""
    raw = jobs_dir if jobs_dir is not None and str(jobs_dir).strip() else os.environ.get("WEB_JOBS_DIR", "")
    if raw and str(raw).strip():
        return Path(str(raw).strip()).expanduser().resolve()
    return DEFAULT_JOBS_DIR.resolve()


def _low_memory_mode() -> bool:
    setting = os.environ.get("WEB_LOW_MEMORY")
    if setting is not None:
        return setting.strip().lower() in ("1", "true", "yes", "on")
    try:
        return Path("/proc/device-tree/model").read_bytes().startswith(b"Raspberry Pi 3 ")
    except OSError:
        return False


LOW_MEMORY = _low_memory_mode()
MAX_RENDER_PIXELS = 5_000_000 if LOW_MEMORY else 16_000_000
MAX_PAGE_ENTRIES = 10_000
MAX_OPTIONS_BYTES = 32 * 1024
MAX_PENDING_JOBS = max(1, int(os.environ.get("WEB_MAX_PENDING_JOBS", "3" if LOW_MEMORY else "32")))
MAX_STORED_LOGS = 80
STATUS_SAVE_INTERVAL = 1.5 if LOW_MEMORY else 0.35
_JOB_ID_RE = re.compile(r"^[a-f0-9]{8,32}$")
_SESSION_COOKIE_NAME = "pdf2ebook_sid"
_SESSION_ID_RE = re.compile(r"^[a-f0-9]{24,64}$")
_OCR_LANG_RE = re.compile(r"^[a-zA-Z]{2,4}(?:\+[a-zA-Z]{2,4})*$")
_ALLOWED_COVER_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
DEFAULT_MAX_CONCURRENT_JOBS = int(os.environ.get("WEB_MAX_CONCURRENT_JOBS") or (1 if LOW_MEMORY else 4))
DEFAULT_JOB_TTL_SECONDS = int(os.environ.get("WEB_JOB_TTL_SECONDS", "3600") or "3600")
DEFAULT_CLEANUP_INTERVAL_SECONDS = 600
SESSION_SUBMIT_COOLDOWN_SECONDS = int(os.environ.get("WEB_SESSION_COOLDOWN_SECONDS", "60") or "60")
SESSION_MAX_ACTIVE_PDFS = int(os.environ.get("WEB_SESSION_MAX_ACTIVE_PDFS", "5") or "5")
SESSION_MAX_HISTORY_JOBS = int(os.environ.get("WEB_SESSION_MAX_HISTORY_JOBS", "10") or "10")
MAX_PDF_UPLOAD_BYTES = int(os.environ.get("WEB_MAX_PDF_BYTES", str(50 * 1024 * 1024)) or str(50 * 1024 * 1024))
MAX_TOTAL_UPLOAD_BYTES = int(os.environ.get("WEB_MAX_TOTAL_UPLOAD_BYTES", str(100 * 1024 * 1024)) or str(100 * 1024 * 1024))
MAX_COVER_UPLOAD_BYTES = int(os.environ.get("WEB_MAX_COVER_BYTES", str(10 * 1024 * 1024)) or str(10 * 1024 * 1024))
MAX_JOB_AUTO_RETRIES = int(os.environ.get("WEB_MAX_JOB_AUTO_RETRIES", "2") or "2")
PDF_EDIT_MAX_PER_MINUTE = int(os.environ.get("WEB_PDF_EDIT_MAX_PER_MIN", "30") or "30")
TRUSTED_PROXIES = {
    ip.strip()
    for ip in os.environ.get("WEB_TRUSTED_PROXIES", "127.0.0.1,::1").split(",")
    if ip.strip()
}
ALLOWED_ORIGINS = {
    o.strip().rstrip("/").lower()
    for o in os.environ.get("WEB_ALLOWED_ORIGINS", "").split(",")
    if o.strip()
}
_WEB_LOG = logging.getLogger("pdfmulti.web")
_APP_START_TIME = time.time()
SETTINGS_FILENAME = "_web_settings.json"
LAYOUT_SETTING_KEYS = (
    "image_only_pages",
    "exclude_pages",
    "ocr_languages",
    "batch_mode",
    "remove_blank_pages",
    "preserve_display_pages_as_image",
    "non_latin_as_image",
    "center_align_as_image",
    "format_dialogue",
    "preserve_font_styles",
    "toc_from_metadata_only",
    "remove_page_numbers",
    "separate_footnotes",
    "cover_from_first_page",
    "use_source_filename",
    "ocr_enabled",
    "extract_images",
    "continuous_flow",
    "footnote_font_ratio",
    "image_quality",
    "display_page_dpi",
    "display_page_font_ratio",
    "ocr_dpi",
    "min_ocr_confidence",
    "mask_embedded_images",
    "filter_diagram_noise",
    "optimize_images",
)


def safe_output_filename(name: str, fallback: str = "upload.pdf") -> str:
    """Strip directory traversal and unsafe characters from an uploaded filename."""
    cleaned = Path(name or "").name.strip()
    cleaned = re.sub(r"[^\w.\- ()]", "_", cleaned)
    cleaned = cleaned.strip(". ")
    return cleaned or fallback


def resolve_job_file(job_output_dir: Path, filename: str) -> Optional[Path]:
    """Safely resolve a downloadable file strictly inside ``job_output_dir``."""
    if not filename or "/" in filename or "\\" in filename or ".." in filename:
        return None
    root = job_output_dir.resolve()
    for candidate in root.rglob("*"):
        if candidate.is_file() and candidate.name == filename:
            try:
                candidate.resolve().relative_to(root)
                return candidate
            except ValueError:
                return None
    return None


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if "}" in tag else tag.lower()


def _parse_nav_ol(ol_elem: ET.Element, depth: int = 0) -> list[dict[str, Any]]:
    chapters: list[dict[str, Any]] = []
    for child in list(ol_elem):
        if _local_tag(child.tag) != "li":
            continue
        title = ""
        href = ""
        nested_ol: Optional[ET.Element] = None
        for sub in list(child):
            t = _local_tag(sub.tag)
            if t in ("a", "span") and not title:
                title = " ".join("".join(sub.itertext()).split())
                if t == "a":
                    href = sub.attrib.get("href", "")
            elif t == "ol":
                nested_ol = sub
        if title:
            chapters.append({"title": title, "href": href, "depth": depth})
        if nested_ol is not None:
            chapters.extend(_parse_nav_ol(nested_ol, depth + 1))
    return chapters


def _parse_ncx_navpoints(parent: ET.Element, depth: int = 0) -> list[dict[str, Any]]:
    chapters: list[dict[str, Any]] = []
    for child in list(parent):
        if _local_tag(child.tag) != "navpoint":
            continue
        title = ""
        href = ""
        for sub in list(child):
            t = _local_tag(sub.tag)
            if t == "navlabel":
                for txt in sub.iter():
                    if _local_tag(txt.tag) == "text":
                        title = " ".join("".join(txt.itertext()).split())
                        break
            elif t == "content":
                href = sub.attrib.get("src", "")
        if title:
            chapters.append({"title": title, "href": href, "depth": depth})
        chapters.extend(_parse_ncx_navpoints(child, depth + 1))
    return chapters


def inspect_output_file(file_path: Path, format_name: str = "") -> dict[str, Any]:
    """Read metadata and chapter TOC from an output file (full inspection for EPUB)."""
    ext = file_path.suffix.lower()
    fmt = (format_name or ext.lstrip(".")).lower()
    info: dict[str, Any] = {
        "filename": file_path.name,
        "format": fmt,
        "size_bytes": file_path.stat().st_size if file_path.exists() else 0,
        "supported": ext == ".epub",
        "metadata": {},
        "chapters": [],
        "xhtml_count": 0,
        "image_count": 0,
        "note": "",
    }
    if ext != ".epub" or not file_path.exists():
        info["note"] = "Inspeksi metadata & daftar chapter langsung tersedia untuk file EPUB."
        return info

    try:
        with zipfile.ZipFile(file_path, "r") as zf:
            names = zf.namelist()
            name_map = {n.lower(): n for n in names}
            info["xhtml_count"] = sum(1 for n in names if n.lower().endswith((".xhtml", ".html", ".htm")))
            info["image_count"] = sum(
                1 for n in names if n.lower().endswith((".jpg", ".jpeg", ".png", ".webp", ".gif", ".svg"))
            )

            opf_path = ""
            if "meta-inf/container.xml" in name_map:
                container_root = ET.fromstring(zf.read(name_map["meta-inf/container.xml"]))
                for elem in container_root.iter():
                    if _local_tag(elem.tag) == "rootfile" and elem.attrib.get("full-path"):
                        opf_path = elem.attrib["full-path"]
                        break
            if not opf_path:
                opf_path = next((n for n in names if n.lower().endswith(".opf")), "")

            metadata: dict[str, str] = {}
            nav_path = ""
            ncx_path = ""
            if opf_path and opf_path.lower() in name_map:
                real_opf = name_map[opf_path.lower()]
                opf_dir = posixpath.dirname(real_opf)
                opf_root = ET.fromstring(zf.read(real_opf))

                # Extract OPF Dublin Core metadata
                meta_keys = ("title", "creator", "language", "identifier", "publisher", "description", "date", "rights", "subject")
                for elem in opf_root.iter():
                    tag = _local_tag(elem.tag)
                    if tag in meta_keys:
                        val = " ".join("".join(elem.itertext()).split())
                        if val:
                            if tag in metadata and val not in metadata[tag]:
                                metadata[tag] = f"{metadata[tag]}, {val}"
                            elif tag not in metadata:
                                metadata[tag] = val
                    elif tag == "item":
                        href = elem.attrib.get("href", "")
                        props = elem.attrib.get("properties", "").split()
                        mtype = elem.attrib.get("media-type", "")
                        resolved = posixpath.normpath(posixpath.join(opf_dir, href)) if opf_dir else href
                        if "nav" in props and not nav_path:
                            nav_path = resolved
                        if (mtype == "application/x-dtbncx+xml" or href.lower().endswith(".ncx")) and not ncx_path:
                            ncx_path = resolved

            info["metadata"] = metadata

            chapters: list[dict[str, Any]] = []
            # Prefer EPUB 3 nav.xhtml
            if nav_path and nav_path.lower() in name_map:
                nav_root = ET.fromstring(zf.read(name_map[nav_path.lower()]))
                target_ol: Optional[ET.Element] = None
                for elem in nav_root.iter():
                    if _local_tag(elem.tag) == "nav":
                        epub_type = " ".join(
                            v for k, v in elem.attrib.items() if k.lower().endswith("type")
                        ).lower()
                        if "toc" in epub_type or target_ol is None:
                            for sub in elem.iter():
                                if _local_tag(sub.tag) == "ol":
                                    target_ol = sub
                                    break
                        if "toc" in epub_type and target_ol is not None:
                            break
                if target_ol is not None:
                    chapters = _parse_nav_ol(target_ol)

            # Fallback to toc.ncx
            if not chapters and ncx_path and ncx_path.lower() in name_map:
                ncx_root = ET.fromstring(zf.read(name_map[ncx_path.lower()]))
                for elem in ncx_root.iter():
                    if _local_tag(elem.tag) == "navmap":
                        chapters = _parse_ncx_navpoints(elem)
                        break

            info["chapters"] = chapters
    except Exception:
        info["note"] = "Gagal membaca isi EPUB."
    return info


def _as_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    if isinstance(value, (int, float)):
        return bool(value)
    return default


def _as_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _as_float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError, OverflowError):
        return default


def parse_formats_option(raw_formats: Any) -> list[str]:
    """Normalize selected output formats from list or comma-separated string."""
    if isinstance(raw_formats, str):
        items = [p.strip().lower() for p in raw_formats.split(",") if p.strip()]
    elif isinstance(raw_formats, (list, tuple, set)):
        items = [str(p).strip().lower() for p in raw_formats if str(p).strip()]
    else:
        items = ["epub"]

    if "all" in items:
        return list(SUPPORTED_FORMATS)

    valid = [f for f in items if f in SUPPORTED_FORMATS]
    # Deduplicate preserving order
    seen: set[str] = set()
    ordered: list[str] = []
    for fmt in valid:
        if fmt not in seen:
            seen.add(fmt)
            ordered.append(fmt)
    return ordered or ["epub"]


def sanitize_ocr_languages(raw: Any, default: str = "eng+ind") -> str:
    """Validate OCR language specification to prevent unexpected CLI arguments."""
    cleaned = str(raw or "").strip()
    if cleaned and _OCR_LANG_RE.match(cleaned):
        return cleaned
    return default


def _validate_web_options(options: dict[str, Any]) -> None:
    # Reject non-finite numbers and unpaired surrogates before storing options.
    json.dumps(options, allow_nan=False, ensure_ascii=False).encode("utf-8")
    for key in ("image_only_pages", "exclude_pages"):
        parse_page_selection(options.get(key), max_entries=MAX_PAGE_ENTRIES)


def build_config_overrides_from_options(
    options: dict[str, Any],
    external_cover_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Map Web UI form options into ``ConfigManager`` override dictionary."""
    overrides: dict[str, Any] = {
        "general": {
            "use_metadata_title_filename": not _as_bool(options.get("use_source_filename"), False),
            "organize_by_format": True,
            "max_render_pixels": MAX_RENDER_PIXELS,
        },
        "epub": {
            "continuous_flow": _as_bool(options.get("continuous_flow"), True),
            "format_dialogue": _as_bool(options.get("format_dialogue"), True),
            "preserve_font_styles": _as_bool(options.get("preserve_font_styles"), True),
            "toc_from_metadata_only": _as_bool(options.get("toc_from_metadata_only"), True),
            "use_headings": not _as_bool(options.get("toc_from_metadata_only"), True),
            "remove_page_numbers": _as_bool(options.get("remove_page_numbers"), True),
            "remove_blank_pages": _as_bool(options.get("remove_blank_pages"), True),
            "separate_footnotes": _as_bool(options.get("separate_footnotes"), True),
            "footnote_font_ratio": _as_float(options.get("footnote_font_ratio"), 0.82),
            "extract_images": _as_bool(options.get("extract_images"), True),
            "optimize_images": _as_bool(options.get("optimize_images"), True),
            "image_quality": _as_int(options.get("image_quality"), 82),
            "cover_from_first_page": _as_bool(options.get("cover_from_first_page"), True),
            "preserve_display_pages_as_image": _as_bool(options.get("preserve_display_pages_as_image"), True),
            "non_latin_as_image": _as_bool(options.get("non_latin_as_image"), False),
            "center_align_as_image": _as_bool(options.get("center_align_as_image"), False),
            "display_page_font_ratio": _as_float(options.get("display_page_font_ratio"), 1.65),
            "display_page_dpi": _as_int(options.get("display_page_dpi"), 180),
            "image_only_pages": options.get("image_only_pages", ""),
            "exclude_pages": options.get("exclude_pages", ""),
            "cover_image_path": str(external_cover_path) if external_cover_path else "",
        },
        "ocr": {
            "enabled": _as_bool(options.get("ocr_enabled"), True),
            "languages": sanitize_ocr_languages(options.get("ocr_languages"), default="eng+ind"),
            "dpi": _as_int(options.get("ocr_dpi"), 300),
            "min_ocr_confidence": _as_float(options.get("min_ocr_confidence"), 40.0),
            "mask_embedded_images": _as_bool(options.get("mask_embedded_images"), True),
            "filter_diagram_noise": _as_bool(options.get("filter_diagram_noise"), True),
        },
    }
    return overrides


def compute_session_id(client_ip: str, user_agent: str) -> str:
    """Compute a deterministic session key from client IP and User-Agent."""
    ip = (client_ip or "unknown").strip().lower()
    ua = (user_agent or "unknown").strip()
    return hashlib.sha256(f"{ip}|{ua}".encode("utf-8")).hexdigest()[:24]


def get_trusted_client_ip(request: Any, trusted_proxies: Optional[set[str]] = None) -> str:
    """Resolve client IP, trusting forwarding headers only from explicitly trusted proxies."""
    proxies = TRUSTED_PROXIES if trusted_proxies is None else trusted_proxies
    headers = getattr(request, "headers", None) or {}
    peer_ip = ""
    if getattr(request, "client", None) and getattr(request.client, "host", None):
        peer_ip = str(request.client.host).strip()

    if peer_ip and peer_ip in proxies:
        cf_ip = headers.get("cf-connecting-ip", "")
        if cf_ip and cf_ip.strip():
            return cf_ip.strip()
        xff = headers.get("x-forwarded-for", "")
        if xff:
            first = xff.split(",")[0].strip()
            if first:
                return first
    return peer_ip or "unknown"


def get_request_session_id(request: Any) -> str:
    """Return session ID from request.state, opaque HttpOnly cookie, or proxy-aware IP+UA hash."""
    state = getattr(request, "state", None)
    state_sid = str(getattr(state, "session_id", "") or "").strip().lower()
    if state_sid and _SESSION_ID_RE.match(state_sid):
        return state_sid
    cookies = getattr(request, "cookies", None) or {}
    cookie_sid = str(cookies.get(_SESSION_COOKIE_NAME) or "").strip().lower()
    if cookie_sid and _SESSION_ID_RE.match(cookie_sid):
        return cookie_sid
    headers = getattr(request, "headers", None) or {}
    client_ip = get_trusted_client_ip(request)
    ua = headers.get("user-agent", "unknown")
    return compute_session_id(client_ip, ua)


class IpRateLimiter:
    """Lightweight in-memory per-IP sliding-window rate limiter with bounded memory."""

    def __init__(self, max_keys: int = 4096):
        self.max_keys = max(64, int(max_keys))
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def check(self, key: str, limit: int, window_seconds: float) -> Optional[int]:
        """Record an attempt if allowed; return retry-after seconds if blocked, else None."""
        if limit <= 0 or window_seconds <= 0:
            return None
        now = time.monotonic()
        cutoff = now - float(window_seconds)
        with self._lock:
            if len(self._hits) >= self.max_keys and key not in self._hits:
                # Evict oldest idle entries
                stale_keys = [k for k, dq in self._hits.items() if not dq or dq[-1] <= cutoff]
                for k in stale_keys:
                    self._hits.pop(k, None)
                if len(self._hits) >= self.max_keys:
                    oldest_key = next(iter(self._hits))
                    self._hits.pop(oldest_key, None)

            dq = self._hits.setdefault(key, deque())
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if len(dq) >= limit:
                retry_after = max(1, int(round(window_seconds - (now - dq[0]))))
                return retry_after
            dq.append(now)
            return None

    def peek_cooldown(self, key: str, cooldown_seconds: float) -> Optional[int]:
        """Return remaining cooldown seconds without recording a new attempt."""
        if cooldown_seconds <= 0:
            return None
        now = time.monotonic()
        with self._lock:
            dq = self._hits.get(key)
            if not dq:
                return None
            elapsed = now - dq[-1]
            if elapsed < cooldown_seconds:
                return max(1, int(round(cooldown_seconds - elapsed)))
            return None

    def mark(self, key: str, window_seconds: float = 120.0) -> None:
        now = time.monotonic()
        cutoff = now - float(window_seconds)
        with self._lock:
            dq = self._hits.setdefault(key, deque())
            while dq and dq[0] <= cutoff:
                dq.popleft()
            dq.append(now)


@dataclass
class JobRecord:
    """In-memory state of one background conversion job."""

    job_id: str
    job_dir: Path
    input_dir: Path
    output_dir: Path
    formats: list[str]
    options: dict[str, Any]
    external_cover_path: Optional[Path] = None
    status: str = "queued"  # queued | running | completed | failed
    stage: str = "Menunggu antrean..."
    current: int = 0
    total: int = 0
    progress_pct: int = 0
    error: str = ""
    cancel_requested: bool = False
    session_id: str = ""
    worker_pid: Optional[int] = None
    retry_count: int = 0
    logs: list[str] = field(default_factory=list)
    books: list[dict[str, Any]] = field(default_factory=list)
    summaries: list[dict[str, Any]] = field(default_factory=list)
    outputs: list[dict[str, Any]] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)
    finished_at: Optional[float] = None

    def _common_fields(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "status": self.status,
            "stage": self.stage,
            "current": self.current,
            "total": self.total,
            "progress_pct": self.progress_pct,
            "cancel_requested": self.cancel_requested,
            "options": dict(self.options) if isinstance(self.options, dict) else {},
            "outputs": list(self.outputs),
            "created_at": self.created_at,
            "finished_at": self.finished_at,
            "duration_seconds": round(max(0.0, self.finished_at - self.created_at), 1) if self.finished_at else None,
        }

    def to_dict(self) -> dict[str, Any]:
        """Private disk snapshot, including ownership and recovery state."""
        return {
            **self._common_fields(),
            "error": self.error,
            "session_id": self.session_id,
            "worker_pid": self.worker_pid,
            "retry_count": self.retry_count,
            "external_cover_filename": self.external_cover_path.name if self.external_cover_path else "",
            "logs": list(self.logs[-MAX_STORED_LOGS:]),
            "books": list(self.books),
            "summaries": list(self.summaries),
        }

    def public_dict(self, *, include_logs: bool = True) -> dict[str, Any]:
        """Project a snapshot for the owner without exposing recovery data or raw exceptions."""
        data = self._common_fields()
        data["options"] = {k: v for k, v in data["options"].items() if k in LAYOUT_SETTING_KEYS or k == "formats"}
        data["logs"] = _public_logs(self.logs[-MAX_STORED_LOGS:]) if include_logs else []
        data["error"] = _public_error(self.error)
        data["books"] = [
            {**book, "error": _public_error(book.get("error")),
             "logs": _public_logs(book.get("logs", [])) if include_logs else []}
            for book in self.books
        ]
        data["summaries"] = []
        for summary in self.summaries:
            formats = []
            for item in summary.get("formats", []):
                message = ""
                if not item.get("success"):
                    message = ("Gagal membuat AZW3. Periksa ketersediaan Calibre."
                               if item.get("format") == "azw3" else "Gagal membuat format ini.")
                formats.append({**item, "warnings": [], "message": message})
            data["summaries"].append({
                **summary, "error": _public_error(summary.get("error")), "formats": formats,
            })
        return data


def _active_pdf_count(job: dict[str, Any]) -> int:
    # Progress totals can mean pages or percent. Prefer actual files when available.
    return len(job.get("uploaded_files") or []) or max(1, int(job.get("total") or 0))


def _public_error(error: Any) -> str:
    if not error:
        return ""
    if error in ("Dibatalkan oleh pengguna.", "File PDF sumber tidak ditemukan di folder job."):
        return str(error)
    return "Konversi gagal. Periksa dokumen dan ketersediaan format keluaran."


def _public_logs(lines: list[str]) -> list[str]:
    # Also filter historical status.json records, which can include exception traces.
    result = []
    for line in lines:
        parts = line.split(" | ", 2)
        if len(parts) != 3 or not re.fullmatch(r"\d{2}:\d{2}:\d{2}", parts[0]):
            continue
        timestamp, level, message = parts
        if level == "INFO" and message.startswith((
            "Membaca PDF ", "Halaman ", "Analisis selesai:", "EPUB 3 berhasil dibuat",
            "Menjalankan konversi AZW3:", "Server di-restart", "Server sedang di-restart",
            "XTC ", "XTCH ", "XTCZ ", "[",
        )) and not any(c in message for c in ("/", "\\", "\n", "\r")):
            result.append(line)
        elif level in ("ERROR", "WARNING"):
            result.append(f"{timestamp} | {level} | Ada kendala saat memproses dokumen.")
    return result


class _JobLogHandler(logging.Handler):
    def __init__(self, record: JobRecord, on_update=None):
        super().__init__(level=logging.INFO)
        self.job_record = record
        self._on_update = on_update
        self._last_flush = 0.0
        self.setFormatter(logging.Formatter("%(asctime)s | %(levelname)s | %(message)s", "%H:%M:%S"))

    def emit(self, log_record: logging.LogRecord) -> None:
        try:
            msg = self.format(log_record)
            self.job_record.logs.append(msg)
            if len(self.job_record.logs) > MAX_STORED_LOGS * 2:
                self.job_record.logs = self.job_record.logs[-MAX_STORED_LOGS:]
            now = time.monotonic()
            if self._on_update and (now - self._last_flush) >= STATUS_SAVE_INTERVAL:
                self._last_flush = now
                self._on_update(self.job_record)
        except Exception:
            pass


def _pid_is_alive(pid: int) -> bool:
    """Return True if a local process with ``pid`` currently exists."""
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


class JobManager:
    """Concurrent thread-pool job manager with atomic disk-backed ``status.json``.

    Supports:
    - Multiple browser tabs converting PDFs simultaneously (each with isolated dir & logger).
    - Multiple Uvicorn worker processes without 404 errors (shared job state on disk).
    """

    def __init__(
        self,
        jobs_root: Optional[Path] = None,
        max_concurrent_jobs: Optional[int] = None,
        job_ttl_seconds: Optional[int] = None,
    ):
        self.jobs_root = resolve_jobs_dir(jobs_root)
        self.jobs_root.mkdir(parents=True, exist_ok=True)
        env_workers = int(os.environ.get("WEB_MAX_CONCURRENT_JOBS") or DEFAULT_MAX_CONCURRENT_JOBS)
        env_ttl = int(os.environ.get("WEB_JOB_TTL_SECONDS", str(DEFAULT_JOB_TTL_SECONDS)) or "3600")
        self.max_concurrent_jobs = max(1, int(max_concurrent_jobs or env_workers))
        self.job_ttl_seconds = max(0, int(env_ttl if job_ttl_seconds is None else job_ttl_seconds))
        self._jobs: dict[str, JobRecord] = {}
        self._cancel_events: dict[str, threading.Event] = {}
        self._lock = threading.Lock()
        self._book_semaphore = threading.BoundedSemaphore(self.max_concurrent_jobs)
        self._executor: Optional[ThreadPoolExecutor] = None
        self._last_cleanup = 0.0
        self._cleanup_started = False
        self._shutting_down = False
        self._session_settings: dict[str, dict[str, Any]] = {}

    def _ensure_executor(self) -> ThreadPoolExecutor:
        with self._lock:
            if self._executor is None:
                self._executor = ThreadPoolExecutor(
                    max_workers=self.max_concurrent_jobs,
                    thread_name_prefix="pdfmulti-job",
                )
            return self._executor

    @staticmethod
    def _status_path(job_dir: Path) -> Path:
        return job_dir / "status.json"

    @staticmethod
    def _cancel_marker_path(job_dir: Path) -> Path:
        return job_dir / ".cancel"

    @property
    def settings_path(self) -> Path:
        return self.jobs_root / SETTINGS_FILENAME

    def load_settings(self, session_id: Optional[str] = None) -> dict[str, Any]:
        """Load last-saved Section 3 layout/text/OCR settings (per-session in memory, or global on disk)."""
        if session_id:
            with self._lock:
                stored = self._session_settings.get(session_id)
                if stored is not None:
                    return dict(stored)
            return {}
        if not self.settings_path.exists():
            return {}
        try:
            raw = json.loads(self.settings_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return {}
            return {k: raw[k] for k in LAYOUT_SETTING_KEYS if k in raw}
        except Exception:
            return {}

    def save_settings(self, payload: dict[str, Any], session_id: Optional[str] = None) -> dict[str, Any]:
        """Persist Section 3 layout/text/OCR settings safely (isolated per session for public web)."""
        if not isinstance(payload, dict):
            return self.load_settings(session_id=session_id)
        cleaned = {k: payload[k] for k in LAYOUT_SETTING_KEYS if k in payload}
        if "ocr_languages" in cleaned:
            cleaned["ocr_languages"] = sanitize_ocr_languages(cleaned["ocr_languages"])
        if session_id:
            with self._lock:
                if session_id not in self._session_settings and len(self._session_settings) >= 256:
                    oldest_key = next(iter(self._session_settings))
                    self._session_settings.pop(oldest_key, None)
                self._session_settings[session_id] = dict(cleaned)
            return cleaned
        try:
            self.jobs_root.mkdir(parents=True, exist_ok=True)
            tmp_path = self.jobs_root / f".settings.{os.getpid()}.{threading.get_ident()}.tmp"
            tmp_path.write_text(json.dumps(cleaned, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp_path, self.settings_path)
        except OSError:
            pass
        return cleaned

    def save_status(self, rec: JobRecord) -> None:
        """Atomically persist job status to disk so other worker processes see live updates."""
        try:
            rec.job_dir.mkdir(parents=True, exist_ok=True)
            payload = rec.to_dict()
            payload["formats"] = list(rec.formats)
            tmp_path = rec.job_dir / f".status.{os.getpid()}.{threading.get_ident()}.tmp"
            tmp_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp_path, self._status_path(rec.job_dir))
        except Exception:
            _WEB_LOG.exception("Gagal menyimpan status job %s", rec.job_id)

    def _load_from_disk(self, job_id: str) -> Optional[JobRecord]:
        if not _JOB_ID_RE.match(job_id or ""):
            return None
        job_dir = self.jobs_root / job_id
        status_file = self._status_path(job_dir)
        if not status_file.exists():
            return None
        try:
            data = json.loads(status_file.read_text(encoding="utf-8"))
        except Exception:
            return None
        raw_options = data.get("options")
        options = dict(raw_options) if isinstance(raw_options, dict) else {}
        cover_name = str(data.get("external_cover_filename") or "").strip()
        external_cover_path: Optional[Path] = None
        if cover_name and "/" not in cover_name and "\\" not in cover_name and ".." not in cover_name:
            candidate_cover = job_dir / cover_name
            try:
                candidate_cover.resolve().relative_to(job_dir.resolve())
                if candidate_cover.exists() and candidate_cover.is_file():
                    external_cover_path = candidate_cover
            except ValueError:
                external_cover_path = None
        raw_worker_pid = data.get("worker_pid")
        worker_pid = int(raw_worker_pid) if isinstance(raw_worker_pid, int) and raw_worker_pid > 0 else None
        raw_retry = data.get("retry_count")
        retry_count = max(0, int(raw_retry)) if isinstance(raw_retry, int) else 0
        return JobRecord(
            job_id=job_id,
            job_dir=job_dir,
            input_dir=job_dir / "input",
            output_dir=job_dir / "output",
            formats=list(data.get("formats") or []),
            options=options,
            external_cover_path=external_cover_path,
            status=str(data.get("status") or "queued"),
            stage=str(data.get("stage") or ""),
            current=int(data.get("current") or 0),
            total=int(data.get("total") or 0),
            progress_pct=int(data.get("progress_pct") or 0),
            error=str(data.get("error") or ""),
            cancel_requested=bool(data.get("cancel_requested", False)) or self._cancel_marker_path(job_dir).exists(),
            session_id=str(data.get("session_id") or ""),
            worker_pid=worker_pid,
            retry_count=retry_count,
            logs=list(data.get("logs") or []),
            books=list(data.get("books") or []),
            summaries=list(data.get("summaries") or []),
            outputs=list(data.get("outputs") or []),
            created_at=float(data.get("created_at") or time.time()),
            finished_at=data.get("finished_at"),
        )

    def create_job(
        self,
        formats: list[str],
        options: dict[str, Any],
        session_id: str = "",
    ) -> JobRecord:
        job_id = uuid.uuid4().hex
        job_dir = self.jobs_root / job_id
        input_dir = job_dir / "input"
        output_dir = job_dir / "output"
        input_dir.mkdir(parents=True, exist_ok=True)
        output_dir.mkdir(parents=True, exist_ok=True)

        record = JobRecord(
            job_id=job_id,
            job_dir=job_dir,
            input_dir=input_dir,
            output_dir=output_dir,
            formats=formats,
            options=options,
            session_id=session_id,
        )
        with self._lock:
            self._jobs[job_id] = record
            self._cancel_events[job_id] = threading.Event()
        self.save_status(record)
        now = time.monotonic()
        if (now - self._last_cleanup) >= 300:
            self._last_cleanup = now
            self.cleanup_expired()
        return record

    def enqueue(self, job_id: str) -> None:
        with self._lock:
            rec = self._jobs.get(job_id)
            if rec is not None and rec.worker_pid is None:
                rec.worker_pid = os.getpid()
                self.save_status(rec)
        executor = self._ensure_executor()
        executor.submit(self._run_job_by_id, job_id)

    def is_shutting_down(self) -> bool:
        with self._lock:
            return self._shutting_down

    def begin_shutdown(self) -> None:
        """Stop accepting new jobs and prepare active jobs for recovery on next startup."""
        with self._lock:
            self._shutting_down = True
            active_records = [
                rec for rec in self._jobs.values()
                if rec.status in ("queued", "running")
            ]
            executor = self._executor
        now_label = time.strftime("%H:%M:%S")
        for rec in active_records:
            if rec.cancel_requested or self._cancel_marker_path(rec.job_dir).exists():
                continue
            rec.worker_pid = None
            rec.status = "queued"
            rec.stage = "Server sedang di-restart — akan dilanjutkan otomatis..."
            rec.logs.append(f"{now_label} | INFO | Server sedang di-restart, job akan dijadwalkan ulang saat aktif kembali.")
            self.save_status(rec)
        if executor is not None:
            executor.shutdown(wait=False, cancel_futures=True)

    def recover_interrupted_jobs(self) -> list[str]:
        """Re-enqueue jobs left in ``queued``/``running`` state after a process restart.

        Skips jobs owned by a different live worker PID (safe with ``--workers > 1``).
        Returns the list of re-enqueued job IDs.
        """
        if not self.jobs_root.exists():
            return []
        recovered: list[str] = []
        now_label = time.strftime("%H:%M:%S")
        my_pid = os.getpid()

        for entry in sorted(self.jobs_root.iterdir()):
            if not entry.is_dir() or not _JOB_ID_RE.match(entry.name):
                continue
            with self._lock:
                if entry.name in self._jobs:
                    continue
            rec = self._load_from_disk(entry.name)
            if rec is None or rec.status not in ("queued", "running"):
                continue
            if rec.worker_pid is not None and rec.worker_pid != my_pid and _pid_is_alive(rec.worker_pid):
                continue

            if rec.cancel_requested or self._cancel_marker_path(rec.job_dir).exists():
                rec.cancel_requested = True
                rec.status = "cancelled"
                rec.stage = "Dibatalkan oleh pengguna."
                rec.error = ""
                rec.worker_pid = None
                rec.finished_at = time.time()
                self.save_status(rec)
                continue

            input_pdfs = (
                [p for p in rec.input_dir.iterdir() if p.is_file() and p.suffix.lower() == ".pdf"]
                if rec.input_dir.exists()
                else []
            )
            if not input_pdfs:
                rec.status = "failed"
                rec.stage = "Gagal memulihkan job setelah restart."
                rec.error = "File PDF sumber tidak ditemukan di folder job."
                rec.worker_pid = None
                rec.finished_at = time.time()
                self.save_status(rec)
                continue

            if rec.retry_count >= MAX_JOB_AUTO_RETRIES:
                rec.status = "failed"
                rec.stage = "Job dihentikan setelah beberapa kali restart/crash."
                rec.error = (
                    f"Proses terhenti berulang kali ({rec.retry_count}/{MAX_JOB_AUTO_RETRIES} percobaan ulang). "
                    "Periksa ukuran atau struktur file PDF sebelum mencoba lagi."
                )
                rec.worker_pid = None
                rec.finished_at = time.time()
                self.save_status(rec)
                continue

            if rec.output_dir.exists():
                shutil.rmtree(rec.output_dir, ignore_errors=True)
            rec.output_dir.mkdir(parents=True, exist_ok=True)

            rec.retry_count += 1
            rec.status = "queued"
            rec.stage = f"Server di-restart — menjadwalkan ulang otomatis ({rec.retry_count}/{MAX_JOB_AUTO_RETRIES})..."
            rec.current = 0
            rec.progress_pct = 0
            rec.error = ""
            rec.books = []
            rec.summaries = []
            rec.outputs = []
            rec.finished_at = None
            rec.worker_pid = my_pid
            rec.logs.append(
                f"{now_label} | INFO | Server di-restart, job dijadwalkan ulang otomatis "
                f"(percobaan {rec.retry_count}/{MAX_JOB_AUTO_RETRIES})."
            )

            with self._lock:
                self._jobs[rec.job_id] = rec
                self._cancel_events[rec.job_id] = threading.Event()
            self.save_status(rec)
            self.enqueue(rec.job_id)
            recovered.append(rec.job_id)

        return recovered

    def get(self, job_id: str) -> Optional[JobRecord]:
        with self._lock:
            rec = self._jobs.get(job_id)
        if rec is not None:
            return rec
        # Fallback to disk for multi-worker Uvicorn processes.
        return self._load_from_disk(job_id)

    def delete(self, job_id: str) -> bool:
        with self._lock:
            rec = self._jobs.pop(job_id, None)
            self._cancel_events.pop(job_id, None)
        job_dir = rec.job_dir if rec is not None else (self.jobs_root / job_id if _JOB_ID_RE.match(job_id or "") else None)
        if job_dir is None or (rec is None and not job_dir.exists()):
            return False
        if job_dir.exists():
            shutil.rmtree(job_dir, ignore_errors=True)
        return True

    def _job_status_and_timestamp(self, job_dir: Path) -> tuple[str, float]:
        job_id = job_dir.name
        with self._lock:
            rec = self._jobs.get(job_id)
        if rec is not None:
            ts = float(rec.finished_at or rec.created_at)
            return rec.status, ts
        status_file = self._status_path(job_dir)
        if status_file.exists():
            try:
                data = json.loads(status_file.read_text(encoding="utf-8"))
                status = str(data.get("status") or "")
                ts = float(data.get("finished_at") or data.get("created_at") or status_file.stat().st_mtime)
                return status, ts
            except Exception:
                pass
        try:
            return "", float(job_dir.stat().st_mtime)
        except OSError:
            return "", time.time()

    def active_counts(self) -> tuple[int, int]:
        """Count jobs without traversing uploaded files, outputs, or serializing logs."""
        active = queued = 0
        for entry in self.jobs_root.iterdir():
            if _JOB_ID_RE.fullmatch(entry.name) and entry.is_dir():
                status, _ = self._job_status_and_timestamp(entry)
                active += status == "running"
                queued += status == "queued"
        return active, queued

    def cleanup_expired(self, max_age_seconds: Optional[float] = None) -> int:
        """Remove non-active job folders older than ``max_age_seconds`` (default: ``job_ttl_seconds``)."""
        ttl = self.job_ttl_seconds if max_age_seconds is None else float(max_age_seconds)
        if ttl <= 0 or not self.jobs_root.exists():
            return 0
        now = time.time()
        deleted = 0
        for entry in list(self.jobs_root.iterdir()):
            if not entry.is_dir() or not _JOB_ID_RE.match(entry.name):
                continue
            status, ts = self._job_status_and_timestamp(entry)
            if status in ("queued", "running"):
                continue
            if (now - ts) >= ttl:
                shutil.rmtree(entry, ignore_errors=True)
                with self._lock:
                    self._jobs.pop(entry.name, None)
                    self._cancel_events.pop(entry.name, None)
                deleted += 1
        return deleted

    def cleanup_all_finished(self, session_id: Optional[str] = None) -> dict[str, int]:
        """Remove finished/failed/orphaned job folders (optionally scoped to one session_id)."""
        deleted = 0
        skipped_active = 0
        if not self.jobs_root.exists():
            return {"deleted": 0, "skipped_active": 0}
        for entry in list(self.jobs_root.iterdir()):
            if not entry.is_dir() or not _JOB_ID_RE.match(entry.name):
                continue
            if session_id is not None:
                rec = self.get(entry.name)
                if rec is None or rec.session_id != session_id:
                    continue
            status, _ts = self._job_status_and_timestamp(entry)
            if status in ("queued", "running"):
                skipped_active += 1
                continue
            shutil.rmtree(entry, ignore_errors=True)
            with self._lock:
                self._jobs.pop(entry.name, None)
                self._cancel_events.pop(entry.name, None)
            deleted += 1
        return {"deleted": deleted, "skipped_active": skipped_active}

    def list_jobs(self, session_id: Optional[str] = None) -> list[dict[str, Any]]:
        """List existing job folders on disk (newest first), optionally filtered by session_id."""
        items: list[dict[str, Any]] = []
        if not self.jobs_root.exists():
            return items
        now = time.time()
        for entry in self.jobs_root.iterdir():
            if not entry.is_dir() or not _JOB_ID_RE.match(entry.name):
                continue
            rec = self.get(entry.name)
            if rec is None:
                continue
            if session_id is not None and rec.session_id != session_id:
                continue
            data = rec.public_dict(include_logs=False)
            uploaded_files: list[dict[str, Any]] = []
            if rec.input_dir.exists():
                for f in sorted(rec.input_dir.iterdir()):
                    if f.is_file():
                        try:
                            uploaded_files.append({"filename": f.name, "size_bytes": f.stat().st_size})
                        except OSError:
                            pass
            outputs = list(data.get("outputs") or [])
            # Backfill outputs from disk if status.json didn't list them
            if not outputs and rec.output_dir.exists():
                for f in sorted(rec.output_dir.rglob("*")):
                    if f.is_file():
                        try:
                            fmt = f.parent.name if f.parent != rec.output_dir else f.suffix.lstrip(".")
                            outputs.append(
                                {
                                    "filename": f.name,
                                    "format": fmt,
                                    "size_bytes": f.stat().st_size,
                                    "experimental": fmt in ("xtc", "xtch", "xtcz"),
                                    "download_url": f"/api/jobs/{rec.job_id}/download/{f.name}",
                                }
                            )
                        except OSError:
                            pass
            data["uploaded_files"] = uploaded_files
            data["outputs"] = outputs
            ref_ts = float(rec.finished_at or rec.created_at)
            if self.job_ttl_seconds > 0 and rec.status not in ("queued", "running"):
                data["ttl_remaining_seconds"] = max(0, int(self.job_ttl_seconds - (now - ref_ts)))
            else:
                data["ttl_remaining_seconds"] = None
            # Keep list payload compact (omit full logs)
            data.pop("logs", None)
            items.append(data)
        items.sort(key=lambda x: float(x.get("created_at") or 0), reverse=True)
        return items

    def check_session_limits(self, session_id: str, incoming_pdf_count: int) -> Optional[str]:
        """Enforce per-session submit cooldown, max active PDFs, and max history count.

        Returns an Indonesian error message if blocked, or None if allowed.
        """
        session_jobs = self.list_jobs(session_id=session_id)
        now = time.time()

        # 1. Max history per session (10)
        if len(session_jobs) >= SESSION_MAX_HISTORY_JOBS:
            return (
                f"Riwayat session kamu sudah penuh ({len(session_jobs)}/{SESSION_MAX_HISTORY_JOBS}). "
                "Hapus beberapa riwayat terlebih dahulu sebelum submit PDF kembali."
            )

        # 2. Rate limit submit (1x per minute)
        if session_jobs and SESSION_SUBMIT_COOLDOWN_SECONDS > 0:
            latest_ts = max(float(j.get("created_at") or 0) for j in session_jobs)
            elapsed = now - latest_ts
            if elapsed < SESSION_SUBMIT_COOLDOWN_SECONDS:
                wait_s = max(1, int(round(SESSION_SUBMIT_COOLDOWN_SECONDS - elapsed)))
                return (
                    f"Terlalu cepat: maksimal 1x submit per menit. "
                    f"Tunggu {wait_s} detik lagi sebelum mengirim konversi baru."
                )

        # 3. Max active PDFs per session (5)
        active_pdfs = 0
        for j in session_jobs:
            if j.get("status") in ("queued", "running"):
                active_pdfs += _active_pdf_count(j)
        if (active_pdfs + incoming_pdf_count) > SESSION_MAX_ACTIVE_PDFS:
            remaining = max(0, SESSION_MAX_ACTIVE_PDFS - active_pdfs)
            return (
                f"Batas maksimal {SESSION_MAX_ACTIVE_PDFS} PDF sedang diproses per session "
                f"(saat ini aktif: {active_pdfs}, sisa slot: {remaining}). "
                "Tunggu sampai ada yang selesai dulu atau kurangi jumlah file."
            )
        return None

    def start_auto_cleanup(self, interval_seconds: int = DEFAULT_CLEANUP_INTERVAL_SECONDS) -> None:
        """Start a lightweight daemon thread that periodically purges expired job folders."""
        with self._lock:
            if self._cleanup_started or self.job_ttl_seconds <= 0:
                return
            self._cleanup_started = True

        def _loop() -> None:
            while True:
                time.sleep(max(60, interval_seconds))
                try:
                    self.cleanup_expired()
                except Exception:
                    pass

        thread = threading.Thread(target=_loop, name="pdfmulti-cleanup", daemon=True)
        thread.start()

    def is_cancelled(self, job_id: str) -> bool:
        with self._lock:
            ev = self._cancel_events.get(job_id)
        if ev is not None and ev.is_set():
            return True
        if _JOB_ID_RE.match(job_id or ""):
            return self._cancel_marker_path(self.jobs_root / job_id).exists()
        return False

    def cancel_job(self, job_id: str) -> Optional[JobRecord]:
        """Request cancellation of a queued or running job (safe across multiple Uvicorn workers)."""
        if not _JOB_ID_RE.match(job_id or ""):
            return None
        with self._lock:
            rec = self._jobs.get(job_id)
            ev = self._cancel_events.get(job_id)
        if rec is None:
            rec = self._load_from_disk(job_id)
        if rec is None:
            return None

        if rec.status in ("completed", "failed", "cancelled"):
            return rec

        # Persist cross-worker cancel marker first
        try:
            rec.job_dir.mkdir(parents=True, exist_ok=True)
            self._cancel_marker_path(rec.job_dir).write_text("cancelled", encoding="utf-8")
        except OSError:
            pass

        if ev is not None:
            ev.set()

        rec.cancel_requested = True
        if rec.status == "queued":
            rec.status = "cancelled"
            rec.stage = "Dibatalkan oleh pengguna."
            rec.error = ""
            rec.finished_at = time.time()
        else:
            rec.stage = "Membatalkan proses..."
        self.save_status(rec)
        return rec

    def _run_job_by_id(self, job_id: str) -> None:
        if self.is_shutting_down():
            return
        rec = self.get(job_id)
        if rec is None:
            return
        if self.is_cancelled(job_id) or rec.status == "cancelled":
            rec.cancel_requested = True
            rec.status = "cancelled"
            rec.stage = "Dibatalkan oleh pengguna."
            rec.error = ""
            if rec.finished_at is None:
                rec.finished_at = time.time()
            self.save_status(rec)
            return
        self._run_job(rec)

    @staticmethod
    def _build_job_logger(rec: JobRecord, on_update) -> tuple[logging.Logger, _JobLogHandler, Optional[logging.FileHandler]]:
        """Create an isolated per-job logger so parallel tabs never mix logs or contend on locks."""
        job_logger = logging.Logger(f"pdfmulti.job.{rec.job_id}")
        job_logger.setLevel(logging.INFO)
        job_logger.propagate = False

        mem_handler = _JobLogHandler(rec, on_update=on_update)
        job_logger.addHandler(mem_handler)

        file_handler: Optional[logging.FileHandler] = None
        try:
            log_dir = rec.job_dir / "logs"
            log_dir.mkdir(parents=True, exist_ok=True)
            file_handler = logging.FileHandler(log_dir / f"job_{rec.job_id}.log", encoding="utf-8")
            file_handler.setLevel(logging.INFO)
            file_handler.setFormatter(logging.Formatter("%(asctime)s | %(levelname)-7s | %(name)s | %(message)s"))
            job_logger.addHandler(file_handler)
        except OSError:
            file_handler = None

        return job_logger, mem_handler, file_handler

    def _run_job(self, rec: JobRecord) -> None:
        rec.worker_pid = os.getpid()
        rec.status = "running"
        rec.stage = "Menyiapkan mesin konversi..."
        rec.progress_pct = 2
        self.save_status(rec)

        logger, mem_handler, file_handler = self._build_job_logger(rec, on_update=self.save_status)
        last_saved = [0.0]
        progress_lock = threading.Lock()

        def _books_cb(snapshot: list[dict[str, Any]]) -> None:
            with progress_lock:
                rec.books = snapshot
                now = time.monotonic()
                if (now - last_saved[0]) >= STATUS_SAVE_INTERVAL:
                    last_saved[0] = now
                    self.save_status(rec)

        def _progress(stage: str, current: int, total: int) -> None:
            with progress_lock:
                rec.stage = stage
                rec.current = current
                rec.total = total
                if total > 0:
                    rec.progress_pct = max(rec.progress_pct, min(98, int((current / total) * 100)))
                now = time.monotonic()
                if (now - last_saved[0]) >= STATUS_SAVE_INTERVAL or current >= total:
                    last_saved[0] = now
                    self.save_status(rec)

        try:
            _validate_web_options(rec.options)  # Also validate jobs restored after a restart.
            overrides = build_config_overrides_from_options(rec.options, rec.external_cover_path)
            config = ConfigManager(overrides=overrides)
            engine = ConversionEngine(config=config, logger=logger)
            outcomes = engine.convert_batch(
                source=rec.input_dir,
                formats=rec.formats,
                output_dir=rec.output_dir,
                recursive=False,
                progress_cb=_progress,
                max_workers=1 if str(rec.options.get("batch_mode") or "parallel").strip().lower() == "sequential" else self.max_concurrent_jobs,
                slot_semaphore=self._book_semaphore,
                is_cancelled=lambda: self.is_cancelled(rec.job_id),
                book_status_cb=_books_cb,
                retain_documents=False,
            )

            summaries: list[dict[str, Any]] = []
            outputs: list[dict[str, Any]] = []

            for pdf_file, doc, results, err in outcomes:
                item_summary: dict[str, Any] = {
                    "source_name": pdf_file.name,
                    "title": doc.metadata.title if doc else pdf_file.stem,
                    "error": str(err) if err else "",
                    "stats": dict(doc.stats) if doc else {},
                    "formats": [],
                }
                for res in results:
                    fmt_entry: dict[str, Any] = {
                        "format": res.format_name,
                        "success": res.success,
                        "experimental": res.experimental,
                        "message": res.message,
                        "warnings": list(res.warnings),
                        "size_bytes": res.file_size_bytes,
                        "filename": res.output_path.name if res.output_path else "",
                    }
                    item_summary["formats"].append(fmt_entry)
                    if res.success and res.output_path and res.output_path.exists():
                        outputs.append(
                            {
                                "filename": res.output_path.name,
                                "format": res.format_name,
                                "size_bytes": res.file_size_bytes,
                                "experimental": res.experimental,
                                "download_url": f"/api/jobs/{rec.job_id}/download/{res.output_path.name}",
                            }
                        )
                summaries.append(item_summary)

            rec.summaries = summaries
            rec.outputs = outputs
            if self.is_cancelled(rec.job_id):
                rec.cancel_requested = True
                rec.status = "cancelled"
                rec.stage = "Dibatalkan oleh pengguna."
                rec.error = ""
            elif outputs:
                rec.status = "completed"
                rec.stage = "Konversi selesai!"
                rec.progress_pct = 100
            else:
                rec.status = "failed"
                rec.stage = "Tidak ada file output yang berhasil dibuat."
                first_err = next((s["error"] for s in summaries if s["error"]), "")
                if not first_err:
                    for s in summaries:
                        for f in s["formats"]:
                            if not f["success"] and f["message"]:
                                first_err = f["message"]
                                break
                rec.error = first_err or "Periksa log proses dan pastikan dependensi format (mis. Calibre untuk AZW3) tersedia."
        except Exception:
            logger.exception("Kesalahan saat memproses job web %s", rec.job_id)
            rec.status = "failed"
            rec.stage = "Terjadi kesalahan saat konversi."
            rec.error = "Konversi gagal. Periksa dokumen dan pengaturan."
        finally:
            rec.worker_pid = None
            rec.finished_at = time.time()
            self.save_status(rec)
            logger.removeHandler(mem_handler)
            if file_handler is not None:
                logger.removeHandler(file_handler)
                file_handler.close()



def _read_cpu_temperature_c() -> Optional[float]:
    """Read CPU/SoC temperature in Celsius on Linux/Raspberry Pi; returns None if unavailable."""
    thermal_root = Path("/sys/class/thermal")
    if thermal_root.exists():
        candidates: list[tuple[int, float]] = []
        for zone in sorted(thermal_root.glob("thermal_zone*")):
            temp_file = zone / "temp"
            if not temp_file.exists():
                continue
            try:
                raw = temp_file.read_text(encoding="utf-8").strip()
                val = float(raw)
                if val > 200:
                    val /= 1000.0
                if 0.0 < val < 150.0:
                    ztype = ""
                    type_file = zone / "type"
                    if type_file.exists():
                        ztype = type_file.read_text(encoding="utf-8").strip().lower()
                    priority = 0 if any(k in ztype for k in ("cpu", "soc", "x86_pkg", "k10temp", "tctl")) else 1
                    candidates.append((priority, round(val, 1)))
            except Exception:
                continue
        if candidates:
            candidates.sort(key=lambda item: item[0])
            return candidates[0][1]

    # Raspberry Pi fallback via vcgencmd
    if shutil.which("vcgencmd"):
        try:
            res = subprocess.run(
                ["vcgencmd", "measure_temp"],
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
            m = re.search(r"([0-9]+(?:\.[0-9]+)?)", res.stdout or "")
            if m:
                val = float(m.group(1))
                if 0.0 < val < 150.0:
                    return round(val, 1)
        except Exception:
            pass
    return None


def _read_memory_info() -> dict[str, Optional[float]]:
    """Read RAM usage from /proc/meminfo on Linux; returns None values elsewhere."""
    meminfo = Path("/proc/meminfo")
    if meminfo.exists():
        try:
            vals: dict[str, int] = {}
            for line in meminfo.read_text(encoding="utf-8").splitlines():
                parts = line.split()
                if len(parts) >= 2:
                    key = parts[0].rstrip(":")
                    vals[key] = int(parts[1])  # kB
            total_kb = vals.get("MemTotal", 0)
            if total_kb > 0:
                avail_kb = vals.get("MemAvailable")
                if avail_kb is None:
                    avail_kb = vals.get("MemFree", 0) + vals.get("Buffers", 0) + vals.get("Cached", 0)
                used_kb = max(0, total_kb - avail_kb)
                return {
                    "ram_used_mb": round(used_kb / 1024.0, 1),
                    "ram_total_mb": round(total_kb / 1024.0, 1),
                    "ram_percent": round((used_kb / total_kb) * 100.0, 1),
                }
        except Exception:
            pass
    return {"ram_used_mb": None, "ram_total_mb": None, "ram_percent": None}


def get_server_stats(job_ttl_seconds: int = DEFAULT_JOB_TTL_SECONDS) -> dict[str, Any]:
    """Return lightweight host load, memory, temperature, and app runtime/TTL metrics."""
    cpu_cores = os.cpu_count() or 1
    load_1m = load_5m = load_15m = cpu_load_pct = None
    try:
        l1, l5, l15 = os.getloadavg()
        load_1m = round(l1, 2)
        load_5m = round(l5, 2)
        load_15m = round(l15, 2)
        cpu_load_pct = round(min(999.0, (l1 / cpu_cores) * 100.0), 1)
    except (AttributeError, OSError):
        pass

    mem = _read_memory_info()
    temp_c = _read_cpu_temperature_c()

    sys_uptime: Optional[int] = None
    proc_uptime = Path("/proc/uptime")
    if proc_uptime.exists():
        try:
            sys_uptime = int(float(proc_uptime.read_text(encoding="utf-8").split()[0]))
        except Exception:
            pass

    return {
        "cpu_cores": cpu_cores,
        "cpu_load_1m": load_1m,
        "cpu_load_5m": load_5m,
        "cpu_load_15m": load_15m,
        "cpu_load_pct": cpu_load_pct,
        "ram_used_mb": mem["ram_used_mb"],
        "ram_total_mb": mem["ram_total_mb"],
        "ram_percent": mem["ram_percent"],
        "temp_c": temp_c,
        "app_uptime_seconds": int(max(0, time.time() - _APP_START_TIME)),
        "system_uptime_seconds": sys_uptime,
        "job_ttl_seconds": max(0, int(job_ttl_seconds)),
    }


def _is_https_request(request: Any) -> bool:
    url = getattr(request, "url", None)
    if url is not None and getattr(url, "scheme", "") == "https":
        return True
    headers = getattr(request, "headers", None) or {}
    peer_ip = ""
    if getattr(request, "client", None) and getattr(request.client, "host", None):
        peer_ip = str(request.client.host).strip()
    if peer_ip in TRUSTED_PROXIES:
        return str(headers.get("x-forwarded-proto") or "").strip().lower() == "https"
    return False


def _is_allowed_origin(request: Any) -> bool:
    """Validate Origin header on state-changing requests to mitigate cross-origin CSRF."""
    headers = getattr(request, "headers", None) or {}
    origin = str(headers.get("origin") or "").strip()
    if not origin:
        return True
    origin_lower = origin.rstrip("/").lower()
    if ALLOWED_ORIGINS and origin_lower in ALLOWED_ORIGINS:
        return True
    from urllib.parse import urlparse

    parsed = urlparse(origin)
    origin_host = (parsed.netloc or "").strip().lower()
    if not origin_host:
        return False

    peer_ip = ""
    if getattr(request, "client", None) and getattr(request.client, "host", None):
        peer_ip = str(request.client.host).strip()
    expected_hosts = {str(headers.get("host") or "").strip().lower()}
    if peer_ip in TRUSTED_PROXIES:
        xfh = str(headers.get("x-forwarded-host") or "").split(",")[0].strip().lower()
        if xfh:
            expected_hosts.add(xfh)
    return origin_host in expected_hosts


def create_app():
    """Create and configure the FastAPI application instance."""
    try:
        from fastapi import FastAPI, HTTPException, Request
        from fastapi.responses import FileResponse, JSONResponse, Response
        from fastapi.staticfiles import StaticFiles
        from starlette.datastructures import UploadFile as StarletteUploadFile
        from starlette.formparsers import MultiPartException, MultiPartParser
    except ImportError as exc:
        raise RuntimeError(
            "Dependensi Web UI belum terpasang. Jalankan:\n"
            "  pip install fastapi 'uvicorn[standard]' python-multipart"
        ) from exc

    if LOW_MEMORY:
        os.environ.setdefault("OMP_THREAD_LIMIT", "1")
    job_manager = JobManager()
    convert_ip_limiter = IpRateLimiter()
    pdf_edit_ip_limiter = IpRateLimiter()

    upload_slots = threading.BoundedSemaphore(1 if LOW_MEMORY else 4)

    class BodyTooLarge(MultiPartException):
        """Let the multipart parser close temporary files on size errors."""

    async def _bounded_stream(request: Request, limit: int):
        length = request.headers.get("content-length")
        if length is not None:
            try:
                size = int(length)
                if size < 0:
                    raise ValueError
            except ValueError as exc:
                raise HTTPException(status_code=400, detail="Ukuran request tidak valid.") from exc
            if size > limit:
                raise BodyTooLarge("Request terlalu besar.")
        remaining = limit
        async for chunk in request.stream():
            remaining -= len(chunk)
            if remaining < 0:
                raise BodyTooLarge("Request terlalu besar.")
            yield chunk

    async def _upload_form(request: Request, limit: int, max_files: int = 1):
        if request.headers.get("content-type", "").split(";")[0].strip().lower() != "multipart/form-data":
            raise HTTPException(status_code=400, detail="Gunakan formulir multipart.")
        if not upload_slots.acquire(blocking=False):
            raise HTTPException(status_code=429, detail="Server sedang menerima unggahan lain. Coba lagi.")
        request.state.upload_slot = True
        # Include room for multipart headers, options and editor metadata.
        stream = _bounded_stream(request, limit + 512 * 1024)
        parser = MultiPartParser(request.headers, stream, max_files=max_files, max_fields=16)
        try:
            form = await asyncio.wait_for(parser.parse(), timeout=300)
        except asyncio.TimeoutError as exc:
            raise HTTPException(status_code=408, detail="Batas waktu unggahan terlampaui.") from exc
        except BodyTooLarge as exc:
            raise HTTPException(status_code=413, detail="Ukuran unggahan terlalu besar.") from exc
        except (MultiPartException, ValueError, KeyError) as exc:
            raise HTTPException(status_code=400, detail="Formulir unggahan tidak valid.") from exc
        request.state.upload_form = form
        return form

    def _ensure_job_owner(rec: JobRecord, request: Request) -> None:
        session_id = get_request_session_id(request)
        if not rec.session_id or rec.session_id != session_id:
            raise HTTPException(status_code=403, detail="Tidak diizinkan mengakses job milik session lain.")

    async def _read_upload_limited(upload: Any, max_bytes: int, label: str = "file") -> bytes:
        try:
            if upload.size is not None and upload.size > max_bytes:
                raise HTTPException(status_code=413, detail=f"Ukuran {label} terlalu besar.")
            # The parser already spooled the file. Avoid a second full copy via join().
            data = await upload.read(max_bytes + 1)
            if len(data) > max_bytes:
                raise HTTPException(status_code=413, detail=f"Ukuran {label} terlalu besar.")
            return data
        finally:
            await upload.close()

    def _validate_cover(source: Any) -> None:
        # Check dimensions from the header before decoding full resolution RGB/RGBA.
        try:
            with Image.open(source, formats=("JPEG", "PNG", "WEBP", "GIF")) as image:
                if image.width * image.height > MAX_RENDER_PIXELS:
                    raise HTTPException(status_code=413, detail="Resolusi gambar cover terlalu besar.")
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            raise HTTPException(status_code=400, detail="Gambar cover tidak valid.") from exc

    def _check_pdf_editor_rate_limit(request: Request) -> None:
        client_ip = get_trusted_client_ip(request)
        retry_after = pdf_edit_ip_limiter.check(f"pdfedit:{client_ip}", PDF_EDIT_MAX_PER_MINUTE, 60.0)
        if retry_after is not None:
            raise HTTPException(
                status_code=429,
                detail=f"Terlalu banyak permintaan editor PDF. Coba lagi dalam {retry_after} detik.",
            )

    @asynccontextmanager
    async def lifespan(_app):
        job_manager.cleanup_expired()
        job_manager.start_auto_cleanup()
        job_manager.recover_interrupted_jobs()
        try:
            yield
        finally:
            job_manager.begin_shutdown()

    app = FastAPI(
        title="Universal PDF Multi-Format Ebook Converter",
        version="1.0.0",
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def security_and_session_middleware(request: Request, call_next):
        if request.method in ("POST", "PUT", "PATCH", "DELETE") and not _is_allowed_origin(request):
            return JSONResponse(
                status_code=403,
                content={"detail": "Permintaan lintas-origin (CSRF) ditolak."},
            )

        existing_sid = str(request.cookies.get(_SESSION_COOKIE_NAME) or "").strip().lower()
        new_sid: Optional[str] = None
        if not (existing_sid and _SESSION_ID_RE.match(existing_sid)):
            path = request.url.path
            if path == "/" or path.startswith("/api/"):
                new_sid = secrets.token_hex(16)
                request.state.session_id = new_sid

        try:
            response = await call_next(request)
        finally:
            if getattr(request.state, "upload_slot", False):
                try:
                    form = getattr(request.state, "upload_form", None)
                    if form is not None:
                        await form.close()
                finally:
                    upload_slots.release()

        if new_sid is not None:
            response.set_cookie(
                key=_SESSION_COOKIE_NAME,
                value=new_sid,
                httponly=True,
                samesite="lax",
                secure=_is_https_request(request),
                path="/",
                max_age=max(3600, job_manager.job_ttl_seconds or 86400),
            )

        path = request.url.path
        if path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "private, no-store")
        elif path in {"/", "/sw.js", "/manifest.json", "/static/index.html", "/static/sw.js", "/static/manifest.json"}:
            # The entry points select the current release. Never reuse them across clients at the CDN.
            response.headers["Cache-Control"] = "private, no-cache"
        elif path in {"/static/app.js", "/static/styles.css", "/static/pdf_preview.js"}:
            version = request.query_params.get("v", "")
            if response.status_code in (200, 304) and version.isascii() and version.isdigit():
                response.headers["Cache-Control"] = "public, max-age=14400"
            else:
                response.headers["Cache-Control"] = "private, no-cache"
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' blob: data:; style-src 'self' 'unsafe-inline'; "
            "script-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'",
        )
        if _is_https_request(request):
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        return response

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(_request: Request, exc: Exception):
        _WEB_LOG.exception("Unhandled server exception: %s", exc)
        return JSONResponse(
            status_code=500,
            content={"detail": "Terjadi kesalahan internal pada server."},
        )

    @app.get("/")
    def index():
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/manifest.json")
    def manifest():
        return FileResponse(STATIC_DIR / "manifest.json", media_type="application/manifest+json")

    @app.get("/sw.js")
    def service_worker():
        return FileResponse(STATIC_DIR / "sw.js", media_type="application/javascript")

    @app.get("/api/health")
    def health():
        cfg = ConfigManager()
        engine = ConversionEngine(config=cfg)
        deps = engine.check_dependencies()
        return {
            "status": "ok",
            "pdf_backend": engine.analyzer.available_backend(),
            "dependencies": deps,
            "supported_formats": list(SUPPORTED_FORMATS),
            "defaults": {
                "formats": ["epub"],
                "continuous_flow": False,
                "format_dialogue": False,
                "preserve_font_styles": True,
                "toc_from_metadata_only": False,
                "remove_page_numbers": False,
                "remove_blank_pages": True,
                "separate_footnotes": True,
                "footnote_font_ratio": float(cfg.get("epub", "footnote_font_ratio", 0.82)),
                "extract_images": True,
                "optimize_images": bool(cfg.get("epub", "optimize_images", True)),
                "image_quality": int(cfg.get("epub", "image_quality", 82)),
                "cover_from_first_page": True,
                "preserve_display_pages_as_image": False,
                "non_latin_as_image": False,
                "center_align_as_image": False,
                "display_page_font_ratio": float(cfg.get("epub", "display_page_font_ratio", 1.65)),
                "display_page_dpi": int(cfg.get("epub", "display_page_dpi", 180)),
                "ocr_enabled": True,
                "ocr_languages": str(cfg.get("ocr", "languages", "eng+ind")),
                "ocr_dpi": int(cfg.get("ocr", "dpi", 300)),
                "min_ocr_confidence": float(cfg.get("ocr", "min_ocr_confidence", 40.0)),
                "mask_embedded_images": bool(cfg.get("ocr", "mask_embedded_images", True)),
                "filter_diagram_noise": bool(cfg.get("ocr", "filter_diagram_noise", True)),
            },
        }

    @app.get("/api/system")
    def system_stats():
        stats = get_server_stats(job_ttl_seconds=job_manager.job_ttl_seconds)
        stats["active_jobs"], stats["queued_jobs"] = job_manager.active_counts()
        return stats

    @app.post("/api/convert")
    async def convert(request: Request):
        if job_manager.is_shutting_down():
            raise HTTPException(
                status_code=503,
                detail="Server sedang di-restart. Silakan tunggu sebentar lalu kirim ulang.",
            )
        session_id = get_request_session_id(request)
        client_ip = get_trusted_client_ip(request)
        ip_wait = convert_ip_limiter.peek_cooldown(f"convert:{client_ip}", SESSION_SUBMIT_COOLDOWN_SECONDS)
        if ip_wait is not None:
            raise HTTPException(
                status_code=429,
                detail=(
                    f"Terlalu cepat: maksimal 1x submit per menit. "
                    f"Tunggu {ip_wait} detik lagi sebelum mengirim konversi baru."
                ),
            )
        if sum(job_manager.active_counts()) >= MAX_PENDING_JOBS:
            raise HTTPException(status_code=503, detail="Antrean konversi penuh. Coba lagi nanti.")
        form = await _upload_form(request, MAX_TOTAL_UPLOAD_BYTES + MAX_COVER_UPLOAD_BYTES,
                                  max_files=SESSION_MAX_ACTIVE_PDFS + 1)
        raw_pdfs = form.getlist("pdfs")
        pdfs = [item for item in raw_pdfs if isinstance(item, StarletteUploadFile) or hasattr(item, "read")]
        if not pdfs:
            raise HTTPException(status_code=400, detail="Pilih minimal satu file PDF.")

        raw_options = form.get("options", "{}")
        options_str = raw_options if isinstance(raw_options, str) else "{}"
        if len(options_str.encode("utf-8")) > MAX_OPTIONS_BYTES:
            raise HTTPException(status_code=413, detail="Opsi konversi terlalu besar.")
        try:
            parsed_options = json.loads(options_str) if options_str else {}
            if not isinstance(parsed_options, dict):
                parsed_options = {}
            parsed_options = {k: v for k, v in parsed_options.items() if k in LAYOUT_SETTING_KEYS or k == "formats"}
            _validate_web_options(parsed_options)
        except (ValueError, RecursionError) as exc:
            raise HTTPException(status_code=400, detail=f"Opsi tidak valid. Maksimal {MAX_PAGE_ENTRIES} pilihan per kolom halaman.") from exc

        valid_pdf_count = sum(
            1
            for upload in pdfs
            if (getattr(upload, "filename", "") or "").lower().endswith(".pdf")
        )
        if valid_pdf_count == 0:
            raise HTTPException(status_code=400, detail="Tidak ada file .pdf valid yang diunggah.")

        # Other submissions may have completed while the body was being received.
        if job_manager.is_shutting_down() or sum(job_manager.active_counts()) >= MAX_PENDING_JOBS:
            raise HTTPException(status_code=503, detail="Server sedang sibuk. Coba lagi nanti.")
        limit_error = job_manager.check_session_limits(session_id, incoming_pdf_count=valid_pdf_count)
        if limit_error:
            raise HTTPException(status_code=429, detail=limit_error)

        formats = parse_formats_option(parsed_options.get("formats", ["epub"]))
        rec = job_manager.create_job(formats=formats, options=parsed_options, session_id=session_id)

        saved_pdfs = 0
        total_bytes = 0
        try:
            for upload in pdfs:
                filename = getattr(upload, "filename", "") or ""
                if not filename:
                    continue
                fname = safe_output_filename(filename, fallback=f"doc_{saved_pdfs + 1}.pdf")
                if not fname.lower().endswith(".pdf"):
                    continue
                dest = rec.input_dir / fname
                file_bytes = 0
                with dest.open("wb") as fh:
                    while True:
                        chunk = await upload.read(65536)
                        if not chunk:
                            break
                        file_bytes += len(chunk)
                        total_bytes += len(chunk)
                        if file_bytes > MAX_PDF_UPLOAD_BYTES:
                            max_mb = max(1, round(MAX_PDF_UPLOAD_BYTES / (1024 * 1024)))
                            raise HTTPException(
                                status_code=413,
                                detail=f"Ukuran file PDF melebihi batas maksimum ({max_mb} MB).",
                            )
                        if total_bytes > MAX_TOTAL_UPLOAD_BYTES:
                            max_tot_mb = max(1, round(MAX_TOTAL_UPLOAD_BYTES / (1024 * 1024)))
                            raise HTTPException(
                                status_code=413,
                                detail=f"Total ukuran upload melebihi batas maksimum ({max_tot_mb} MB).",
                            )
                        fh.write(chunk)
                await upload.close()
                saved_pdfs += 1

            if saved_pdfs == 0:
                job_manager.delete(rec.job_id)
                raise HTTPException(status_code=400, detail="Tidak ada file .pdf valid yang diunggah.")

            cover = form.get("cover")
            if cover is not None and hasattr(cover, "read") and getattr(cover, "filename", ""):
                cover_name = safe_output_filename(getattr(cover, "filename", "cover.jpg"), fallback="cover.jpg")
                if Path(cover_name).suffix.lower() not in _ALLOWED_COVER_EXTS:
                    raise HTTPException(
                        status_code=400,
                        detail="Format cover harus JPG, PNG, WebP, atau GIF.",
                    )
                cover_dest = rec.job_dir / f"external_{cover_name}"
                cover_bytes = 0
                with cover_dest.open("wb") as fh:
                    while True:
                        chunk = await cover.read(65536)
                        if not chunk:
                            break
                        cover_bytes += len(chunk)
                        if cover_bytes > MAX_COVER_UPLOAD_BYTES:
                            max_cov_mb = max(1, round(MAX_COVER_UPLOAD_BYTES / (1024 * 1024)))
                            raise HTTPException(
                                status_code=413,
                                detail=f"Ukuran cover melebihi batas maksimum ({max_cov_mb} MB).",
                            )
                        fh.write(chunk)
                await cover.close()
                if cover_dest.stat().st_size > 0:
                    _validate_cover(cover_dest)
                    rec.external_cover_path = cover_dest
                    job_manager.save_status(rec)
        except (Exception, asyncio.CancelledError):
            job_manager.delete(rec.job_id)
            raise

        convert_ip_limiter.mark(f"convert:{client_ip}", window_seconds=max(120.0, float(SESSION_SUBMIT_COOLDOWN_SECONDS) * 2))
        job_manager.enqueue(rec.job_id)
        return JSONResponse(status_code=202, content={"job_id": rec.job_id, "status": rec.status})

    @app.post("/api/pdf/inspect")
    async def inspect_pdf_endpoint(request: Request):
        _check_pdf_editor_rate_limit(request)
        form = await _upload_form(request, MAX_PDF_UPLOAD_BYTES)
        pdf_file = form.get("file")
        if pdf_file is None or not hasattr(pdf_file, "read"):
            raise HTTPException(status_code=400, detail="File PDF wajib diunggah.")
        data = await _read_upload_limited(pdf_file, MAX_PDF_UPLOAD_BYTES, "PDF")
        if not data:
            raise HTTPException(status_code=400, detail="File PDF kosong.")
        try:
            info = inspect_pdf_bytes(data, include_layout=form.get("include_layout") == "1")
            info["filename"] = safe_output_filename(getattr(pdf_file, "filename", "dokumen.pdf") or "dokumen.pdf")
            return info
        except Exception as exc:
            _WEB_LOG.warning("inspect_pdf failed: %s", exc)
            raise HTTPException(status_code=400, detail="Gagal membaca file PDF. Pastikan file valid.") from exc

    @app.post("/api/pdf/preview")
    async def preview_pdf_page_endpoint(request: Request):
        _check_pdf_editor_rate_limit(request)
        form = await _upload_form(request, MAX_PDF_UPLOAD_BYTES)
        pdf_file = form.get("file")
        if pdf_file is None or not hasattr(pdf_file, "read"):
            raise HTTPException(status_code=400, detail="File PDF wajib diunggah.")
        data = await _read_upload_limited(pdf_file, MAX_PDF_UPLOAD_BYTES, "PDF")
        if not data:
            raise HTTPException(status_code=400, detail="File PDF kosong.")
        try:
            page_num = int(str(form.get("page") or "1").strip() or "1")
        except ValueError:
            page_num = 1
        try:
            img_bytes, media_type, page_count = render_pdf_page_preview_bytes(data, page_number=page_num)
            clamped = max(1, min(page_count, page_num))
            return Response(
                content=img_bytes,
                media_type=media_type,
                headers={
                    "Cache-Control": "no-store",
                    "X-PDF-Page": str(clamped),
                    "X-PDF-Page-Count": str(page_count),
                },
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Periksa dokumen dan parameter editor.") from exc
        except Exception as exc:
            _WEB_LOG.warning("preview_pdf failed: %s", exc)
            raise HTTPException(status_code=500, detail="Gagal merender preview halaman PDF.") from exc

    @app.post("/api/pdf/edit")
    async def edit_pdf_endpoint(request: Request):
        _check_pdf_editor_rate_limit(request)
        form = await _upload_form(request, MAX_PDF_UPLOAD_BYTES)
        pdf_file = form.get("file")
        if pdf_file is None or not hasattr(pdf_file, "read"):
            raise HTTPException(status_code=400, detail="File PDF wajib diunggah.")
        if any(len(str(form.get(key) or "")) > MAX_OPTIONS_BYTES for key in ("delete_pages", "crop_pages")):
            raise HTTPException(status_code=413, detail="Pilihan halaman terlalu panjang.")
        raw_name = getattr(pdf_file, "filename", "dokumen.pdf") or "dokumen.pdf"
        data = await _read_upload_limited(pdf_file, MAX_PDF_UPLOAD_BYTES, "PDF")
        if not data:
            raise HTTPException(status_code=400, detail="File PDF kosong.")

        def _f(key: str, default: float = 0.0) -> float:
            raw = form.get(key)
            if raw in (None, ""):
                return default
            try:
                return float(str(raw).replace(",", "."))
            except ValueError:
                return default

        try:
            out_bytes, summary = edit_pdf_bytes(
                data,
                delete_pages=str(form.get("delete_pages") or ""),
                crop_scope=str(form.get("crop_scope") or "all"),
                crop_pages=str(form.get("crop_pages") or ""),
                crop_unit=str(form.get("crop_unit") or "percent"),
                crop_top=_f("crop_top", 0.0),
                crop_right=_f("crop_right", 0.0),
                crop_bottom=_f("crop_bottom", 0.0),
                crop_left=_f("crop_left", 0.0),
                visual_margins=form.get("visual_margins") == "1",
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Periksa dokumen dan parameter editor.") from exc
        except Exception as exc:
            _WEB_LOG.warning("edit_pdf failed: %s", exc)
            raise HTTPException(status_code=500, detail="Gagal memproses edit PDF.") from exc

        stem = Path(raw_name).stem or "dokumen"
        out_name = safe_output_filename(f"{stem}_edited.pdf", fallback="dokumen_edited.pdf")
        return Response(
            content=out_bytes,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="{out_name}"',
                "Cache-Control": "no-store",
                "X-PDF-Original-Pages": str(summary["original_pages"]),
                "X-PDF-Output-Pages": str(summary["output_pages"]),
                "X-PDF-Deleted-Count": str(summary["deleted_count"]),
                "X-PDF-Cropped-Count": str(summary["cropped_count"]),
                "X-PDF-Filename": out_name,
            },
        )

    @app.get("/api/settings")
    def get_settings(request: Request):
        session_id = get_request_session_id(request)
        return {"settings": job_manager.load_settings(session_id=session_id)}

    @app.put("/api/settings")
    async def update_settings(request: Request):
        try:
            raw = bytearray()
            async for chunk in _bounded_stream(request, MAX_OPTIONS_BYTES):
                raw.extend(chunk)
            body = json.loads(raw)
        except BodyTooLarge as exc:
            raise HTTPException(status_code=413, detail="Pengaturan terlalu besar.") from exc
        except (ValueError, RecursionError) as exc:
            raise HTTPException(status_code=400, detail="Format JSON pengaturan tidak valid.") from exc
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="Body pengaturan harus berupa objek JSON.")
        payload = body.get("settings") if isinstance(body.get("settings"), dict) else body
        session_id = get_request_session_id(request)
        try:
            _validate_web_options(payload)
        except (ValueError, RecursionError) as exc:
            raise HTTPException(status_code=400, detail="Pilihan pengaturan tidak valid.") from exc
        saved = job_manager.save_settings(payload, session_id=session_id)
        return {"settings": saved}

    @app.get("/api/jobs")
    def list_jobs(request: Request):
        session_id = get_request_session_id(request)
        jobs = job_manager.list_jobs(session_id=session_id)
        active_pdfs = sum(
            _active_pdf_count(j)
            for j in jobs
            if j.get("status") in ("queued", "running")
        )
        return {
            "jobs": jobs,
            "ttl_seconds": job_manager.job_ttl_seconds,
            "history_count": len(jobs),
            "active_pdfs": active_pdfs,
            "limits": {
                "cooldown_seconds": SESSION_SUBMIT_COOLDOWN_SECONDS,
                "max_active_pdfs": SESSION_MAX_ACTIVE_PDFS,
                "max_history_jobs": SESSION_MAX_HISTORY_JOBS,
            },
        }

    @app.post("/api/jobs/cleanup")
    def cleanup_jobs(request: Request):
        session_id = get_request_session_id(request)
        result = job_manager.cleanup_all_finished(session_id=session_id)
        return result

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: str, request: Request):
        rec = job_manager.get(job_id)
        if rec is None:
            raise HTTPException(status_code=404, detail="Job konversi tidak ditemukan.")
        _ensure_job_owner(rec, request)
        return rec.public_dict()

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel_job(job_id: str, request: Request):
        existing = job_manager.get(job_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="Job konversi tidak ditemukan.")
        _ensure_job_owner(existing, request)
        rec = job_manager.cancel_job(job_id)
        if rec is None:
            raise HTTPException(status_code=404, detail="Job konversi tidak ditemukan.")
        return rec.public_dict()

    @app.get("/api/jobs/{job_id}/inspect/{filename}")
    def inspect_file(job_id: str, filename: str, request: Request):
        rec = job_manager.get(job_id)
        if rec is None:
            raise HTTPException(status_code=404, detail="Job konversi tidak ditemukan.")
        _ensure_job_owner(rec, request)
        target = resolve_job_file(rec.output_dir, filename)
        if target is None or not target.exists():
            raise HTTPException(status_code=404, detail="File hasil tidak ditemukan.")
        fmt = target.parent.name if target.parent != rec.output_dir else target.suffix.lstrip(".")
        info = inspect_output_file(target, format_name=fmt)
        # Fallback metadata from job summary if non-EPUB (e.g., AZW3)
        if not info["metadata"] and rec.summaries:
            first_summary = rec.summaries[0]
            if first_summary.get("title"):
                info["metadata"]["title"] = str(first_summary["title"])
        if target.suffix.lower() == ".epub":
            info["font"] = extract_epub_font_settings(target)
            cov = extract_epub_cover(target)
            info["has_cover"] = cov is not None
            info["cover_url"] = (
                f"/api/jobs/{job_id}/cover/{target.name}?t={int(target.stat().st_mtime)}"
                if cov is not None
                else ""
            )
        return info

    @app.get("/api/jobs/{job_id}/cover/{filename}")
    def get_epub_cover(job_id: str, filename: str, request: Request):
        rec = job_manager.get(job_id)
        if rec is None:
            raise HTTPException(status_code=404, detail="Job konversi tidak ditemukan.")
        _ensure_job_owner(rec, request)
        target = resolve_job_file(rec.output_dir, filename)
        if target is None or not target.exists() or target.suffix.lower() != ".epub":
            raise HTTPException(status_code=404, detail="File EPUB tidak ditemukan.")
        cov = extract_epub_cover(target)
        if cov is None:
            raise HTTPException(status_code=404, detail="Cover tidak ditemukan di dalam EPUB.")
        data, media_type = cov
        return Response(content=data, media_type=media_type, headers={"Cache-Control": "no-store"})

    @app.post("/api/jobs/{job_id}/edit/{filename}")
    async def edit_epub_file(job_id: str, filename: str, request: Request):
        rec = job_manager.get(job_id)
        if rec is None:
            raise HTTPException(status_code=404, detail="Job konversi tidak ditemukan.")
        _ensure_job_owner(rec, request)
        target = resolve_job_file(rec.output_dir, filename)
        if target is None or not target.exists() or target.suffix.lower() != ".epub":
            raise HTTPException(status_code=404, detail="File EPUB tidak ditemukan.")

        form = await _upload_form(request, MAX_COVER_UPLOAD_BYTES)
        raw_payload = str(form.get("payload") or "{}")
        if len(raw_payload) > 256 * 1024:
            raise HTTPException(status_code=413, detail="Ukuran payload metadata terlalu besar.")
        try:
            payload = json.loads(raw_payload) if raw_payload else {}
            if not isinstance(payload, dict):
                payload = {}
        except (ValueError, RecursionError) as exc:
            raise HTTPException(status_code=400, detail="Format JSON tidak valid.") from exc

        metadata = payload.get("metadata") if isinstance(payload.get("metadata"), dict) else None
        chapters = payload.get("chapters") if isinstance(payload.get("chapters"), list) else None
        font = payload.get("font") if isinstance(payload.get("font"), dict) else None

        cover_bytes = None
        cover_filename = "cover.jpg"
        cover = form.get("cover")
        if cover is not None and hasattr(cover, "read") and getattr(cover, "filename", ""):
            cover_filename = safe_output_filename(getattr(cover, "filename", "cover.jpg"), fallback="cover.jpg")
            if Path(cover_filename).suffix.lower() not in _ALLOWED_COVER_EXTS:
                raise HTTPException(status_code=400, detail="Format cover harus JPG, PNG, WebP, atau GIF.")
            cover_bytes = await _read_upload_limited(cover, MAX_COVER_UPLOAD_BYTES, "gambar cover")
            _validate_cover(io.BytesIO(cover_bytes))

        try:
            res = update_epub(
                epub_path=target,
                metadata=metadata,
                chapters=chapters,
                font=font,
                cover_bytes=cover_bytes if cover_bytes else None,
                cover_filename=cover_filename,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Periksa dokumen dan parameter editor.") from exc
        except Exception as exc:
            _WEB_LOG.warning("edit_epub failed: %s", exc)
            raise HTTPException(status_code=500, detail="Gagal memperbarui file EPUB.") from exc

        # Invalidate cached ZIP archive so next download-all reflects edited EPUB
        stale_zip = rec.job_dir / f"hasil_konversi_{job_id}.zip"
        if stale_zip.exists():
            try:
                stale_zip.unlink()
            except OSError:
                pass

        # Update stored size_bytes in job outputs
        new_size = int(res.get("size_bytes", target.stat().st_size))
        for item in rec.outputs:
            if item.get("filename") == target.name:
                item["size_bytes"] = new_size
        if metadata and str(metadata.get("title") or "").strip():
            new_title = str(metadata["title"]).strip()
            for s_item in rec.summaries:
                if any(f.get("filename") == target.name for f in s_item.get("formats", [])):
                    s_item["title"] = new_title
        job_manager.save_status(rec)

        info = inspect_output_file(target, format_name="epub")
        info["font"] = extract_epub_font_settings(target)
        cov = extract_epub_cover(target)
        info["has_cover"] = cov is not None
        info["cover_url"] = f"/api/jobs/{job_id}/cover/{target.name}?t={int(target.stat().st_mtime)}" if cov is not None else ""
        return {"updated": True, "size_bytes": new_size, "info": info}


    @app.get("/api/jobs/{job_id}/download/{filename}")
    def download_file(job_id: str, filename: str, request: Request):
        rec = job_manager.get(job_id)
        if rec is None:
            raise HTTPException(status_code=404, detail="Job konversi tidak ditemukan.")
        _ensure_job_owner(rec, request)
        target = resolve_job_file(rec.output_dir, filename)
        if target is None or not target.exists():
            raise HTTPException(status_code=404, detail="File hasil tidak ditemukan.")
        return FileResponse(path=target, filename=target.name, media_type="application/octet-stream")

    @app.get("/api/jobs/{job_id}/download-all")
    def download_all(job_id: str, request: Request):
        rec = job_manager.get(job_id)
        if rec is None:
            raise HTTPException(status_code=404, detail="Job konversi tidak ditemukan.")
        _ensure_job_owner(rec, request)
        if not rec.outputs:
            raise HTTPException(status_code=404, detail="Belum ada file hasil untuk diunduh.")
        zip_path = rec.job_dir / f"hasil_konversi_{job_id}.zip"
        targets: list[tuple[dict[str, Any], Path]] = []
        latest_mtime = 0.0
        for item in rec.outputs:
            target = resolve_job_file(rec.output_dir, item["filename"])
            if target is not None and target.exists():
                targets.append((item, target))
                try:
                    latest_mtime = max(latest_mtime, target.stat().st_mtime)
                except OSError:
                    pass
        if not targets:
            raise HTTPException(status_code=404, detail="Belum ada file hasil untuk diunduh.")

        need_rebuild = not zip_path.exists()
        if not need_rebuild:
            try:
                need_rebuild = zip_path.stat().st_mtime < latest_mtime
            except OSError:
                need_rebuild = True
        if need_rebuild:
            tmp_zip = rec.job_dir / f".zip.{os.getpid()}.{threading.get_ident()}.tmp"
            with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for item, target in targets:
                    zf.write(target, arcname=f"{item['format']}/{target.name}")
            os.replace(tmp_zip, zip_path)
        return FileResponse(path=zip_path, filename=zip_path.name, media_type="application/zip")

    @app.delete("/api/jobs/{job_id}")
    def delete_job(job_id: str, request: Request):
        rec = job_manager.get(job_id)
        if rec is None:
            raise HTTPException(status_code=404, detail="Job konversi tidak ditemukan.")
        _ensure_job_owner(rec, request)
        if not job_manager.delete(job_id):
            raise HTTPException(status_code=404, detail="Job konversi tidak ditemukan.")
        return {"deleted": True}

    return app


def cli_main() -> None:
    parser = argparse.ArgumentParser(
        prog="pdfmulti-web",
        description="Jalankan antarmuka Web/PWA Universal PDF Multi-Format Ebook Converter (FastAPI + Uvicorn).",
    )
    parser.add_argument("--host", default="0.0.0.0", help="Host listen (default: 0.0.0.0 agar bisa diakses dari LAN/HP).")
    parser.add_argument("--port", type=int, default=8000, help="Port server web (default: 8000).")
    parser.add_argument("--max-jobs", type=int, default=DEFAULT_MAX_CONCURRENT_JOBS, help=f"Jumlah maksimal konversi paralel antar tab (default: {DEFAULT_MAX_CONCURRENT_JOBS}).")
    parser.add_argument("--workers", type=int, default=1, help="Jumlah worker Uvicorn (default: 1; aman > 1 karena status job disimpan di disk).")
    parser.add_argument("--job-ttl-seconds", type=int, default=DEFAULT_JOB_TTL_SECONDS, help="Hapus otomatis folder job yang lebih lama dari N detik (default: 3600 = 1 jam; 0 untuk nonaktif).")
    parser.add_argument("--jobs-dir", default=None, help="Folder penyimpanan job (input/ & output/) di luar project. Bisa juga lewat env WEB_JOBS_DIR.")
    parser.add_argument("--reload", action="store_true", help="Aktifkan auto-reload untuk pengembangan.")
    args = parser.parse_args()

    os.environ["WEB_MAX_CONCURRENT_JOBS"] = str(max(1, args.max_jobs))
    os.environ["WEB_JOB_TTL_SECONDS"] = str(max(0, args.job_ttl_seconds))
    if args.jobs_dir:
        resolved_jobs_dir = resolve_jobs_dir(args.jobs_dir)
        resolved_jobs_dir.mkdir(parents=True, exist_ok=True)
        os.environ["WEB_JOBS_DIR"] = str(resolved_jobs_dir)
    print(f"Folder job (input/output): {resolve_jobs_dir()}")

    try:
        import uvicorn
    except ImportError as exc:
        raise SystemExit(
            "Uvicorn belum terpasang. Jalankan:\n"
            "  pip install fastapi 'uvicorn[standard]' python-multipart"
        ) from exc

    uvicorn.run(
        "pdfmulti.web_app:create_app",
        factory=True,
        host=args.host,
        port=args.port,
        workers=max(1, args.workers),
        reload=args.reload,
    )
