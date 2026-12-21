"""Tests for the /api/cover thumbnail caching proxy endpoint."""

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


class _FakeUpstreamResponse:
    def __init__(self, payload: bytes, content_type: str) -> None:
        self._payload = payload
        self.headers = {"Content-Type": content_type}

    def read(self, n: int = -1) -> bytes:
        return self._payload if n < 0 else self._payload[:n]

    def __enter__(self) -> _FakeUpstreamResponse:
        return self

    def __exit__(self, *args: object) -> None:
        return None


@unittest.skipUnless(HAS_FLASK, "Flask is not installed")
class TestCoverCache(unittest.TestCase):
    def test_cover_cache_miss_then_hit_and_validation(self) -> None:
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

                # Invalid URLs rejected
                self.assertEqual(client.get("/api/cover").status_code, 400)
                self.assertEqual(
                    client.get("/api/cover?url=file:///etc/passwd").status_code, 400
                )

                # Non-image upstream response rejected
                with patch(
                    "xstream_util.web.urllib.request.urlopen",
                    return_value=_FakeUpstreamResponse(b"<html>nope</html>", "text/html"),
                ):
                    bad = client.get("/api/cover?url=https://example.com/not-an-image")
                    self.assertEqual(bad.status_code, 502)

                # First fetch is a MISS and caches to disk
                fake_jpg = b"\xff\xd8\xff\xe0fake-jpeg-bytes"
                with patch(
                    "xstream_util.web.urllib.request.urlopen",
                    return_value=_FakeUpstreamResponse(fake_jpg, "image/jpeg"),
                ) as mock_open:
                    r1 = client.get("/api/cover?url=https://example.com/poster.jpg")
                    self.assertEqual(r1.status_code, 200)
                    self.assertEqual(r1.mimetype, "image/jpeg")
                    self.assertEqual(r1.headers.get("X-Cover-Cache"), "MISS")
                    self.assertEqual(
                        r1.headers.get("Cache-Control"), "public, max-age=604800"
                    )
                    self.assertEqual(r1.get_data(), fake_jpg)
                    self.assertEqual(mock_open.call_count, 1)

                # Second fetch is a HIT with zero upstream HTTP calls
                with patch(
                    "xstream_util.web.urllib.request.urlopen",
                    side_effect=AssertionError("Should not call upstream on cache hit"),
                ):
                    r2 = client.get("/api/cover?url=https://example.com/poster.jpg")
                    self.assertEqual(r2.status_code, 200)
                    self.assertEqual(r2.mimetype, "image/jpeg")
                    self.assertEqual(r2.headers.get("X-Cover-Cache"), "HIT")
                    self.assertEqual(
                        r2.headers.get("Cache-Control"), "public, max-age=604800"
                    )
                    self.assertEqual(r2.get_data(), fake_jpg)


if __name__ == "__main__":
    unittest.main()
