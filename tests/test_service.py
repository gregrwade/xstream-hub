"""Tests for shared XstreamService, common logging, and Flask web UI."""

from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from xstream_util.config import ConnectionConfig  # noqa: E402
from xstream_util.models import Category, ContentType, ShowItem, ShowMetadata, StreamLink  # noqa: E402
from xstream_util.provider import StreamProvider  # noqa: E402
from xstream_util.service import XstreamService, configure_logging  # noqa: E402
from xstream_util.web import create_app  # noqa: E402
from tests.mock_server import MockXtreamServer  # noqa: E402

HAS_FLASK = importlib.util.find_spec("flask") is not None


class TestXstreamServiceAndWeb(unittest.TestCase):
    def test_service_common_logging_and_execution(self) -> None:
        configure_logging()
        with tempfile.TemporaryDirectory() as tmp:
            with MockXtreamServer() as server:
                cfg = ConnectionConfig(
                    provider="auto",
                    url=server.url,
                    username="testuser",
                    password="testpass",
                )
                service = XstreamService(config=cfg, cache_dir=tmp)

                with self.assertLogs("xstream_util", level="INFO") as cm:
                    cats = service.get_categories(ContentType.SERIES)
                    self.assertEqual(cats[0].id, "all")
                    self.assertEqual(cats[0].name, "ALL")
                    shows = service.list_shows(ContentType.SERIES, category=cats[1].name)
                    meta = service.get_metadata(ContentType.SERIES, shows[0].id)
                    links = service.get_stream_links(ContentType.SERIES, meta.id, season=1, episode=1)

                self.assertEqual(len(links), 1)
                joined = "\n".join(cm.output)
                self.assertIn("[auto] get_categories type=series", joined)
                self.assertIn(f"[auto] list_shows type=series category={cats[1].name!r}", joined)
                self.assertIn("[auto] get_metadata type=series id=301", joined)
                self.assertIn("[auto] get_stream_links type=series id=301", joined)

    def test_skip_languages_filters_categories_and_shows(self) -> None:
        class MultiLangProvider(StreamProvider):
            def authenticate(self) -> dict:
                return {}

            def get_categories(self, content_type: ContentType) -> list[Category]:
                return [
                    Category(id="1714", name="|EN| 4K SERIES", content_type=content_type),
                    Category(id="1800", name="D+ - Originals", content_type=content_type),
                    Category(id="2136", name="|FR| 4K/UHD SERIES", content_type=content_type),
                    Category(id="1674", name="|ES| PRIME+", content_type=content_type),
                    Category(id="836", name="|LA| LATINO SERIES", content_type=content_type),
                    Category(id="563", name="|AR| Foreign", content_type=content_type),
                ]

            def list_shows(self, content_type: ContentType, category=None, search=None) -> list[ShowItem]:
                return [
                    ShowItem(id="44545", name="EN - The Expanse 4K (2015)", content_type=content_type, category="|EN| 4K SERIES"),
                    ShowItem(id="50001", name="D+ - Andor", content_type=content_type, category="D+ - Originals"),
                    ShowItem(id="50002", name="Star Trek: Strange New Worlds", content_type=content_type, category="|EN| 4K SERIES"),
                    ShowItem(id="43276", name="4K - The Expanse (2015)", content_type=content_type, category="|FR| Series"),
                    ShowItem(id="2921", name="FR - The Expanse", content_type=content_type, category="|FR| Series"),
                    ShowItem(id="30393", name="ES - The Expanse", content_type=content_type, category="|ES| Series"),
                    ShowItem(id="33921", name="LAT - The Expanse", content_type=content_type, category="|LA| Series"),
                    ShowItem(id="14653", name="AR - The Expanse", content_type=content_type, category="|AR| Foreign"),
                ]

            def get_metadata(self, content_type: ContentType, item_id: str) -> ShowMetadata:
                return ShowMetadata(id=item_id, name="Test", content_type=content_type)

            def get_stream_links(self, content_type: ContentType, item_id: str, season=None, episode=None, ext=None) -> list[StreamLink]:
                return []

        with tempfile.TemporaryDirectory() as tmp:
            # Default skip_languages is empty unless configured
            svc_default = XstreamService(config=ConnectionConfig(provider="xtream"), cache_dir=tmp, provider=MultiLangProvider())
            self.assertEqual(len(svc_default.list_shows(ContentType.SERIES)), 8)

            # Configured skip_languages hides FR/ES/LA/LAT/AR (including 43276 via |FR| category)
            svc = XstreamService(
                config=ConnectionConfig(provider="xtream", skip_languages=("FR", "ES", "LA", "LAT", "AR")),
                cache_dir=tmp,
                provider=MultiLangProvider(),
            )
            cats = svc.get_categories(ContentType.SERIES)
            self.assertEqual([c.name for c in cats], ["ALL", "|EN| 4K SERIES", "D+ - Originals"])

            shows = svc.list_shows(ContentType.SERIES)
            self.assertEqual(
                [s.id for s in shows],
                ["44545", "50001", "50002"],
            )

            # Disabling skip_languages (--all-languages) shows everything
            svc_all = XstreamService(
                config=ConnectionConfig(provider="xtream", skip_languages=()),
                cache_dir=tmp,
                provider=MultiLangProvider(),
            )
            self.assertEqual(len(svc_all.list_shows(ContentType.SERIES)), 8)

    @unittest.skipIf(HAS_FLASK, "Only verify missing-Flask error when Flask is not installed")
    def test_create_app_without_flask_raises_clear_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = ConnectionConfig(provider="cache")
            service = XstreamService(config=cfg, cache_dir=tmp)
            with self.assertRaises(RuntimeError) as ctx:
                create_app(service=service)
            self.assertIn("pip install -e '.[web]'", str(ctx.exception))

    @unittest.skipUnless(HAS_FLASK, "Flask is not installed")
    def test_flask_tree_navigation_and_logging(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with MockXtreamServer() as server:
                cfg = ConnectionConfig(
                    provider="auto",
                    url=server.url,
                    username="testuser",
                    password="testpass",
                    downloads_dir=str(Path(tmp) / "downloads"),
                )
                service = XstreamService(config=cfg, cache_dir=tmp)
                app = create_app(service=service)
                client = app.test_client()

                res_home = client.get("/")
                self.assertEqual(res_home.status_code, 200)
                self.assertIn(b"/iptv", res_home.data)
                self.assertIn(b"/cache/clear", res_home.data)

                res_iptv = client.get("/iptv")
                self.assertEqual(res_iptv.status_code, 200)
                self.assertIn(b"/browse/series", res_iptv.data)

                with self.assertLogs("xstream_util", level="INFO") as cm:
                    res_cats = client.get("/browse/series")
                    self.assertEqual(res_cats.status_code, 200)
                    self.assertIn(b"Sci-Fi", res_cats.data)

                    res_list = client.get("/browse/series/Sci-Fi")
                    self.assertEqual(res_list.status_code, 200)
                    self.assertIn(b"The Expanse", res_list.data)

                    res_item = client.get("/item/series/301")
                    self.assertEqual(res_item.status_code, 200)
                    self.assertIn(b"S01E01", res_item.data)
                    self.assertNotIn(b"download.sh", res_item.data)

                joined = "\n".join(cm.output)
                self.assertIn("[auto] get_categories type=series", joined)
                self.assertIn("[auto] list_shows type=series category='Sci-Fi'", joined)
                self.assertIn("[auto] get_metadata type=series id=301", joined)
                self.assertIn("[auto] get_stream_links type=series id=301", joined)
                log_file = Path(tmp) / "xstream.log"
                self.assertTrue(log_file.is_file())
                log_text = log_file.read_text(encoding="utf-8")
                self.assertIn("Startup config:", log_text)
                self.assertIn("--> GET /iptv", log_text)

                # Orphan preview, unparseable orphan hiding Add to Library, and staying on '/'
                dl_root = Path(cfg.downloads_dir)
                dl_root.mkdir(parents=True, exist_ok=True)
                (dl_root / "Fallout.S01E01.1080p.mkv").write_bytes(b"ep1")
                (dl_root / "sample.mkv").write_bytes(b"junk")

                res_orphans = client.get("/")
                self.assertIn(b"fallout/fallout_s01e01.mkv", res_orphans.data)
                self.assertIn(b"Cannot add to library", res_orphans.data)

                res_add = client.post(
                    "/orphans/bookmark",
                    data={"rel_path": "Fallout.S01E01.1080p.mkv", "next": "/"},
                )
                self.assertEqual(res_add.status_code, 303)
                self.assertTrue(res_add.headers["Location"].endswith("/"))
                self.assertTrue((dl_root / "fallout" / "fallout_s01e01.mkv").is_file())

                # Bulk Add All (importable) and Delete All Invalid
                (dl_root / "Black.Sails.S01E01.mkv").write_bytes(b"ep1")
                (dl_root / "notes.txt").write_bytes(b"bad")
                res_bulk_add = client.post("/orphans/bookmark-all", data={"next": "/"})
                self.assertEqual(res_bulk_add.status_code, 303)
                self.assertTrue((dl_root / "black_sails" / "black_sails_s01e01.mkv").is_file())
                self.assertTrue((dl_root / "sample.mkv").is_file())
                self.assertTrue((dl_root / "notes.txt").is_file())

                res_bulk_del = client.post("/orphans/delete-invalid", data={"next": "/"})
                self.assertEqual(res_bulk_del.status_code, 303)
                self.assertFalse((dl_root / "sample.mkv").exists())
                self.assertFalse((dl_root / "notes.txt").exists())

                # Preview & HTTP Range streaming
                res_prev = client.get("/preview?path=fallout/fallout_s01e01.mkv&next=/")
                self.assertEqual(res_prev.status_code, 200)
                self.assertIn(b"<video", res_prev.data)
                self.assertIn(b"/media/stream?path=fallout/fallout_s01e01.mkv", res_prev.data)

                res_stream = client.get(
                    "/media/stream?path=fallout/fallout_s01e01.mkv&transcode=0",
                    headers={"Range": "bytes=0-1"},
                )
                self.assertEqual(res_stream.status_code, 206)
                self.assertEqual(res_stream.data, b"ep")
                res_stream.close()

                # Live ffmpeg audio transcode path
                import io
                from unittest import mock

                class FakeProc:
                    def __init__(self) -> None:
                        self.stdout = io.BytesIO(b"ftypmp42")
                        self._code: int | None = 0

                    def poll(self) -> int | None:
                        return self._code

                    def terminate(self) -> None:
                        self._code = 0

                    def wait(self, timeout: float | None = None) -> int:
                        return 0

                with (
                    mock.patch("xstream_util.web.shutil.which", return_value="/usr/bin/ffmpeg"),
                    mock.patch("xstream_util.web.subprocess.Popen", return_value=FakeProc()) as popen_mock,
                ):
                    res_tx = client.get("/media/stream?path=fallout/fallout_s01e01.mkv")
                    self.assertEqual(res_tx.status_code, 200)
                    self.assertEqual(res_tx.mimetype, "video/mp4")
                    self.assertEqual(res_tx.data, b"ftypmp42")
                    cmd_args = popen_mock.call_args[0][0]
                    self.assertIn("-c:v", cmd_args)
                    self.assertIn("copy", cmd_args)
                    self.assertIn("aac", cmd_args)

                res_bad = client.get("/media/stream?path=../etc/passwd")
                self.assertEqual(res_bad.status_code, 400)

    def test_skip_languages_filters_categories_and_shows(self) -> None:
        class MultiLangProvider(StreamProvider):
            def authenticate(self) -> dict:
                return {}

            def get_categories(self, content_type: ContentType) -> list[Category]:
                return [
                    Category(id="1714", name="|EN| 4K SERIES", content_type=content_type),
                    Category(id="1800", name="D+ - Originals", content_type=content_type),
                    Category(id="2136", name="|FR| 4K/UHD SERIES", content_type=content_type),
                    Category(id="1674", name="|ES| PRIME+", content_type=content_type),
                    Category(id="836", name="|LA| LATINO SERIES", content_type=content_type),
                    Category(id="563", name="|AR| Foreign", content_type=content_type),
                ]

            def list_shows(self, content_type: ContentType, category=None, search=None) -> list[ShowItem]:
                return [
                    ShowItem(id="44545", name="EN - The Expanse 4K (2015)", content_type=content_type, category="|EN| 4K SERIES"),
                    ShowItem(id="50001", name="D+ - Andor", content_type=content_type, category="D+ - Originals"),
                    ShowItem(id="50002", name="Star Trek: Strange New Worlds", content_type=content_type, category="|EN| 4K SERIES"),
                    ShowItem(id="43276", name="4K - The Expanse (2015)", content_type=content_type, category="|FR| Series"),
                    ShowItem(id="2921", name="FR - The Expanse", content_type=content_type, category="|FR| Series"),
                    ShowItem(id="30393", name="ES - The Expanse", content_type=content_type, category="|ES| Series"),
                    ShowItem(id="33921", name="LAT - The Expanse", content_type=content_type, category="|LA| Series"),
                    ShowItem(id="14653", name="AR - The Expanse", content_type=content_type, category="|AR| Foreign"),
                ]

            def get_metadata(self, content_type: ContentType, item_id: str) -> ShowMetadata:
                return ShowMetadata(id=item_id, name="Test", content_type=content_type)

            def get_stream_links(self, content_type: ContentType, item_id: str, season=None, episode=None, ext=None) -> list[StreamLink]:
                return []

        with tempfile.TemporaryDirectory() as tmp:
            # Default skip_languages is empty unless configured
            svc_default = XstreamService(config=ConnectionConfig(provider="xtream"), cache_dir=tmp, provider=MultiLangProvider())
            self.assertEqual(len(svc_default.list_shows(ContentType.SERIES)), 8)

            # Configured skip_languages hides FR/ES/LA/LAT/AR (including 43276 via |FR| category)
            svc = XstreamService(
                config=ConnectionConfig(provider="xtream", skip_languages=("FR", "ES", "LA", "LAT", "AR")),
                cache_dir=tmp,
                provider=MultiLangProvider(),
            )
            cats = svc.get_categories(ContentType.SERIES)
            self.assertEqual([c.name for c in cats], ["ALL", "|EN| 4K SERIES", "D+ - Originals"])

            shows = svc.list_shows(ContentType.SERIES)
            self.assertEqual(
                [s.id for s in shows],
                ["44545", "50001", "50002"],
            )

            # Disabling skip_languages (--all-languages) shows everything
            svc_all = XstreamService(
                config=ConnectionConfig(provider="xtream", skip_languages=()),
                cache_dir=tmp,
                provider=MultiLangProvider(),
            )
            self.assertEqual(len(svc_all.list_shows(ContentType.SERIES)), 8)

    def test_search_facets_and_library_episode_api(self) -> None:
        from xstream_util.web import create_app

        with tempfile.TemporaryDirectory() as tmp:
            with MockXtreamServer() as server:
                cfg = ConnectionConfig(
                    provider="auto",
                    url=server.url,
                    username="testuser",
                    password="testpass",
                )
                svc = XstreamService(config=cfg, cache_dir=tmp)
                svc.bookmark_item(ContentType.SERIES, "301")

                app = create_app(svc)
                client = app.test_client()

                # 1-char q without narrower filters is rejected
                bad = client.get("/api/search?q=e")
                self.assertEqual(bad.status_code, 400)

                res_search = client.get("/api/search?type=series&q=expanse")
                self.assertEqual(res_search.status_code, 200)
                payload = res_search.get_json()
                self.assertEqual(payload["total"], 1)
                self.assertEqual(payload["items"][0]["slug"], "the_expanse")
                self.assertTrue(payload["items"][0]["in_library"])

                res_facets = client.get("/api/facets/categories?type=series")
                self.assertEqual(res_facets.status_code, 200)
                self.assertEqual(res_facets.get_json()["items"][0]["value"], "Sci-Fi")

                res_avail = client.get("/api/facets?type=series")
                self.assertEqual(res_avail.status_code, 200)
                self.assertIn("categories", res_avail.get_json()["fields"])

                res_ep = client.get("/api/library/episodes/search?q=dulcinea")
                self.assertEqual(res_ep.status_code, 200)
                self.assertEqual(res_ep.get_json()["total"], 1)

                res_show_details = client.get("/api/shows/the_expanse")
                self.assertEqual(res_show_details.status_code, 200)
                details_json = res_show_details.get_json()
                self.assertEqual(details_json["seasons"], [1, 2])
                self.assertEqual(details_json["season_count"], 2)
                self.assertEqual(details_json["episode_count"], 3)

                res_show = client.get("/api/shows/the_expanse/episodes")
                self.assertEqual(res_show.status_code, 200)
                ep_json = res_show.get_json()
                self.assertEqual(ep_json["seasons"], [1, 2])
                self.assertEqual(ep_json["season_count"], 2)
                self.assertEqual(ep_json["episode_count"], 3)
                self.assertEqual(len(ep_json["episodes"]), 3)

                # Library-only show with no IPTV catalog match falls back to library_episodes / episode_guide_cache
                svc.catalog_db.upsert_library_item(
                    content_type=ContentType.SERIES,
                    slug="black_sails",
                    name="Black Sails",
                )
                svc.catalog_db.replace_library_episodes(
                    "black_sails",
                    [
                        {"season_num": 1, "episode_num": 1, "title": "I."},
                        {"season_num": 4, "episode_num": 10, "title": "XXXVIII."},
                    ],
                )
                res_lib_show = client.get("/api/shows/black_sails")
                self.assertEqual(res_lib_show.status_code, 200)
                self.assertEqual(res_lib_show.get_json()["seasons"], [1, 4])
                self.assertEqual(res_lib_show.get_json()["season_count"], 2)
                self.assertEqual(res_lib_show.get_json()["episode_count"], 2)

                res_lib_eps = client.get("/api/shows/black_sails/episodes?season=4")
                self.assertEqual(res_lib_eps.status_code, 200)
                self.assertEqual(res_lib_eps.get_json()["episode_count"], 1)
                self.assertEqual(res_lib_eps.get_json()["episodes"][0]["title"], "XXXVIII.")

                res_api_test = client.get("/api-test")
                self.assertEqual(res_api_test.status_code, 200)
                self.assertIn(b"REST API Test", res_api_test.data)
                self.assertIn(b"/api/search", res_api_test.data)


if __name__ == "__main__":
    unittest.main()
