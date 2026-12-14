"""Tests for Virtual Media Library, TVMaze caching/fallback, and season grouping."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from xstream_util.cli import main  # noqa: E402
from xstream_util.config import ConnectionConfig  # noqa: E402
from xstream_util.models import ContentType  # noqa: E402
from xstream_util.service import XstreamService  # noqa: E402
from xstream_util.tvmaze import fetch_show_episodes  # noqa: E402
from tests.mock_server import MockXtreamServer  # noqa: E402


class TestVirtualMediaLibrary(unittest.TestCase):
    def test_bookmark_list_remove_and_season_grouping_with_local_highlight(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp) / "cache"
            dl_dir = Path(tmp) / "downloads"
            dl_dir.mkdir(parents=True, exist_ok=True)

            # Pre-seed TVMaze cache for the_expanse (including S01E03 not on mock IPTV)
            tvmaze_dir = cache_dir / "tvmaze"
            tvmaze_dir.mkdir(parents=True, exist_ok=True)
            (tvmaze_dir / "the_expanse.json").write_text(
                json.dumps(
                    {
                        "name": "The Expanse",
                        "_embedded": {
                            "episodes": [
                                {"id": 1, "season": 1, "number": 1, "name": "Dulcinea", "runtime": 47},
                                {"id": 2, "season": 1, "number": 2, "name": "The Big Empty", "runtime": 44},
                                {"id": 3, "season": 1, "number": 3, "name": "Remember the Cant", "runtime": 43},
                                {"id": 4, "season": 2, "number": 1, "name": "Safe", "runtime": 45},
                            ]
                        },
                    }
                ),
                encoding="utf-8",
            )

            # Pre-seed a locally downloaded episode (S01E01)
            (dl_dir / "the_expanse_s01e01.mp4").write_bytes(b"video-bytes")

            with MockXtreamServer() as server:
                cfg = ConnectionConfig(
                    provider="auto",
                    url=server.url,
                    username="testuser",
                    password="testpass",
                    downloads_dir=str(dl_dir),
                )
                svc = XstreamService(config=cfg, cache_dir=cache_dir)

                # Initially empty
                self.assertEqual(svc.list_library(), [])

                # Bookmark series 301 ("The Expanse")
                bm = svc.bookmark_item(ContentType.SERIES, "301")
                self.assertEqual(bm["slug"], "the_expanse")
                self.assertTrue((cache_dir / "library" / "the_expanse.json").is_file())

                lib = svc.list_library()
                self.assertEqual(len(lib), 1)
                self.assertEqual(lib[0]["local_count"], 1)

                # Inspect Season 1: 3 episodes (1 local + 2 IPTV available, 1 missing from IPTV)
                s1 = svc.get_library_series("the_expanse", season=1)
                self.assertEqual(s1["seasons"], [1, 2])
                self.assertEqual(s1["selected_season"], 1)
                self.assertEqual(len(s1["episodes"]), 3)

                ep1, ep2, ep3 = s1["episodes"]
                self.assertTrue(ep1["downloaded"])
                self.assertEqual(len(ep1["sources"]), 1)
                self.assertFalse(ep2["downloaded"])
                self.assertEqual(len(ep2["sources"]), 1)
                self.assertFalse(ep3["downloaded"])
                self.assertEqual(ep3["sources"], [])

                # Remove bookmark
                self.assertTrue(svc.remove_bookmark("the_expanse"))
                self.assertEqual(svc.list_library(), [])

    def test_cli_library_bookmark_and_library_show(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp) / "cache"
            dl_dir = Path(tmp) / "downloads"
            dl_dir.mkdir(parents=True, exist_ok=True)
            with MockXtreamServer() as server:
                base_args = [
                    "--url",
                    server.url,
                    "--username",
                    "testuser",
                    "--password",
                    "testpass",
                    "--cache-dir",
                    str(cache_dir),
                    "--downloads-dir",
                    str(dl_dir),
                ]
                # Empty library
                out = io.StringIO()
                err = io.StringIO()
                self.assertEqual(main([*base_args, "library"], stdout=out, stderr=err), 0)
                self.assertIn("Media Library is empty", out.getvalue())

                # Bookmark VOD 201 ("The Matrix")
                out = io.StringIO()
                self.assertEqual(
                    main([*base_args, "bookmark", "--type", "vod", "--id", "201"], stdout=out, stderr=err),
                    0,
                )
                self.assertIn("Bookmarked The Matrix as the_matrix", out.getvalue())

                # Inspect library-show
                out = io.StringIO()
                self.assertEqual(
                    main([*base_args, "library-show", "the_matrix"], stdout=out, stderr=err),
                    0,
                )
                self.assertIn("The Matrix (the_matrix) [MISSING]", out.getvalue())
                self.assertIn("the_matrix.mkv", out.getvalue())

    def test_tvmaze_offline_fallback_returns_empty_without_crash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch("urllib.request.urlopen", side_effect=OSError("offline")):
                eps = fetch_show_episodes("The Expanse", Path(tmp), "the_expanse")
                self.assertEqual(eps, [])

    def test_orphaned_files_rebookmark_and_delete(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp) / "cache"
            dl_dir = Path(tmp) / "downloads"
            media_dir = cache_dir / "media"
            dl_dir.mkdir(parents=True, exist_ok=True)
            media_dir.mkdir(parents=True, exist_ok=True)

            # Create an unbookmarked downloaded episode + its 1:1 media JSON
            (dl_dir / "the_expanse_s01e01.mkv").write_bytes(b"abc")
            (media_dir / "the_expanse_s01e01.json").write_text(
                json.dumps(
                    {
                        "slug_filename": "the_expanse_s01e01.mkv",
                        "path": str(dl_dir / "the_expanse_s01e01.mkv"),
                        "metadata": {"name": "The Expanse", "genre": "Sci-Fi"},
                    }
                ),
                encoding="utf-8",
            )

            svc = XstreamService(
                config=ConnectionConfig(provider="cache", downloads_dir=str(dl_dir)),
                cache_dir=cache_dir,
            )

            # 1. Shows up as orphaned with relative path
            orphans = svc.list_orphaned_media()
            self.assertEqual(len(orphans), 1)
            self.assertEqual(orphans[0]["slug"], "the_expanse_s01e01")
            self.assertEqual(orphans[0]["rel_path"], "the_expanse_s01e01.mkv")
            self.assertEqual(orphans[0]["show_slug"], "the_expanse")
            self.assertEqual(orphans[0]["content_type"], "series")

            # 2. Re-bookmark from orphan -> moves into <show_slug>/ folder and adds to library
            bm = svc.bookmark_orphan("the_expanse_s01e01")
            self.assertEqual(bm["slug"], "the_expanse")
            self.assertEqual(bm["name"], "The Expanse")
            self.assertFalse((dl_dir / "the_expanse_s01e01.mkv").exists())
            self.assertTrue((dl_dir / "the_expanse" / "the_expanse_s01e01.mkv").is_file())
            self.assertEqual(svc.list_orphaned_media(), [])
            self.assertEqual(len(svc.list_library()), 1)

            # 3. Delete media removes both video file and media JSON
            self.assertTrue(svc.delete_media("the_expanse_s01e01"))
            self.assertFalse((dl_dir / "the_expanse" / "the_expanse_s01e01.mkv").exists())
            self.assertFalse((media_dir / "the_expanse_s01e01.json").exists())
            self.assertFalse(svc.delete_media("the_expanse_s01e01"))

            with self.assertRaises(ValueError):
                svc.delete_media("../bad")

    def test_bookmark_cleans_provider_tags_on_save_and_load(self) -> None:
        from xstream_util.library import bookmark_show, get_bookmark, list_bookmarks
        from xstream_util.models import ContentType, ShowMetadata

        with tempfile.TemporaryDirectory() as tmp:
            lib_dir = Path(tmp) / "library"
            entry1 = bookmark_show(
                lib_dir,
                ShowMetadata(
                    id="10",
                    name="EN - The Curse Of Oak Island (2014) (US)",
                    content_type=ContentType.SERIES,
                ),
                "the_curse_of_oak_island",
            )
            self.assertEqual(entry1["name"], "The Curse Of Oak Island")

            entry2 = bookmark_show(
                lib_dir,
                ShowMetadata(
                    id="11",
                    name="EN - Thunderbolts* 4K (2025)",
                    content_type=ContentType.VOD,
                ),
                "thunderbolts",
            )
            self.assertEqual(entry2["name"], "Thunderbolts*")

            from xstream_util.service import canonical_slug

            self.assertEqual(canonical_slug("The Mandalorian (2019-2023)"), "the_mandalorian")
            entry3 = bookmark_show(
                lib_dir,
                ShowMetadata(
                    id="12",
                    name="The Mandalorian (2019-2023)",
                    content_type=ContentType.SERIES,
                ),
                canonical_slug("The Mandalorian (2019-2023)"),
            )
            self.assertEqual(entry3["name"], "The Mandalorian")

            # Simulate an older uncleaned JSON on disk and verify get/list clean it.
            legacy_file = lib_dir / "legacy_show.json"
            legacy_file.write_text(
                json.dumps(
                    {
                        "slug": "legacy_show",
                        "name": "|EN| Legacy Show (2022) 1080p",
                        "content_type": "series",
                    }
                ),
                encoding="utf-8",
            )
            self.assertEqual(get_bookmark(lib_dir, "legacy_show")["name"], "Legacy Show")
            names = [item["name"] for item in list_bookmarks(lib_dir)]
            self.assertEqual(
                names,
                ["Legacy Show", "The Curse Of Oak Island", "The Mandalorian", "Thunderbolts*"],
            )

    def test_get_library_series_caches_season_metadata_and_supports_refresh(self) -> None:
        from unittest import mock
        from xstream_util.config import ConnectionConfig
        from xstream_util.models import ContentType, ShowItem, ShowMetadata, StreamLink
        from xstream_util.service import XstreamService

        class CountingProvider:
            def __init__(self) -> None:
                self.list_calls = 0
                self.link_calls = 0

            def list_shows(self, content_type, category=None, search=None):
                self.list_calls += 1
                return [ShowItem(id="99", name="The Expanse", content_type=ContentType.SERIES)]

            def get_metadata(self, content_type, item_id):
                return ShowMetadata(id=item_id, name="The Expanse", content_type=ContentType.SERIES)

            def get_stream_links(self, content_type, item_id, season=None, episode=None, ext=None):
                self.link_calls += 1
                return [
                    StreamLink(
                        id="9901",
                        title="S01E01 Dulcinea",
                        url="http://example.com/1.mkv",
                        content_type=ContentType.SERIES,
                        container_extension="mkv",
                        show_name="The Expanse",
                        season_num=1,
                        episode_num=1,
                    ),
                    StreamLink(
                        id="9902",
                        title="S02E01 Safe",
                        url="http://example.com/2.mkv",
                        content_type=ContentType.SERIES,
                        container_extension="mkv",
                        show_name="The Expanse",
                        season_num=2,
                        episode_num=1,
                    ),
                ]

        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp) / "cache"
            dl_dir = Path(tmp) / "downloads"
            dl_dir.mkdir(parents=True, exist_ok=True)
            provider = CountingProvider()
            svc = XstreamService(
                config=ConnectionConfig(provider="xtream", downloads_dir=str(dl_dir)),
                cache_dir=cache_dir,
                provider=provider,
            )
            svc.bookmark_item(ContentType.SERIES, "99")

            with mock.patch("xstream_util.service.fetch_show_episodes", return_value=[]) as tv_mock:
                res1 = svc.get_library_series("the_expanse", season=1)
                self.assertEqual(res1["seasons"], [1, 2])
                self.assertEqual(len(res1["episodes"]), 1)
                self.assertEqual(provider.list_calls, 1)
                self.assertEqual(provider.link_calls, 1)
                self.assertEqual(tv_mock.call_count, 1)

                # Switching to season 2 hits the season metadata cache without remote calls
                res2 = svc.get_library_series("the_expanse", season=2)
                self.assertEqual(res2["selected_season"], 2)
                self.assertEqual(res2["episodes"][0]["title"], "S02E01 Safe")
                self.assertEqual(provider.list_calls, 1)
                self.assertEqual(provider.link_calls, 1)
                self.assertEqual(tv_mock.call_count, 1)

                # refresh=True bypasses the cache
                svc.get_library_series("the_expanse", season=2, refresh=True)
                self.assertEqual(provider.list_calls, 2)
                self.assertEqual(provider.link_calls, 2)
                self.assertEqual(tv_mock.call_count, 2)

    def test_get_library_vod_caches_sources_and_skips_remote_when_downloaded(self) -> None:
        from xstream_util.config import ConnectionConfig
        from xstream_util.models import ContentType, ShowItem, ShowMetadata, StreamLink
        from xstream_util.service import XstreamService

        class CountingVodProvider:
            def __init__(self) -> None:
                self.list_calls = 0
                self.link_calls = 0

            def list_shows(self, content_type, category=None, search=None):
                self.list_calls += 1
                return [ShowItem(id="55", name="Thunderbolts*", content_type=ContentType.VOD)]

            def get_metadata(self, content_type, item_id):
                return ShowMetadata(id=item_id, name="Thunderbolts*", content_type=ContentType.VOD)

            def get_stream_links(self, content_type, item_id, season=None, episode=None, ext=None):
                self.link_calls += 1
                return [
                    StreamLink(
                        id="5501",
                        title="Thunderbolts*",
                        url="http://example.com/5501.mkv",
                        content_type=ContentType.VOD,
                        container_extension="mkv",
                        show_name="Thunderbolts*",
                    )
                ]

        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp) / "cache"
            dl_dir = Path(tmp) / "downloads"
            dl_dir.mkdir(parents=True, exist_ok=True)
            provider = CountingVodProvider()
            svc = XstreamService(
                config=ConnectionConfig(provider="xtream", downloads_dir=str(dl_dir)),
                cache_dir=cache_dir,
                provider=provider,
            )
            svc.bookmark_item(ContentType.VOD, "55")

            # First call fetches & caches sources
            res1 = svc.get_library_vod("thunderbolts")
            self.assertFalse(res1["downloaded"])
            self.assertEqual(len(res1["sources"]), 1)
            self.assertEqual(provider.list_calls, 1)
            self.assertEqual(provider.link_calls, 1)

            # Second call hits VOD cache
            res2 = svc.get_library_vod("thunderbolts")
            self.assertEqual(len(res2["sources"]), 1)
            self.assertEqual(provider.list_calls, 1)
            self.assertEqual(provider.link_calls, 1)

            # Once downloaded locally, skips remote calls completely
            (dl_dir / "thunderbolts.mkv").write_bytes(b"video")
            res3 = svc.get_library_vod("thunderbolts", refresh=True)
            self.assertEqual(provider.list_calls, 2)
            res4 = svc.get_library_vod("thunderbolts")
            self.assertTrue(res4["downloaded"])
            self.assertEqual(res4["sources"], [])
            self.assertEqual(provider.list_calls, 2)

    def test_clear_non_media_caches_preserves_library_and_media(self) -> None:
        from xstream_util.config import ConnectionConfig
        from xstream_util.service import XstreamService

        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp) / "cache"
            dl_dir = Path(tmp) / "downloads"
            dl_dir.mkdir(parents=True, exist_ok=True)
            svc = XstreamService(
                config=ConnectionConfig(
                    provider="auto",
                    profile="iptv1",
                    url="http://example.com",
                    username="u",
                    password="p",
                    downloads_dir=str(dl_dir),
                ),
                cache_dir=cache_dir,
            )

            # Preserved files
            (svc.library_dir / "black_sails.json").parent.mkdir(parents=True, exist_ok=True)
            (svc.library_dir / "black_sails.json").write_text("{}", encoding="utf-8")
            (svc.media_dir / "black_sails_s01e01.json").parent.mkdir(parents=True, exist_ok=True)
            (svc.media_dir / "black_sails_s01e01.json").write_text("{}", encoding="utf-8")
            (svc.downloads_state_dir / "abc.json").parent.mkdir(parents=True, exist_ok=True)
            (svc.downloads_state_dir / "abc.json").write_text("{}", encoding="utf-8")

            # Non-media cache files that should be cleared
            (svc.tvmaze_dir / "black_sails.json").parent.mkdir(parents=True, exist_ok=True)
            (svc.tvmaze_dir / "black_sails.json").write_text("{}", encoding="utf-8")
            (svc.library_seasons_dir / "black_sails.json").parent.mkdir(parents=True, exist_ok=True)
            (svc.library_seasons_dir / "black_sails.json").write_text("{}", encoding="utf-8")
            (svc.library_vod_dir / "thunderbolts.json").parent.mkdir(parents=True, exist_ok=True)
            (svc.library_vod_dir / "thunderbolts.json").write_text("{}", encoding="utf-8")
            (svc.cache_dir / "list_series_search_black_sails.json").parent.mkdir(parents=True, exist_ok=True)
            (svc.cache_dir / "list_series_search_black_sails.json").write_text("[]", encoding="utf-8")

            removed = svc.clear_non_media_caches()
            self.assertEqual(removed, 4)
            self.assertTrue((svc.library_dir / "black_sails.json").is_file())
            self.assertTrue((svc.media_dir / "black_sails_s01e01.json").is_file())
            self.assertTrue((svc.downloads_state_dir / "abc.json").is_file())
            self.assertFalse((svc.tvmaze_dir / "black_sails.json").exists())
            self.assertFalse((svc.library_seasons_dir / "black_sails.json").exists())
            self.assertFalse((svc.library_vod_dir / "thunderbolts.json").exists())
            self.assertFalse((svc.cache_dir / "list_series_search_black_sails.json").exists())

    def test_startup_refresh_only_refreshes_expired_caches(self) -> None:
        import os
        import time
        from xstream_util.config import ConnectionConfig
        from xstream_util.models import Category, ContentType, ShowItem, ShowMetadata, StreamLink
        from xstream_util.service import XstreamService

        class CountingStartupProvider:
            def __init__(self) -> None:
                self.cat_calls = 0
                self.list_calls = 0

            def get_categories(self, content_type, max_age=None):
                self.cat_calls += 1
                return [Category(id="1", name="Action", content_type=content_type)]

            def list_shows(self, content_type, category_id=None, search=None, max_age=None):
                self.list_calls += 1
                return [ShowItem(id="10", name="Test Show", content_type=content_type)]

            def get_metadata(self, content_type, item_id, max_age=None):
                return ShowMetadata(id=item_id, name="Test Show", content_type=content_type)

            def get_stream_links(self, content_type, item_id, season=None, episode=None, ext=None, max_age=None):
                return [
                    StreamLink(
                        id="10",
                        title="Test Show",
                        url="http://example.com/10.mkv",
                        content_type=content_type,
                    )
                ]

        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp) / "cache"
            dl_dir = Path(tmp) / "downloads"
            dl_dir.mkdir(parents=True, exist_ok=True)
            provider = CountingStartupProvider()
            svc = XstreamService(
                config=ConnectionConfig(provider="auto", max_age=60.0, downloads_dir=str(dl_dir)),
                cache_dir=cache_dir,
                provider=provider,
            )

            # No cache files exist yet -> startup refresh does nothing
            self.assertIsNone(svc.refresh_expired_caches_async())
            self.assertEqual(provider.cat_calls, 0)

            # Fresh cache in catalog.db -> startup refresh does nothing
            from datetime import datetime, timedelta, timezone
            from xstream_util.models import Category

            svc.catalog_db.replace_categories(
                "auto",
                ContentType.SERIES,
                [Category(id="1", name="Action", content_type=ContentType.SERIES)],
            )
            self.assertIsNone(svc.refresh_expired_caches_async())
            self.assertEqual(provider.cat_calls, 0)

            # Backdate only categories_series sync_state past max_age -> refreshed async
            old_iso = (datetime.now(timezone.utc) - timedelta(seconds=120)).isoformat()
            with svc.catalog_db._connect() as conn:
                conn.execute(
                    "UPDATE sync_state SET synced_at = ? WHERE provider = ? AND scope = ?",
                    (old_iso, "auto", "categories_series"),
                )
            thread = svc.refresh_expired_caches_async()
            self.assertIsNotNone(thread)
            thread.join(timeout=5.0)
            self.assertEqual(provider.cat_calls, 1)
            self.assertEqual(provider.list_calls, 0)

            # Bookmarked series with 0 library_episodes is also populated on startup
            svc.catalog_db.upsert_library_item(
                content_type=ContentType.SERIES,
                slug="the_expanse",
                name="The Expanse",
            )
            from unittest import mock

            with mock.patch("xstream_util.service.fetch_show_episodes", return_value=[]):
                thread2 = svc.refresh_expired_caches_async()
                self.assertIsNotNone(thread2)
                thread2.join(timeout=5.0)
            self.assertEqual(provider.list_calls, 1)

    def test_guess_media_info_and_import_relocates_and_conforms_filename(self) -> None:
        from xstream_util.library import guess_media_info

        # Series with scene release tags
        g1 = guess_media_info("Incoming/The.Expanse.S01E01.Dulcinea.1080p.WEB-DL.x264.mkv")
        self.assertTrue(g1["can_import"])
        self.assertEqual(g1["guessed_type"], "series")
        self.assertEqual(g1["guessed_title"], "The Expanse")
        self.assertEqual(g1["guessed_season"], 1)
        self.assertEqual(g1["guessed_episode"], 1)
        self.assertEqual(g1["proposed_rel_path"], "the_expanse/the_expanse_s01e01.mkv")

        # Series using Season folder + 1x02 format
        g2 = guess_media_info("Black Sails (2014)/Season 01/1x02.mp4")
        self.assertTrue(g2["can_import"])
        self.assertEqual(g2["guessed_type"], "series")
        self.assertEqual(g2["guessed_title"], "Black Sails")
        self.assertEqual(g2["guessed_season"], 1)
        self.assertEqual(g2["guessed_episode"], 2)
        self.assertEqual(g2["proposed_rel_path"], "black_sails/black_sails_s01e02.mp4")

        # Movie with language tag + year + quality tokens
        g3 = guess_media_info("[FR] Thunderbolts.2025.1080p.WEBRip.mkv")
        self.assertTrue(g3["can_import"])
        self.assertEqual(g3["guessed_type"], "vod")
        self.assertEqual(g3["guessed_title"], "Thunderbolts")
        self.assertEqual(g3["guessed_language"], "FR")
        self.assertEqual(g3["proposed_rel_path"], "thunderbolts/thunderbolts.mkv")

        # Unparseable / junk files
        for bad in ("sample.mkv", "12345.mp4", "notes.txt"):
            gb = guess_media_info(bad)
            self.assertFalse(gb["can_import"])

        # End-to-end import moves & renames file to canonical path
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp) / "cache"
            dl_dir = Path(tmp) / "downloads"
            src_dir = dl_dir / "Incoming"
            src_dir.mkdir(parents=True, exist_ok=True)
            messy_file = src_dir / "The.Expanse.S01E01.Dulcinea.1080p.WEB-DL.x264.mkv"
            messy_file.write_bytes(b"video-data")
            (dl_dir / "sample.mkv").write_bytes(b"junk")

            svc = XstreamService(
                config=ConnectionConfig(provider="cache", downloads_dir=str(dl_dir)),
                cache_dir=cache_dir,
            )
            orphans = svc.list_orphaned_media()
            self.assertEqual(len(orphans), 2)

            entry = svc.bookmark_orphan("Incoming/The.Expanse.S01E01.Dulcinea.1080p.WEB-DL.x264.mkv")
            self.assertEqual(entry["slug"], "the_expanse")
            self.assertEqual(entry["name"], "The Expanse")
            self.assertFalse(messy_file.exists())
            self.assertTrue((dl_dir / "the_expanse" / "the_expanse_s01e01.mkv").is_file())

            with self.assertRaises(ValueError):
                svc.bookmark_orphan("sample.mkv")

            # Un-conformed file for an already-bookmarked show still appears as orphaned until imported
            season_dir = dl_dir / "the_expanse" / "Season 1 (1080p)"
            season_dir.mkdir(parents=True, exist_ok=True)
            unconformed = season_dir / "The Expanse (2015) - S01E02 - The Big Empty (1080p).mkv"
            unconformed.write_bytes(b"ep2")
            orphans2 = svc.list_orphaned_media()
            self.assertTrue(
                any(o["rel_path"].endswith("S01E02 - The Big Empty (1080p).mkv") for o in orphans2)
            )
            svc.bookmark_all_importable_orphans()
            self.assertFalse(unconformed.exists())
            self.assertFalse(season_dir.exists())
            self.assertTrue((dl_dir / "the_expanse" / "the_expanse_s01e02.mkv").is_file())

    def test_active_downloads_excluded_from_orphaned_media(self) -> None:
        import os

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache_dir = root / "cache"
            dl_dir = root / "downloads"
            svc = XstreamService(
                config=ConnectionConfig(provider="cache", downloads_dir=str(dl_dir)),
                cache_dir=cache_dir,
            )
            svc.downloads_state_dir.mkdir(parents=True, exist_ok=True)

            active_file = dl_dir / "fallout" / "fallout_s01e01.mkv"
            active_file.parent.mkdir(parents=True, exist_ok=True)
            active_file.write_bytes(b"partial")

            queued_file = dl_dir / "silo" / "silo_s01e01.mkv"
            queued_file.parent.mkdir(parents=True, exist_ok=True)
            queued_file.write_bytes(b"queued")

            done_file = dl_dir / "severance" / "severance_s01e01.mkv"
            done_file.parent.mkdir(parents=True, exist_ok=True)
            done_file.write_bytes(b"done")

            (svc.downloads_state_dir / "tok1.json").write_text(
                json.dumps({"token": "tok1", "status": "downloading", "path": str(active_file), "pid": os.getpid()}),
                encoding="utf-8",
            )
            (svc.downloads_state_dir / "tok2.json").write_text(
                json.dumps({"token": "tok2", "status": "queued", "path": str(queued_file), "pid": os.getpid()}),
                encoding="utf-8",
            )
            (svc.downloads_state_dir / "tok3.json").write_text(
                json.dumps({"token": "tok3", "status": "completed", "path": str(done_file), "pid": None}),
                encoding="utf-8",
            )

            orphans = svc.list_orphaned_media()
            rel_paths = [o["rel_path"] for o in orphans]
            self.assertEqual(rel_paths, ["severance/severance_s01e01.mkv"])


if __name__ == "__main__":
    unittest.main()
