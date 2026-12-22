"""Tests for HTTP Range-resumable downloader and relative downloads_dir enforcement."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from xstream_util.cli import main  # noqa: E402
from xstream_util.downloader import (  # noqa: E402
    download_file,
    format_bytes,
    format_speed,
    resolve_download_path,
)
from xstream_util.link_registry import (  # noqa: E402
    DEFAULT_LINK_TTL_SECONDS,
    register_authorized_links,
    resolve_authorized_link,
)
from xstream_util.models import ContentType, StreamLink  # noqa: E402
from xstream_util.provider import NotFoundError  # noqa: E402


class RangeMockHandler(BaseHTTPRequestHandler):
    """Local HTTP server supporting Range requests for resume testing."""

    payload = b"0123456789abcdefghijklmnopqrstuvwxyz"
    support_range = True

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def do_GET(self) -> None:
        if self.path.startswith("/slow"):
            self.send_response(200)
            self.send_header("Content-Length", str(len(self.payload)))
            self.end_headers()
            for byte_idx in range(len(self.payload)):
                try:
                    self.wfile.write(self.payload[byte_idx : byte_idx + 1])
                    self.wfile.flush()
                    time.sleep(0.05)
                except OSError:
                    return
            return

        range_hdr = self.headers.get("Range")
        if self.support_range and range_hdr and range_hdr.startswith("bytes="):
            start_str = range_hdr[len("bytes=") :].split("-", 1)[0]
            start = int(start_str)
            if start >= len(self.payload):
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{len(self.payload)}")
                self.end_headers()
                return
            chunk = self.payload[start:]
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{len(self.payload) - 1}/{len(self.payload)}")
            self.send_header("Content-Length", str(len(chunk)))
            self.end_headers()
            self.wfile.write(chunk)
            return

        self.send_response(200)
        self.send_header("Content-Length", str(len(self.payload)))
        self.end_headers()
        self.wfile.write(self.payload)


class RangeMockServer:
    def __init__(self) -> None:
        self._server = HTTPServer(("127.0.0.1", 0), RangeMockHandler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        host, port = self._server.server_address
        return f"http://{host}:{port}"

    def __enter__(self) -> RangeMockServer:
        self._thread.start()
        return self

    def __exit__(self, *_: Any) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2)


class TestDownloader(unittest.TestCase):
    def test_resolve_download_path_rejects_subpaths_and_non_slugs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            valid = resolve_download_path(root, "the_expanse_s01e01.mkv")
            self.assertEqual(valid, root.resolve() / "the_expanse" / "the_expanse_s01e01.mkv")

            valid_movie = resolve_download_path(root, "thunderbolts.mkv")
            self.assertEqual(valid_movie, root.resolve() / "thunderbolts" / "thunderbolts.mkv")

            valid_no_ext = resolve_download_path(
                root,
                "the_expanse_s01e01",
                fallback_url="http://example.com/series/u/p/30101.mp4",
            )
            self.assertEqual(valid_no_ext, root.resolve() / "the_expanse" / "the_expanse_s01e01.mp4")

            for invalid in (
                "shows/expanse_s01e01.mkv",
                "/tmp/outside.mkv",
                "../outside.mkv",
                "Bad Name.mkv",
            ):
                with self.assertRaises(ValueError):
                    resolve_download_path(root, invalid)

    def test_download_fresh_resume_and_416_complete(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with RangeMockServer() as server:
                RangeMockHandler.support_range = True
                url = f"{server.url}/series/u/p/30101.mp4"

                # 1. Pre-seed partial file (first 10 bytes)
                target = Path(tmp) / "the_expanse_s01e01.mp4"
                target.write_bytes(RangeMockHandler.payload[:10])

                # 2. Resume download directly
                res = download_file(url, target)
                self.assertTrue(res.resumed)
                self.assertEqual(res.resumed_from, 10)
                self.assertEqual(res.bytes_written, len(RangeMockHandler.payload) - 10)
                self.assertEqual(target.read_bytes(), RangeMockHandler.payload)

                # 3. Re-running on complete file gets 416 -> 0 bytes written
                res2 = download_file(url, target)
                self.assertEqual(res2.bytes_written, 0)
                self.assertEqual(res2.total_size, len(RangeMockHandler.payload))

    def test_async_download_poll_list_and_cancel(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp) / "cache"
            dl_dir = Path(tmp) / "downloads"
            dl_dir.mkdir(parents=True, exist_ok=True)
            base_args = ["--cache-dir", str(cache_dir), "--downloads-dir", str(dl_dir)]

            with RangeMockServer() as server:
                reg_path = cache_dir / "authorized_links.json"
                fast_url = f"{server.url}/series/u/p/30101.mp4"
                slow_url = f"{server.url}/slow/30102.mp4"
                fast_tok, slow_tok = register_authorized_links(
                    reg_path,
                    [
                        StreamLink(id="30101", title="Ep 1", url=fast_url, content_type=ContentType.SERIES, container_extension="mp4", show_name="The Expanse", season_num=1, episode_num=1),
                        StreamLink(id="30102", title="Ep 2", url=slow_url, content_type=ContentType.SERIES, container_extension="mp4", show_name="The Expanse", season_num=1, episode_num=2),
                    ],
                    filename_fn=lambda lnk: f"the_expanse_s01e0{lnk.episode_num}.mp4",
                )

                # 1. Start async download by token (returns immediately with job token)
                stdout = io.StringIO()
                stderr = io.StringIO()
                code = main(
                    [*base_args, "--json", "download", fast_tok],
                    stdout=stdout,
                    stderr=stderr,
                )
                self.assertEqual(code, 0)
                job = json.loads(stdout.getvalue())
                token = job["token"]
                self.assertEqual(job["slug_filename"], "the_expanse_s01e01.mp4")

                # 2. Poll until completed
                final_job = job
                for _ in range(40):
                    poll_out = io.StringIO()
                    self.assertEqual(
                        main([*base_args, "--json", "downloads", "--token", token], stdout=poll_out, stderr=stderr),
                        0,
                    )
                    final_job = json.loads(poll_out.getvalue())
                    if final_job["status"] == "completed":
                        break
                    time.sleep(0.05)

                self.assertEqual(final_job["status"], "completed")
                self.assertGreater(final_job["speed_bps"], 0)
                self.assertEqual(
                    (dl_dir / "the_expanse" / "the_expanse_s01e01.mp4").read_bytes(),
                    RangeMockHandler.payload,
                )
                # Job JSON moved from downloads/<token>.json to media/the_expanse_s01e01.json
                self.assertFalse((cache_dir / "downloads" / f"{token}.json").exists())
                media_json = cache_dir / "media" / "the_expanse_s01e01.json"
                self.assertTrue(media_json.is_file())
                log_text = (cache_dir / "downloads" / "downloads.log").read_text(encoding="utf-8")
                self.assertIn("Download started:", log_text)
                self.assertIn("Download finished:", log_text)

                # 3. Start slow download by token and cancel by job token
                slow_out = io.StringIO()
                code = main(
                    [*base_args, "--json", "download", slow_tok],
                    stdout=slow_out,
                    stderr=stderr,
                )
                self.assertEqual(code, 0)
                slow_token = json.loads(slow_out.getvalue())["token"]

                # Wait briefly until the worker transitions from queued -> downloading
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline:
                    poll_out = io.StringIO()
                    main([*base_args, "--json", "downloads", "--token", slow_token], stdout=poll_out, stderr=stderr)
                    if json.loads(poll_out.getvalue()).get("status") == "downloading":
                        break
                    time.sleep(0.05)

                cancel_out = io.StringIO()
                self.assertEqual(
                    main([*base_args, "--json", "download-cancel", slow_token], stdout=cancel_out, stderr=stderr),
                    0,
                )
                self.assertEqual(json.loads(cancel_out.getvalue())["status"], "cancelled")

                # 4. List all downloads returns both jobs
                list_out = io.StringIO()
                self.assertEqual(main([*base_args, "--json", "downloads"], stdout=list_out, stderr=stderr), 0)
                all_jobs = json.loads(list_out.getvalue())
                self.assertEqual({j["token"] for j in all_jobs}, {token, slow_token})

    def test_only_one_download_active_at_a_time(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp) / "cache"
            dl_dir = Path(tmp) / "downloads"
            dl_dir.mkdir(parents=True, exist_ok=True)
            base_args = ["--cache-dir", str(cache_dir), "--downloads-dir", str(dl_dir)]

            with RangeMockServer() as server:
                reg_path = cache_dir / "authorized_links.json"
                tok_a, tok_b = register_authorized_links(
                    reg_path,
                    [
                        StreamLink(id="a", title="A", url=f"{server.url}/slow/a.mp4", content_type=ContentType.VOD),
                        StreamLink(id="b", title="B", url=f"{server.url}/slow/b.mp4", content_type=ContentType.VOD),
                    ],
                    filename_fn=lambda lnk: f"show_{lnk.id}.mp4",
                )
                out1 = io.StringIO()
                out2 = io.StringIO()
                err = io.StringIO()
                self.assertEqual(
                    main([*base_args, "--json", "download", tok_a], stdout=out1, stderr=err),
                    0,
                )
                self.assertEqual(
                    main([*base_args, "--json", "download", tok_b], stdout=out2, stderr=err),
                    0,
                )
                t1 = json.loads(out1.getvalue())["token"]
                t2 = json.loads(out2.getvalue())["token"]

                # Give first worker a moment to acquire the lock
                time.sleep(0.15)
                list_out = io.StringIO()
                self.assertEqual(main([*base_args, "--json", "downloads"], stdout=list_out, stderr=err), 0)
                jobs = json.loads(list_out.getvalue())
                downloading = [j for j in jobs if j["status"] == "downloading"]
                self.assertLessEqual(len(downloading), 1)

                # Clean up both slow jobs
                main([*base_args, "download-cancel", t1], stdout=io.StringIO(), stderr=err)
                main([*base_args, "download-cancel", t2], stdout=io.StringIO(), stderr=err)

    def test_authorized_link_registry_rejects_unknown_and_expired(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            reg_path = Path(tmp) / "authorized_links.json"
            with self.assertRaises(NotFoundError):
                resolve_authorized_link(reg_path, "deadbeef")

            (tok,) = register_authorized_links(
                reg_path,
                [StreamLink(id="1", title="T", url="http://example.com/1.mp4", content_type=ContentType.VOD)],
                filename_fn=lambda _: "t.mp4",
            )
            entry = resolve_authorized_link(reg_path, tok, ttl_seconds=DEFAULT_LINK_TTL_SECONDS)
            self.assertEqual(entry["url"], "http://example.com/1.mp4")

            # Backdate created_ts beyond 24h TTL
            data = json.loads(reg_path.read_text(encoding="utf-8"))
            data[tok]["created_ts"] = time.time() - (DEFAULT_LINK_TTL_SECONDS + 10)
            reg_path.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaises(ValueError):
                resolve_authorized_link(reg_path, tok, ttl_seconds=DEFAULT_LINK_TTL_SECONDS)

    def test_format_bytes_and_speed(self) -> None:
        self.assertEqual(format_bytes(512), "512 B")
        self.assertEqual(format_bytes(1536), "1.5 KB")
        self.assertEqual(format_bytes(2 * 1024 * 1024), "2.0 MB")
        self.assertEqual(format_speed(0), "0 B/s")
        self.assertEqual(format_speed(1536), "1.5 KB/s")

    def test_start_download_fetches_and_embeds_metadata(self) -> None:
        from xstream_util.config import ConnectionConfig
        from xstream_util.models import ShowMetadata
        from xstream_util.provider import StreamProvider
        from xstream_util.service import XstreamService

        class MetaProvider(StreamProvider):
            def authenticate(self) -> dict:
                return {}

            def get_categories(self, content_type):
                return []

            def list_shows(self, content_type, category_id=None, search=None):
                return []

            def get_metadata(self, content_type, item_id):
                return ShowMetadata(
                    id=item_id,
                    name="The Matrix",
                    content_type=content_type,
                    plot="Welcome to the real world.",
                    genre="Sci-Fi",
                    rating="8.7",
                    container_extension="mkv",
                )

            def get_stream_links(self, content_type, item_id, season=None, episode=None, ext=None):
                return []

        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp) / "cache"
            dl_dir = Path(tmp) / "downloads"
            dl_dir.mkdir(parents=True, exist_ok=True)
            with RangeMockServer() as server:
                svc = XstreamService(
                    config=ConnectionConfig(provider="xtream", downloads_dir=str(dl_dir)),
                    cache_dir=cache_dir,
                    provider=MetaProvider(),
                )
                (tok,) = svc.authorize_links(
                    [
                        StreamLink(
                            id="201",
                            title="The Matrix",
                            url=f"{server.url}/movie/u/p/201.mkv",
                            content_type=ContentType.VOD,
                            container_extension="mkv",
                            show_name="The Matrix",
                        )
                    ],
                    item_id="201",
                )
                job = svc.start_download(tok)
                self.assertIsNotNone(job["metadata"])
                self.assertEqual(job["metadata"]["name"], "The Matrix")
                self.assertEqual(job["metadata"]["plot"], "Welcome to the real world.")

                for _ in range(40):
                    polled = svc.get_download(job["token"])
                    if polled["status"] == "completed":
                        break
                    time.sleep(0.05)

                media_file = cache_dir / "media" / "the_matrix.json"
                self.assertTrue(media_file.is_file())
                saved = json.loads(media_file.read_text(encoding="utf-8"))
                self.assertEqual(saved["metadata"]["genre"], "Sci-Fi")

    def test_resume_and_delete_cancelled_download(self) -> None:
        from xstream_util.config import ConnectionConfig
        from xstream_util.service import XstreamService

        class DummyProvider:
            def get_metadata(self, content_type, item_id):
                raise NotFoundError("not found")

            def get_stream_links(self, content_type, item_id, season=None, episode=None, ext=None):
                return []

        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp) / "cache"
            dl_dir = Path(tmp) / "downloads"
            dl_dir.mkdir(parents=True, exist_ok=True)
            with RangeMockServer() as server:
                svc = XstreamService(
                    config=ConnectionConfig(provider="xtream", downloads_dir=str(dl_dir)),
                    cache_dir=cache_dir,
                    provider=DummyProvider(),
                )
                (tok1, tok2) = svc.authorize_links(
                    [
                        StreamLink(
                            id="301",
                            title="Resume Show",
                            url=f"{server.url}/slow/resume_show.mkv",
                            content_type=ContentType.VOD,
                            container_extension="mkv",
                            show_name="Resume Show",
                        ),
                        StreamLink(
                            id="302",
                            title="Delete Show",
                            url=f"{server.url}/slow/delete_show.mkv",
                            content_type=ContentType.VOD,
                            container_extension="mkv",
                            show_name="Delete Show",
                        ),
                    ],
                    item_id="301",
                )

                # 1. Start, cancel, and resume first download.
                job1 = svc.start_download(tok1)
                time.sleep(0.2)
                svc.cancel_download(job1["token"])
                for _ in range(40):
                    polled = svc.get_download(job1["token"])
                    if polled["status"] == "cancelled":
                        break
                    time.sleep(0.05)
                self.assertEqual(svc.get_download(job1["token"])["status"], "cancelled")

                resumed = svc.resume_download(job1["token"])
                self.assertNotEqual(resumed["token"], job1["token"])
                self.assertFalse((cache_dir / "downloads" / f"{job1['token']}.json").exists())

                for _ in range(80):
                    polled = svc.get_download(resumed["token"])
                    if polled["status"] == "completed":
                        break
                    time.sleep(0.05)
                self.assertEqual(svc.get_download(resumed["token"])["status"], "completed")
                self.assertEqual(Path(resumed["path"]).read_bytes(), RangeMockHandler.payload)

                # 2. Start, cancel, and delete second download + partial file.
                job2 = svc.start_download(tok2)
                time.sleep(0.2)
                svc.cancel_download(job2["token"])
                for _ in range(40):
                    polled = svc.get_download(job2["token"])
                    if polled["status"] == "cancelled":
                        break
                    time.sleep(0.05)
                self.assertEqual(svc.get_download(job2["token"])["status"], "cancelled")
                self.assertTrue((cache_dir / "downloads" / f"{job2['token']}.json").exists())

                deleted = svc.delete_download_and_file(job2["token"])
                self.assertTrue(deleted)
                self.assertFalse((cache_dir / "downloads" / f"{job2['token']}.json").exists())
                self.assertFalse(Path(job2["path"]).exists())

    def test_dismiss_and_delete_completed_download(self) -> None:
        from xstream_util.config import ConnectionConfig
        from xstream_util.service import XstreamService

        class DummyProvider:
            def get_metadata(self, content_type, item_id):
                raise NotFoundError("not found")

            def get_stream_links(self, content_type, item_id, season=None, episode=None, ext=None):
                return []

        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp) / "cache"
            dl_dir = Path(tmp) / "downloads"
            dl_dir.mkdir(parents=True, exist_ok=True)
            with RangeMockServer() as server:
                svc = XstreamService(
                    config=ConnectionConfig(provider="xtream", downloads_dir=str(dl_dir)),
                    cache_dir=cache_dir,
                    provider=DummyProvider(),
                )
                (tok1, tok2) = svc.authorize_links(
                    [
                        StreamLink(
                            id="401",
                            title="Dismiss Movie",
                            url=f"{server.url}/movie/401.mkv",
                            content_type=ContentType.VOD,
                            container_extension="mkv",
                            show_name="Dismiss Movie",
                        ),
                        StreamLink(
                            id="402",
                            title="Delete Movie",
                            url=f"{server.url}/movie/402.mkv",
                            content_type=ContentType.VOD,
                            container_extension="mkv",
                            show_name="Delete Movie",
                        ),
                    ],
                    item_id="401",
                )

                job1 = svc.start_download(tok1)
                for _ in range(40):
                    if svc.get_download(job1["token"])["status"] == "completed":
                        break
                    time.sleep(0.05)
                self.assertEqual(svc.get_download(job1["token"])["status"], "completed")

                # Dismiss removes from list_downloads() but keeps video file & media metadata.
                self.assertTrue(svc.dismiss_download(job1["token"]))
                self.assertEqual([j["token"] for j in svc.list_downloads()], [])
                self.assertTrue(Path(job1["path"]).is_file())
                self.assertTrue((cache_dir / "media" / "dismiss_movie.json").is_file())

                # delete_download_and_file removes from list_downloads() AND deletes video & media metadata.
                job2 = svc.start_download(tok2)
                for _ in range(40):
                    if svc.get_download(job2["token"])["status"] == "completed":
                        break
                    time.sleep(0.05)
                self.assertEqual(svc.get_download(job2["token"])["status"], "completed")

                self.assertTrue(svc.delete_download_and_file(job2["token"]))
                self.assertEqual([j["token"] for j in svc.list_downloads()], [])
                self.assertFalse(Path(job2["path"]).exists())
                self.assertFalse((cache_dir / "media" / "delete_movie.json").exists())



if __name__ == "__main__":
    unittest.main()
