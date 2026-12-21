"""Unit tests for SQLite CatalogDB, facets, FTS5 search, and provider-independent library."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from xstream_util.catalog_db import CatalogDB  # noqa: E402
from xstream_util.models import ContentType, ShowItem  # noqa: E402


class TestCatalogDB(unittest.TestCase):
    def test_replace_catalog_facets_and_composable_search(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = CatalogDB(Path(tmp) / "catalog.db")
            shows = [
                ShowItem(
                    id="101",
                    name="EN - Black Sails (2014)",
                    content_type=ContentType.SERIES,
                    category="EN - Drama",
                    slug="black_sails",
                    plot="Pirate adventures of Captain Flint.",
                    cast="Toby Stephens, Luke Arnold",
                    director="Jonathan E. Steinberg, Robert Levine",
                    genre="Drama / Action & Adventure",
                    release_date="2014-01-25",
                    rating="8",
                ),
                ShowItem(
                    id="102",
                    name="EN - The Expanse (2015)",
                    content_type=ContentType.SERIES,
                    category="EN - Sci-Fi",
                    slug="the_expanse",
                    plot="A detective and a rogue ship crew uncover a solar system conspiracy.",
                    cast="Steven Strait, Dominique Tipper",
                    director="Terry McDonough",
                    genre="Drama / Sci-Fi & Fantasy",
                    release_date="2015-12-14",
                    rating="8.5",
                ),
            ]
            movies = [
                ShowItem(
                    id="201",
                    name="EN - Water For Elephants (2011)",
                    content_type=ContentType.VOD,
                    category="EN - Movies",
                    slug="water_for_elephants",
                    container_extension="mp4",
                    rating="6.9",
                )
            ]

            self.assertEqual(db.replace_catalog("auto", ContentType.SERIES, shows), 2)
            self.assertEqual(db.replace_catalog("auto", ContentType.VOD, movies), 1)

            # Available facets reflect actual populated metadata
            self.assertEqual(
                db.available_facets(content_type=ContentType.SERIES),
                ["categories", "genres", "directors", "cast", "years"],
            )
            self.assertEqual(
                db.available_facets(content_type=ContentType.VOD),
                ["categories", "years"],
            )

            # Multi-value genre splitting
            genres = db.list_facets("genres", content_type=ContentType.SERIES)
            genre_vals = {g["value"]: g["count"] for g in genres["items"]}
            self.assertEqual(genre_vals["Drama"], 2)
            self.assertEqual(genre_vals["Action & Adventure"], 1)
            self.assertEqual(genre_vals["Sci-Fi & Fantasy"], 1)

            # Cast search with q filter on facet
            cast_res = db.list_facets("cast", q="toby")
            self.assertEqual([c["value"] for c in cast_res["items"]], ["Toby Stephens"])

            # Composable searches
            by_cast = db.search_catalog(cast="Toby Stephens", content_type=ContentType.SERIES)
            self.assertEqual([i["slug"] for i in by_cast["items"]], ["black_sails"])

            by_plot = db.search_catalog(plot="conspiracy", genre="Sci-Fi")
            self.assertEqual([i["slug"] for i in by_plot["items"]], ["the_expanse"])

            by_year = db.search_catalog(year=2014, content_type=ContentType.SERIES)
            self.assertEqual([i["slug"] for i in by_year["items"]], ["black_sails"])

            by_2char = db.search_catalog(q="bl", content_type=ContentType.SERIES)
            self.assertEqual([i["slug"] for i in by_2char["items"]], ["black_sails"])

            by_fts = db.search_catalog(q="pirate captain", content_type=ContentType.SERIES)
            self.assertEqual([i["slug"] for i in by_fts["items"]], ["black_sails"])

    def test_provider_independent_library_and_episode_search(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lib_dir = root / "library"
            lib_dir.mkdir()
            (lib_dir / "black_sails.json").write_text(
                json.dumps(
                    {
                        "slug": "black_sails",
                        "name": "Black Sails",
                        "content_type": "series",
                        "plot": "Pirate adventures of Captain Flint.",
                        "cast": "Toby Stephens",
                        "director": "Jonathan E. Steinberg",
                        "genre": "Drama / Action & Adventure",
                        "release_date": "2014-01-25",
                    }
                ),
                encoding="utf-8",
            )

            db = CatalogDB(root / "catalog.db")
            self.assertEqual(db.migrate_json_bookmarks(lib_dir), 1)

            db.replace_library_episodes(
                "black_sails",
                [
                    {"season_num": 1, "episode_num": 1, "title": "I."},
                    {"season_num": 1, "episode_num": 2, "title": "Treasure Map", "plot": "Flint seeks the Urca gold."},
                ],
            )

            # Library search works with zero provider catalog rows
            lib_res = db.search_catalog(in_library=True, director="Steinberg")
            self.assertEqual([i["slug"] for i in lib_res["items"]], ["black_sails"])

            ep_res = db.search_library_episodes("treasure")
            self.assertEqual(ep_res["total"], 1)
            self.assertEqual(ep_res["items"][0]["slug"], "black_sails")
            self.assertEqual(ep_res["items"][0]["episode_num"], 2)

    def test_startup_backfill_and_deleting_legacy_json_files(self) -> None:
        from xstream_util.config import ConnectionConfig
        from xstream_util.service import XstreamService

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache_dir = root / "cache"
            lib_dir = cache_dir / "library"
            seasons_dir = cache_dir / "library_seasons"
            lib_dir.mkdir(parents=True)
            seasons_dir.mkdir(parents=True)

            # Seed catalog_items first so enrichment has metadata to copy
            db = CatalogDB(cache_dir / "catalog.db")
            db.replace_catalog(
                "auto",
                ContentType.SERIES,
                [
                    ShowItem(
                        id="301",
                        name="EN - The Expanse (2015)",
                        content_type=ContentType.SERIES,
                        category="EN - Sci-Fi",
                        slug="the_expanse",
                        plot="Solar system conspiracy.",
                        cast="Steven Strait",
                        director="Terry McDonough",
                        genre="Drama / Sci-Fi",
                        release_date="2015-12-14",
                    )
                ],
            )

            # Legacy minimal bookmark + cached season file
            bm_file = lib_dir / "the_expanse.json"
            bm_file.write_text(
                json.dumps({"slug": "the_expanse", "name": "The Expanse", "content_type": "series"}),
                encoding="utf-8",
            )
            (seasons_dir / "the_expanse.json").write_text(
                json.dumps(
                    {
                        "episodes": [
                            {"season_num": 1, "episode_num": 1, "title": "Dulcinea"},
                            {"season_num": 1, "episode_num": 2, "title": "The Big Empty"},
                        ]
                    }
                ),
                encoding="utf-8",
            )

            svc = XstreamService(config=ConnectionConfig(provider="cache"), cache_dir=cache_dir)
            self.assertTrue(svc.is_bookmarked("the_expanse"))

            # Delete legacy JSON files and re-initialize service
            bm_file.unlink()
            (seasons_dir / "the_expanse.json").unlink()

            svc2 = XstreamService(config=ConnectionConfig(provider="cache"), cache_dir=cache_dir)
            self.assertTrue(svc2.is_bookmarked("the_expanse"))
            self.assertEqual([b["slug"] for b in svc2.list_library()], ["the_expanse"])
            res = svc2.search_catalog(in_library=True, cast="Steven Strait")
            self.assertEqual(res["total"], 1)
            ep_res = svc2.search_library_episodes("Dulcinea")
            self.assertEqual(ep_res["total"], 1)

    def test_episode_guide_cache_and_tvmaze_migration(self) -> None:
        from unittest import mock
        from xstream_util.tvmaze import fetch_show_episodes

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = CatalogDB(root / "catalog.db")
            tvmaze_dir = root / "tvmaze"
            tvmaze_dir.mkdir()
            (tvmaze_dir / "black_sails.json").write_text(
                json.dumps(
                    {
                        "id": 123,
                        "_embedded": {
                            "episodes": [
                                {"season": 1, "number": 1, "name": "I.", "runtime": 60, "summary": "Flint."}
                            ]
                        },
                    }
                ),
                encoding="utf-8",
            )

            db.backfill_library(root / "library", tvmaze_dir=tvmaze_dir)
            guide = db.get_episode_guide("black_sails", source="tvmaze")
            self.assertIsNotNone(guide)
            self.assertEqual(guide["external_show_id"], "123")
            self.assertEqual(guide["episodes"][0]["title"], "I.")

            # fetch_show_episodes hits episode_guide_cache without HTTP or JSON files
            with mock.patch("xstream_util.tvmaze.urllib.request.urlopen") as m_open:
                eps = fetch_show_episodes("black sails", cache_dir=None, slug="black_sails", catalog_db=db)
                self.assertEqual(m_open.call_count, 0)
                self.assertEqual(len(eps), 1)
                self.assertEqual(eps[0].title, "I.")

    def test_tvmaze_ratings_captured_and_rendered(self) -> None:
        from unittest import mock
        from xstream_util.config import ConnectionConfig
        from xstream_util.service import XstreamService
        from xstream_util.tvmaze import fetch_show_guide
        from xstream_util.web import create_app

        payload = {
            "id": 999,
            "rating": {"average": 8.4},
            "_embedded": {
                "episodes": [
                    {"season": 1, "number": 1, "name": "Dulcinea", "runtime": 45, "rating": {"average": 8.1}},
                    {"season": 1, "number": 2, "name": "The Big Empty", "runtime": 45, "rating": {"average": 8.7}},
                ]
            },
        }

        class _FakeResp:
            def __init__(self, body: bytes) -> None:
                self._body = body

            def read(self) -> bytes:
                return self._body

            def __enter__(self) -> _FakeResp:
                return self

            def __exit__(self, *args: object) -> None:
                return None

        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp) / "cache"
            svc = XstreamService(config=ConnectionConfig(provider="cache"), cache_dir=cache_dir)
            svc.catalog_db.upsert_library_item(
                content_type=ContentType.SERIES,
                slug="the_expanse",
                name="The Expanse",
            )

            with mock.patch(
                "xstream_util.tvmaze.urllib.request.urlopen",
                return_value=_FakeResp(json.dumps(payload).encode("utf-8")),
            ):
                guide = fetch_show_guide(
                    "the expanse", cache_dir=None, slug="the_expanse", catalog_db=svc.catalog_db
                )
            self.assertEqual(guide["rating"], "8.4")
            self.assertEqual(guide["episodes"][0].rating, "8.1")

            data = svc.get_library_series("the_expanse", season=1)
            self.assertEqual(data["average_rating"], "8.4")
            self.assertEqual(data["episodes"][0]["rating"], "8.1")

            app = create_app(svc)
            client = app.test_client()
            res = client.get("/api/shows/the_expanse/episodes?season=1")
            self.assertEqual(res.status_code, 200)
            payload = res.get_json()
            self.assertEqual(payload["episodes"][0]["rating"], "8.1")

            # Movie (VOD) rating from catalog/bookmark is returned on /api/movies/<slug>
            svc.catalog_db.replace_catalog(
                "cache",
                ContentType.VOD,
                [
                    ShowItem(
                        id="201",
                        name="Water For Elephants (2011)",
                        content_type=ContentType.VOD,
                        slug="water_for_elephants",
                        rating="6.928",
                    )
                ],
            )
            svc.catalog_db.upsert_library_item(
                content_type=ContentType.VOD,
                slug="water_for_elephants",
                name="Water For Elephants",
            )
            res_vod = client.get("/api/movies/water_for_elephants")
            self.assertEqual(res_vod.status_code, 200)
            self.assertEqual(res_vod.get_json()["rating"], "6.928")


if __name__ == "__main__":
    unittest.main()
