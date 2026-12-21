"""Tests for SPA parity REST endpoints (library bookmark, orphans, cache, links)."""

from __future__ import annotations

import importlib.util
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
class TestSpaParityApi(unittest.TestCase):
    def test_bookmark_orphans_cache_and_links_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with MockXtreamServer() as server:
                cfg = ConnectionConfig(
                    provider="xtream",
                    url=server.url,
                    username="testuser",
                    password="testpass",
                    downloads_dir=str(Path(tmp) / "downloads"),
                )
                svc = XstreamService(config=cfg, cache_dir=tmp)
                app = create_app(svc)
                client = app.test_client()

                # Bookmark & remove
                self.assertEqual(client.post("/api/library/bookmark", json={}).status_code, 400)
                bm = client.post(
                    "/api/library/bookmark",
                    json={"content_type": "series", "item_id": "301"},
                )
                self.assertEqual(bm.status_code, 201)
                slug = bm.get_json()["slug"]
                rm = client.delete(f"/api/library/{slug}")
                self.assertEqual(rm.status_code, 200)
                self.assertTrue(rm.get_json()["removed"])

                # Authorized links (no raw credentials exposed)
                links_resp = client.get("/api/links?type=series&id=301&season=1&episode=1")
                self.assertEqual(links_resp.status_code, 200)
                links_text = links_resp.get_data(as_text=True)
                self.assertNotIn("testuser", links_text)
                self.assertNotIn("testpass", links_text)
                links = links_resp.get_json()["links"]
                self.assertEqual(len(links), 1)
                self.assertTrue(links[0]["token"])

                # Cache clear
                self.assertEqual(client.post("/api/cache/clear").status_code, 200)

                # Orphans endpoints
                self.assertEqual(client.get("/api/orphans").status_code, 200)
                self.assertEqual(
                    client.post("/api/orphans/bookmark", json={}).status_code, 400
                )
                self.assertEqual(
                    client.post("/api/orphans/delete", json={}).status_code, 400
                )
                with (
                    patch.object(svc, "bookmark_orphan") as m_bm,
                    patch.object(svc, "bookmark_all_importable_orphans", return_value=2) as m_bma,
                    patch.object(svc, "delete_orphan_file") as m_del,
                    patch.object(svc, "delete_all_invalid_orphans", return_value=1) as m_deli,
                ):
                    self.assertEqual(
                        client.post("/api/orphans/bookmark", json={"rel_path": "a.mkv"}).status_code,
                        200,
                    )
                    self.assertEqual(
                        client.post("/api/orphans/bookmark-all").get_json()["imported"],
                        2,
                    )
                    self.assertEqual(
                        client.post("/api/orphans/delete", json={"rel_path": "b.txt"}).status_code,
                        200,
                    )
                    self.assertEqual(
                        client.post("/api/orphans/delete-invalid").get_json()["deleted"],
                        1,
                    )
                    m_bm.assert_called_once_with("a.mkv")
                    m_bma.assert_called_once()
                    m_del.assert_called_once_with("b.txt")
                    m_deli.assert_called_once()

                # Delete local media file endpoint
                with patch.object(svc, "delete_media", return_value=True) as m_dm:
                    dm_resp = client.delete("/api/media/the_expanse_s01e01")
                    self.assertEqual(dm_resp.status_code, 200)
                    self.assertTrue(dm_resp.get_json()["deleted"])
                    m_dm.assert_called_once_with("the_expanse_s01e01")


if __name__ == "__main__":
    unittest.main()
