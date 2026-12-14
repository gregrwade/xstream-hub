"""Tests for AutoCacheProvider ('auto') and max_age cache expiry."""

from __future__ import annotations

import io
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from xstream_util import (  # noqa: E402
    AutoCacheProvider,
    CacheExpiredError,
    Category,
    ContentType,
    LocalCacheProvider,
    ShowItem,
    ShowMetadata,
    StreamLink,
    StreamProvider,
    list_providers,
)
from xstream_util.cli import main  # noqa: E402
from xstream_util.config import DEFAULT_MAX_AGE, DEFAULT_PROVIDER  # noqa: E402
from tests.mock_server import MockXtreamServer  # noqa: E402


class SpyRemoteProvider(StreamProvider):
    """Counts remote calls to verify cache hits vs refreshes."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.version = 1

    def authenticate(self) -> dict[str, Any]:
        self.calls.append("authenticate")
        return {"user_info": {"auth": 1, "status": "Active"}}

    def get_categories(self, content_type: ContentType) -> list[Category]:
        self.calls.append(f"categories:{content_type.value}:v{self.version}")
        return [Category(id="1", name=f"Cat v{self.version}", content_type=content_type)]

    def list_shows(
        self,
        content_type: ContentType,
        category: str | None = None,
        search: str | None = None,
    ) -> list[ShowItem]:
        self.calls.append(f"list:{content_type.value}:v{self.version}")
        return [ShowItem(id="301", name=f"Show v{self.version}", content_type=content_type, category=category)]

    def get_metadata(self, content_type: ContentType, item_id: str) -> ShowMetadata:
        self.calls.append(f"metadata:{content_type.value}:{item_id}:v{self.version}")
        return ShowMetadata(
            id=item_id,
            name=f"Show v{self.version}",
            content_type=content_type,
            container_extension="mkv",
        )

    def get_stream_links(
        self,
        content_type: ContentType,
        item_id: str,
        season: int | None = None,
        episode: int | None = None,
        ext: str | None = None,
    ) -> list[StreamLink]:
        self.calls.append(f"links:{content_type.value}:{item_id}")
        return [
            StreamLink(
                id=item_id,
                title=f"Stream {item_id}",
                url=f"http://remote/{item_id}.{ext or 'ts'}",
                content_type=content_type,
                container_extension=ext or "ts",
            )
        ]


def _backdate_file(path: Path, age_seconds: float) -> None:
    target_time = time.time() - age_seconds
    os.utime(path, (target_time, target_time))


class TestAutoCacheProvider(unittest.TestCase):
    def test_defaults_and_registration(self) -> None:
        self.assertEqual(DEFAULT_PROVIDER, "auto")
        self.assertEqual(DEFAULT_MAX_AGE, 86400.0)
        self.assertIn("auto", list_providers())

    def test_local_cache_raises_when_expired(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            spy = SpyRemoteProvider()
            auto = AutoCacheProvider(cache_dir=tmp, remote_provider=spy, max_age=3600)
            auto.get_categories(ContentType.VOD)

            cat_file = Path(tmp) / "categories_vod.json"
            _backdate_file(cat_file, 120)

            cache = LocalCacheProvider(cache_dir=tmp)
            # Without max_age, still succeeds
            self.assertEqual(cache.get_categories(ContentType.VOD)[0].name, "Cat v1")
            # With explicit max_age=60, raises CacheExpiredError
            with self.assertRaises(CacheExpiredError):
                cache.get_categories(ContentType.VOD, max_age=60)

    def test_auto_provider_hits_cache_and_refreshes_on_expiry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            spy = SpyRemoteProvider()
            auto = AutoCacheProvider(
                cache_dir=tmp,
                url="http://example.com",
                username="u",
                password="p",
                remote_provider=spy,
                max_age=3600,
            )

            # 1. Miss -> fetches v1 from remote and caches
            cats = auto.get_categories(ContentType.SERIES)
            self.assertEqual(cats[0].name, "Cat v1")
            self.assertEqual(len(spy.calls), 1)

            # 2. Hit within max_age -> no remote call even if remote version changes
            spy.version = 2
            cats_cached = auto.get_categories(ContentType.SERIES)
            self.assertEqual(cats_cached[0].name, "Cat v1")
            self.assertEqual(len(spy.calls), 1)

            # 3. Per-call max_age shorter than file age -> refreshes from remote v2
            cat_file = Path(tmp) / "categories_series.json"
            _backdate_file(cat_file, 120)
            cats_refreshed = auto.get_categories(ContentType.SERIES, max_age=60)
            self.assertEqual(cats_refreshed[0].name, "Cat v2")
            self.assertEqual(len(spy.calls), 2)

            # 4. Metadata + links also respect per-call max_age
            meta1 = auto.get_metadata(ContentType.VOD, "201")
            self.assertEqual(meta1.name, "Show v2")
            meta_file = Path(tmp) / "metadata_vod_201.json"
            _backdate_file(meta_file, 50)
            spy.version = 3
            links = auto.get_stream_links(ContentType.VOD, "201", max_age=10)
            self.assertEqual(links[0].title, "Show v3")
            self.assertEqual(links[0].url, "http://example.com/movie/u/p/201.mkv")

    def test_cli_default_auto_provider_and_max_age_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with MockXtreamServer() as server:
                stdout = io.StringIO()
                stderr = io.StringIO()
                # No --provider flag: defaults to 'auto'
                code = main(
                    [
                        "--url",
                        server.url,
                        "--username",
                        "testuser",
                        "--password",
                        "testpass",
                        "--cache-dir",
                        tmp,
                        "--max-age",
                        "3600",
                        "--json",
                        "categories",
                        "--type",
                        "vod",
                    ],
                    stdout=stdout,
                    stderr=stderr,
                )
                self.assertEqual(code, 0)
                self.assertEqual(json_loads_name(stdout.getvalue()), "Action")
                from xstream_util.catalog_db import CatalogDB

                db = CatalogDB(Path(tmp) / "catalog.db")
                cats = db.get_categories("auto", ContentType.VOD)
                self.assertTrue(any(c["name"] == "Action" for c in cats))
                self.assertFalse((Path(tmp) / "categories_vod.json").exists())

    def test_stale_while_revalidate_returns_stale_and_refreshes_in_background(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            spy = SpyRemoteProvider()
            auto = AutoCacheProvider(
                cache_dir=tmp,
                remote_provider=spy,
                max_age=60,
            )
            # 1. Cold miss -> v1
            self.assertEqual(auto.get_categories(ContentType.VOD)[0].name, "Cat v1")
            self.assertEqual(len(spy.calls), 1)

            # 2. Expire cache file and bump remote to v2
            cat_file = Path(tmp) / "categories_vod.json"
            _backdate_file(cat_file, 120)
            spy.version = 2

            # Immediate call returns stale v1 without blocking
            stale_cats = auto.get_categories(ContentType.VOD)
            self.assertEqual(stale_cats[0].name, "Cat v1")

            # Wait briefly for background refresh to write v2
            for _ in range(40):
                if len(spy.calls) >= 2:
                    break
                time.sleep(0.02)
            # Touch wait for file write to complete
            for _ in range(40):
                fresh_cats = auto.get_categories(ContentType.VOD)
                if fresh_cats[0].name == "Cat v2":
                    break
                time.sleep(0.02)
            self.assertEqual(auto.get_categories(ContentType.VOD)[0].name, "Cat v2")

    def test_empty_full_list_cache_does_not_block_category_fetch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            spy = SpyRemoteProvider()
            (Path(tmp) / "list_series.json").write_text("[]\n", encoding="utf-8")
            auto = AutoCacheProvider(cache_dir=tmp, remote_provider=spy, max_age=3600)
            items = auto.list_shows(ContentType.SERIES, category="Sci-Fi")
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0].id, "301")
            self.assertTrue((Path(tmp) / "list_series_cat_Sci-Fi.json").is_file())


def json_loads_name(raw: str) -> str:
    import json

    return str(json.loads(raw)[1]["name"])


if __name__ == "__main__":
    unittest.main()
