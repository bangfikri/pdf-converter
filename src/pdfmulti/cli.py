"""Command-line interface for Universal PDF Multi-Format Ebook Converter."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Optional, Sequence

from .config import ConfigManager
from .engine import SUPPORTED_FORMATS, ConversionEngine
from .logger import ConverterError, setup_logger


def _render_progress(stage: str, current: int, total: int) -> None:
    if total <= 0:
        return
    pct = int((current / total) * 100)
    bar_len = 24
    filled = int(bar_len * current / total)
    bar = "#" * filled + "-" * (bar_len - filled)
    sys.stdout.write(f"\r[{bar}] {pct:3d}% | {stage} ({current}/{total})")
    sys.stdout.flush()
    if current >= total:
        sys.stdout.write("\n")
        sys.stdout.flush()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pdfmulti",
        description=(
            "Universal PDF Multi-Format Ebook Converter — "
            "Konversi satu PDF atau seluruh PDF di dalam folder ke EPUB 3, Kindle AZW3, Xteink XTC/XTCH/XTCZ."
        ),
    )
    parser.add_argument(
        "input_path",
        nargs="?",
        help="Path ke file PDF sumber atau folder berisi PDF (default: folder 'pdf/' dari settings.json).",
    )
    parser.add_argument(
        "--input-dir",
        dest="input_dir",
        default=None,
        help="Folder sumber PDF untuk konversi massal (default: 'pdf').",
    )
    parser.add_argument(
        "--recursive",
        action="store_true",
        help="Cari file PDF secara rekursif di dalam subfolder.",
    )
    parser.add_argument(
        "-f",
        "--format",
        dest="formats",
        default="epub",
        help=(
            f"Format output, pisahkan dengan koma (contoh: epub,azw3,xtc) atau 'all'. "
            f"Didukung: {', '.join(SUPPORTED_FORMATS)}."
        ),
    )
    parser.add_argument(
        "-o",
        "--output-dir",
        dest="output_dir",
        default=None,
        help="Folder tujuan utama (hasil disimpan ke subfolder tiap format, contoh: output/epub/).",
    )
    parser.add_argument(
        "--flat-output",
        action="store_true",
        help="Simpan semua hasil langsung di folder output tanpa subfolder per format.",
    )
    parser.add_argument(
        "--use-source-filename",
        action="store_true",
        help="Gunakan nama file PDF sumber alih-alih metadata judul buku.",
    )
    parser.add_argument(
        "-c",
        "--config",
        dest="config_path",
        default=None,
        help="Path file konfigurasi JSON (default: config/settings.json).",
    )
    parser.add_argument(
        "--ocr-lang",
        dest="ocr_lang",
        default=None,
        help="Bahasa Tesseract OCR, contoh: eng+ind, ind, eng.",
    )
    parser.add_argument(
        "--no-ocr",
        action="store_true",
        help="Nonaktifkan OCR otomatis.",
    )
    parser.add_argument(
        "--keep-page-numbers",
        action="store_true",
        help="Jangan hapus nomor halaman tercetak di margin.",
    )
    parser.add_argument(
        "--no-footnotes",
        action="store_true",
        help="Jangan pisahkan footnote dari teks utama.",
    )
    parser.add_argument(
        "--footnote-ratio",
        type=float,
        default=None,
        help="Rasio ukuran font footnote dibanding teks utama (default: 0.82).",
    )
    parser.add_argument(
        "--no-images",
        action="store_true",
        help="Nonaktifkan ekstraksi gambar/ilustrasi konten.",
    )
    parser.add_argument(
        "--cover",
        dest="cover_image",
        default=None,
        help="Path ke file gambar eksternal (JPG/PNG/WebP) sebagai cover EPUB.",
    )
    parser.add_argument(
        "--no-cover",
        action="store_true",
        help="Jangan gunakan halaman pertama PDF sebagai cover EPUB.",
    )
    parser.add_argument(
        "--image-pages",
        dest="image_pages",
        default=None,
        help="Nomor halaman PDF (1-based) yang selalu disimpan sebagai gambar tanpa diubah ke teks, contoh: '2,3,41,109-111'.",
    )
    parser.add_argument(
        "--exclude-pages",
        dest="exclude_pages",
        default=None,
        help="Nomor halaman PDF (1-based) yang dihapus/dilewati dari hasil konversi, contoh: '5,218-220'.",
    )
    parser.add_argument(
        "--keep-blank-pages",
        action="store_true",
        help="Jangan hapus halaman kosong (putih polos atau hitam polos) secara otomatis.",
    )
    parser.add_argument(
        "--preserve-font-styles",
        action="store_true",
        help="Pertahankan style font inline (bold, italic, monospace, superscript) dari PDF (default: aktif).",
    )
    parser.add_argument(
        "--no-font-styles",
        action="store_true",
        help="Nonaktifkan pelestarian style font inline (output teks polos).",
    )
    parser.add_argument(
        "--non-latin-as-image",
        action="store_true",
        help="Simpan teks non-Latin (mis. Arab/Quran/CJK) sebagai gambar inline dari halaman PDF.",
    )
    parser.add_argument(
        "--center-align-as-image",
        action="store_true",
        help="Simpan blok teks rata tengah (center alignment) sebagai gambar dari halaman PDF.",
    )
    parser.add_argument(
        "--toc-metadata-only",
        action="store_true",
        help="Hanya ambil chapter/TOC dari metadata bookmark PDF, bukan dari teks isi (default: aktif).",
    )
    parser.add_argument(
        "--check-deps",
        action="store_true",
        help="Periksa ketersediaan backend PDF, Tesseract, Calibre, EPUBCheck, dan LZ4.",
    )
    parser.add_argument(
        "--log-level",
        choices=("DEBUG", "INFO", "WARNING", "ERROR"),
        default=None,
        help="Level logging terminal dan file log.",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Sembunyikan progress bar.",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    overrides: dict = {}
    if args.ocr_lang:
        overrides.setdefault("ocr", {})["languages"] = args.ocr_lang
    if args.no_ocr:
        overrides.setdefault("ocr", {})["enabled"] = False
    if args.keep_page_numbers:
        overrides.setdefault("epub", {})["remove_page_numbers"] = False
    if args.no_footnotes:
        overrides.setdefault("epub", {})["separate_footnotes"] = False
    if args.footnote_ratio is not None:
        overrides.setdefault("epub", {})["footnote_font_ratio"] = args.footnote_ratio
    if args.no_images:
        overrides.setdefault("epub", {})["extract_images"] = False
    if args.cover_image:
        overrides.setdefault("epub", {})["cover_image_path"] = args.cover_image
    if args.no_cover:
        overrides.setdefault("epub", {})["cover_from_first_page"] = False
    if args.image_pages is not None:
        overrides.setdefault("epub", {})["image_only_pages"] = args.image_pages
    if args.exclude_pages is not None:
        overrides.setdefault("epub", {})["exclude_pages"] = args.exclude_pages
    if args.keep_blank_pages:
        overrides.setdefault("epub", {})["remove_blank_pages"] = False
    if args.preserve_font_styles:
        overrides.setdefault("epub", {})["preserve_font_styles"] = True
    if args.no_font_styles:
        overrides.setdefault("epub", {})["preserve_font_styles"] = False
    if args.non_latin_as_image:
        overrides.setdefault("epub", {})["non_latin_as_image"] = True
    if args.center_align_as_image:
        overrides.setdefault("epub", {})["center_align_as_image"] = True
    if args.toc_metadata_only:
        overrides.setdefault("epub", {})["toc_from_metadata_only"] = True
        overrides.setdefault("epub", {})["use_headings"] = False
    if args.input_dir:
        overrides.setdefault("general", {})["input_dir"] = args.input_dir
    if args.output_dir:
        overrides.setdefault("general", {})["output_dir"] = args.output_dir
    if args.flat_output:
        overrides.setdefault("general", {})["organize_by_format"] = False
    if args.use_source_filename:
        overrides.setdefault("general", {})["use_metadata_title_filename"] = False
    if args.log_level:
        overrides.setdefault("general", {})["log_level"] = args.log_level

    config = ConfigManager(config_path=args.config_path, overrides=overrides)
    logger = setup_logger(
        log_dir=config.get("general", "log_dir", "logs"),
        level=str(config.get("general", "log_level", "INFO")),
    )
    engine = ConversionEngine(config=config, logger=logger)

    if args.check_deps:
        deps = engine.check_dependencies()
        print("Status Dependensi:")
        print(f"  - Backend PDF ({engine.analyzer.available_backend()}): {'OK' if deps['pdf_backend'] else 'MISSING'}")
        print(f"  - Tesseract OCR: {'OK' if deps['tesseract_ocr'] else 'MISSING'}")
        print(f"  - Calibre (ebook-convert / AZW3): {'OK' if deps['calibre_ebook_convert'] else 'MISSING'}")
        print(f"  - EPUBCheck: {'OK' if deps['epubcheck'] else 'MISSING'}")
        print(f"  - LZ4 (kompresi XTCZ): {'OK' if deps['lz4'] else 'OPSIONAL (tidak terpasang)'}")
        if not args.input_path and not args.input_dir:
            return 0

    source_target = args.input_path or args.input_dir or str(config.get("general", "input_dir", "pdf"))
    formats = [part.strip() for part in args.formats.split(",") if part.strip()]
    progress_cb = None if args.quiet else _render_progress

    try:
        outcomes = engine.convert_batch(
            source=source_target,
            formats=formats,
            output_dir=args.output_dir,
            recursive=args.recursive,
            progress_cb=progress_cb,
        )
    except (ConverterError, ValueError, FileNotFoundError) as exc:
        logger.error("Error: %s", exc)
        print(f"\n[GAGAL] {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        logger.exception("Terjadi kesalahan tidak terduga.")
        print(f"\n[ERROR] Kesalahan tidak terduga: {exc}", file=sys.stderr)
        return 1

    total_files = len(outcomes)
    any_success = False
    print(f"\nRingkasan Konversi ({total_files} file sumber):")
    for pdf_file, doc, results, err in outcomes:
        print(f"\n--- {pdf_file.name} ---")
        if err is not None:
            print(f"  [GAGAL] {err}")
            continue
        if doc is not None:
            print(
                f"  Judul: {doc.metadata.title} | Hal.: {doc.stats.get('page_count', 0)} | "
                f"OCR: {doc.stats.get('ocr_pages', 0)} | Nomor hal. dihapus: {doc.stats.get('removed_page_numbers', 0)} | "
                f"Footnote: {doc.stats.get('footnotes_count', 0)} | Chapter (metadata): {doc.stats.get('headings_count', 0)} | "
                f"Ilustrasi: {doc.stats.get('content_images_count', 0)} | Hal. gambar: {doc.stats.get('display_pages_count', 0)} | Hal. dihapus: {doc.stats.get('excluded_pages_count', 0)} | Hal. kosong: {doc.stats.get('blank_pages_count', 0)}"
            )
        for res in results:
            status = "BERHASIL" if res.success else "GAGAL"
            exp = " [EKSPERIMENTAL]" if res.experimental else ""
            out_info = f" -> {res.output_path}" if res.output_path else ""
            print(f"  [{status}] {res.format_name.upper()}{exp}{out_info}: {res.message}")
            for w in res.warnings:
                print(f"    ! Peringatan: {w}")
            if res.success:
                any_success = True

    return 0 if any_success else 2


if __name__ == "__main__":
    raise SystemExit(main())
