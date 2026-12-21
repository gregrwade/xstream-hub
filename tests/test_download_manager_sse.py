"""Tests for the SSE event stream (/api/v1/events) and /downloads-v2 prototype."""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from xstream_util.config import ConnectionConfig  # noqa: E402
from xstream_util.service import XstreamService  # noqa: E402
from xstream_util.web import create_app  # noqa: E402
from tests.mock_server import MockXtreamServer  # noqa: E402

HAS_FLASK = importlib.util.find_spec("flask") is not None


@unittest.skipUnless(HAS_FLASK, "Flask is not installed")
class TestDownloadManagerSSE(unittest.TestCase):
    def test_sse_events_and_downloads_v2_page(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with MockXtreamServer() as server:
                cfg = ConnectionConfig(
                    provider="xtream",
                    url=server.url,
                    username="testuser",
                    password="testpass",
                )
                svc = XstreamService(config=cfg, cache_dir=tmp)
                app = create_app(svc)
                client = app.test_client()

                # 1. Root URL serves the SPA and /app redirects to /
                root_resp = client.get("/")
                self.assertEqual(root_resp.status_code, 200)
                self.assertIn('<div id="root"></div>', root_resp.get_data(as_text=True))

                # Legacy HTML routes removed
                self.assertEqual(client.get("/downloads-v2").status_code, 404)
                self.assertEqual(client.get("/downloads").status_code, 404)

                # 3. /api/v1/events?topics=downloads&once=1 emits SSE frame with enriched job data
                fake_jobs = [
                    {
                        "token": "abc123",
                        "slug_filename": "the_expanse_s01e01.mkv",
                        "status": "downloading",
                        "total_size": 1000,
                        "resumed_from": 0,
                        "bytes_written": 250,
                        "speed_bps": 500.0,
                    }
                ]
                with patch.object(svc, "list_downloads", return_value=fake_jobs):
                    sse_resp = client.get("/api/v1/events?topics=downloads&once=1")
                self.assertEqual(sse_resp.status_code, 200)
                self.assertEqual(sse_resp.mimetype, "text/event-stream")
                self.assertEqual(sse_resp.headers.get("Cache-Control"), "no-cache")
                body = sse_resp.get_data(as_text=True)
                self.assertIn("event: downloads\n", body)
                data_line = next(
                    line for line in body.splitlines() if line.startswith("data: ")
                )
                payload = json.loads(data_line[len("data: "):])
                self.assertEqual(len(payload["downloads"]), 1)
                job = payload["downloads"][0]
                self.assertEqual(job["token"], "abc123")
                self.assertEqual(job["percent"], 25)
                self.assertEqual(job["percent_human"], "25%")

                # 4. Unsupported topic returns 400
                bad_resp = client.get("/api/v1/events?topics=bogus&once=1")
                self.assertEqual(bad_resp.status_code, 400)

                # 5. Download action API routes delegate cleanly
                with (
                    patch.object(svc, "resume_download", return_value={"token": "abc123", "status": "queued"}) as m_res,
                    patch.object(svc, "dismiss_download", return_value={"token": "abc123", "dismissed": True}) as m_dis,
                    patch.object(svc, "delete_download_and_file", return_value={"token": "abc123", "deleted": True}) as m_del,
                ):
                    self.assertEqual(client.post("/api/v1/downloads/abc123/resume").status_code, 200)
                    self.assertEqual(client.post("/api/v1/downloads/abc123/dismiss").status_code, 200)
                    self.assertEqual(client.post("/api/v1/downloads/abc123/delete").status_code, 200)
                    m_res.assert_called_once_with("abc123")
                    m_dis.assert_called_once_with("abc123")
                    m_del.assert_called_once_with("abc123")

                # 6. Legacy /app and /app/ redirect to root /
                redir_resp = client.get("/app")
                self.assertEqual(redir_resp.status_code, 302)
                self.assertTrue(redir_resp.headers["Location"].endswith("/"))

                spa_resp = client.get("/app/")
                self.assertEqual(spa_resp.status_code, 302)
                self.assertTrue(spa_resp.headers["Location"].endswith("/"))


if __name__ == "__main__":
    unittest.main()
