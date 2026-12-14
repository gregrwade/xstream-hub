"""Tests for LocalCacheProvider ('cache' provider) operating strictly from local JSON files."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from xstream_util import (  # noqa: E402
    AuthenticationError,
    ContentType,
    LocalCacheProvider,
    NotFoundError,
    get_provider,
    list_providers,
)
from xstream_util.cli import main  # noqa: E402
from tests.mock_server import MockXtreamServer  # noqa: E402


class TestLocalCacheProvider(unittest.TestCase):
    def test_provider_registered(self) -> None:
        self.assertIn("cache", list_providers())
        provider = get_provider("cache", cache_dir="/tmp/some-dir")
        self.assertIsInstance(provider, LocalCacheProvider)

    def test_offline_workflow_from_populated_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # 1. Populate cache from mock Xtream server
            with MockXtreamServer() as server:
                populate_args = [
                    "--provider",
                    "xtream",
                    "--url",
                    server.url,
                    "--username",
                    "testuser",
                    "--password",
                    "testpass",
                    "--cache-dir",
                    tmp,
                ]
                self.assertEqual(
                    main([*populate_args, "cache", "--type", "series"], stdout=io.StringIO(), stderr=io.StringIO()),
                    0,
                )
                self.assertEqual(
                    main(
                        [*populate_args, "metadata", "--type", "series", "--id", "301"],
                        stdout=io.StringIO(),
                        stderr=io.StringIO(),
                    ),
                    0,
                )

            # 2. Server is now closed — query strictly from local JSON cache
            offline_args = [
                "--provider",
                "cache",
                "--cache-dir",
                tmp,
                "--url",
                "http://offline.example",
                "--username",
                "testuser",
                "--password",
                "testpass",
            ]

            stdout = io.StringIO()
            stderr = io.StringIO()
            self.assertEqual(main([*offline_args, "info-account"], stdout=stdout, stderr=stderr), 0)
            self.assertIn("Active", stdout.getvalue())

            stdout = io.StringIO()
            self.assertEqual(
                main([*offline_args, "--json", "categories", "--type", "series"], stdout=stdout, stderr=stderr),
                0,
            )
            cats = json.loads(stdout.getvalue())
            self.assertEqual(cats[0]["name"], "ALL")
            self.assertEqual(cats[1]["name"], "Sci-Fi")

            stdout = io.StringIO()
            self.assertEqual(
                main(
                    [*offline_args, "--json", "list", "--type", "series", "--search", "expanse"],
                    stdout=stdout,
                    stderr=stderr,
                ),
                0,
            )
            shows = json.loads(stdout.getvalue())
            self.assertEqual(len(shows), 1)
            self.assertEqual(shows[0]["id"], "301")

            stdout = io.StringIO()
            self.assertEqual(
                main([*offline_args, "metadata", "--type", "series", "--id", "301"], stdout=stdout, stderr=stderr),
                0,
            )
            self.assertIn("The Expanse", stdout.getvalue())
            self.assertIn("S01E01", stdout.getvalue())

            stdout = io.StringIO()
            self.assertEqual(
                main(
                    [*offline_args, "links", "--type", "series", "--id", "301", "--season", "1", "--format", "script"],
                    stdout=stdout,
                    stderr=stderr,
                ),
                0,
            )
            self.assertIn("wget -c -O the_expanse_s01e01.mp4", stdout.getvalue())

    def test_missing_cache_files_raise_not_found(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            provider = LocalCacheProvider(cache_dir=tmp)
            with self.assertRaises(NotFoundError):
                provider.get_categories(ContentType.VOD)
            with self.assertRaises(NotFoundError):
                provider.list_shows(ContentType.SERIES)
            with self.assertRaises(NotFoundError):
                provider.get_metadata(ContentType.VOD, "999")

    def test_stream_links_require_credentials(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            provider = LocalCacheProvider(cache_dir=tmp)
            with self.assertRaises(AuthenticationError):
                provider.get_stream_links(ContentType.LIVE, "101")


if __name__ == "__main__":
    unittest.main()
