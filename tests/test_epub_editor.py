"""Unit tests for atomic EPUB editor (metadata, TOC chapters, font CSS, cover)."""

import io
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from PIL import Image

from pdfmulti.epub_editor import (
    extract_epub_cover,
    extract_epub_font_settings,
    parse_editor_font_css,
    update_epub,
)


def _make_png_bytes(color=(30, 90, 180), size=(64, 96)) -> bytes:
    img = Image.new("RGB", size, color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _create_sample_epub(path: Path, with_cover: bool = True) -> Path:
    container_xml = """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="EPUB/content.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>"""

    cover_manifest = (
        '    <item id="cover-image" href="images/cover.png" media-type="image/png" properties="cover-image"/>\n'
        '    <item id="cover" href="cover.xhtml" media-type="application/xhtml+xml"/>\n'
        if with_cover
        else ""
    )
    cover_meta = '    <meta name="cover" content="cover-image"/>\n' if with_cover else ""
    opf_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="uid">urn:uuid:12345678-1234-1234-1234-123456789012</dc:identifier>
    <dc:title>Judul Lama</dc:title>
    <dc:creator>Penulis Lama</dc:creator>
    <dc:language>id</dc:language>
    <dc:publisher>Penerbit Lama</dc:publisher>
{cover_meta}  </metadata>
  <manifest>
    <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
    <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>
    <item id="style" href="style/main.css" media-type="text/css"/>
    <item id="ch1" href="chap1.xhtml" media-type="application/xhtml+xml"/>
    <item id="ch2" href="chap2.xhtml" media-type="application/xhtml+xml"/>
{cover_manifest}  </manifest>
  <spine toc="ncx">
    <itemref idref="ch1"/>
    <itemref idref="ch2"/>
  </spine>
</package>"""

    nav_xhtml = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="id">
  <head><title>Daftar Isi</title></head>
  <body>
    <nav epub:type="toc" id="toc">
      <h1>Daftar Isi</h1>
      <ol>
        <li><a href="chap1.xhtml">Bab 1 Awal</a></li>
        <li><a href="chap2.xhtml">Bab 2 Akhir</a></li>
      </ol>
    </nav>
  </body>
</html>"""

    toc_ncx = """<?xml version="1.0" encoding="UTF-8"?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">
  <head><meta name="dtb:uid" content="urn:uuid:12345678"/></head>
  <docTitle><text>Judul Lama</text></docTitle>
  <navMap>
    <navPoint id="navPoint-1" playOrder="1">
      <navLabel><text>Bab 1 Awal</text></navLabel>
      <content src="chap1.xhtml"/>
    </navPoint>
    <navPoint id="navPoint-2" playOrder="2">
      <navLabel><text>Bab 2 Akhir</text></navLabel>
      <content src="chap2.xhtml"/>
    </navPoint>
  </navMap>
</ncx>"""

    css = "body { margin: 0; color: #111; }\n"
    ch_html = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Bab</title></head>'
        '<body><p>Isi bab.</p></body></html>'
    )
    cover_xhtml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Cover</title></head>'
        '<body><img src="images/cover.png" alt="Cover"/></body></html>'
    )

    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr("META-INF/container.xml", container_xml, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("EPUB/content.opf", opf_xml, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("EPUB/nav.xhtml", nav_xhtml, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("EPUB/toc.ncx", toc_ncx, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("EPUB/style/main.css", css, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("EPUB/chap1.xhtml", ch_html, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("EPUB/chap2.xhtml", ch_html, compress_type=zipfile.ZIP_DEFLATED)
        if with_cover:
            zf.writestr("EPUB/cover.xhtml", cover_xhtml, compress_type=zipfile.ZIP_DEFLATED)
            zf.writestr("EPUB/images/cover.png", _make_png_bytes((20, 40, 80)), compress_type=zipfile.ZIP_DEFLATED)
    return path


class TestEpubEditor(unittest.TestCase):
    def test_update_metadata_chapters_font_and_cover(self):
        with tempfile.TemporaryDirectory() as tmp:
            epub_path = _create_sample_epub(Path(tmp) / "book.epub", with_cover=True)
            new_cover_png = _make_png_bytes(color=(220, 50, 40), size=(80, 120))

            result = update_epub(
                epub_path,
                metadata={
                    "title": "Judul Baru & Revisi",
                    "creator": "Fikri Test",
                    "publisher": "Penerbit Baru",
                    "description": "Ringkasan buku hasil edit.",
                    "subject": "Fiksi",
                    "date": "2026-12-21",
                },
                chapters=[
                    {"title": "Bab 2 Dipindah ke Awal", "href": "chap2.xhtml"},
                    {"title": "Bab 1 Revisi", "href": "chap1.xhtml"},
                    {"title": "Epilog Baru", "href": "chap2.xhtml#epilog"},
                ],
                font={
                    "font_family": "Georgia, serif",
                    "font_size_em": 1.15,
                    "line_height": 1.7,
                    "text_align": "justify",
                },
                cover_bytes=new_cover_png,
                cover_filename="cover_baru.png",
            )

            self.assertTrue(result["updated"])
            self.assertGreater(result["size_bytes"], 0)

            with zipfile.ZipFile(epub_path, "r") as zf:
                infos = zf.infolist()
                self.assertEqual(infos[0].filename, "mimetype")
                self.assertEqual(infos[0].compress_type, zipfile.ZIP_STORED)
                self.assertIsNone(zf.testzip())

                opf_xml = zf.read("EPUB/content.opf").decode("utf-8")
                root = ET.fromstring(opf_xml)
                texts = {el.tag.rsplit("}", 1)[-1]: (el.text or "") for el in root.iter()}
                self.assertEqual(texts["title"], "Judul Baru & Revisi")
                self.assertEqual(texts["creator"], "Fikri Test")
                self.assertEqual(texts["publisher"], "Penerbit Baru")
                self.assertEqual(texts["description"], "Ringkasan buku hasil edit.")
                self.assertEqual(texts["subject"], "Fiksi")
                self.assertEqual(texts["date"], "2026-12-21")
                self.assertIn('href="images/cover.jpg"', opf_xml)
                self.assertIn('media-type="image/jpeg"', opf_xml)

                cover_xhtml = zf.read("EPUB/cover.xhtml").decode("utf-8")
                self.assertIn('src="images/cover.jpg"', cover_xhtml)

                nav_text = zf.read("EPUB/nav.xhtml").decode("utf-8")
                self.assertIn("Bab 2 Dipindah ke Awal", nav_text)
                self.assertIn("Bab 1 Revisi", nav_text)
                self.assertIn("Epilog Baru", nav_text)
                self.assertLess(nav_text.index("Bab 2 Dipindah ke Awal"), nav_text.index("Bab 1 Revisi"))

                ncx_text = zf.read("EPUB/toc.ncx").decode("utf-8")
                self.assertIn("Judul Baru &amp; Revisi", ncx_text)
                self.assertIn("Epilog Baru", ncx_text)

            font_cfg = extract_epub_font_settings(epub_path)
            self.assertEqual(font_cfg["font_family"], "Georgia, serif")
            self.assertAlmostEqual(font_cfg["font_size_em"], 1.15, places=2)
            self.assertAlmostEqual(font_cfg["line_height"], 1.7, places=2)
            self.assertEqual(font_cfg["text_align"], "justify")

            extracted = extract_epub_cover(epub_path)
            self.assertIsNotNone(extracted)
            cov_bytes, cov_mime = extracted
            self.assertEqual(cov_mime, "image/jpeg")
            self.assertGreater(len(cov_bytes), 100)

    def test_add_cover_when_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            epub_path = _create_sample_epub(Path(tmp) / "no_cover.epub", with_cover=False)
            self.assertIsNone(extract_epub_cover(epub_path))

            update_epub(
                epub_path,
                cover_bytes=_make_png_bytes(color=(10, 150, 80)),
                cover_filename="new.png",
            )

            extracted = extract_epub_cover(epub_path)
            self.assertIsNotNone(extracted)
            cov_bytes, cov_mime = extracted
            self.assertEqual(cov_mime, "image/jpeg")
            self.assertGreater(len(cov_bytes), 100)

            with zipfile.ZipFile(epub_path, "r") as zf:
                infos = zf.infolist()
                self.assertEqual(infos[0].filename, "mimetype")
                self.assertEqual(infos[0].compress_type, zipfile.ZIP_STORED)

    def test_parse_editor_font_css_defaults(self):
        parsed = parse_editor_font_css("body { margin: 0; }")
        self.assertEqual(parsed["font_family"], "")
        self.assertEqual(parsed["font_size_em"], 1.0)
        self.assertEqual(parsed["line_height"], 1.55)
        self.assertEqual(parsed["text_align"], "")

    def test_security_sanitizes_href_css_and_ncx_backreferences(self):
        with tempfile.TemporaryDirectory() as tmp:
            epub_path = _create_sample_epub(Path(tmp) / "sec.epub", with_cover=False)
            update_epub(
                epub_path,
                chapters=[
                    {"title": r"Bab \1 Regex Test", "href": "javascript:alert(1)"},
                    {"title": "Eksternal", "href": "https://evil.example/x"},
                    {"title": "Valid", "href": "chap1.xhtml#s1"},
                ],
                font={
                    "font_family": "Georgia */ body { background: url(https://evil.example/a) } /*",
                },
            )
            with zipfile.ZipFile(epub_path, "r") as zf:
                nav_txt = zf.read("EPUB/nav.xhtml").decode("utf-8")
                ncx_txt = zf.read("EPUB/toc.ncx").decode("utf-8")
                css_txt = zf.read("EPUB/style/main.css").decode("utf-8")
                self.assertNotIn("javascript:", nav_txt.lower())
                self.assertNotIn("https://evil.example", nav_txt.lower())
                self.assertIn('href="chap1.xhtml#s1"', nav_txt)
                self.assertIn(r"Bab \1 Regex Test", ncx_txt)
                self.assertNotIn("javascript:", ncx_txt.lower())
                self.assertNotIn("url(", css_txt.lower())
                self.assertNotIn("https://evil.example", css_txt.lower())


if __name__ == "__main__":
    unittest.main()
