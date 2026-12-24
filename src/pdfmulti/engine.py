"""High-level orchestration engine for PDF multi-format conversion (single & batch)."""

from __future__ import annotations

import logging
import re
import shutil
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable, Optional

from .config import ConfigManager
from .epub_builder import EPUBBuilder
from .kindle_encoder import KindleEncoder
from .logger import ConversionCancelledError, ConverterError, setup_logger
from .models import ConversionResult, DocumentData
from .pdf_reader import PDFAnalyzer
from .xteink_encoder import XteinkEncoder

SUPPORTED_FORMATS = ("epub", "azw3", "xtc", "xtch", "xtcz")
ProgressCallback = Callable[[str, int, int], None]

_FORBIDDEN_FILENAME_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_MULTISPACE_RE = re.compile(r"\s+")


def sanitize_filename(title: str, fallback: str = "Untitled Document", max_length: int = 120) -> str:
    """Convert a book metadata title into a safe cross-platform filename stem."""
    raw = (title or "").strip()
    if not raw or raw.lower() in ("untitled", "untitled document"):
        raw = (fallback or "Untitled Document").strip()
    cleaned = _FORBIDDEN_FILENAME_CHARS_RE.sub(" ", raw)
    cleaned = _MULTISPACE_RE.sub(" ", cleaned).strip(" .")
    if not cleaned:
        cleaned = "Untitled Document"
    if len(cleaned) > max_length:
        cleaned = cleaned[:max_length].rstrip(" .")
    return cleaned or "Untitled Document"


def discover_pdfs(source: Path | str, recursive: bool = False) -> list[Path]:
    """Return sorted list of PDF files from a file path or directory."""
    target = Path(source)
    if not target.exists():
        raise FileNotFoundError(f"Path sumber tidak ditemukan: {target}")
    if target.is_file():
        return [target]
    pattern = "**/*" if recursive else "*"
    pdfs = [
        p for p in target.glob(pattern)
        if p.is_file() and p.suffix.lower() == ".pdf"
    ]
    pdfs.sort(key=lambda p: p.name.lower())
    return pdfs


class ConversionEngine:
    """Coordinates PDF analysis and modular output format encoders."""

    def __init__(self, config: Optional[ConfigManager] = None, logger: Optional[logging.Logger] = None):
        self.config = config or ConfigManager()
        self.logger = logger or setup_logger(
            log_dir=self.config.get("general", "log_dir", "logs"),
            level=str(self.config.get("general", "log_level", "INFO")),
        )
        self.analyzer = PDFAnalyzer(self.config, logger=self.logger)
        self.epub_builder = EPUBBuilder(self.config, logger=self.logger)
        self.kindle_encoder = KindleEncoder(self.config, logger=self.logger)
        self.xteink_encoder = XteinkEncoder(self.config, logger=self.logger)

    def check_dependencies(self) -> dict[str, bool]:
        """Inspect availability of internal and external backends."""
        return {
            "pdf_backend": self.analyzer.available_backend() != "none",
            "tesseract_ocr": self.analyzer.ocr.is_available(),
            "calibre_ebook_convert": self.kindle_encoder.is_available(),
            "epubcheck": shutil.which("epubcheck") is not None,
            "lz4": self._has_lz4(),
        }

    @staticmethod
    def _has_lz4() -> bool:
        try:
            import lz4.block  # noqa: F401
            return True
        except ImportError:
            return False

    def _normalize_formats(self, formats: list[str]) -> list[str]:
        normalized: list[str] = []
        for fmt in formats:
            f = fmt.strip().lower()
            if f == "all":
                for item in SUPPORTED_FORMATS:
                    if item not in normalized:
                        normalized.append(item)
            elif f in SUPPORTED_FORMATS and f not in normalized:
                normalized.append(f)
            elif f not in SUPPORTED_FORMATS:
                self.logger.warning("Format tidak didukung diabaikan: %s", f)
        if not normalized:
            raise ValueError(
                f"Tidak ada format valid yang dipilih. Gunakan: {', '.join(SUPPORTED_FORMATS)} atau 'all'."
            )
        return normalized

    def _resolve_output_path(
        self,
        out_dir: Path,
        fmt: str,
        stem: str,
        organize_by_format: bool,
        used_names: Optional[dict[str, set[str]]] = None,
        used_names_lock: Optional[threading.Lock] = None,
    ) -> Path:
        folder = (out_dir / fmt) if organize_by_format else out_dir
        folder.mkdir(parents=True, exist_ok=True)

        candidate_stem = stem
        if used_names is not None:
            if used_names_lock is not None:
                with used_names_lock:
                    seen = used_names.setdefault(fmt, set())
                    counter = 2
                    while candidate_stem.lower() in seen:
                        candidate_stem = f"{stem} ({counter})"
                        counter += 1
                    seen.add(candidate_stem.lower())
            else:
                seen = used_names.setdefault(fmt, set())
                counter = 2
                while candidate_stem.lower() in seen:
                    candidate_stem = f"{stem} ({counter})"
                    counter += 1
                seen.add(candidate_stem.lower())
        return folder / f"{candidate_stem}.{fmt}"

    def convert(
        self,
        pdf_path: Path | str,
        formats: list[str],
        output_dir: Optional[Path | str] = None,
        progress_cb: Optional[ProgressCallback] = None,
        _used_names: Optional[dict[str, set[str]]] = None,
        _used_names_lock: Optional[threading.Lock] = None,
        is_cancelled: Optional[Callable[[], bool]] = None,
    ) -> tuple[DocumentData, list[ConversionResult]]:
        """Analyze one PDF and convert it to one or more requested ebook formats."""
        normalized_formats = self._normalize_formats(formats)
        out_dir = Path(output_dir or self.config.get("general", "output_dir", "output"))
        out_dir.mkdir(parents=True, exist_ok=True)

        organize_by_format = bool(self.config.get("general", "organize_by_format", True))
        use_meta_title = bool(self.config.get("general", "use_metadata_title_filename", True))

        if is_cancelled and is_cancelled():
            raise ConversionCancelledError("Konversi dibatalkan oleh pengguna.")
        doc = self.analyzer.analyze(pdf_path, progress_cb=progress_cb, is_cancelled=is_cancelled)
        fallback_stem = Path(pdf_path).stem
        base_stem = (
            sanitize_filename(doc.metadata.title, fallback=fallback_stem)
            if use_meta_title
            else sanitize_filename(fallback_stem, fallback=fallback_stem)
        )

        results: list[ConversionResult] = []
        want_epub = "epub" in normalized_formats
        want_azw3 = "azw3" in normalized_formats

        epub_path_for_kindle: Optional[Path] = None
        temp_dir_obj: Optional[tempfile.TemporaryDirectory[str]] = None

        try:
            if want_epub or want_azw3:
                if want_epub:
                    target_epub = self._resolve_output_path(
                        out_dir, "epub", base_stem, organize_by_format, _used_names, _used_names_lock
                    )
                else:
                    temp_dir_obj = tempfile.TemporaryDirectory(prefix="pdfmulti_epub_")
                    target_epub = Path(temp_dir_obj.name) / f"{base_stem}.epub"

                if is_cancelled and is_cancelled():
                    raise ConversionCancelledError("Konversi dibatalkan oleh pengguna.")
                if progress_cb:
                    progress_cb("Membangun EPUB 3", 1, 1)
                epub_res = self.epub_builder.build(doc, target_epub)
                epub_path_for_kindle = epub_res.output_path if epub_res.success else target_epub
                if want_epub:
                    results.append(epub_res)

            for fmt in normalized_formats:
                if is_cancelled and is_cancelled():
                    raise ConversionCancelledError("Konversi dibatalkan oleh pengguna.")
                if fmt == "epub":
                    continue
                if fmt == "azw3":
                    if progress_cb:
                        progress_cb("Mengonversi Kindle AZW3", 1, 1)
                    target_azw3 = self._resolve_output_path(
                        out_dir, "azw3", base_stem, organize_by_format, _used_names, _used_names_lock
                    )
                    results.append(
                        self.kindle_encoder.encode_from_epub(
                            epub_path_for_kindle or target_azw3.with_suffix(".epub"),
                            target_azw3,
                        )
                    )
                elif fmt in ("xtc", "xtch", "xtcz"):
                    if progress_cb:
                        progress_cb(f"Mengonversi Xteink {fmt.upper()}", 1, 1)
                    target_xt = self._resolve_output_path(
                        out_dir, fmt, base_stem, organize_by_format, _used_names, _used_names_lock
                    )
                    results.append(
                        self.xteink_encoder.encode(
                            doc=doc,
                            fmt=fmt,
                            output_path=target_xt,
                            render_page_fn=self.analyzer.render_page_image,
                        )
                    )
        finally:
            if temp_dir_obj is not None:
                temp_dir_obj.cleanup()

        return doc, results

    def convert_batch(
        self,
        source: Path | str,
        formats: list[str],
        output_dir: Optional[Path | str] = None,
        recursive: bool = False,
        progress_cb: Optional[ProgressCallback] = None,
        max_workers: int = 1,
        slot_semaphore: Optional[threading.BoundedSemaphore] = None,
        is_cancelled: Optional[Callable[[], bool]] = None,
        book_status_cb: Optional[Callable[[list[dict[str, Any]]], None]] = None,
        retain_documents: bool = True,
    ) -> list[tuple[Path, Optional[DocumentData], list[ConversionResult], Optional[str]]]:
        """Convert all PDFs in a folder (or a single PDF) into per-format subfolders.

        When ``max_workers > 1`` and multiple PDFs are found, books are converted
        in parallel (bounded by ``slot_semaphore`` if provided so total concurrency
        across multiple jobs never exceeds the configured worker limit).

        With retain_documents=False only metadata and stats survive each conversion.
        Returns a list of tuples: (pdf_path, doc_or_none, results, error_message_or_none).
        """
        pdf_files = discover_pdfs(source, recursive=recursive)
        if not pdf_files:
            raise ValueError(f"Tidak ditemukan file PDF di: {source}")

        normalized_formats = self._normalize_formats(formats)
        used_names: dict[str, set[str]] = {}
        used_names_lock = threading.Lock()
        total_books = len(pdf_files)
        effective_workers = max(1, min(int(max_workers or 1), total_books))
        book_states: list[dict[str, Any]] = [
            {
                "index": idx,
                "filename": pf.name,
                "status": "queued",
                "stage": "Menunggu antrean...",
                "current": 0,
                "total": 0,
                "progress_pct": 0,
                "error": "",
                "logs": [],
            }
            for idx, pf in enumerate(pdf_files, start=1)
        ]
        books_lock = threading.Lock()
        _MAX_BOOK_LOGS = 60

        def _emit_books(force: bool = False) -> None:
            if not book_status_cb:
                return
            with books_lock:
                snapshot = [
                    {**b, "logs": list(b["logs"][-_MAX_BOOK_LOGS:])}
                    for b in book_states
                ]
            book_status_cb(snapshot)

        def _update_book(idx: int, **fields: Any) -> None:
            with books_lock:
                state = book_states[idx - 1]
                state.update(fields)
            _emit_books()

        def _make_book_logger(idx: int) -> tuple[logging.Logger, logging.Handler]:
            book_logger = logging.Logger(f"{self.logger.name}.book{idx}")
            book_logger.setLevel(logging.INFO)
            book_logger.propagate = False

            parent_logger = self.logger

            class _BookHandler(logging.Handler):
                def __init__(self) -> None:
                    super().__init__(level=logging.INFO)
                    self.setFormatter(logging.Formatter("%(asctime)s | %(levelname)s | %(message)s", "%H:%M:%S"))

                def emit(self, record: logging.LogRecord) -> None:
                    try:
                        msg = self.format(record)
                        with books_lock:
                            lst = book_states[idx - 1]["logs"]
                            lst.append(msg)
                            if len(lst) > _MAX_BOOK_LOGS * 2:
                                book_states[idx - 1]["logs"] = lst[-_MAX_BOOK_LOGS:]
                        parent_logger.handle(record)
                    except Exception:
                        pass

            handler = _BookHandler()
            book_logger.addHandler(handler)
            return book_logger, handler

        _emit_books(force=True)

        def _acquire_slot() -> bool:
            if slot_semaphore is None:
                return True
            while not slot_semaphore.acquire(timeout=0.15):
                if is_cancelled and is_cancelled():
                    return False
            return True

        def _process_one(
            idx: int,
            pdf_file: Path,
            worker_engine: ConversionEngine,
            on_progress: Optional[ProgressCallback],
        ) -> tuple[Path, Optional[DocumentData], list[ConversionResult], Optional[str]]:
            if is_cancelled and is_cancelled():
                self.logger.info("[%d/%d] Dilewati karena dibatalkan: %s", idx, total_books, pdf_file.name)
                _update_book(idx, status="cancelled", stage="Dibatalkan oleh pengguna.", error="")
                return (pdf_file, None, [], "Dibatalkan oleh pengguna.")
            _update_book(idx, status="running", stage="Memulai proses...", progress_pct=max(2, book_states[idx - 1]["progress_pct"]))
            worker_engine.logger.info("[%d/%d] Memproses PDF: %s", idx, total_books, pdf_file.name)
            try:
                doc, results = worker_engine.convert(
                    pdf_path=pdf_file,
                    formats=normalized_formats,
                    output_dir=output_dir,
                    progress_cb=on_progress,
                    _used_names=used_names,
                    _used_names_lock=used_names_lock,
                    is_cancelled=is_cancelled,
                )
                any_ok = any(r.success for r in results) if results else True
                if any_ok:
                    _update_book(idx, status="completed", stage="Selesai!", progress_pct=100, error="")
                else:
                    first_err = next((r.message for r in results if not r.success and r.message), "Gagal membuat output.")
                    _update_book(idx, status="failed", stage="Gagal konversi.", error=first_err)
                if not retain_documents:
                    doc = DocumentData(source_path=pdf_file, metadata=doc.metadata, stats=doc.stats,
                                       backend_used=doc.backend_used)
                return (pdf_file, doc, results, None)
            except ConversionCancelledError:
                worker_engine.logger.info("Konversi '%s' dibatalkan oleh pengguna.", pdf_file.name)
                _update_book(idx, status="cancelled", stage="Dibatalkan oleh pengguna.", error="")
                return (pdf_file, None, [], "Dibatalkan oleh pengguna.")
            except (ConverterError, ValueError) as exc:
                worker_engine.logger.error("Gagal memproses '%s': %s", pdf_file.name, exc)
                _update_book(idx, status="failed", stage="Gagal memproses PDF.", error=str(exc))
                return (pdf_file, None, [], str(exc))
            except Exception as exc:
                worker_engine.logger.exception("Kesalahan tidak terduga pada '%s'.", pdf_file.name)
                _update_book(idx, status="failed", stage="Kesalahan tidak terduga.", error=str(exc))
                return (pdf_file, None, [], str(exc))

        # Sequential fast path (single PDF or single worker)
        if effective_workers <= 1:
            batch_outcomes: list[tuple[Path, Optional[DocumentData], list[ConversionResult], Optional[str]]] = []
            for idx, pdf_file in enumerate(pdf_files, start=1):
                if is_cancelled and is_cancelled():
                    batch_outcomes.append((pdf_file, None, [], "Dibatalkan oleh pengguna."))
                    continue

                def _seq_progress(stage: str, current: int, total: int, _idx: int = idx, _name: str = pdf_file.name) -> None:
                    frac = min(1.0, max(0.0, current / total)) if total > 0 else 0.0
                    pct = min(99, int(frac * 100)) if total > 0 else book_states[_idx - 1]["progress_pct"]
                    _update_book(_idx, status="running", stage=stage, current=current, total=total, progress_pct=max(book_states[_idx - 1]["progress_pct"], pct))
                    if not progress_cb:
                        return
                    if total_books == 1:
                        progress_cb(stage, current, total)
                        return
                    agg_pct = min(99, int((((_idx - 1) + frac) / total_books) * 100))
                    progress_cb(f"[{_idx}/{total_books}] {_name} — {stage}", agg_pct, 100)

                book_logger, book_handler = _make_book_logger(idx)
                book_engine = self if effective_workers == 1 and total_books == 1 and not book_status_cb else ConversionEngine(config=self.config, logger=book_logger)
                try:
                    if slot_semaphore is not None:
                        if not _acquire_slot():
                            _update_book(idx, status="cancelled", stage="Dibatalkan oleh pengguna.", error="")
                            batch_outcomes.append((pdf_file, None, [], "Dibatalkan oleh pengguna."))
                            continue
                        try:
                            batch_outcomes.append(_process_one(idx, pdf_file, book_engine, _seq_progress))
                        finally:
                            slot_semaphore.release()
                    else:
                        batch_outcomes.append(_process_one(idx, pdf_file, book_engine, _seq_progress))
                finally:
                    book_logger.removeHandler(book_handler)
            return batch_outcomes

        # Parallel path: each book gets an isolated ConversionEngine instance
        ordered_outcomes: list[Optional[tuple[Path, Optional[DocumentData], list[ConversionResult], Optional[str]]]] = [
            None
        ] * total_books
        completed_count = 0
        book_fracs: dict[int, float] = {}
        progress_lock = threading.Lock()

        def _worker(idx: int, pdf_file: Path) -> tuple[int, tuple[Path, Optional[DocumentData], list[ConversionResult], Optional[str]]]:
            def _book_progress(stage: str, current: int, total: int) -> None:
                frac = min(0.98, max(0.0, current / total)) if total > 0 else 0.0
                pct = min(98, int(frac * 100)) if total > 0 else book_states[idx - 1]["progress_pct"]
                _update_book(
                    idx,
                    status="running",
                    stage=stage,
                    current=current,
                    total=total,
                    progress_pct=max(book_states[idx - 1]["progress_pct"], pct),
                )
                if not progress_cb:
                    return
                with progress_lock:
                    if total > 0 and frac >= book_fracs.get(idx, 0.0):
                        book_fracs[idx] = frac
                    agg_pct = min(99, int((sum(book_fracs.values()) / total_books) * 100))
                    progress_cb(
                        f"[{completed_count}/{total_books} selesai] {pdf_file.name} — {stage}",
                        agg_pct,
                        100,
                    )

            book_logger, book_handler = _make_book_logger(idx)
            worker_engine = ConversionEngine(config=self.config, logger=book_logger)
            try:
                if slot_semaphore is not None:
                    if not _acquire_slot():
                        _update_book(idx, status="cancelled", stage="Dibatalkan oleh pengguna.", error="")
                        return idx, (pdf_file, None, [], "Dibatalkan oleh pengguna.")
                    try:
                        outcome = _process_one(idx, pdf_file, worker_engine, _book_progress)
                    finally:
                        slot_semaphore.release()
                else:
                    outcome = _process_one(idx, pdf_file, worker_engine, _book_progress)
                return idx, outcome
            finally:
                book_logger.removeHandler(book_handler)

        with ThreadPoolExecutor(max_workers=effective_workers, thread_name_prefix="pdfmulti-book") as pool:
            futures = [pool.submit(_worker, idx, pdf_file) for idx, pdf_file in enumerate(pdf_files, start=1)]
            for fut in as_completed(futures):
                idx, outcome = fut.result()
                ordered_outcomes[idx - 1] = outcome
                with progress_lock:
                    completed_count += 1
                    book_fracs[idx] = 1.0
                    agg_pct = min(99, int((sum(book_fracs.values()) / total_books) * 100)) if completed_count < total_books else 100
                    if progress_cb:
                        progress_cb(
                            f"Selesai {completed_count}/{total_books} buku",
                            agg_pct,
                            100,
                        )

        return [item for item in ordered_outcomes if item is not None]
