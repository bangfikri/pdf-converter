"""Unit tests for Web/PWA helpers, static shell integrity, and security guards."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from pdfmulti.web_app import (
    STATIC_DIR,
    JobManager,
    build_config_overrides_from_options,
    parse_formats_option,
    resolve_job_file,
    safe_output_filename,
)


class WebAppTests(unittest.TestCase):
    def test_pwa_static_assets_and_manifest(self) -> None:
        for fname in ("index.html", "styles.css", "app.js", "pdf_preview.js", "manifest.json", "sw.js", "icon-192.png", "icon-512.png"):
            self.assertTrue((STATIC_DIR / fname).exists(), f"Missing static asset: {fname}")

        manifest = json.loads((STATIC_DIR / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest.get("display"), "standalone")
        self.assertEqual(manifest.get("start_url"), "/")
        self.assertGreaterEqual(len(manifest.get("icons", [])), 2)

    def test_safe_output_filename_strips_traversal(self) -> None:
        self.assertEqual(safe_output_filename("../../etc/passwd.pdf"), "passwd.pdf")
        self.assertEqual(safe_output_filename("Buku Aneh (Uketsu).pdf"), "Buku Aneh (Uketsu).pdf")
        self.assertEqual(safe_output_filename(""), "upload.pdf")

    def test_resolve_job_file_prevents_path_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            epub_dir = root / "epub"
            epub_dir.mkdir()
            target = epub_dir / "Buku.epub"
            target.write_bytes(b"ok")

            self.assertEqual(resolve_job_file(root, "Buku.epub"), target.resolve())
            self.assertIsNone(resolve_job_file(root, "../Buku.epub"))
            self.assertIsNone(resolve_job_file(root, "epub/Buku.epub"))
            self.assertIsNone(resolve_job_file(root, "tidak_ada.epub"))

    def test_parse_formats_option(self) -> None:
        self.assertEqual(parse_formats_option("epub, xtc, invalid, epub"), ["epub", "xtc"])
        self.assertEqual(parse_formats_option(["all"]), ["epub", "azw3", "xtc", "xtch", "xtcz"])
        self.assertEqual(parse_formats_option([]), ["epub"])

    def test_build_config_overrides_maps_all_features(self) -> None:
        cover = Path("/tmp/custom_cover.jpg")
        ov = build_config_overrides_from_options(
            {
                "image_only_pages": "2,3,41",
                "exclude_pages": "5,220",
                "remove_blank_pages": False,
                "format_dialogue": True,
                "preserve_font_styles": False,
                "toc_from_metadata_only": True,
                "footnote_font_ratio": 0.80,
                "ocr_languages": "ind+eng",
                "ocr_dpi": 200,
                "use_source_filename": True,
            },
            external_cover_path=cover,
        )
        self.assertEqual(ov["epub"]["image_only_pages"], "2,3,41")
        self.assertEqual(ov["epub"]["exclude_pages"], "5,220")
        self.assertFalse(ov["epub"]["remove_blank_pages"])
        self.assertEqual(ov["epub"]["cover_image_path"], str(cover))
        self.assertFalse(ov["epub"]["preserve_font_styles"])
        self.assertTrue(ov["epub"]["toc_from_metadata_only"])
        self.assertFalse(ov["epub"]["use_headings"])
        self.assertEqual(ov["ocr"]["languages"], "ind+eng")
        self.assertEqual(ov["ocr"]["dpi"], 200)
        self.assertFalse(ov["general"]["use_metadata_title_filename"])

    def test_web_app_has_no_future_annotations(self) -> None:
        src = (Path(__file__).resolve().parents[1] / "src" / "pdfmulti" / "web_app.py").read_text(encoding="utf-8")
        self.assertNotIn("from __future__ import annotations", src)

    def test_kindle_encoder_strips_virtualenv_from_env(self) -> None:
        import os
        from pdfmulti.kindle_encoder import KindleEncoder

        with patch.dict(
            os.environ,
            {
                "VIRTUAL_ENV": "/tmp/fake_venv",
                "PYTHONPATH": "/tmp/fake_src",
                "PATH": "/tmp/fake_venv/bin:/usr/bin:/bin",
            },
            clear=False,
        ):
            clean = KindleEncoder._build_clean_env()
            self.assertNotIn("VIRTUAL_ENV", clean)
            self.assertNotIn("PYTHONPATH", clean)
            self.assertNotIn("/tmp/fake_venv/bin", clean.get("PATH", ""))
            self.assertIn("/usr/bin", clean.get("PATH", ""))

    def test_job_manager_disk_persistence_across_workers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            jobs_root = Path(tmp)
            worker_1 = JobManager(jobs_root=jobs_root, max_concurrent_jobs=2)
            worker_2 = JobManager(jobs_root=jobs_root, max_concurrent_jobs=2)

            rec = worker_1.create_job(formats=["epub"], options={"ocr_enabled": False})
            rec.status = "running"
            rec.stage = "Memproses halaman 1/10"
            rec.progress_pct = 10
            rec.logs.append("mulai")
            worker_1.save_status(rec)

            loaded = worker_2.get(rec.job_id)
            self.assertIsNotNone(loaded)
            assert loaded is not None
            self.assertEqual(loaded.job_id, rec.job_id)
            self.assertEqual(loaded.status, "running")
            self.assertEqual(loaded.stage, "Memproses halaman 1/10")
            self.assertEqual(loaded.progress_pct, 10)
            self.assertEqual(loaded.formats, ["epub"])
            self.assertEqual(loaded.logs, ["mulai"])

            self.assertTrue(worker_2.delete(rec.job_id))
            self.assertIsNone(worker_2.get(rec.job_id))

    def test_job_manager_runs_multiple_jobs_concurrently(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mgr = JobManager(jobs_root=Path(tmp), max_concurrent_jobs=2)
            barrier = threading.Barrier(2, timeout=5.0)
            seen_loggers: list[str] = []
            seen_lock = threading.Lock()

            class _FakeEngine:
                def __init__(self, config, logger):
                    self.logger = logger

                def convert_batch(self, source, formats, output_dir, recursive=False, progress_cb=None, max_workers=1, slot_semaphore=None, is_cancelled=None, book_status_cb=None, retain_documents=True):
                    with seen_lock:
                        seen_loggers.append(self.logger.name)
                    self.logger.info("running in %s", self.logger.name)
                    # Raises BrokenBarrierError if jobs run sequentially instead of in parallel.
                    barrier.wait()
                    if progress_cb:
                        progress_cb("Selesai simulasi", 1, 1)
                    out_file = output_dir / "sample.epub"
                    out_file.parent.mkdir(parents=True, exist_ok=True)
                    out_file.write_bytes(b"epub")
                    from types import SimpleNamespace

                    fake_res = SimpleNamespace(
                        format_name="epub",
                        success=True,
                        experimental=False,
                        message="ok",
                        warnings=[],
                        file_size_bytes=4,
                        output_path=out_file,
                    )
                    fake_doc = SimpleNamespace(
                        metadata=SimpleNamespace(title="Sample"),
                        stats={},
                    )
                    return [(source / "sample.pdf", fake_doc, [fake_res], None)]

            job_a = mgr.create_job(formats=["epub"], options={})
            job_b = mgr.create_job(formats=["epub"], options={})

            with patch("pdfmulti.web_app.ConversionEngine", _FakeEngine):
                mgr.enqueue(job_a.job_id)
                mgr.enqueue(job_b.job_id)
                executor = mgr._ensure_executor()
                executor.shutdown(wait=True)

            done_a = mgr.get(job_a.job_id)
            done_b = mgr.get(job_b.job_id)
            assert done_a is not None and done_b is not None
            self.assertEqual(done_a.status, "completed")
            self.assertEqual(done_b.status, "completed")
            self.assertEqual(len(set(seen_loggers)), 2)
            self.assertIn(f"pdfmulti.job.{job_a.job_id}", seen_loggers)
            self.assertIn(f"pdfmulti.job.{job_b.job_id}", seen_loggers)


    def test_job_manager_cleanup_expired_removes_only_old_finished_jobs(self) -> None:
        import time

        with tempfile.TemporaryDirectory() as tmp:
            mgr = JobManager(jobs_root=Path(tmp), max_concurrent_jobs=2, job_ttl_seconds=3600)

            old_done = mgr.create_job(formats=["epub"], options={})
            old_done.status = "completed"
            old_done.finished_at = time.time() - 3700
            mgr.save_status(old_done)

            old_running = mgr.create_job(formats=["epub"], options={})
            old_running.status = "running"
            old_running.created_at = time.time() - 7200
            mgr.save_status(old_running)

            recent_done = mgr.create_job(formats=["epub"], options={})
            recent_done.status = "completed"
            recent_done.finished_at = time.time() - 600
            mgr.save_status(recent_done)

            deleted = mgr.cleanup_expired()
            self.assertEqual(deleted, 1)
            self.assertIsNone(mgr.get(old_done.job_id))
            self.assertIsNotNone(mgr.get(old_running.job_id))
            self.assertIsNotNone(mgr.get(recent_done.job_id))

    def test_job_manager_cleanup_all_finished_skips_active(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mgr = JobManager(jobs_root=Path(tmp), max_concurrent_jobs=2, job_ttl_seconds=3600)

            done_job = mgr.create_job(formats=["epub"], options={})
            done_job.status = "completed"
            mgr.save_status(done_job)

            failed_job = mgr.create_job(formats=["epub"], options={})
            failed_job.status = "failed"
            mgr.save_status(failed_job)

            active_job = mgr.create_job(formats=["epub"], options={})
            active_job.status = "running"
            mgr.save_status(active_job)

            result = mgr.cleanup_all_finished()
            self.assertEqual(result, {"deleted": 2, "skipped_active": 1})
            self.assertIsNone(mgr.get(done_job.job_id))
            self.assertIsNone(mgr.get(failed_job.job_id))
            self.assertIsNotNone(mgr.get(active_job.job_id))


    def test_job_manager_list_jobs_and_duration(self) -> None:
        import time

        with tempfile.TemporaryDirectory() as tmp:
            mgr = JobManager(jobs_root=Path(tmp), max_concurrent_jobs=2, job_ttl_seconds=3600)

            job_1 = mgr.create_job(formats=["epub"], options={})
            (job_1.input_dir / "buku_satu.pdf").write_bytes(b"%PDF-1.4")
            job_1.created_at = time.time() - 120
            job_1.finished_at = job_1.created_at + 18.4
            job_1.status = "completed"
            out_1 = job_1.output_dir / "epub"
            out_1.mkdir(parents=True, exist_ok=True)
            (out_1 / "Buku Satu.epub").write_bytes(b"fake-epub")
            mgr.save_status(job_1)

            job_2 = mgr.create_job(formats=["epub"], options={})
            (job_2.input_dir / "buku_dua.pdf").write_bytes(b"%PDF-1.4")
            job_2.created_at = time.time() - 10
            job_2.status = "running"
            mgr.save_status(job_2)

            listed = mgr.list_jobs()
            self.assertEqual(len(listed), 2)
            # Newest first
            self.assertEqual(listed[0]["job_id"], job_2.job_id)
            self.assertIsNone(listed[0]["ttl_remaining_seconds"])

            first_done = listed[1]
            self.assertEqual(first_done["job_id"], job_1.job_id)
            self.assertAlmostEqual(first_done["duration_seconds"], 18.4, places=1)
            self.assertEqual(first_done["uploaded_files"][0]["filename"], "buku_satu.pdf")
            self.assertEqual(first_done["outputs"][0]["filename"], "Buku Satu.epub")
            self.assertIsNotNone(first_done["ttl_remaining_seconds"])

    def test_inspect_output_file_reads_epub_metadata_and_chapters(self) -> None:
        import zipfile
        from pdfmulti.web_app import inspect_output_file

        with tempfile.TemporaryDirectory() as tmp:
            epub_path = Path(tmp) / "sample.epub"
            with zipfile.ZipFile(epub_path, "w") as zf:
                zf.writestr(
                    "META-INF/container.xml",
                    '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                    '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>',
                )
                zf.writestr(
                    "OEBPS/content.opf",
                    '<?xml version="1.0" encoding="utf-8"?>'
                    '<package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
                    '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
                    '<dc:title>Buku Uji Inspeksi</dc:title>'
                    '<dc:creator>Penulis Uji</dc:creator>'
                    '<dc:language>id</dc:language>'
                    '</metadata>'
                    '<manifest>'
                    '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
                    '<item id="ch1" href="ch1.xhtml" media-type="application/xhtml+xml"/>'
                    '</manifest>'
                    '<spine><itemref idref="ch1"/></spine>'
                    '</package>',
                )
                zf.writestr(
                    "OEBPS/nav.xhtml",
                    '<?xml version="1.0" encoding="utf-8"?>'
                    '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">'
                    '<body><nav epub:type="toc"><ol>'
                    '<li><a href="ch1.xhtml">Bab 1: Pendahuluan</a>'
                    '<ol><li><a href="ch1.xhtml#s1">Subbab 1.1</a></li></ol></li>'
                    '<li><a href="ch1.xhtml#b2">Bab 2: Penutup</a></li>'
                    '</ol></nav></body></html>',
                )
                zf.writestr("OEBPS/ch1.xhtml", "<html xmlns='http://www.w3.org/1999/xhtml'><body>ok</body></html>")

            info = inspect_output_file(epub_path, format_name="epub")
            self.assertTrue(info["supported"])
            self.assertEqual(info["metadata"]["title"], "Buku Uji Inspeksi")
            self.assertEqual(info["metadata"]["creator"], "Penulis Uji")
            self.assertEqual(info["metadata"]["language"], "id")
            self.assertEqual([c["title"] for c in info["chapters"]], [
                "Bab 1: Pendahuluan",
                "Subbab 1.1",
                "Bab 2: Penutup",
            ])
            self.assertEqual([c["depth"] for c in info["chapters"]], [0, 1, 0])

            xtc_path = Path(tmp) / "sample.xtc"
            xtc_path.write_bytes(b"XTG")
            xtc_info = inspect_output_file(xtc_path, format_name="xtc")
            self.assertFalse(xtc_info["supported"])
            self.assertTrue(bool(xtc_info["note"]))

    def test_cancel_queued_job_skips_execution(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mgr = JobManager(jobs_root=Path(tmp), max_concurrent_jobs=2)
            rec = mgr.create_job(formats=["epub"], options={})
            cancelled = mgr.cancel_job(rec.job_id)
            self.assertIsNotNone(cancelled)
            self.assertEqual(cancelled.status, "cancelled")
            self.assertTrue(cancelled.cancel_requested)
            self.assertTrue((rec.job_dir / ".cancel").exists())
            mgr._run_job_by_id(rec.job_id)
            after = mgr.get(rec.job_id)
            self.assertEqual(after.status, "cancelled")

    def test_cancel_running_job_cross_worker_marker(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            jobs_root = Path(tmp)
            worker_1 = JobManager(jobs_root=jobs_root, max_concurrent_jobs=2)
            worker_2 = JobManager(jobs_root=jobs_root, max_concurrent_jobs=2)
            rec = worker_1.create_job(formats=["epub"], options={})
            rec.status = "running"
            worker_1.save_status(rec)

            cancelled = worker_2.cancel_job(rec.job_id)
            self.assertIsNotNone(cancelled)
            self.assertTrue(cancelled.cancel_requested)
            self.assertTrue(worker_1.is_cancelled(rec.job_id))

    def test_layout_settings_persist_across_workers_and_survive_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            jobs_root = Path(tmp)
            worker_1 = JobManager(jobs_root=jobs_root, max_concurrent_jobs=2)
            worker_2 = JobManager(jobs_root=jobs_root, max_concurrent_jobs=2)

            saved = worker_1.save_settings({
                "ocr_dpi": 200,
                "ocr_languages": "ind",
                "toc_from_metadata_only": False,
                "image_quality": 90,
                "formats": ["azw3"],  # not in Section 3 -> ignored
            })
            self.assertEqual(saved["ocr_dpi"], 200)
            self.assertNotIn("formats", saved)

            loaded = worker_2.load_settings()
            self.assertEqual(loaded["ocr_dpi"], 200)
            self.assertEqual(loaded["ocr_languages"], "ind")
            self.assertFalse(loaded["toc_from_metadata_only"])
            self.assertEqual(loaded["image_quality"], 90)
            self.assertEqual(worker_2.list_jobs(), [])

            # Cleanup must not erase saved settings file
            worker_2.cleanup_all_finished()
            self.assertEqual(worker_1.load_settings()["ocr_dpi"], 200)

    def test_load_from_disk_restores_options_and_external_cover(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            jobs_root = Path(tmp)
            worker_1 = JobManager(jobs_root=jobs_root, max_concurrent_jobs=2)
            worker_2 = JobManager(jobs_root=jobs_root, max_concurrent_jobs=2)

            opts = {"ocr_enabled": True, "ocr_languages": "ind", "non_latin_as_image": True}
            rec = worker_1.create_job(formats=["epub"], options=opts)
            cover_path = rec.job_dir / "external_cover.jpg"
            cover_path.write_bytes(b"fake-jpg")
            rec.external_cover_path = cover_path
            worker_1.save_status(rec)

            loaded = worker_2.get(rec.job_id)
            self.assertIsNotNone(loaded)
            assert loaded is not None
            self.assertEqual(loaded.options, opts)
            self.assertEqual(loaded.external_cover_path, cover_path)

    def test_recover_interrupted_jobs_requeues_and_preserves_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            jobs_root = Path(tmp)
            old_mgr = JobManager(jobs_root=jobs_root, max_concurrent_jobs=2)

            opts = {"ocr_enabled": False, "format_dialogue": True}
            rec = old_mgr.create_job(formats=["epub"], options=opts)
            (rec.input_dir / "book.pdf").write_bytes(b"%PDF-1.4")
            cover_path = rec.job_dir / "external_cover.png"
            cover_path.write_bytes(b"png")
            rec.external_cover_path = cover_path
            partial_out = rec.output_dir / "epub" / "partial.epub"
            partial_out.parent.mkdir(parents=True, exist_ok=True)
            partial_out.write_bytes(b"partial")
            rec.status = "running"
            rec.progress_pct = 45
            rec.worker_pid = 999999  # simulated dead worker PID
            old_mgr.save_status(rec)

            seen: dict[str, object] = {}

            class _FakeEngine:
                def __init__(self, config, logger):
                    seen["format_dialogue"] = config.get("epub", "format_dialogue")
                    seen["cover_image_path"] = config.get("epub", "cover_image_path")

                def convert_batch(self, source, formats, output_dir, recursive=False, progress_cb=None, max_workers=1, slot_semaphore=None, is_cancelled=None, book_status_cb=None, retain_documents=True):
                    seen["partial_existed"] = partial_out.exists()
                    out_file = output_dir / "epub" / "book.epub"
                    out_file.parent.mkdir(parents=True, exist_ok=True)
                    out_file.write_bytes(b"epub-ok")
                    from types import SimpleNamespace

                    fake_res = SimpleNamespace(
                        format_name="epub",
                        success=True,
                        experimental=False,
                        message="ok",
                        warnings=[],
                        file_size_bytes=7,
                        output_path=out_file,
                    )
                    fake_doc = SimpleNamespace(
                        metadata=SimpleNamespace(title="Recovered"),
                        stats={},
                    )
                    return [(source / "book.pdf", fake_doc, [fake_res], None)]

            new_mgr = JobManager(jobs_root=jobs_root, max_concurrent_jobs=2)
            with patch("pdfmulti.web_app._pid_is_alive", return_value=False), patch(
                "pdfmulti.web_app.ConversionEngine", _FakeEngine
            ):
                recovered = new_mgr.recover_interrupted_jobs()
                executor = new_mgr._ensure_executor()
                executor.shutdown(wait=True)

            self.assertEqual(recovered, [rec.job_id])
            self.assertFalse(seen.get("partial_existed"))
            self.assertTrue(seen.get("format_dialogue"))
            self.assertEqual(seen.get("cover_image_path"), str(cover_path))
            final_rec = new_mgr.get(rec.job_id)
            assert final_rec is not None
            self.assertEqual(final_rec.status, "completed")
            self.assertTrue(any("dijadwalkan ulang" in line for line in final_rec.logs))

    def test_recover_interrupted_jobs_handles_cancelled_missing_input_and_live_pid(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            jobs_root = Path(tmp)
            old_mgr = JobManager(jobs_root=jobs_root, max_concurrent_jobs=2)

            cancelled_job = old_mgr.create_job(formats=["epub"], options={})
            (cancelled_job.input_dir / "a.pdf").write_bytes(b"%PDF-1.4")
            cancelled_job.status = "running"
            old_mgr.save_status(cancelled_job)
            (cancelled_job.job_dir / ".cancel").write_text("cancelled", encoding="utf-8")

            missing_pdf_job = old_mgr.create_job(formats=["epub"], options={})
            missing_pdf_job.status = "running"
            old_mgr.save_status(missing_pdf_job)

            live_pid_job = old_mgr.create_job(formats=["epub"], options={})
            (live_pid_job.input_dir / "b.pdf").write_bytes(b"%PDF-1.4")
            live_pid_job.status = "running"
            live_pid_job.worker_pid = 123456
            old_mgr.save_status(live_pid_job)

            done_job = old_mgr.create_job(formats=["epub"], options={})
            done_job.status = "completed"
            old_mgr.save_status(done_job)

            new_mgr = JobManager(jobs_root=jobs_root, max_concurrent_jobs=2)
            with patch("pdfmulti.web_app._pid_is_alive", side_effect=lambda pid: pid == 123456):
                recovered = new_mgr.recover_interrupted_jobs()

            self.assertEqual(recovered, [])
            self.assertEqual(new_mgr.get(cancelled_job.job_id).status, "cancelled")
            self.assertEqual(new_mgr.get(missing_pdf_job.job_id).status, "failed")
            self.assertEqual(new_mgr.get(live_pid_job.job_id).status, "running")
            self.assertEqual(new_mgr.get(done_job.job_id).status, "completed")

    def test_begin_shutdown_marks_flag_and_requeues_active_job(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            jobs_root = Path(tmp)
            mgr = JobManager(jobs_root=jobs_root, max_concurrent_jobs=2)
            rec = mgr.create_job(formats=["epub"], options={"ocr_enabled": False})
            (rec.input_dir / "a.pdf").write_bytes(b"%PDF-1.4")
            rec.status = "running"
            rec.worker_pid = 4242
            mgr.save_status(rec)

            mgr.begin_shutdown()
            self.assertTrue(mgr.is_shutting_down())

            reloaded = JobManager(jobs_root=jobs_root).get(rec.job_id)
            assert reloaded is not None
            self.assertEqual(reloaded.status, "queued")
            self.assertIsNone(reloaded.worker_pid)
            self.assertEqual(reloaded.options, {"ocr_enabled": False})

    def test_job_id_is_128_bit_hex(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mgr = JobManager(jobs_root=Path(tmp))
            rec = mgr.create_job(formats=["epub"], options={})
            self.assertEqual(len(rec.job_id), 32)
            int(rec.job_id, 16)

    def test_recover_interrupted_jobs_stops_after_max_retries(self) -> None:
        from pdfmulti.web_app import MAX_JOB_AUTO_RETRIES

        with tempfile.TemporaryDirectory() as tmp:
            jobs_root = Path(tmp)
            old_mgr = JobManager(jobs_root=jobs_root, max_concurrent_jobs=2)
            rec = old_mgr.create_job(formats=["epub"], options={})
            (rec.input_dir / "poison.pdf").write_bytes(b"%PDF-1.4")
            rec.status = "running"
            rec.worker_pid = 999999
            rec.retry_count = MAX_JOB_AUTO_RETRIES
            old_mgr.save_status(rec)

            new_mgr = JobManager(jobs_root=jobs_root, max_concurrent_jobs=2)
            with patch("pdfmulti.web_app._pid_is_alive", return_value=False):
                recovered = new_mgr.recover_interrupted_jobs()

            self.assertEqual(recovered, [])
            failed = new_mgr.get(rec.job_id)
            assert failed is not None
            self.assertEqual(failed.status, "failed")
            self.assertIn("berulang kali", failed.error)

    def test_sanitize_ocr_languages(self) -> None:
        from pdfmulti.web_app import sanitize_ocr_languages

        self.assertEqual(sanitize_ocr_languages("ind+eng"), "ind+eng")
        self.assertEqual(sanitize_ocr_languages("ara"), "ara")
        self.assertEqual(sanitize_ocr_languages("--psm 6"), "eng+ind")
        self.assertEqual(sanitize_ocr_languages("eng; rm -rf /"), "eng+ind")
        self.assertEqual(sanitize_ocr_languages(""), "eng+ind")

    def test_get_trusted_client_ip_ignores_spoofed_headers_from_untrusted_peer(self) -> None:
        from types import SimpleNamespace
        from pdfmulti.web_app import get_trusted_client_ip

        untrusted = SimpleNamespace(
            client=SimpleNamespace(host="203.0.113.50"),
            headers={"cf-connecting-ip": "1.2.3.4", "x-forwarded-for": "5.6.7.8"},
        )
        self.assertEqual(get_trusted_client_ip(untrusted, trusted_proxies={"127.0.0.1"}), "203.0.113.50")

        trusted = SimpleNamespace(
            client=SimpleNamespace(host="127.0.0.1"),
            headers={"cf-connecting-ip": "198.51.100.7", "x-forwarded-for": "5.6.7.8"},
        )
        self.assertEqual(get_trusted_client_ip(trusted, trusted_proxies={"127.0.0.1"}), "198.51.100.7")

    def test_ip_rate_limiter_cooldown_and_window(self) -> None:
        from pdfmulti.web_app import IpRateLimiter

        lim = IpRateLimiter()
        self.assertIsNone(lim.peek_cooldown("convert:1.1.1.1", 60.0))
        lim.mark("convert:1.1.1.1")
        wait = lim.peek_cooldown("convert:1.1.1.1", 60.0)
        self.assertIsNotNone(wait)
        self.assertGreaterEqual(wait, 1)

        self.assertIsNone(lim.check("pdfedit:1.1.1.1", 2, 60.0))
        self.assertIsNone(lim.check("pdfedit:1.1.1.1", 2, 60.0))
        blocked = lim.check("pdfedit:1.1.1.1", 2, 60.0)
        self.assertIsNotNone(blocked)
        self.assertGreaterEqual(blocked, 1)

    def test_session_settings_isolated_from_global(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mgr = JobManager(jobs_root=Path(tmp))
            mgr.save_settings({"ocr_dpi": 200}, session_id="a" * 32)
            mgr.save_settings({"ocr_dpi": 150}, session_id="b" * 32)
            self.assertEqual(mgr.load_settings(session_id="a" * 32)["ocr_dpi"], 200)
            self.assertEqual(mgr.load_settings(session_id="b" * 32)["ocr_dpi"], 150)
            self.assertEqual(mgr.load_settings(), {})

    def test_origin_check_blocks_cross_origin_csrf(self) -> None:
        from types import SimpleNamespace
        from pdfmulti.web_app import _is_allowed_origin

        same = SimpleNamespace(
            client=SimpleNamespace(host="127.0.0.1"),
            headers={"origin": "https://pdf.bangfikri.web.id", "host": "pdf.bangfikri.web.id"},
        )
        self.assertTrue(_is_allowed_origin(same))

        cross = SimpleNamespace(
            client=SimpleNamespace(host="127.0.0.1"),
            headers={"origin": "https://evil.example", "host": "pdf.bangfikri.web.id"},
        )
        self.assertFalse(_is_allowed_origin(cross))

        no_origin = SimpleNamespace(
            client=SimpleNamespace(host="127.0.0.1"),
            headers={"host": "pdf.bangfikri.web.id"},
        )
        self.assertTrue(_is_allowed_origin(no_origin))


if __name__ == "__main__":
    unittest.main()
