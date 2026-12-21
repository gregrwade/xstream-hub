"""Tests for live stream preview and token-based streaming endpoints."""

from __future__ import annotations

import importlib.util
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from xstream_util.config import ConnectionConfig  # noqa: E402
from xstream_util.models import ContentType  # noqa: E402
from xstream_util.provider import NotFoundError  # noqa: E402
from xstream_util.service import XstreamService  # noqa: E402
from xstream_util.web import create_app  # noqa: E402
from tests.mock_server import MockXtreamServer  # noqa: E402

HAS_FLASK = importlib.util.find_spec("flask") is not None


class _FakeProc:
    def __init__(self, payload: bytes) -> None:
        self.stdout = io.BytesIO(payload)
        self._returncode: int | None = None
        self.terminated = False

    def poll(self) -> int | None:
        return self._returncode

    def terminate(self) -> None:
        self.terminated = True
        self._returncode = 0

    def wait(self, timeout: float | None = None) -> int:
        self._returncode = 0
        return 0

    def kill(self) -> None:
        self._returncode = -9


class TestLiveStreamPreview(unittest.TestCase):
    def test_service_live_stream_details_and_resolve(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with MockXtreamServer() as server:
                cfg = ConnectionConfig(
                    provider="xtream",
                    url=server.url,
                    username="testuser",
                    password="testpass",
                    user_agent="TestAgent/1.0",
                )
                svc = XstreamService(config=cfg, cache_dir=tmp)
                details = svc.get_live_stream_details("101")

                self.assertEqual(details["id"], "101")
                self.assertEqual(details["content_type"], "live")
                self.assertEqual(len(details["streams"]), 1)
                stream_info = details["streams"][0]
                tok = stream_info["token"]
                self.assertEqual(stream_info["stream_url"], f"/api/streams/{tok}")
                self.assertEqual(stream_info["preview_url"], f"/preview?token={tok}")
                self.assertNotIn("testuser", str(details))
                self.assertNotIn("testpass", str(details))

                target = svc.resolve_stream_target(tok)
                self.assertIn("testuser/testpass/101", target["url"])
                self.assertEqual(target["user_agent"], "TestAgent/1.0")

                with self.assertRaises(ValueError):
                    svc.resolve_stream_target("")
                with self.assertRaises(NotFoundError):
                    svc.resolve_stream_target("nonexistent_token")

    @unittest.skipUnless(HAS_FLASK, "Flask is not installed")
    def test_web_and_api_live_stream_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with MockXtreamServer() as server:
                cfg = ConnectionConfig(
                    provider="xtream",
                    url=server.url,
                    username="testuser",
                    password="testpass",
                    user_agent="TestAgent/1.0",
                )
                svc = XstreamService(config=cfg, cache_dir=tmp)
                app = create_app(svc)
                client = app.test_client()

                # 1. JSON API for live categories, listing, and channel details
                cats_resp = client.get("/api/live/categories")
                self.assertEqual(cats_resp.status_code, 200)
                cats_payload = cats_resp.get_json()
                self.assertGreaterEqual(len(cats_payload["categories"]), 1)

                list_resp = client.get("/api/live")
                self.assertEqual(list_resp.status_code, 200)
                list_payload = list_resp.get_json()
                self.assertGreaterEqual(list_payload["total"], 1)
                self.assertTrue(any(it["id"] == "101" for it in list_payload["items"]))

                resp = client.get("/api/live/101")
                self.assertEqual(resp.status_code, 200)
                payload = resp.get_json()
                self.assertEqual(payload["id"], "101")
                self.assertEqual(len(payload["streams"]), 1)
                tok = payload["streams"][0]["token"]
                self.assertNotIn("testuser", resp.get_data(as_text=True))
                self.assertNotIn("testpass", resp.get_data(as_text=True))

                # 2. Item detail page for live shows Watch Live instead of Download
                item_resp = client.get("/item/live/101")
                self.assertEqual(item_resp.status_code, 200)
                item_html = item_resp.get_data(as_text=True)
                self.assertIn("Watch Live", item_html)
                self.assertIn(f"/preview?token={tok}", item_html)
                self.assertNotIn("/downloads/start", item_html)

                # 3. Preview page renders video pointing at /api/streams/<token>
                prev_resp = client.get(f"/preview?token={tok}")
                self.assertEqual(prev_resp.status_code, 200)
                prev_html = prev_resp.get_data(as_text=True)
                self.assertIn("Live Preview", prev_html)
                self.assertIn(f"/api/streams/{tok}", prev_html)
                self.assertNotIn("testuser", prev_html)
                self.assertNotIn("testpass", prev_html)

                # 4. Token-based stream endpoints invoke ffmpeg and stream video/mp4
                captured_cmds: list[list[str]] = []

                def _fake_popen(cmd: list[str], **kwargs: object) -> _FakeProc:
                    captured_cmds.append(cmd)
                    return _FakeProc(b"fmp4-bytes")

                with (
                    patch("xstream_util.web.shutil.which", return_value="/usr/bin/ffmpeg"),
                    patch("xstream_util.web.subprocess.Popen", side_effect=_fake_popen),
                ):
                    api_stream_resp = client.get(f"/api/streams/{tok}")
                    self.assertEqual(api_stream_resp.status_code, 200)
                    self.assertEqual(api_stream_resp.mimetype, "video/mp4")
                    self.assertEqual(api_stream_resp.get_data(), b"fmp4-bytes")

                    query_stream_resp = client.get(f"/live/stream?token={tok}")
                    self.assertEqual(query_stream_resp.status_code, 200)
                    self.assertEqual(query_stream_resp.mimetype, "video/mp4")
                    self.assertEqual(query_stream_resp.get_data(), b"fmp4-bytes")

                self.assertEqual(len(captured_cmds), 2)
                cmd = captured_cmds[0]
                self.assertIn("-user_agent", cmd)
                self.assertIn("TestAgent/1.0", cmd)
                self.assertTrue(any("testuser/testpass/101" in part for part in cmd))
                self.assertIn("frag_keyframe+empty_moov+default_base_moof", cmd)

                # 5. Unknown token returns 404; missing ffmpeg returns 400
                missing_resp = client.get("/api/streams/unknown_tok")
                self.assertEqual(missing_resp.status_code, 404)

                with patch("xstream_util.web.shutil.which", return_value=None):
                    no_ffmpeg_resp = client.get(f"/api/streams/{tok}")
                    self.assertEqual(no_ffmpeg_resp.status_code, 400)

    @unittest.skipUnless(HAS_FLASK, "Flask is not installed")
    def test_theater_mode_on_file_and_live_preview(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            downloads_dir = Path(tmp) / "downloads"
            downloads_dir.mkdir()
            (downloads_dir / "sample_movie.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42")
            cache_dir = Path(tmp) / "cache"
            with MockXtreamServer() as server:
                cfg = ConnectionConfig(
                    provider="xtream",
                    url=server.url,
                    username="testuser",
                    password="testpass",
                    downloads_dir=str(downloads_dir),
                )
                svc = XstreamService(config=cfg, cache_dir=cache_dir)
                app = create_app(svc)
                client = app.test_client()

                # Local file preview (default vs ?theater=1)
                file_resp = client.get("/preview?path=sample_movie.mp4")
                self.assertEqual(file_resp.status_code, 200)
                file_html = file_resp.get_data(as_text=True)
                self.assertIn('id="theater-toggle"', file_html)
                self.assertIn("xstream_theater_mode", file_html)
                self.assertNotIn('<body class="theater-mode">', file_html)

                file_theater = client.get("/preview?path=sample_movie.mp4&theater=1")
                self.assertEqual(file_theater.status_code, 200)
                file_theater_html = file_theater.get_data(as_text=True)
                self.assertIn('<body class="theater-mode">', file_theater_html)
                self.assertIn("Exit Theater Mode", file_theater_html)

                # Live preview (?theater=1)
                tok = svc.get_live_stream_details("101")["streams"][0]["token"]
                live_theater = client.get(f"/preview?token={tok}&theater=1")
                self.assertEqual(live_theater.status_code, 200)
                live_html = live_theater.get_data(as_text=True)
                self.assertIn('<body class="theater-mode">', live_html)
                self.assertIn('id="theater-toggle"', live_html)
                self.assertIn("xstream_theater_mode", live_html)

    @unittest.skipUnless(HAS_FLASK, "Flask is not installed")
    def test_transcoded_media_preview_and_seek_start(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            downloads_dir = Path(tmp) / "downloads"
            show_dir = downloads_dir / "the_expanse"
            show_dir.mkdir(parents=True)
            mkv_path = show_dir / "the_expanse_s01e01.mkv"
            mkv_path.write_bytes(b"fake-mkv-data")

            with MockXtreamServer() as server:
                cfg = ConnectionConfig(
                    provider="xtream",
                    url=server.url,
                    username="testuser",
                    password="testpass",
                    downloads_dir=str(downloads_dir),
                )
                svc = XstreamService(config=cfg, cache_dir=tmp)
                app = create_app(svc)
                client = app.test_client()

                class _FakeRunResult:
                    returncode = 0
                    stdout = "1800.5\n"

                def _fake_which(name: str) -> str | None:
                    if name == "ffmpeg":
                        return "/usr/bin/ffmpeg"
                    if name == "ffprobe":
                        return "/usr/bin/ffprobe"
                    return None

                with (
                    patch("xstream_util.web.shutil.which", side_effect=_fake_which),
                    patch("xstream_util.web.subprocess.run", return_value=_FakeRunResult()),
                ):
                    resp = client.get(
                        "/preview?path=the_expanse/the_expanse_s01e01.mkv&transcode=1&start=120"
                    )
                    self.assertEqual(resp.status_code, 200)
                    html = resp.get_data(as_text=True)
                    self.assertIn('id="seek-slider"', html)
                    self.assertIn('max="1800"', html)
                    self.assertIn("30:00", html)
                    self.assertIn('data-jump="30"', html)
                    self.assertIn('data-jump="-30"', html)
                    self.assertIn("&amp;start=120.0", html)

                    info_resp = client.get(
                        "/api/media/info?path=the_expanse/the_expanse_s01e01.mkv&transcode=1"
                    )
                    self.assertEqual(info_resp.status_code, 200)
                    info_json = info_resp.get_json()
                    self.assertTrue(info_json["will_transcode"])
                    self.assertAlmostEqual(info_json["duration_sec"], 1800.5)

                captured_cmds: list[list[str]] = []

                def _fake_popen(cmd: list[str], **kwargs: object) -> _FakeProc:
                    captured_cmds.append(cmd)
                    return _FakeProc(b"fmp4-seeked")

                with (
                    patch("xstream_util.web.shutil.which", return_value="/usr/bin/ffmpeg"),
                    patch("xstream_util.web.subprocess.Popen", side_effect=_fake_popen),
                ):
                    seek_resp = client.get(
                        "/media/stream?path=the_expanse/the_expanse_s01e01.mkv&transcode=1&start=125"
                    )
                    self.assertEqual(seek_resp.status_code, 200)
                    self.assertEqual(seek_resp.mimetype, "video/mp4")
                    self.assertEqual(seek_resp.get_data(), b"fmp4-seeked")

                    invalid_resp = client.get(
                        "/media/stream?path=the_expanse/the_expanse_s01e01.mkv&transcode=1&start=-5"
                    )
                    self.assertEqual(invalid_resp.status_code, 200)

                seek_cmd = captured_cmds[0]
                self.assertIn("-noaccurate_seek", seek_cmd)
                self.assertIn("-ss", seek_cmd)
                ss_idx = seek_cmd.index("-ss")
                i_idx = seek_cmd.index("-i")
                self.assertEqual(seek_cmd[ss_idx + 1], "125.000")
                self.assertLess(seek_cmd.index("-noaccurate_seek"), ss_idx)
                self.assertLess(ss_idx, i_idx)
                self.assertIn("-avoid_negative_ts", seek_cmd)
                self.assertIn("make_zero", seek_cmd)

                no_seek_cmd = captured_cmds[1]
                self.assertNotIn("-ss", no_seek_cmd)


if __name__ == "__main__":
    unittest.main()
