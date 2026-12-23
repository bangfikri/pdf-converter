"""Atomic in-place EPUB metadata, TOC chapters, font CSS, and cover editor (stdlib only)."""

import io
import os
import posixpath
import re
import zipfile
from pathlib import Path
from typing import Any, Optional
import xml.etree.ElementTree as ET

_MAX_EPUB_UNCOMPRESSED_BYTES = 200 * 1024 * 1024
_STYLE_START = "/* pdfmulti-editor-style-start */"
_STYLE_END = "/* pdfmulti-editor-style-end */"
_STYLE_BLOCK_RE = re.compile(
    re.escape(_STYLE_START) + r".*?" + re.escape(_STYLE_END),
    re.DOTALL,
)

_EDITABLE_DC_KEYS = (
    "title",
    "creator",
    "language",
    "publisher",
    "description",
    "subject",
    "date",
    "rights",
)

_DC_NS = "http://purl.org/dc/elements/1.1/"
_OPF_NS = "http://www.idpf.org/2007/opf"
_XHTML_NS = "http://www.w3.org/1999/xhtml"
_EPUB_OPS_NS = "http://www.idpf.org/2007/ops"
_NCX_NS = "http://www.daisy.org/z3986/2005/ncx/"

ET.register_namespace("", _OPF_NS)
ET.register_namespace("dc", _DC_NS)


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if "}" in tag else tag.lower()


def _find_opf_path(zf: zipfile.ZipFile) -> str:
    names = zf.namelist()
    name_map = {n.lower(): n for n in names}
    if "meta-inf/container.xml" in name_map:
        root = ET.fromstring(zf.read(name_map["meta-inf/container.xml"]))
        for elem in root.iter():
            if _local_tag(elem.tag) == "rootfile" and elem.attrib.get("full-path"):
                fp = elem.attrib["full-path"]
                if fp.lower() in name_map:
                    return name_map[fp.lower()]
    return next((n for n in names if n.lower().endswith(".opf")), "")


def _parse_opf_refs(zf: zipfile.ZipFile, opf_path: str) -> dict[str, str]:
    """Return resolved paths for nav, ncx, cover_img, cover_xhtml, and primary css."""
    refs = {"nav": "", "ncx": "", "cover_img": "", "cover_xhtml": "", "css": ""}
    if not opf_path:
        return refs
    names = zf.namelist()
    name_map = {n.lower(): n for n in names}
    opf_dir = posixpath.dirname(opf_path)
    root = ET.fromstring(zf.read(opf_path))

    cover_meta_id = ""
    for elem in root.iter():
        tag = _local_tag(elem.tag)
        if tag == "meta" and elem.attrib.get("name", "").lower() == "cover":
            cover_meta_id = elem.attrib.get("content", "")

    for elem in root.iter():
        if _local_tag(elem.tag) != "item":
            continue
        href = elem.attrib.get("href", "")
        if not href:
            continue
        resolved = posixpath.normpath(posixpath.join(opf_dir, href)) if opf_dir else href
        real = name_map.get(resolved.lower(), "")
        if not real:
            continue
        props = elem.attrib.get("properties", "").split()
        mtype = elem.attrib.get("media-type", "").lower()
        item_id = elem.attrib.get("id", "")

        if "nav" in props and not refs["nav"]:
            refs["nav"] = real
        if (mtype == "application/x-dtbncx+xml" or real.lower().endswith(".ncx")) and not refs["ncx"]:
            refs["ncx"] = real
        if (
            "cover-image" in props
            or (cover_meta_id and item_id == cover_meta_id)
            or (mtype.startswith("image/") and "cover" in real.lower())
        ) and not refs["cover_img"]:
            refs["cover_img"] = real
        if mtype == "text/css" and not refs["css"]:
            refs["css"] = real
        if mtype in ("application/xhtml+xml", "text/html") and "cover" in real.lower() and not refs["cover_xhtml"]:
            refs["cover_xhtml"] = real

    if not refs["cover_img"]:
        for n in names:
            nl = n.lower()
            if "cover" in nl and nl.endswith((".jpg", ".jpeg", ".png", ".webp", ".gif")):
                refs["cover_img"] = n
                break
    return refs


def extract_epub_cover(epub_path: Path) -> Optional[tuple[bytes, str]]:
    """Return ``(cover_bytes, media_type)`` from an EPUB if present."""
    if not epub_path.exists():
        return None
    with zipfile.ZipFile(epub_path, "r") as zf:
        opf_path = _find_opf_path(zf)
        refs = _parse_opf_refs(zf, opf_path)
        cover_path = refs.get("cover_img", "")
        if not cover_path:
            return None
        data = zf.read(cover_path)
        ext = posixpath.splitext(cover_path)[1].lower()
        mime_map = {
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".png": "image/png",
            ".webp": "image/webp",
            ".gif": "image/gif",
        }
        return data, mime_map.get(ext, "image/jpeg")


def parse_editor_font_css(css_text: str) -> dict[str, Any]:
    """Read previously saved editor typography settings from our managed CSS block."""
    out: dict[str, Any] = {
        "font_family": "",
        "font_size_em": 1.0,
        "line_height": 1.55,
        "text_align": "",
    }
    m = _STYLE_BLOCK_RE.search(css_text or "")
    if not m:
        return out
    block = m.group(0)
    fm = re.search(r"font-family\s*:\s*([^;!}]+)", block, re.IGNORECASE)
    if fm:
        out["font_family"] = fm.group(1).strip()
    fs = re.search(r"font-size\s*:\s*([0-9.]+)\s*em", block, re.IGNORECASE)
    if fs:
        try:
            out["font_size_em"] = float(fs.group(1))
        except ValueError:
            pass
    lh = re.search(r"line-height\s*:\s*([0-9.]+)", block, re.IGNORECASE)
    if lh:
        try:
            out["line_height"] = float(lh.group(1))
        except ValueError:
            pass
    ta = re.search(r"text-align\s*:\s*(left|justify|center|right)", block, re.IGNORECASE)
    if ta:
        out["text_align"] = ta.group(1).lower()
    return out


def extract_epub_font_settings(epub_path: Path) -> dict[str, Any]:
    """Return current managed font settings from an EPUB stylesheet."""
    defaults = {"font_family": "", "font_size_em": 1.0, "line_height": 1.55, "text_align": ""}
    if not epub_path.exists():
        return defaults
    try:
        with zipfile.ZipFile(epub_path, "r") as zf:
            opf_path = _find_opf_path(zf)
            refs = _parse_opf_refs(zf, opf_path)
            css_path = refs.get("css", "")
            if not css_path:
                return defaults
            return parse_editor_font_css(zf.read(css_path).decode("utf-8", errors="replace"))
    except Exception:
        return defaults


def _build_managed_css(font_cfg: dict[str, Any]) -> str:
    rules: list[str] = []
    family = str(font_cfg.get("font_family") or "").strip()
    family = re.sub(r"/\*.*?\*/", "", family, flags=re.DOTALL)
    family = family.replace("/*", "").replace("*/", "")
    family = re.sub(r"url\s*\([^)]*\)", "", family, flags=re.IGNORECASE)
    family = re.sub(r"@import\b", "", family, flags=re.IGNORECASE)
    family = re.sub(r"[^A-Za-z0-9 ,\'\"_-]", "", family).strip()
    if family:
        rules.append(f"  font-family: {family} !important;")
    size_raw = font_cfg.get("font_size_em")
    if size_raw not in (None, ""):
        try:
            size_val = max(0.6, min(2.4, float(size_raw)))
            rules.append(f"  font-size: {size_val:.2f}em;")
        except (TypeError, ValueError):
            pass
    lh_raw = font_cfg.get("line_height")
    if lh_raw not in (None, ""):
        try:
            lh_val = max(1.0, min(2.8, float(lh_raw)))
            rules.append(f"  line-height: {lh_val:.2f};")
        except (TypeError, ValueError):
            pass
    align = str(font_cfg.get("text_align") or "").strip().lower()
    if align in ("left", "justify"):
        p_align = f"p {{ text-align: {align}; }}"
    else:
        p_align = ""

    if not rules and not p_align:
        return ""
    body_block = f"body {{\n" + "\n".join(rules) + "\n}" if rules else ""
    parts = [p for p in (body_block, p_align) if p]
    return f"{_STYLE_START}\n" + "\n".join(parts) + f"\n{_STYLE_END}"


def _update_opf_metadata_xml(opf_bytes: bytes, metadata: dict[str, Any]) -> bytes:
    """Update Dublin Core metadata fields in OPF XML while preserving structure."""
    root = ET.fromstring(opf_bytes)
    meta_elem: Optional[ET.Element] = None
    for elem in root:
        if _local_tag(elem.tag) == "metadata":
            meta_elem = elem
            break
    if meta_elem is None:
        return opf_bytes

    for key in _EDITABLE_DC_KEYS:
        if key not in metadata:
            continue
        val = str(metadata.get(key) or "").strip()
        existing = [el for el in list(meta_elem) if _local_tag(el.tag) == key]
        if not val:
            # Keep required title/language if cleared; remove optional empty tags
            if key not in ("title", "language"):
                for el in existing:
                    meta_elem.remove(el)
            continue
        if existing:
            existing[0].text = val
            for extra in existing[1:]:
                meta_elem.remove(extra)
        else:
            new_el = ET.SubElement(meta_elem, f"{{{_DC_NS}}}{key}")
            new_el.text = val

    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _xml_escape(text: str) -> str:
    return (
        str(text or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&#39;")
    )


def _sanitize_chapter_href(href: str) -> str:
    """Allow only safe local relative EPUB href targets (block javascript:/data:/external URLs)."""
    cleaned = str(href or "#").strip()
    if not cleaned:
        return "#"
    lower = cleaned.lower()
    if (
        ":" in cleaned.split("/", 1)[0].split("#", 1)[0]
        or lower.startswith(("//", "\\", "javascript:", "data:", "vbscript:"))
    ):
        return "#"
    if cleaned.startswith("/") or ".." in cleaned.split("#", 1)[0].split("/"):
        return "#"
    return cleaned


def _update_nav_xhtml(nav_bytes: bytes, chapters: list[dict[str, Any]]) -> bytes:
    """Rewrite the main TOC <ol> inside EPUB 3 nav.xhtml."""
    text = nav_bytes.decode("utf-8", errors="replace")
    items_html = []
    for ch in chapters:
        title = _xml_escape(str(ch.get("title") or "").strip())
        href = _xml_escape(_sanitize_chapter_href(str(ch.get("href") or "#")))
        if not title:
            continue
        items_html.append(f'      <li><a href="{href}">{title}</a></li>')
    new_ol = "<ol>\n" + "\n".join(items_html) + "\n    </ol>"

    # Replace first <ol>...</ol> inside <nav ... toc ...>
    nav_re = re.compile(r"(<nav\b[^>]*>.*?)(<ol\b[^>]*>.*?</ol>)(.*?</nav>)", re.DOTALL | re.IGNORECASE)
    if nav_re.search(text):
        updated = nav_re.sub(lambda m: m.group(1) + new_ol + m.group(3), text, count=1)
        return updated.encode("utf-8")
    return nav_bytes


def _update_ncx(ncx_bytes: bytes, title: Optional[str], chapters: Optional[list[dict[str, Any]]]) -> bytes:
    """Keep EPUB 2 toc.ncx docTitle and navMap synchronized with edited values."""
    text = ncx_bytes.decode("utf-8", errors="replace")
    if title is not None and title.strip():
        esc_title = _xml_escape(title.strip())
        text = re.sub(
            r"(<docTitle>\s*<text>)(.*?)(</text>\s*</docTitle>)",
            lambda m: m.group(1) + esc_title + m.group(3),
            text,
            count=1,
            flags=re.DOTALL | re.IGNORECASE,
        )
    if chapters is not None:
        nav_points = []
        order = 1
        for ch in chapters:
            ch_title = _xml_escape(str(ch.get("title") or "").strip())
            href = _xml_escape(_sanitize_chapter_href(str(ch.get("href") or "#")))
            if not ch_title:
                continue
            nav_points.append(
                f'    <navPoint id="navPoint-{order}" playOrder="{order}">\n'
                f'      <navLabel><text>{ch_title}</text></navLabel>\n'
                f'      <content src="{href}"/>\n'
                f'    </navPoint>'
            )
            order += 1
        new_map = "<navMap>\n" + "\n".join(nav_points) + "\n  </navMap>"
        text = re.sub(
            r"<navMap\b[^>]*>.*?</navMap>",
            lambda _m: new_map,
            text,
            count=1,
            flags=re.DOTALL | re.IGNORECASE,
        )
    return text.encode("utf-8")


def _normalize_cover_bytes(raw_bytes: bytes, target_ext: str) -> tuple[bytes, str, str]:
    """Convert uploaded cover image to clean JPEG for broad e-reader compatibility."""
    try:
        from PIL import Image

        img = Image.open(io.BytesIO(raw_bytes))
        if img.mode in ("RGBA", "LA", "P"):
            bg = Image.new("RGB", img.size, (255, 255, 255))
            rgba = img.convert("RGBA")
            bg.paste(rgba, mask=rgba.split()[-1])
            img = bg
        else:
            img = img.convert("RGB")
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=90, optimize=True)
        return buf.getvalue(), ".jpg", "image/jpeg"
    except Exception:
        ext = target_ext.lower() if target_ext else ".jpg"
        if not ext.startswith("."):
            ext = "." + ext
        mime = {".png": "image/png", ".webp": "image/webp", ".gif": "image/gif"}.get(ext, "image/jpeg")
        return raw_bytes, ext, mime


def update_epub(
    epub_path: Path,
    metadata: Optional[dict[str, Any]] = None,
    chapters: Optional[list[dict[str, Any]]] = None,
    font: Optional[dict[str, Any]] = None,
    cover_bytes: Optional[bytes] = None,
    cover_filename: str = "cover.jpg",
) -> dict[str, Any]:
    """Atomically rewrite an EPUB file with updated metadata, TOC chapters, font CSS, and/or cover."""
    if not epub_path.exists():
        raise FileNotFoundError(f"File EPUB tidak ditemukan: {epub_path}")

    with zipfile.ZipFile(epub_path, "r") as zf:
        total_uncompressed = sum(max(0, info.file_size) for info in zf.infolist())
        if total_uncompressed > _MAX_EPUB_UNCOMPRESSED_BYTES:
            raise ValueError("Ukuran isi arsip EPUB melebihi batas maksimum yang diizinkan.")
        entries: dict[str, bytes] = {info.filename: zf.read(info.filename) for info in zf.infolist()}
        entry_order = [info.filename for info in zf.infolist()]
        opf_path = _find_opf_path(zf)
        refs = _parse_opf_refs(zf, opf_path)

    opf_dir = posixpath.dirname(opf_path) if opf_path else ""

    # 1. Update metadata in OPF
    new_title: Optional[str] = None
    if metadata is not None and opf_path and opf_path in entries:
        entries[opf_path] = _update_opf_metadata_xml(entries[opf_path], metadata)
        if "title" in metadata and str(metadata.get("title") or "").strip():
            new_title = str(metadata["title"]).strip()

    # 2. Update chapters in nav.xhtml and toc.ncx
    if chapters is not None and refs["nav"] and refs["nav"] in entries:
        entries[refs["nav"]] = _update_nav_xhtml(entries[refs["nav"]], chapters)
    if (new_title is not None or chapters is not None) and refs["ncx"] and refs["ncx"] in entries:
        entries[refs["ncx"]] = _update_ncx(entries[refs["ncx"]], new_title, chapters)

    # 3. Update font / typography CSS
    if font is not None:
        managed_block = _build_managed_css(font)
        css_path = refs.get("css", "")
        if css_path and css_path in entries:
            css_text = entries[css_path].decode("utf-8", errors="replace")
            css_text = _STYLE_BLOCK_RE.sub("", css_text).rstrip()
            if managed_block:
                css_text = f"{css_text}\n\n{managed_block}\n"
            else:
                css_text = f"{css_text}\n"
            entries[css_path] = css_text.encode("utf-8")

    # 4. Replace cover image
    if cover_bytes:
        src_ext = Path(cover_filename or "cover.jpg").suffix.lower() or ".jpg"
        norm_bytes, norm_ext, norm_mime = _normalize_cover_bytes(cover_bytes, src_ext)
        existing_cover = refs.get("cover_img", "")
        if existing_cover and existing_cover in entries:
            old_ext = posixpath.splitext(existing_cover)[1].lower()
            if old_ext == norm_ext:
                entries[existing_cover] = norm_bytes
            else:
                # Replace under same path if JPEG conversion succeeded or rename cleanly
                new_cover_path = posixpath.splitext(existing_cover)[0] + norm_ext
                entries.pop(existing_cover, None)
                entries[new_cover_path] = norm_bytes
                entry_order = [new_cover_path if n == existing_cover else n for n in entry_order]
                if opf_path and opf_path in entries:
                    old_rel = posixpath.relpath(existing_cover, opf_dir) if opf_dir else existing_cover
                    new_rel = posixpath.relpath(new_cover_path, opf_dir) if opf_dir else new_cover_path
                    opf_txt = entries[opf_path].decode("utf-8", errors="replace")
                    opf_txt = opf_txt.replace(f'href="{old_rel}"', f'href="{new_rel}"')
                    opf_txt = re.sub(
                        rf'(href="{re.escape(new_rel)}"[^>]*media-type=")[^"]+(")',
                        rf"\1{norm_mime}\2",
                        opf_txt,
                    )
                    entries[opf_path] = opf_txt.encode("utf-8")
                if refs.get("cover_xhtml") and refs["cover_xhtml"] in entries:
                    cx_dir = posixpath.dirname(refs["cover_xhtml"])
                    old_src = posixpath.relpath(existing_cover, cx_dir) if cx_dir else existing_cover
                    new_src = posixpath.relpath(new_cover_path, cx_dir) if cx_dir else new_cover_path
                    cx_txt = entries[refs["cover_xhtml"]].decode("utf-8", errors="replace")
                    entries[refs["cover_xhtml"]] = cx_txt.replace(old_src, new_src).encode("utf-8")
        else:
            # Add new cover image inside images/cover.jpg
            new_cover_path = posixpath.join(opf_dir, "images", f"cover{norm_ext}") if opf_dir else f"images/cover{norm_ext}"
            entries[new_cover_path] = norm_bytes
            entry_order.append(new_cover_path)
            if opf_path and opf_path in entries:
                root = ET.fromstring(entries[opf_path])
                manifest = next((el for el in root if _local_tag(el.tag) == "manifest"), None)
                meta_el = next((el for el in root if _local_tag(el.tag) == "metadata"), None)
                if manifest is not None:
                    rel_href = posixpath.relpath(new_cover_path, opf_dir) if opf_dir else new_cover_path
                    item = ET.SubElement(manifest, f"{{{_OPF_NS}}}item")
                    item.set("id", "cover-image")
                    item.set("href", rel_href)
                    item.set("media-type", norm_mime)
                    item.set("properties", "cover-image")
                if meta_el is not None:
                    meta_cov = ET.SubElement(meta_el, f"{{{_OPF_NS}}}meta")
                    meta_cov.set("name", "cover")
                    meta_cov.set("content", "cover-image")
                entries[opf_path] = ET.tostring(root, encoding="utf-8", xml_declaration=True)

    # Atomic write: mimetype MUST be first and uncompressed (ZIP_STORED)
    tmp_path = epub_path.parent / f".{epub_path.name}.{os.getpid()}.tmp"
    with zipfile.ZipFile(tmp_path, "w") as zout:
        if "mimetype" in entries:
            zout.writestr("mimetype", entries["mimetype"], compress_type=zipfile.ZIP_STORED)
        written = {"mimetype"} if "mimetype" in entries else set()
        for name in entry_order:
            if name in written or name not in entries:
                continue
            zout.writestr(name, entries[name], compress_type=zipfile.ZIP_DEFLATED)
            written.add(name)
        for name, data in entries.items():
            if name in written:
                continue
            zout.writestr(name, data, compress_type=zipfile.ZIP_DEFLATED)

    os.replace(tmp_path, epub_path)
    return {
        "updated": True,
        "size_bytes": epub_path.stat().st_size,
    }
