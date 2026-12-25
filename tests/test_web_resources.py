"""Resource and session regression tests using temporary storage and local ASGI calls."""

import asyncio
import io
import zipfile
import json
import math
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from pdfmulti import web_app as web
from pdfmulti.config import ConfigManager
from pdfmulti.engine import ConversionEngine
from pdfmulti.page_layout import bounded_render_scale, parse_page_selection
from tests.fixtures import create_digital_sample_pdf


class ResourceTests(unittest.TestCase):
    def test_pi_detection_and_override(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(
            Path, "read_bytes", return_value=b"Raspberry Pi 3 Model B Rev 1.2\0"
        ):
            self.assertTrue(web._low_memory_mode())
            os.environ["WEB_LOW_MEMORY"] = "0"
            self.assertFalse(web._low_memory_mode())

    def test_range_budget_counts_overlaps(self):
        self.assertEqual(parse_page_selection("4-2;6", max_entries=4), {2, 3, 4, 6})
        for spec in ("1-5", "1-3,2-3", [1, 2, 3, 4, 5]):
            with self.assertRaises(ValueError):
                parse_page_selection(spec, max_entries=4)

    def test_active_count_uses_files_not_page_progress(self):
        job = {"total": 220, "uploaded_files": [{"filename": "book.pdf"}]}
        self.assertEqual(web._active_pdf_count(job), 1)

    def test_raster_budget(self):
        for w, h in ((595, 842), (842, 595), (4000, 4000), (12000, 600)):
            scale = bounded_render_scale(w, h, 600 / 72, 5_000_000)
            self.assertLessEqual(math.ceil(w * scale) * math.ceil(h * scale), 5_000_000)
        self.assertEqual(bounded_render_scale(595, 842, 1.5, 5_000_000), 1.5)

    def test_batch_releases_document_after_encoding(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = create_digital_sample_pdf(root / "test.pdf")
            config = ConfigManager(overrides={
                "general": {"log_dir": str(root / "logs"), "max_render_pixels": 500_000},
                "epub": {"validate_epubcheck": False},
                "ocr": {"enabled": False},
            })
            engine = ConversionEngine(config)
            image = engine.analyzer.render_page_image(source, 0, dpi=300)
            self.assertLessEqual(image.width * image.height, 500_000)
            _, doc, results, error = engine.convert_batch(
                source, ["epub"], output_dir=root / "output", retain_documents=False
            )[0]
            self.assertIsNone(error)
            self.assertTrue(results[0].success)
            self.assertTrue(doc.metadata.title)
            self.assertGreater(doc.stats["page_count"], 0)
            self.assertFalse(doc.pages or doc.elements or doc.images or doc.cover_image)

    def test_invalid_recovered_job_finishes(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = web.JobManager(jobs_root=Path(tmp))
            rec = manager.create_job(["epub"], {"exclude_pages": "1-10001"})
            manager._run_job(rec)
            saved = manager._load_from_disk(rec.job_id)
            self.assertEqual(saved.status, "failed")
            self.assertIsNotNone(saved.finished_at)
            self.assertIsNone(saved.worker_pid)
            self.assertEqual(manager.active_counts(), (0, 0))


class WebContractTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.manager = web.JobManager(jobs_root=self.root)
        with patch.object(web, "JobManager", return_value=self.manager), patch.dict(os.environ):
            self.app = web.create_app()
        self.owner = "a" * 32

    async def request(self, method, path, chunks=(), headers=None, sid=None):
        path, _, query = path.partition("?")
        fields = {"host": "localhost", "cookie": f"pdf2ebook_sid={sid or self.owner}"}
        fields.update(headers or {})
        scope = {
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
            "method": method, "scheme": "https", "path": path, "raw_path": path.encode(),
            "query_string": query.encode(), "client": ("127.0.0.1", 9000), "server": ("localhost", 443),
            "headers": [(key.encode(), val.encode()) for key, val in fields.items()],
        }
        pending = list(chunks) or [b""]
        finished = asyncio.Event()
        messages = []

        async def receive():
            if not pending:
                await finished.wait()
                return {"type": "http.disconnect"}
            return {"type": "http.request", "body": pending.pop(0),
                    "more_body": bool(pending)}

        async def send(message):
            messages.append(message)
            if message["type"] == "http.response.body" and not message.get("more_body"):
                finished.set()

        await self.app(scope, receive, send)
        start = messages[0]
        data = b"".join(m.get("body", b"") for m in messages)
        return start["status"], dict(start["headers"]), data

    async def test_shell_assets_share_version_and_bypass_stale_urls(self):
        status, _, html = await self.request("GET", "/")
        self.assertEqual(status, 200)
        version = re.search(rb'/static/app\.js\?v=(\d+)"', html)
        self.assertIsNotNone(version)
        query = "?v=" + version.group(1).decode()
        status, _, worker = await self.request("GET", "/sw.js" + query)
        self.assertEqual(status, 200)
        self.assertIn(b'pdf2ebook-shell-v' + version.group(1) + b'"', worker)
        for name in ("app.js", "styles.css", "pdf_preview.js"):
            url = "/static/" + name + query
            self.assertIn(url.encode(), worker)
            if name != "pdf_preview.js":
                self.assertIn(url.encode(), html)
            status, headers, body = await self.request("GET", url)
            self.assertEqual(status, 200)
            self.assertIn(b"public", headers[b"cache-control"])
            self.assertEqual(body, (web.STATIC_DIR / name).read_bytes())
            if name == "app.js":
                self.assertIn(b'document.currentScript.src', body)
                self.assertIn(b'"/static/pdf_preview.js" + assetQuery', body)
                self.assertIn(b'"/sw.js" + assetQuery', body)

    async def test_entry_points_and_legacy_urls_are_not_shared_cacheable(self):
        for path in ("/", "/manifest.json", "/sw.js", "/sw.js?v=42", "/static/index.html",
                     "/static/app.js", "/static/styles.css", "/static/pdf_preview.js", "/static/app.js?v=invalid"):
            with self.subTest(path=path):
                status, headers, _ = await self.request("GET", path)
                self.assertEqual(status, 200)
                self.assertEqual(headers[b"cache-control"], b"private, no-cache")
        for path in ("/api/system", "/api/health"):
            status, headers, body = await self.request("GET", path)
            self.assertEqual(status, 200)
            self.assertEqual(headers[b"cache-control"], b"private, no-store")
            payload = json.loads(body)
            if path == "/api/system":
                self.assertIn("app_uptime_seconds", payload)
                self.assertIn("job_ttl_seconds", payload)
                for removed in ("cpu_load_pct", "ram_used_mb", "temp_c"):
                    self.assertNotIn(removed, payload)
            else:
                self.assertIn("dependencies", payload)

    async def test_ownership_and_private_snapshot(self):
        rec = self.manager.create_job(["epub"], {}, session_id=self.owner)
        rec.error = "private detail"
        rec.logs = ["10:00:00 | ERROR | private detail", "10:01:00 | INFO | Halaman 1 selesai"]
        rec.books = [{"error": rec.error, "logs": rec.logs}]
        rec.summaries = [{"error": rec.error, "formats": [{"message": rec.error, "warnings": [rec.error]}]}]
        self.manager.save_status(rec)
        self.assertEqual(self.manager._load_from_disk(rec.job_id).session_id, self.owner)
        base = f"/api/jobs/{rec.job_id}"
        for method, suffix in (("GET", ""), ("POST", "/cancel"), ("DELETE", ""),
                               ("GET", "/inspect/test.epub"), ("GET", "/cover/test.epub"),
                               ("POST", "/edit/test.epub"), ("GET", "/download/test.epub"),
                               ("GET", "/download-all")):
            status, _, _ = await self.request(method, base + suffix, sid="b" * 32)
            self.assertEqual(status, 403, suffix)
        for method, path in (("GET", "/api/jobs"), ("GET", base), ("POST", base + "/cancel")):
            status, headers, body = await self.request(method, path)
            self.assertEqual(status, 200)
            self.assertIn(b"no-store", headers[b"cache-control"])
            for field in (b"session_id", b"worker_pid", b"external_cover_filename",
                          b"private detail", self.owner.encode()):
                self.assertNotIn(field, body)
            if path == base:
                self.assertIn(b"Halaman 1 selesai", body)

    async def test_size_limits_and_slot_release(self):
        path = "/api/pdf/preview"
        headers = {"content-type": "multipart/form-data; boundary=test"}
        with patch.object(web, "MAX_PDF_UPLOAD_BYTES", 128):
            for _ in range(2):
                status, _, _ = await self.request("POST", path, headers={**headers, "content-length": "600000"})
                self.assertEqual(status, 413)
            first = b'--test\r\nContent-Disposition: form-data; name="file"; filename="a.pdf"\r\n\r\n'
            status, _, _ = await self.request("POST", path, [first, b"x" * 525000], headers)
            self.assertEqual(status, 413)
            status, _, _ = await self.request("POST", path, [first + b"x" * 129 + b"\r\n--test--\r\n"], headers)
            self.assertEqual(status, 413)
        status, _, _ = await self.request("PUT", "/api/settings", [b"x" * (web.MAX_OPTIONS_BYTES + 1)])
        self.assertEqual(status, 413)

    async def test_conversion_validation_and_queue_limit(self):
        headers = {"content-type": "multipart/form-data; boundary=test"}
        pdf = b'--test\r\nContent-Disposition: form-data; name="pdfs"; filename="a.pdf"\r\n\r\npdf\r\n'
        opts = b'--test\r\nContent-Disposition: form-data; name="options"\r\n\r\n'
        invalid = pdf + opts + b'{"image_only_pages":"1-10001"}\r\n--test--\r\n'
        status, _, _ = await self.request("POST", "/api/convert", [invalid], headers)
        self.assertEqual(status, 400)
        self.assertEqual(list(self.root.iterdir()), [])
        with patch.object(self.manager, "enqueue") as enqueue:
            status, _, body = await self.request("POST", "/api/convert", [pdf + b"--test--\r\n"], headers)
            self.assertEqual(status, 202, body)
            enqueue.assert_called_once_with(json.loads(body)["job_id"])
        with patch.object(web, "MAX_PENDING_JOBS", 1), patch.object(web, "SESSION_SUBMIT_COOLDOWN_SECONDS", 0):
            status, _, _ = await self.request("POST", "/api/convert", headers=headers)
            self.assertEqual(status, 503)

    async def test_cover_dimensions_checked_before_enqueue(self):
        buf = io.BytesIO()
        Image.new("RGB", (16, 16)).save(buf, "PNG")
        form = (b'--test\r\nContent-Disposition: form-data; name="pdfs"; filename="a.pdf"\r\n\r\npdf\r\n'
                b'--test\r\nContent-Disposition: form-data; name="cover"; filename="cover.png"\r\n\r\n'
                + buf.getvalue() + b"\r\n--test--\r\n")
        with patch.object(web, "MAX_RENDER_PIXELS", 128):
            status, _, _ = await self.request("POST", "/api/convert", [form],
                                              {"content-type": "multipart/form-data; boundary=test"})
        self.assertEqual(status, 413)
        self.assertEqual(self.manager.active_counts(), (0, 0))

    async def test_invalid_settings_are_rejected(self):
        for settings in (b'{"ocr_dpi":NaN}', b'{"exclude_pages":"10001-1"}'):
            status, _, _ = await self.request("PUT", "/api/settings", [settings])
            self.assertEqual(status, 400)
        self.assertEqual(self.manager.load_settings(self.owner), {})

    async def test_submit_convert_and_download_epub(self):
        source = create_digital_sample_pdf(self.root / "book.pdf")
        form = (b'--test\r\nContent-Disposition: form-data; name="pdfs"; filename="book.pdf"\r\n\r\n'
                + source.read_bytes() + b"\r\n--test--\r\n")
        status, _, body = await self.request("POST", "/api/convert", [form],
                                             {"content-type": "multipart/form-data; boundary=test"})
        self.assertEqual(status, 202)
        await asyncio.to_thread(self.manager._ensure_executor().shutdown, wait=True)
        status, _, raw = await self.request("GET", "/api/jobs/" + json.loads(body)["job_id"])
        self.assertEqual(status, 200)
        result = json.loads(raw)
        self.assertEqual(result["status"], "completed")
        status, _, content = await self.request("GET", result["outputs"][0]["download_url"])
        self.assertEqual(status, 200)
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            self.assertEqual(archive.read("mimetype"), b"application/epub+zip")

    async def test_editor_layout_and_legacy_preview(self):
        source = create_digital_sample_pdf(self.root / "book.pdf")
        headers = {"content-type": "multipart/form-data; boundary=test"}
        file = (b'--test\r\nContent-Disposition: form-data; name="file"; filename="book.pdf"\r\n\r\n'
                + source.read_bytes() + b"\r\n")
        layout = b'--test\r\nContent-Disposition: form-data; name="include_layout"\r\n\r\n1\r\n'
        status, _, raw = await self.request("POST", "/api/pdf/inspect", [file, layout, b"--test--\r\n"], headers)
        self.assertEqual(status, 200)
        info = json.loads(raw)
        self.assertEqual(len(info["page_sizes"]), info["page_count"])
        status, response, image = await self.request("POST", "/api/pdf/preview", [file, b"--test--\r\n"], headers)
        self.assertEqual(status, 200)
        self.assertEqual(response[b"content-type"], b"image/jpeg")
        self.assertTrue(image.startswith(b"\xff\xd8"))

    async def test_system_counts_without_listing_outputs(self):
        self.manager.create_job(["epub"], {}, session_id=self.owner)
        with patch.object(self.manager, "list_jobs", side_effect=AssertionError):
            status, _, body = await self.request("GET", "/api/system")
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)["queued_jobs"], 1)
