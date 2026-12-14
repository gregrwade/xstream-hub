"""Tests for configuration loading and CLI commands."""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from xstream_util.cli import build_download_filename, main  # noqa: E402
from xstream_util.config import ConfigError, load_config  # noqa: E402
from xstream_util.models import ContentType, StreamLink  # noqa: E402
from tests.mock_server import MockXtreamServer  # noqa: E402


class TestConfigAndCli(unittest.TestCase):
    server: MockXtreamServer

    @classmethod
    def setUpClass(cls) -> None:
        cls.server = MockXtreamServer()
        cls.server.__enter__()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.__exit__(None, None, None)

    def test_config_precedence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.toml"
            cfg_path.write_text(
                'url = "http://from-file"\n'
                'username = "fileuser"\n'
                'password = "filepass"\n'
                "timeout = 15\n",
                encoding="utf-8",
            )

            with patch.dict(os.environ, {"XTREAM_USER": "envuser"}, clear=False):
                cfg = load_config(
                    config_path=cfg_path,
                    cli_overrides={"password": "clipass"},
                )
                self.assertEqual(cfg.url, "http://from-file")
                self.assertEqual(cfg.username, "envuser")
                self.assertEqual(cfg.password, "clipass")
                self.assertEqual(cfg.timeout, 15)

    def test_missing_explicit_config_raises(self) -> None:
        with self.assertRaises(ConfigError):
            load_config(config_path="/nonexistent/path/config.json")

    def test_multi_profile_config_and_isolated_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.toml"
            cfg_path.write_text(
                'default_profile = "svc_a"\n'
                'downloads_dir = "./downloads"\n\n'
                "[profiles.svc_a]\n"
                f'url = "{self.server.url}"\n'
                'username = "testuser"\n'
                'password = "testpass"\n\n'
                "[profiles.svc_b]\n"
                'url = "http://other.example"\n'
                'username = "user_b"\n'
                'password = "pass_b"\n',
                encoding="utf-8",
            )

            cfg_a = load_config(config_path=cfg_path)
            self.assertEqual(cfg_a.profile, "svc_a")
            self.assertEqual(cfg_a.username, "testuser")
            self.assertEqual(cfg_a.downloads_dir, "./downloads")

            cfg_b = load_config(config_path=cfg_path, cli_overrides={"profile": "svc_b"})
            self.assertEqual(cfg_b.profile, "svc_b")
            self.assertEqual(cfg_b.username, "user_b")

            with self.assertRaises(ConfigError):
                load_config(config_path=cfg_path, cli_overrides={"profile": "nonexistent"})

            cache_root = Path(tmp) / "cache"
            stdout = io.StringIO()
            stderr = io.StringIO()
            code = main(
                ["--config", str(cfg_path), "--cache-dir", str(cache_root), "categories", "--type", "vod"],
                stdout=stdout,
                stderr=stderr,
            )
            self.assertEqual(code, 0)
            from xstream_util.catalog_db import CatalogDB
            from xstream_util.models import ContentType

            db = CatalogDB(cache_root / "catalog.db")
            self.assertTrue(db.get_categories("auto", ContentType.VOD))
            self.assertFalse((cache_root / "svc_a" / "categories_vod.json").exists())
            self.assertFalse((cache_root / "svc_b" / "categories_vod.json").exists())

    def test_cli_commands_against_mock_server(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base_args = [
                "--url",
                self.server.url,
                "--username",
                "testuser",
                "--password",
                "testpass",
                "--cache-dir",
                tmp,
            ]

            stdout = io.StringIO()
            stderr = io.StringIO()
            code = main(["providers"], stdout=stdout, stderr=stderr)
            self.assertEqual(code, 0)
            self.assertIn("xtream", stdout.getvalue())

            stdout = io.StringIO()
            code = main([*base_args, "--json", "categories", "--type", "vod"], stdout=stdout, stderr=stderr)
            self.assertEqual(code, 0)
            cats = json.loads(stdout.getvalue())
            self.assertEqual(cats[0]["name"], "ALL")
            self.assertEqual(cats[1]["name"], "Action")

            stdout = io.StringIO()
            code = main([*base_args, "metadata", "--type", "series", "--id", "301"], stdout=stdout, stderr=stderr)
            self.assertEqual(code, 0)
            self.assertIn("The Expanse", stdout.getvalue())
            self.assertIn("S01E01", stdout.getvalue())

            stdout = io.StringIO()
            code = main(
                [*base_args, "--json", "links", "--type", "vod", "--id", "201"],
                stdout=stdout,
                stderr=stderr,
            )
            self.assertEqual(code, 0)
            links = json.loads(stdout.getvalue())
            self.assertEqual(links[0]["slug"], "the_matrix")
            self.assertEqual(links[0]["slug_filename"], "the_matrix.mkv")
            self.assertIn("token", links[0])
            self.assertNotIn("url", links[0])

    def test_cache_default_and_override(self) -> None:
        base_args = [
            "--url",
            self.server.url,
            "--username",
            "testuser",
            "--password",
            "testpass",
        ]
        with tempfile.TemporaryDirectory() as tmp:
            prev_cwd = Path.cwd()
            try:
                os.chdir(tmp)
                stdout = io.StringIO()
                stderr = io.StringIO()
                code = main([*base_args, "categories", "--type", "vod"], stdout=stdout, stderr=stderr)
                self.assertEqual(code, 0)

                from xstream_util.catalog_db import CatalogDB
                from xstream_util.models import ContentType

                db_default = CatalogDB(Path(tmp) / ".cache" / "catalog.db")
                self.assertTrue(db_default.db_path.is_file())
                cached_cats = db_default.get_categories("auto", ContentType.VOD)
                self.assertEqual(cached_cats[0]["name"], "Action")
            finally:
                os.chdir(prev_cwd)

            custom_dir = Path(tmp) / "custom_cache"
            stdout = io.StringIO()
            code = main(
                [*base_args, "--cache-dir", str(custom_dir), "list", "--type", "series", "--search", "Expanse"],
                stdout=stdout,
                stderr=stderr,
            )
            self.assertEqual(code, 0)
            db_custom = CatalogDB(custom_dir / "catalog.db")
            self.assertTrue(db_custom.db_path.is_file())
            cached_list = db_custom.get_catalog_items(content_type=ContentType.SERIES, provider="auto")
            self.assertTrue(any(item.id == "301" for item in cached_list))

            code = main(
                [*base_args, "--cache-dir", str(custom_dir), "metadata", "--type", "series", "--id", "301"],
                stdout=stdout,
                stderr=stderr,
            )
            self.assertEqual(code, 0)
            cached_meta = db_custom.get_cached_metadata("auto", ContentType.SERIES, "301")
            self.assertIsNotNone(cached_meta)
            self.assertEqual(cached_meta.name, "The Expanse")

    def test_download_filename_formatting(self) -> None:
        series_link = StreamLink(
            id="1",
            title="S01E01 - Pilot",
            url="http://example.com/1.mkv",
            content_type=ContentType.SERIES,
            container_extension="mkv",
            show_name="EN - The Expanse 4K (2015)",
            season_num=1,
            episode_num=1,
        )
        self.assertEqual(
            build_download_filename(series_link),
            "the_expanse_s01e01.mkv",
        )

        vod_link = StreamLink(
            id="2",
            title="The Matrix",
            url="http://example.com/2.mkv",
            content_type=ContentType.VOD,
            container_extension="mkv",
            show_name="The Matrix",
        )
        self.assertEqual(build_download_filename(vod_link), "the_matrix.mkv")

        us_link = StreamLink(
            id="3",
            title="Thirst Trap",
            url="http://example.com/3.mkv",
            content_type=ContentType.VOD,
            container_extension="mkv",
            show_name="EN - Thirst Trap: The Fame. The Fantasy. The Fallout. (2025) (US)",
        )
        self.assertEqual(
            build_download_filename(us_link),
            "thirst_trap_the_fame_the_fantasy_the_fallout.mkv",
        )

    def test_links_format_script_series_and_vod(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base_args = [
                "--url",
                self.server.url,
                "--username",
                "testuser",
                "--password",
                "testpass",
                "--cache-dir",
                tmp,
            ]

            stdout = io.StringIO()
            stderr = io.StringIO()
            code = main(
                [*base_args, "links", "--type", "series", "--id", "301", "--format", "script"],
                stdout=stdout,
                stderr=stderr,
            )
            self.assertEqual(code, 0)
            script = stdout.getvalue()
            self.assertTrue(script.startswith("#!/bin/sh\nset -eu\n"))
            self.assertIn(
                f"wget -c -O the_expanse_s01e01.mp4 {self.server.url}/series/testuser/testpass/30101.mp4",
                script,
            )
            self.assertIn(
                f"wget -c -O the_expanse_s01e02.mkv {self.server.url}/series/testuser/testpass/30102.mkv",
                script,
            )
            self.assertIn(
                f"wget -c -O the_expanse_s02e01.mp4 {self.server.url}/series/testuser/testpass/30103.mp4",
                script,
            )

            stdout = io.StringIO()
            code = main(
                [*base_args, "--user-agent", "MyAgent/1.0", "links", "--type", "vod", "--id", "201", "--format", "script"],
                stdout=stdout,
                stderr=stderr,
            )
            self.assertEqual(code, 0)
            self.assertIn(
                f"wget -c --user-agent=MyAgent/1.0 -O the_matrix.mkv {self.server.url}/movie/testuser/testpass/201.mkv",
                stdout.getvalue(),
            )

    def test_links_without_id_returns_grouped_results_for_multiple_matches(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base_args = [
                "--url",
                self.server.url,
                "--username",
                "testuser",
                "--password",
                "testpass",
                "--cache-dir",
                tmp,
            ]

            # 1. Multiple items match (e.g. live streams 101 and 102) -> returns each show with its links
            stdout = io.StringIO()
            stderr = io.StringIO()
            code = main(
                [*base_args, "--json", "links", "--type", "live"],
                stdout=stdout,
                stderr=stderr,
            )
            self.assertEqual(code, 0)
            grouped = json.loads(stdout.getvalue())
            self.assertEqual(len(grouped), 2)
            self.assertEqual(grouped[0]["id"], "101")
            self.assertEqual(grouped[0]["links"][0]["id"], "101")
            self.assertEqual(grouped[1]["id"], "102")
            self.assertEqual(grouped[1]["links"][0]["id"], "102")

            text_out = io.StringIO()
            code = main(
                [*base_args, "links", "--type", "live"],
                stdout=text_out,
                stderr=stderr,
            )
            self.assertEqual(code, 0)
            self.assertIn("=== Service:", text_out.getvalue())
            self.assertIn("Local News HD", text_out.getvalue())
            self.assertIn("Sports 1", text_out.getvalue())

            # --limit caps the number of matching shows returned
            limited_out = io.StringIO()
            limited_err = io.StringIO()
            code = main(
                [*base_args, "--json", "links", "--type", "live", "--limit", "1"],
                stdout=limited_out,
                stderr=limited_err,
            )
            self.assertEqual(code, 0)
            self.assertEqual(len(json.loads(limited_out.getvalue())), 1)
            self.assertIn("limiting results to first 1 of 2", limited_err.getvalue())

            # 2. Single item matches (e.g. series search 'expanse'), auto-selected
            stdout = io.StringIO()
            stderr = io.StringIO()
            code = main(
                [*base_args, "links", "--type", "series", "--search", "expanse", "--season", "1", "--episode", "1"],
                stdout=stdout,
                stderr=stderr,
            )
            self.assertEqual(code, 0)
            self.assertIn("S01E01 - Dulcinea", stdout.getvalue())

    def test_cache_command_stores_categories_and_list_without_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base_args = [
                "--url",
                self.server.url,
                "--username",
                "testuser",
                "--password",
                "testpass",
                "--cache-dir",
                tmp,
            ]

            stdout = io.StringIO()
            stderr = io.StringIO()
            code = main(
                [*base_args, "--json", "cache", "--type", "series"],
                stdout=stdout,
                stderr=stderr,
            )
            self.assertEqual(code, 0)
            summary = json.loads(stdout.getvalue())
            self.assertEqual(summary["categories"], 1)
            self.assertEqual(summary["items"], 1)

            self.assertTrue((Path(tmp) / "categories_series.json").is_file())
            self.assertTrue((Path(tmp) / "list_series.json").is_file())
            self.assertFalse((Path(tmp) / "metadata_series_301.json").exists())

            stdout = io.StringIO()
            code = main(
                [*base_args, "cache", "--type", "series"],
                stdout=stdout,
                stderr=stderr,
            )
            self.assertEqual(code, 0)
            self.assertIn("Cached 1 series categories and 1 list items", stdout.getvalue())

    def test_categories_search_id_only_and_piping(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base_args = [
                "--url",
                self.server.url,
                "--username",
                "testuser",
                "--password",
                "testpass",
                "--cache-dir",
                tmp,
            ]

            # 1. Search category with --id-only
            cat_out = io.StringIO()
            err = io.StringIO()
            code = main(
                [*base_args, "categories", "--type", "live", "--search", "news", "--id-only"],
                stdout=cat_out,
                stderr=err,
            )
            self.assertEqual(code, 0)
            self.assertEqual(cat_out.getvalue().strip(), "1")

            # 2. Pipe category name into list --category -
            list_out = io.StringIO()
            code = main(
                [*base_args, "list", "--type", "live", "--category", "-"],
                stdout=list_out,
                stderr=err,
                stdin=io.StringIO("News\n"),
            )
            self.assertEqual(code, 0)
            self.assertIn("Local News HD", list_out.getvalue())
            self.assertNotIn("Sports 1", list_out.getvalue())

            # 3. Also accepts tab-separated category output without --id-only
            list_out2 = io.StringIO()
            code = main(
                [*base_args, "list", "--type", "live", "--category", "-"],
                stdout=list_out2,
                stderr=err,
                stdin=io.StringIO("News\t1\n"),
            )
            self.assertEqual(code, 0)
            self.assertIn("Local News HD", list_out2.getvalue())

            # 4. Fails when --id-only matches >1 item
            multi_err = io.StringIO()
            code = main(
                [*base_args, "list", "--type", "live", "--id-only"],
                stdout=io.StringIO(),
                stderr=multi_err,
            )
            self.assertEqual(code, 1)
            self.assertIn("Expected exactly 1 show, got 2", multi_err.getvalue())

            # 5. Fails when stdin has >1 line
            stdin_err = io.StringIO()
            code = main(
                [*base_args, "list", "--type", "live", "--category-id", "-"],
                stdout=io.StringIO(),
                stderr=stdin_err,
                stdin=io.StringIO("1\tNews\n2\tSports\n"),
            )
            self.assertEqual(code, 1)
            self.assertIn("Expected exactly 1 category from stdin, got 2", stdin_err.getvalue())

            # 6. Pipe show ID into metadata --id -
            meta_out = io.StringIO()
            code = main(
                [*base_args, "metadata", "--type", "series", "--id", "-"],
                stdout=meta_out,
                stderr=err,
                stdin=io.StringIO("301\n"),
            )
            self.assertEqual(code, 0)
            self.assertIn("The Expanse", meta_out.getvalue())

            # 7. ALL category at top operates on full list and dereferences category names + slugs
            all_out = io.StringIO()
            code = main(
                [*base_args, "list", "--type", "live", "--category-id", "all"],
                stdout=all_out,
                stderr=err,
            )
            self.assertEqual(code, 0)
            self.assertIn("101\tlocal_news\tLocal News HD (News)", all_out.getvalue())
            self.assertIn("102\tsports_1\tSports 1\n", all_out.getvalue())

            all_json_out = io.StringIO()
            code = main(
                [*base_args, "--json", "list", "--type", "live", "--category-id", "all"],
                stdout=all_json_out,
                stderr=err,
            )
            self.assertEqual(code, 0)
            listed = json.loads(all_json_out.getvalue())
            self.assertEqual(listed[0]["slug"], "local_news")

    def test_cli_error_returns_nonzero(self) -> None:
        stdout = io.StringIO()
        stderr = io.StringIO()
        code = main(
            ["--url", self.server.url, "--username", "bad", "--password", "bad", "info-account"],
            stdout=stdout,
            stderr=stderr,
        )
        self.assertEqual(code, 1)
        self.assertIn("Error:", stderr.getvalue())

    def test_data_dir_resolves_config_and_cache(self) -> None:
        from unittest import mock
        from xstream_util.service import XstreamService

        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            data_dir.mkdir(parents=True, exist_ok=True)
            dl_dir = Path(tmp) / "downloads"
            (data_dir / "config.toml").write_text(
                f'default_provider = "xtream"\n'
                f'url = "{self.server.url}"\n'
                f'username = "testuser"\n'
                f'password = "testpass"\n'
                f'downloads_dir = "{dl_dir}"\n',
                encoding="utf-8",
            )

            with mock.patch.dict(os.environ, {"XTREAM_DATA_DIR": str(data_dir)}, clear=False):
                svc = XstreamService.from_config()
                self.assertEqual(svc.config.downloads_dir, str(dl_dir))
                self.assertEqual(svc.cache_dir, data_dir / "cache")

            # Also verify --data-dir CLI flag
            stdout = io.StringIO()
            stderr = io.StringIO()
            code = main(
                ["--data-dir", str(data_dir), "categories", "--type", "vod"],
                stdout=stdout,
                stderr=stderr,
            )
            self.assertEqual(code, 0)
            self.assertTrue((data_dir / "cache" / "categories_vod.json").is_file())


if __name__ == "__main__":
    unittest.main()
