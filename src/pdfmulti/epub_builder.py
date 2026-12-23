"""EPUB 3 builder with continuous flow, separated footnotes, valid cover, and validation."""

from __future__ import annotations

import html
import logging
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Optional

from ebooklib import epub

from .config import ConfigManager
from .footnotes import FootnoteProcessor
from .models import ConversionResult, DocumentData, HeadingEntry, ImageAsset, TextSpan


def _build_css(base_font_em: float, line_height: float, footnote_ratio: float) -> str:
    return f"""@namespace epub "http://www.idpf.org/2007/ops";

html, body {{
    font-family: Georgia, "Noto Serif", "Liberation Serif", serif;
    font-size: {base_font_em:.2f}em;
    line-height: {line_height:.2f};
    margin: 0;
    padding: 0 0.8em;
    color: #111111;
    text-align: left;
    widows: 2;
    orphans: 2;
}}

h1, h2, h3 {{
    font-family: -apple-system, BlinkMacSystemFont, "Noto Sans", "Liberation Sans", sans-serif;
    line-height: 1.25;
    margin-top: 1.4em;
    margin-bottom: 0.55em;
    page-break-after: avoid;
    break-after: avoid;
}}

h1 {{
    font-size: 1.45em;
}}

h2 {{
    font-size: 1.22em;
}}

h3 {{
    font-size: 1.08em;
}}

p {{
    margin-top: 0;
    margin-bottom: 0.65em;
    text-indent: 0;
}}

p.dialogue {{
    margin-top: 0;
    margin-bottom: 0.55em;
    padding-left: 1.2em;
    text-indent: -1.2em;
}}

span.speaker {{
    font-weight: bold;
}}

ul.content-list {{
    margin: 0.4em 0 0.8em 1.2em;
    padding-left: 1em;
}}

ul.content-list li {{
    margin-bottom: 0.3em;
}}

figure.illustration {{
    margin: 1.1em auto;
    text-align: center;
    page-break-inside: avoid;
    break-inside: avoid;
}}

figure.illustration img {{
    max-width: 100%;
    height: auto;
    display: inline-block;
}}

figure.illustration figcaption {{
    font-size: 0.85em;
    color: #444444;
    margin-top: 0.35em;
}}

a.footnote-ref {{
    text-decoration: none;
    color: #0b5394;
    font-size: 0.82em;
    vertical-align: super;
    line-height: 0;
    padding: 0 0.08em;
}}

section.footnotes {{
    margin-top: 2em;
    padding-top: 0.8em;
    border-top: 1px solid #bbbbbb;
    font-size: {footnote_ratio:.2f}em;
    line-height: 1.4;
    color: #222222;
}}

section.footnotes h2.footnotes-title {{
    font-size: 1.05em;
    margin-top: 0;
    margin-bottom: 0.6em;
    text-transform: uppercase;
    letter-spacing: 0.04em;
}}

ol.footnotes-list {{
    margin: 0;
    padding-left: 1.3em;
}}

ol.footnotes-list li {{
    margin-bottom: 0.45em;
}}

a.footnote-backref {{
    text-decoration: none;
    margin-left: 0.3em;
    font-size: 0.9em;
    color: #0b5394;
}}

code {{
    font-family: "JetBrains Mono", "Fira Code", "Liberation Mono", monospace;
    font-size: 0.9em;
}}

sup, sub {{
    font-size: 0.78em;
    line-height: 0;
}}

a.chapter-anchor {{
    display: block;
    height: 0;
    margin: 0;
    padding: 0;
}}
"""


def _strip_list_prefix(text: str) -> str:
    return re.sub(r"^(?:[-•●◦▪*]|\d+[\.\)])\s+", "", text).strip()


def validate_epub_structure(epub_path: Path | str) -> dict[str, Any]:
    """Perform structural EPUB 3 checks without external tools."""
    path = Path(epub_path)
    report: dict[str, Any] = {
        "valid_zip": False,
        "has_mimetype": False,
        "mimetype_ok": False,
        "has_container": False,
        "opf_found": False,
        "xhtml_files": [],
        "xml_errors": [],
        "broken_refs": [],
        "toc_labels": [],
        "page_label_in_toc": False,
        "has_cover": False,
        "content_image_count": 0,
        "cover_duplicated_in_content": False,
        "ok": False,
    }
    if not path.exists():
        report["xml_errors"].append(f"File not found: {path}")
        return report

    try:
        with zipfile.ZipFile(path, "r") as zf:
            report["valid_zip"] = True
            names = set(zf.namelist())
            report["has_mimetype"] = "mimetype" in names
            if report["has_mimetype"]:
                mt = zf.read("mimetype").decode("utf-8", errors="replace").strip()
                report["mimetype_ok"] = mt == "application/epub+zip"
            report["has_container"] = "META-INF/container.xml" in names

            opf_path = ""
            if report["has_container"]:
                root = ET.fromstring(zf.read("META-INF/container.xml"))
                rf = root.find(".//{urn:oasis:names:tc:opendocument:xmlns:container}rootfile")
                if rf is not None and rf.attrib.get("full-path"):
                    opf_path = rf.attrib["full-path"]
                    report["opf_found"] = opf_path in names

            # Check XML well-formedness & image references in XHTML files
            for name in sorted(names):
                if name.lower().endswith((".xhtml", ".html", ".xml", ".opf", ".ncx")):
                    raw = zf.read(name)
                    try:
                        ET.fromstring(raw)
                    except ET.ParseError as exc:
                        report["xml_errors"].append(f"{name}: {exc}")

                if name.lower().endswith(".xhtml") and "nav" not in Path(name).name.lower():
                    report["xhtml_files"].append(name)
                    text = zf.read(name).decode("utf-8", errors="replace")
                    if Path(name).name.lower() == "content.xhtml":
                        for match in re.finditer(r'src="([^"]+)"', text):
                            ref = match.group(1)
                            base_dir = Path(name).parent
                            resolved = str((base_dir / ref).as_posix()).lstrip("./")
                            # Normalize simple relative paths
                            norm = _normalize_zip_path(resolved)
                            if norm not in names:
                                report["broken_refs"].append(f"{name} -> {ref}")
                            if "cover" in Path(norm).name.lower():
                                report["cover_duplicated_in_content"] = True

            # Check cover presence & image count
            img_files = [n for n in names if n.lower().endswith((".jpg", ".jpeg", ".png", ".webp", ".gif"))]
            report["content_image_count"] = len(img_files)
            report["has_cover"] = any("cover" in Path(n).name.lower() for n in img_files)

            # Check nav.xhtml TOC labels for prohibited "Page N" entries
            nav_candidates = [n for n in names if Path(n).name.lower() == "nav.xhtml"]
            if nav_candidates:
                nav_text = zf.read(nav_candidates[0]).decode("utf-8", errors="replace")
                labels = re.findall(r"<a\b[^>]*>([^<]+)</a>", nav_text)
                report["toc_labels"] = [lbl.strip() for lbl in labels if lbl.strip()]
                report["page_label_in_toc"] = any(
                    re.match(r"^(?:page|halaman)\s*\d+$", lbl, re.IGNORECASE)
                    for lbl in report["toc_labels"]
                )
    except zipfile.BadZipFile as exc:
        report["xml_errors"].append(f"Invalid ZIP/EPUB archive: {exc}")
        return report

    report["ok"] = (
        report["valid_zip"]
        and report["mimetype_ok"]
        and report["has_container"]
        and report["opf_found"]
        and not report["xml_errors"]
        and not report["broken_refs"]
        and not report["page_label_in_toc"]
        and not report["cover_duplicated_in_content"]
    )
    return report


def _normalize_zip_path(path_str: str) -> str:
    parts: list[str] = []
    for part in path_str.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if parts:
                parts.pop()
        else:
            parts.append(part)
    return "/".join(parts)


def run_epubcheck(epub_path: Path | str) -> dict[str, Any]:
    """Run external EPUBCheck if installed on the system."""
    binary = shutil.which("epubcheck")
    if not binary:
        return {"available": False, "passed": None, "output": "EPUBCheck tidak terpasang di sistem."}
    try:
        proc = subprocess.run(
            [binary, str(epub_path)],
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )
        combined = (proc.stdout + "\n" + proc.stderr).strip()
        return {
            "available": True,
            "passed": proc.returncode == 0,
            "returncode": proc.returncode,
            "output": combined[:2000],
        }
    except Exception as exc:
        return {"available": True, "passed": False, "output": str(exc)}


class EPUBBuilder:
    """Builds clean, lightweight, valid EPUB 3 files from DocumentData."""

    def __init__(self, config: ConfigManager, logger: Optional[logging.Logger] = None):
        self.config = config
        self.logger = logger or logging.getLogger("pdfmulti.epub_builder")

    def build(self, doc: DocumentData, output_path: Path | str) -> ConversionResult:
        out_path = Path(output_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        warnings: list[str] = []

        book = epub.EpubBook()
        book.set_identifier(doc.metadata.identifier)
        book.set_title(doc.metadata.title)
        book.set_language(doc.metadata.language)
        if doc.metadata.author:
            book.add_author(doc.metadata.author)
        if doc.metadata.publisher:
            book.add_metadata("DC", "publisher", doc.metadata.publisher)
        if doc.metadata.subject:
            book.add_metadata("DC", "subject", doc.metadata.subject)

        # Cover from PDF first page (separate cover item; NOT duplicated in content.xhtml).
        cover_item_added = False
        if doc.cover_image and bool(self.config.get("epub", "cover_from_first_page", True)):
            cover_name = f"images/cover.{doc.cover_image.extension}"
            book.set_cover(cover_name, doc.cover_image.data, create_page=True)
            cover_item_added = True
        elif bool(self.config.get("epub", "cover_from_first_page", True)):
            warnings.append("Gambar cover halaman pertama tidak tersedia; EPUB dibuat tanpa cover.")

        # Attach stylesheet
        base_font = float(self.config.get("epub", "base_font_size_em", 1.0))
        line_height = float(self.config.get("epub", "line_height", 1.55))
        fn_ratio = float(self.config.get("epub", "footnote_font_ratio", 0.82))
        style_item = epub.EpubItem(
            uid="style_default",
            file_name="styles/main.css",
            media_type="text/css",
            content=_build_css(base_font, line_height, fn_ratio).encode("utf-8"),
        )
        book.add_item(style_item)

        # Add unique content images only (no duplicates, no unused assets)
        added_image_names: set[str] = set()
        img_ref_map: dict[str, str] = {}
        for img in doc.images:
            if img.is_cover:
                continue
            fname = img.filename or f"images/{img.asset_id}.{img.extension}"
            if fname in added_image_names:
                img_ref_map[img.asset_id] = fname
                continue
            added_image_names.add(fname)
            img_ref_map[img.asset_id] = fname
            item = epub.EpubItem(
                uid=img.asset_id,
                file_name=fname,
                media_type=img.mime_type,
                content=img.data,
            )
            book.add_item(item)

        # Render unified continuous-flow XHTML
        fn_linker = FootnoteProcessor(
            link_in_text_markers=bool(self.config.get("footnotes", "link_in_text_markers", True))
        )
        body_html = self._render_continuous_body(doc, img_ref_map, fn_linker)

        chapter = epub.EpubHtml(
            title=doc.metadata.title,
            file_name="content.xhtml",
            lang=doc.metadata.language,
        )
        chapter.set_content(body_html.encode("utf-8"))
        chapter.add_item(style_item)
        book.add_item(chapter)

        # Smart TOC: headings if available; single main entry otherwise (never Page 1, Page 2...).
        auto_toc = bool(self.config.get("epub", "auto_toc", True))
        fallback_toc_title = str(self.config.get("epub", "fallback_toc_title", "Mulai Membaca"))
        toc_entries: list[epub.Link] = []
        if auto_toc and doc.headings:
            for h in doc.headings:
                toc_entries.append(
                    epub.Link(f"content.xhtml#{h.anchor_id}", h.title, h.anchor_id)
                )
        if not toc_entries:
            toc_entries.append(epub.Link("content.xhtml", fallback_toc_title, "start"))

        book.toc = tuple(toc_entries)
        book.add_item(epub.EpubNcx())
        nav = epub.EpubNav()
        nav.add_item(style_item)
        book.add_item(nav)

        # Spine: cover (if created) -> content.xhtml (never nav duplicate inside reading flow)
        spine: list[Any] = []
        if cover_item_added:
            spine.append("cover")
        spine.append(chapter)
        book.spine = spine

        epub.write_epub(str(out_path), book, {"epub3_pages": False})

        # Structural validation
        struct_val = validate_epub_structure(out_path)
        validation: dict[str, Any] = {"structural": struct_val}

        if bool(self.config.get("epub", "validate_epubcheck", True)):
            epubcheck_res = run_epubcheck(out_path)
            validation["epubcheck"] = epubcheck_res
            if not epubcheck_res["available"]:
                warnings.append("EPUBCheck tidak tersedia; hanya validasi struktur internal yang dijalankan.")
            elif epubcheck_res["passed"] is False:
                warnings.append("EPUBCheck melaporkan peringatan/kesalahan. Periksa detail validasi.")

        size_bytes = out_path.stat().st_size if out_path.exists() else 0
        ok = bool(struct_val.get("ok"))
        msg = (
            f"EPUB 3 berhasil dibuat: {out_path.name} ({size_bytes / 1024:.1f} KB)"
            if ok
            else "EPUB 3 dibuat tetapi memiliki temuan validasi struktur."
        )
        self.logger.info(msg)
        return ConversionResult(
            format_name="epub",
            success=ok,
            output_path=out_path,
            file_size_bytes=size_bytes,
            experimental=False,
            message=msg,
            warnings=warnings,
            validation=validation,
        )

    @staticmethod
    def _wrap_span_style(content_html: str, span: TextSpan) -> str:
        out = content_html
        if span.is_monospace:
            out = f"<code>{out}</code>"
        if span.is_italic:
            out = f"<em>{out}</em>"
        if span.is_bold:
            out = f"<strong>{out}</strong>"
        if span.is_superscript:
            out = f"<sup>{out}</sup>"
        if span.is_subscript:
            out = f"<sub>{out}</sub>"
        return out

    def _render_element_html(
        self,
        text: str,
        spans: list[TextSpan],
        preserve_styles: bool,
        footnotes,
        fn_linker: FootnoteProcessor,
        used_fn_ids: set[str],
        strip_list_prefix: bool = False,
    ) -> str:
        if not preserve_styles or not spans:
            raw_text = _strip_list_prefix(text) if strip_list_prefix else text
            esc = html.escape(raw_text)
            return fn_linker.link_footnotes_in_html(esc, footnotes, used_fn_ids)

        rendered_parts: list[str] = []
        prefix_stripped = not strip_list_prefix
        for sp in spans:
            sp_text = sp.text
            if not prefix_stripped:
                stripped = re.sub(r"^\s*(?:[-•●◦▪*]|\d+[\.\)])\s+", "", sp_text)
                if stripped != sp_text:
                    sp_text = stripped
                    prefix_stripped = True
                elif sp_text.strip():
                    prefix_stripped = True
            if not sp_text:
                continue
            esc = html.escape(sp_text)
            esc = fn_linker.link_footnotes_in_html(esc, footnotes, used_fn_ids)
            rendered_parts.append(self._wrap_span_style(esc, sp))
        return "".join(rendered_parts)

    def _render_continuous_body(
        self,
        doc: DocumentData,
        img_ref_map: dict[str, str],
        fn_linker: FootnoteProcessor,
    ) -> str:
        parts: list[str] = ['<section epub:type="bodymatter" role="doc-chapter">']
        used_fn_ids: set[str] = set()
        in_list = False
        preserve_styles = bool(self.config.get("epub", "preserve_font_styles", True))

        # Pending metadata-only chapter anchors indexed by target page_index.
        pending_anchors: list[HeadingEntry] = [
            h for h in doc.headings if h.anchor_id and not h.anchor_id.startswith("heading-")
        ]
        pending_anchors.sort(key=lambda h: (h.page_index, h.anchor_id))
        emitted_anchors: set[str] = set()

        def close_list() -> None:
            nonlocal in_list
            if in_list:
                parts.append("</ul>")
                in_list = False

        def emit_due_anchors(current_page: int) -> None:
            for h in pending_anchors:
                if h.anchor_id in emitted_anchors:
                    continue
                if h.page_index <= current_page:
                    close_list()
                    parts.append(f'<a id="{html.escape(h.anchor_id)}" class="chapter-anchor"></a>')
                    emitted_anchors.add(h.anchor_id)

        for elem in doc.elements:
            emit_due_anchors(elem.page_index)
            if elem.kind == "heading":
                close_list()
                tag = f"h{min(3, max(1, elem.level))}"
                esc = self._render_element_html(
                    elem.text, elem.spans, preserve_styles, doc.footnotes, fn_linker, used_fn_ids
                )
                if elem.element_id:
                    parts.append(f'<{tag} id="{html.escape(elem.element_id)}">{esc}</{tag}>')
                else:
                    parts.append(f"<{tag}>{esc}</{tag}>")
            elif elem.kind == "list_item":
                if not in_list:
                    parts.append('<ul class="content-list">')
                    in_list = True
                esc = self._render_element_html(
                    elem.text,
                    elem.spans,
                    preserve_styles,
                    doc.footnotes,
                    fn_linker,
                    used_fn_ids,
                    strip_list_prefix=True,
                )
                parts.append(f"<li>{esc}</li>")
            elif elem.kind == "image" and elem.image is not None:
                close_list()
                ref = img_ref_map.get(elem.image.asset_id, elem.image.filename)
                alt = html.escape(elem.text or "Ilustrasi")
                parts.append('<figure class="illustration">')
                parts.append(f'<img src="{html.escape(ref)}" alt="{alt}" />')
                if elem.text:
                    parts.append(f"<figcaption>{html.escape(elem.text)}</figcaption>")
                parts.append("</figure>")
            elif elem.kind == "dialogue":
                close_list()
                speaker_html = html.escape(elem.speaker)
                body_html = self._render_element_html(
                    elem.text, elem.spans, preserve_styles, doc.footnotes, fn_linker, used_fn_ids
                )
                if speaker_html:
                    parts.append(
                        f'<p class="dialogue"><span class="speaker">{speaker_html}</span>: {body_html}</p>'
                    )
                else:
                    parts.append(f'<p class="dialogue">{body_html}</p>')
            elif elem.kind == "paragraph":
                close_list()
                esc = self._render_element_html(
                    elem.text, elem.spans, preserve_styles, doc.footnotes, fn_linker, used_fn_ids
                )
                parts.append(f"<p>{esc}</p>")

        # Ensure any remaining metadata anchor pointing beyond last content element still exists
        for h in pending_anchors:
            if h.anchor_id not in emitted_anchors:
                close_list()
                parts.append(f'<a id="{html.escape(h.anchor_id)}" class="chapter-anchor"></a>')
                emitted_anchors.add(h.anchor_id)

        close_list()
        parts.append("</section>")

        # Dedicated footnotes section at end of the book with smaller font size via CSS
        if doc.footnotes:
            parts.append('<section class="footnotes" epub:type="footnotes" role="doc-endnotes">')
            parts.append('<h2 class="footnotes-title">Catatan Kaki</h2>')
            parts.append('<ol class="footnotes-list">')
            for fn in doc.footnotes:
                back = ""
                if fn.footnote_id in used_fn_ids and fn.link_id:
                    back = f'<a class="footnote-backref" href="#{fn.link_id}" role="doc-backlink" aria-label="Kembali">&#8617;</a>'
                parts.append(
                    f'<li id="{html.escape(fn.footnote_id)}" epub:type="footnote">'
                    f'<strong>{html.escape(fn.marker)}.</strong> {html.escape(fn.text)}{back}'
                    f"</li>"
                )
            parts.append("</ol>")
            parts.append("</section>")

        title_esc = html.escape(doc.metadata.title)
        lang_esc = html.escape(doc.metadata.language or "id")
        body_inner = "\n".join(parts)

        return (
            f'<?xml version="1.0" encoding="utf-8"?>\n'
            f'<!DOCTYPE html>\n'
            f'<html xmlns="http://www.w3.org/1999/xhtml" '
            f'xmlns:epub="http://www.idpf.org/2007/ops" '
            f'xml:lang="{lang_esc}" lang="{lang_esc}">\n'
            f"<head>\n"
            f'  <meta charset="utf-8" />\n'
            f"  <title>{title_esc}</title>\n"
            f'  <link rel="stylesheet" type="text/css" href="styles/main.css" />\n'
            f"</head>\n"
            f"<body>\n"
            f"{body_inner}\n"
            f"</body>\n"
            f"</html>\n"
        )
