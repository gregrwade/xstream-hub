"""Tests for live stream preview and token-based streaming endpoints."""

from __future__ import annotations

import importlib.util
import io
import json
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

                # 2. Legacy HTML routes removed
                self.assertEqual(client.get("/item/live/101").status_code, 404)
                self.assertEqual(client.get(f"/preview?token={tok}").status_code, 404)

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
                self.assertIn("-probesize", cmd)
                self.assertIn("-analyzeduration", cmd)
                self.assertLess(cmd.index("-probesize"), cmd.index("-i"))
                self.assertLess(cmd.index("-analyzeduration"), cmd.index("-i"))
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

                # Root SPA serves index.html; legacy /preview HTML route removed
                root_resp = client.get("/")
                self.assertEqual(root_resp.status_code, 200)
                self.assertIn('<div id="root"></div>', root_resp.get_data(as_text=True))
                self.assertEqual(client.get("/preview?path=sample_movie.mp4").status_code, 404)
                tok = svc.get_live_stream_details("101")["streams"][0]["token"]
                self.assertEqual(client.get(f"/preview?token={tok}&theater=1").status_code, 404)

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

    @unittest.skipUnless(HAS_FLASK, "Flask is not installed")
    def test_remote_stream_pauses_downloads_and_local_stream_does_not(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            downloads_dir = Path(tmp) / "downloads"
            downloads_dir.mkdir()
            local_mp4 = downloads_dir / "local_movie.mp4"
            local_mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42")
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
                tok = svc.get_live_stream_details("101")["streams"][0]["token"]

                # 1. Local file stream does NOT touch stream leases or pause downloads.
                with (
                    patch("xstream_util.web.acquire_stream_lease") as m_acq,
                    patch("xstream_util.web.pause_active_downloads_for_stream") as m_pause,
                ):
                    local_resp = client.get("/media/stream?path=local_movie.mp4")
                    self.assertEqual(local_resp.status_code, 200)
                    local_resp.close()
                    m_acq.assert_not_called()
                    m_pause.assert_not_called()

                # 2. Invalid token or missing ffmpeg does NOT pause downloads.
                with patch("xstream_util.web.pause_active_downloads_for_stream") as m_pause:
                    self.assertEqual(client.get("/live/stream?token=bad_token").status_code, 404)
                    with patch("xstream_util.web.shutil.which", return_value=None):
                        self.assertEqual(client.get(f"/api/streams/{tok}").status_code, 400)
                    m_pause.assert_not_called()

                # 3. Valid remote stream acquires lease, pauses before Popen, releases after close.
                events: list[str] = []

                def _fake_acq(state_dir: Path, token: str = "") -> str:
                    events.append("acquire")
                    return "lease123"

                def _fake_pause(state_dir: Path) -> list[str]:
                    events.append("pause")
                    return ["job1"]

                def _fake_popen(cmd: list[str], **kwargs: object) -> _FakeProc:
                    events.append("popen")
                    return _FakeProc(b"stream-data")

                def _fake_release(state_dir: Path, stream_id: str, cooldown_seconds: float | None = None) -> None:
                    events.append(f"release:{stream_id}")

                with (
                    patch("xstream_util.web.shutil.which", return_value="/usr/bin/ffmpeg"),
                    patch("xstream_util.web.acquire_stream_lease", side_effect=_fake_acq),
                    patch("xstream_util.web.pause_active_downloads_for_stream", side_effect=_fake_pause),
                    patch("xstream_util.web.release_stream_lease", side_effect=_fake_release),
                    patch("xstream_util.web.subprocess.Popen", side_effect=_fake_popen),
                ):
                    resp = client.get(f"/live/stream?token={tok}")
                    self.assertEqual(resp.status_code, 200)
                    self.assertEqual(resp.get_data(), b"stream-data")

                self.assertEqual(events, ["acquire", "pause", "popen", "release:lease123"])

                # 4. Popen failure immediately releases the lease with zero cooldown.
                with (
                    patch("xstream_util.web.shutil.which", return_value="/usr/bin/ffmpeg"),
                    patch("xstream_util.web.acquire_stream_lease", return_value="lease_err"),
                    patch("xstream_util.web.pause_active_downloads_for_stream", return_value=[]),
                    patch("xstream_util.web.release_stream_lease") as m_rel,
                    patch("xstream_util.web.subprocess.Popen", side_effect=OSError("boom")),
                ):
                    err_resp = client.get(f"/live/stream?token={tok}")
                    self.assertEqual(err_resp.status_code, 500)
                    m_rel.assert_called_once_with(
                        svc.downloads_state_dir, "lease_err", cooldown_seconds=0.0
                    )

    @unittest.skipUnless(HAS_FLASK, "Flask is not installed")
    def test_remote_stream_info_returns_cached_duration(self) -> None:
        from xstream_util.models import Episode, ShowItem, ShowMetadata, StreamLink
        from xstream_util.service import _parse_duration_seconds

        self.assertEqual(_parse_duration_seconds("01:02:03"), 3723.0)
        self.assertEqual(_parse_duration_seconds("45:30"), 2730.0)
        self.assertEqual(_parse_duration_seconds("42 min"), 2520.0)
        self.assertEqual(_parse_duration_seconds("2700"), 2700.0)
        self.assertIsNone(_parse_duration_seconds("0"))
        self.assertIsNone(_parse_duration_seconds("not-a-duration"))

        with tempfile.TemporaryDirectory() as tmp:
            with MockXtreamServer() as server:
                cfg = ConnectionConfig(
                    provider="auto",
                    url=server.url,
                    username="testuser",
                    password="testpass",
                )
                svc = XstreamService(config=cfg, cache_dir=tmp)
                app = create_app(svc)
                client = app.test_client()

                # 1. VOD duration from cached metadata
                svc.catalog_db.replace_catalog(
                    "auto",
                    ContentType.VOD,
                    [ShowItem(id="201", name="The Matrix", content_type=ContentType.VOD)],
                )
                svc.catalog_db.enrich_catalog_item(
                    "auto",
                    ContentType.VOD,
                    "201",
                    ShowMetadata(
                        id="201",
                        name="The Matrix",
                        content_type=ContentType.VOD,
                        duration="02:16:00",
                    ),
                )
                (vod_tok,) = svc.authorize_links(
                    [
                        StreamLink(
                            id="201",
                            title="The Matrix",
                            url=f"{server.url}/movie/u/p/201.mkv",
                            content_type=ContentType.VOD,
                            show_name="The Matrix",
                        )
                    ],
                    item_id="201",
                )
                vod_info = client.get(f"/api/streams/info?token={vod_tok}").get_json()
                self.assertEqual(vod_info["duration_sec"], 8160.0)

                # 1b. Pre-existing VOD row with plot but duration=None fetches & stores duration once
                svc.catalog_db.replace_catalog(
                    "auto",
                    ContentType.VOD,
                    [ShowItem(id="202", name="Cached Movie", content_type=ContentType.VOD, plot="Has plot")],
                )
                (vod2_tok,) = svc.authorize_links(
                    [
                        StreamLink(
                            id="202",
                            title="Cached Movie",
                            url=f"{server.url}/movie/u/p/202.mkv",
                            content_type=ContentType.VOD,
                            show_name="Cached Movie",
                        )
                    ],
                    item_id="202",
                )
                with patch.object(
                    svc.provider,
                    "get_metadata",
                    return_value=ShowMetadata(
                        id="202",
                        name="Cached Movie",
                        content_type=ContentType.VOD,
                        plot="Has plot",
                        duration="01:30:00",
                    ),
                ) as m_meta:
                    vod2_info = client.get(f"/api/streams/info?token={vod2_tok}").get_json()
                    self.assertEqual(vod2_info["duration_sec"], 5400.0)
                    m_meta.assert_called_once_with(ContentType.VOD, "202")
                # Second call serves from DB with zero provider calls
                with patch.object(svc.provider, "get_metadata") as m_meta2:
                    vod2_info_cached = client.get(f"/api/streams/info?token={vod2_tok}").get_json()
                    self.assertEqual(vod2_info_cached["duration_sec"], 5400.0)
                    m_meta2.assert_not_called()

                # 2. Series duration from cached provider_episodes
                svc.catalog_db.replace_provider_episodes(
                    "auto",
                    "301",
                    [Episode(id="30101", episode_num=1, season_num=1, title="Ep 1", duration="00:46:15")],
                )
                (ep_tok,) = svc.authorize_links(
                    [
                        StreamLink(
                            id="30101",
                            title="Ep 1",
                            url=f"{server.url}/series/u/p/30101.mkv",
                            content_type=ContentType.SERIES,
                            show_name="The Expanse",
                            season_num=1,
                            episode_num=1,
                        )
                    ],
                    item_id="301",
                )
                ep_info = client.get(f"/api/streams/info?token={ep_tok}").get_json()
                self.assertEqual(ep_info["duration_sec"], 2775.0)

                # 3. Series fallback to TVMaze library_episodes.runtime (minutes -> seconds)
                svc.catalog_db.replace_library_episodes(
                    "the_expanse",
                    [{"season_num": 1, "episode_num": 2, "title": "Ep 2", "runtime": 44}],
                )
                (ep2_tok,) = svc.authorize_links(
                    [
                        StreamLink(
                            id="30102",
                            title="Ep 2",
                            url=f"{server.url}/series/u/p/30102.mkv",
                            content_type=ContentType.SERIES,
                            show_name="The Expanse",
                            season_num=1,
                            episode_num=2,
                        )
                    ],
                    item_id="301",
                )
                ep2_info = client.get(f"/api/streams/info?token={ep2_tok}").get_json()
                self.assertEqual(ep2_info["duration_sec"], 2640.0)

                # 4. Live stream stays None
                (live_tok,) = svc.authorize_links(
                    [
                        StreamLink(
                            id="101",
                            title="Live News",
                            url=f"{server.url}/live/u/p/101.ts",
                            content_type=ContentType.LIVE,
                        )
                    ],
                    item_id="101",
                )
                live_info = client.get(f"/api/streams/info?token={live_tok}").get_json()
                self.assertIsNone(live_info["duration_sec"])

    def test_get_stream_links_uses_cached_catalog_metadata(self) -> None:
        from xstream_util.models import Episode, ShowItem

        with tempfile.TemporaryDirectory() as tmp:
            with MockXtreamServer() as server:
                cfg = ConnectionConfig(
                    provider="auto",
                    url=server.url,
                    username="testuser",
                    password="testpass",
                )
                svc = XstreamService(config=cfg, cache_dir=tmp)

                # Seed cached VOD item with container_extension and series episode list.
                svc.catalog_db.replace_catalog(
                    "auto",
                    ContentType.VOD,
                    [ShowItem(id="201", name="The Matrix", content_type=ContentType.VOD, container_extension="mkv")],
                )
                svc.catalog_db.replace_catalog(
                    "auto",
                    ContentType.SERIES,
                    [ShowItem(id="301", name="The Expanse", content_type=ContentType.SERIES)],
                )
                svc.catalog_db.replace_provider_episodes(
                    "auto",
                    "301",
                    [Episode(id="30101", episode_num=1, season_num=1, title="Dulcinea", container_extension="mp4")],
                )

                with patch.object(svc.provider, "get_stream_links") as m_remote:
                    vod_links = svc.get_stream_links(ContentType.VOD, "201")
                    ep_links = svc.get_stream_links(ContentType.SERIES, "301", season=1, episode=1)
                    m_remote.assert_not_called()

                self.assertEqual(len(vod_links), 1)
                self.assertIn("/movie/testuser/testpass/201.mkv", vod_links[0].url)
                self.assertEqual(vod_links[0].show_name, "The Matrix")

                self.assertEqual(len(ep_links), 1)
                self.assertIn("/series/testuser/testpass/30101.mp4", ep_links[0].url)
                self.assertEqual(ep_links[0].show_name, "The Expanse")

    @unittest.skipUnless(HAS_FLASK, "Flask is not installed")
    def test_hevc_hev1_mp4_auto_probes_and_remuxes_with_hvc1_tag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            downloads_dir = Path(tmp) / "downloads"
            show_dir = downloads_dir / "knight"
            show_dir.mkdir(parents=True)
            hev1_mp4 = show_dir / "knight_s01e01.mp4"
            hev1_mp4.write_bytes(b"raw-hev1")
            hvc1_mp4 = show_dir / "knight_s01e02.mp4"
            hvc1_mp4.write_bytes(b"raw-hvc1")
            h264_mp4 = show_dir / "knight_s01e03.mp4"
            h264_mp4.write_bytes(b"raw-h264")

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

                # Pre-cache hvc1 and h264 files; leave knight_s01e01 uncached (legacy download).
                svc.media_dir.mkdir(parents=True, exist_ok=True)
                (svc.media_dir / "knight_s01e02.json").write_text(
                    json.dumps(
                        {
                            "video_codec": "hevc",
                            "video_tag": "hvc1",
                            "audio_codec": "aac",
                            "audio_channels": 2,
                        }
                    ),
                    encoding="utf-8",
                )
                (svc.media_dir / "knight_s01e03.json").write_text(
                    json.dumps(
                        {
                            "video_codec": "h264",
                            "video_tag": "avc1",
                            "audio_codec": "ac3",
                            "audio_channels": 6,
                        }
                    ),
                    encoding="utf-8",
                )

                def _fake_probe(_target: Path) -> dict[str, object]:
                    return {
                        "video_codec": "hevc",
                        "video_tag": "hev1",
                        "audio_codec": "aac",
                        "audio_channels": 2,
                        "duration_sec": 2491.0,
                    }

                with (
                    patch("xstream_util.web.shutil.which", return_value="/usr/bin/ffmpeg"),
                    patch("xstream_util.web.probe_media_codecs", side_effect=_fake_probe) as m_probe,
                ):
                    info1 = client.get("/api/media/info?path=knight/knight_s01e01.mp4").get_json()
                    info1_cached = client.get("/api/media/info?path=knight/knight_s01e01.mp4").get_json()
                    info2 = client.get("/api/media/info?path=knight/knight_s01e02.mp4").get_json()

                # Uncached hev1 file is probed once, persisted, and switched to remux mode.
                self.assertEqual(m_probe.call_count, 1)
                self.assertEqual(info1["mode"], "remux")
                self.assertTrue(info1["will_transcode"])
                self.assertEqual(info1_cached["mode"], "remux")
                # Already-tagged hvc1 MP4 with AAC stays direct stream.
                self.assertEqual(info2["mode"], "direct")
                self.assertFalse(info2["will_transcode"])

                captured_cmds: list[list[str]] = []

                def _fake_popen(cmd: list[str], **kwargs: object) -> _FakeProc:
                    captured_cmds.append(cmd)
                    return _FakeProc(b"fmp4")

                with (
                    patch("xstream_util.web.shutil.which", return_value="/usr/bin/ffmpeg"),
                    patch("xstream_util.web.subprocess.Popen", side_effect=_fake_popen),
                ):
                    r_hev1 = client.get("/media/stream?path=knight/knight_s01e01.mp4")
                    r_h264 = client.get("/media/stream?path=knight/knight_s01e03.mp4")

                self.assertEqual(r_hev1.status_code, 200)
                self.assertEqual(r_h264.status_code, 200)
                self.assertIn("-tag:v", captured_cmds[0])
                self.assertEqual(captured_cmds[0][captured_cmds[0].index("-tag:v") + 1], "hvc1")
                self.assertIn("copy", captured_cmds[0][captured_cmds[0].index("-c:a") + 1])
                self.assertNotIn("-tag:v", captured_cmds[1])


if __name__ == "__main__":
    unittest.main()
