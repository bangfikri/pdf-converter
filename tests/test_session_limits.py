"""Unit tests for per-session IP+User-Agent isolation and rate/active/history limits."""

import tempfile
import time
import unittest
from pathlib import Path

from pdfmulti.web_app import (
    SESSION_MAX_ACTIVE_PDFS,
    SESSION_MAX_HISTORY_JOBS,
    JobManager,
    compute_session_id,
    resolve_jobs_dir,
)


class TestSessionIsolationAndLimits(unittest.TestCase):
    def test_compute_session_id_deterministic_and_isolated(self):
        s1 = compute_session_id("192.168.1.10", "Mozilla/5.0 Chrome")
        s2 = compute_session_id("192.168.1.10", "Mozilla/5.0 Chrome")
        s3 = compute_session_id("192.168.1.11", "Mozilla/5.0 Chrome")
        s4 = compute_session_id("192.168.1.10", "Mozilla/5.0 Firefox")
        self.assertEqual(s1, s2)
        self.assertNotEqual(s1, s3)
        self.assertNotEqual(s1, s4)

    def test_history_isolation_and_limits(self):
        with tempfile.TemporaryDirectory() as tmp:
            mgr = JobManager(jobs_root=Path(tmp))
            sa = compute_session_id("10.0.0.1", "AgentA")
            sb = compute_session_id("10.0.0.2", "AgentB")

            # Session A submits 1 job
            r1 = mgr.create_job(formats=["epub"], options={}, session_id=sa)
            self.assertEqual(len(mgr.list_jobs(session_id=sa)), 1)
            self.assertEqual(len(mgr.list_jobs(session_id=sb)), 0)

            # Rate limit blocks immediate second submit on Session A, but NOT Session B
            err_rate = mgr.check_session_limits(sa, incoming_pdf_count=1)
            self.assertIsNotNone(err_rate)
            self.assertIn("menit", err_rate.lower())
            self.assertIsNone(mgr.check_session_limits(sb, incoming_pdf_count=1))

            # Advance r1 created_at past cooldown, test max active PDFs (5)
            r1.created_at = time.time() - 120
            r1.status = "running"
            r1.total = 4
            mgr.save_status(r1)
            err_active = mgr.check_session_limits(sa, incoming_pdf_count=2)
            self.assertIsNotNone(err_active)
            self.assertIn(str(SESSION_MAX_ACTIVE_PDFS), err_active)
            self.assertIsNone(mgr.check_session_limits(sa, incoming_pdf_count=1))

            # Cleanup scoped to session B does NOT delete session A's finished job
            r1.status = "completed"
            r1.finished_at = time.time()
            mgr.save_status(r1)
            res_b = mgr.cleanup_all_finished(session_id=sb)
            self.assertEqual(res_b["deleted"], 0)
            self.assertEqual(len(mgr.list_jobs(session_id=sa)), 1)

            # Max history per session (10)
            for i in range(SESSION_MAX_HISTORY_JOBS - 1):
                rj = mgr.create_job(formats=["epub"], options={}, session_id=sa)
                rj.status = "completed"
                rj.created_at = time.time() - 300 - i
                rj.finished_at = rj.created_at + 5
                mgr.save_status(rj)
            self.assertEqual(len(mgr.list_jobs(session_id=sa)), SESSION_MAX_HISTORY_JOBS)
            err_hist = mgr.check_session_limits(sa, incoming_pdf_count=1)
            self.assertIsNotNone(err_hist)
            self.assertIn("penuh", err_hist.lower())



    def test_resolve_jobs_dir_env_override(self):
        import os

        with tempfile.TemporaryDirectory() as tmp:
            old = os.environ.get("WEB_JOBS_DIR")
            try:
                os.environ["WEB_JOBS_DIR"] = tmp
                self.assertEqual(resolve_jobs_dir(), Path(tmp).resolve())
                mgr = JobManager()
                self.assertEqual(mgr.jobs_root, Path(tmp).resolve())
            finally:
                if old is None:
                    os.environ.pop("WEB_JOBS_DIR", None)
                else:
                    os.environ["WEB_JOBS_DIR"] = old


if __name__ == "__main__":
    unittest.main()
