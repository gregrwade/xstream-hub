"""Tests for query-time category/is_adult exclusion and PIN unlock endpoints."""

from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from xstream_util.catalog_db import CatalogDB  # noqa: E402
from xstream_util.config import ConnectionConfig  # noqa: E402
from xstream_util.models import Category, ContentType, ShowItem  # noqa: E402
from xstream_util.service import XstreamService  # noqa: E402
from xstream_util.web import create_app  # noqa: E402
from xstream_util.xtream import _to_bool_flag  # noqa: E402

HAS_FLASK = importlib.util.find_spec("flask") is not None


class _StaticProvider:
    def __init__(self) -> None:
        self._cats = {
            ContentType.LIVE: [
                Category(id="1", name="US News", content_type=ContentType.LIVE),
                Category(id="2", name="US | ADULT 18+", content_type=ContentType.LIVE),
            ],
            ContentType.VOD: [
                Category(id="10", name="Action Movies", content_type=ContentType.VOD),
                Category(id="11", name="XXX Movies", content_type=ContentType.VOD),
            ],
            ContentType.SERIES: [],
        }
        self._items = {
            ContentType.LIVE: [
                ShowItem(id="101", name="News HD", content_type=ContentType.LIVE, category="US News"),
                ShowItem(id="102", name="Late Night", content_type=ContentType.LIVE, category="US | ADULT 18+"),
                ShowItem(id="103", name="Flagged Channel", content_type=ContentType.LIVE, category="US News", is_adult=True),
            ],
            ContentType.VOD: [
                ShowItem(id="201", name="Space Action", content_type=ContentType.VOD, category="Action Movies", genre="Action"),
                ShowItem(id="202", name="Secret Tape", content_type=ContentType.VOD, category="XXX Movies", genre="Erotic"),
                ShowItem(id="203", name="Flagged Movie", content_type=ContentType.VOD, category="Action Movies", genre="Drama", is_adult=True),
            ],
            ContentType.SERIES: [],
        }

    def get_categories(self, content_type: ContentType) -> list[Category]:
        return list(self._cats[content_type])

    def list_shows(self, content_type: ContentType, category: str | None = None, search: str | None = None) -> list[ShowItem]:
        items = list(self._items[content_type])
        if category:
            items = [i for i in items if (i.category or "").lower() == category.lower()]
        if search:
            items = [i for i in items if search.lower() in i.name.lower()]
        return items


class TestCategoryExclusion(unittest.TestCase):
    def test_to_bool_flag_parsing(self) -> None:
        self.assertTrue(_to_bool_flag("1"))
        self.assertTrue(_to_bool_flag(1))
        self.assertTrue(_to_bool_flag(True))
        self.assertTrue(_to_bool_flag("true"))
        self.assertFalse(_to_bool_flag("0"))
        self.assertFalse(_to_bool_flag(0))
        self.assertFalse(_to_bool_flag(None))
        self.assertFalse(_to_bool_flag(""))

    def test_catalog_db_filters_excluded_categories_and_is_adult(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = CatalogDB(Path(tmp) / "catalog.db")
            db.replace_categories(
                "auto",
                ContentType.VOD,
                [
                    Category(id="10", name="Action Movies", content_type=ContentType.VOD),
                    Category(id="11", name="XXX Movies", content_type=ContentType.VOD),
                ],
            )
            db.replace_catalog(
                "auto",
                ContentType.VOD,
                [
                    ShowItem(id="1", name="Safe Movie", content_type=ContentType.VOD, category="Action Movies", genre="Action"),
                    ShowItem(id="2", name="Hidden Cat", content_type=ContentType.VOD, category="XXX Movies", genre="Erotic"),
                    ShowItem(id="3", name="Flagged Adult", content_type=ContentType.VOD, category="Action Movies", genre="Drama", is_adult=True),
                ],
            )

            # Unfiltered returns all 3 items.
            all_res = db.search_catalog(content_type=ContentType.VOD, provider="auto")
            self.assertEqual(all_res["total"], 3)

            # Filtered hides both XXX Movies and is_adult=True without deleting rows.
            filt_res = db.search_catalog(
                content_type=ContentType.VOD,
                provider="auto",
                exclude_categories={"xxx movies"},
                exclude_adult=True,
            )
            self.assertEqual([i["name"] for i in filt_res["items"]], ["Safe Movie"])

            # Facets exclude both category and genres of hidden items.
            cat_facets = db.list_facets(
                "categories",
                content_type=ContentType.VOD,
                provider="auto",
                exclude_categories={"xxx movies"},
                exclude_adult=True,
            )
            self.assertEqual([f["value"] for f in cat_facets["items"]], ["Action Movies"])

            genre_facets = db.list_facets(
                "genres",
                content_type=ContentType.VOD,
                provider="auto",
                exclude_categories={"xxx movies"},
                exclude_adult=True,
            )
            self.assertEqual([f["value"] for f in genre_facets["items"]], ["Action"])

            # Still stored in DB for instant unlock.
            self.assertEqual(db.search_catalog(content_type=ContentType.VOD, provider="auto")["total"], 3)

    @unittest.skipUnless(HAS_FLASK, "Flask is not installed")
    def test_web_filtering_enabled_and_library_unaffected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = ConnectionConfig(
                provider="auto",
                enable_category_exclusion=True,
                exclude_categories=("ADULT", "XXX", "18+"),
                exclude_adult_flag=True,
            )
            svc = XstreamService(config=cfg, cache_dir=tmp, provider=_StaticProvider())
            # Seed a bookmarked item in Library with an excluded category name.
            svc.catalog_db.upsert_library_item(
                content_type=ContentType.VOD,
                slug="secret_tape",
                name="Secret Tape",
                category="XXX Movies",
            )
            app = create_app(svc)
            client = app.test_client()

            live_cats = [c["name"] for c in client.get("/api/live/categories").get_json()["categories"]]
            self.assertIn("US News", live_cats)
            self.assertNotIn("US | ADULT 18+", live_cats)

            live_names = [i["name"] for i in client.get("/api/live").get_json()["items"]]
            self.assertEqual(live_names, ["News HD"])

            vod_names = [i["name"] for i in client.get("/api/search?type=movie").get_json()["items"]]
            self.assertEqual(vod_names, ["Space Action"])

            # Library stays unaffected even when filtering is enabled.
            lib_names = [i["name"] for i in client.get("/api/search?type=movie&in_library=true").get_json()["items"]]
            self.assertEqual(lib_names, ["Secret Tape"])

            # Unlock/PIN endpoints have been removed.
            self.assertEqual(client.get("/api/adult/status").status_code, 404)
            self.assertEqual(client.post("/api/adult/unlock", json={"pin": "1234"}).status_code, 404)
            self.assertEqual(client.post("/api/adult/lock").status_code, 404)

    @unittest.skipUnless(HAS_FLASK, "Flask is not installed")
    def test_disabled_exclusion_shows_everything(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = ConnectionConfig(
                provider="auto",
                enable_category_exclusion=False,
                exclude_categories=("ADULT", "XXX"),
                exclude_adult_flag=True,
            )
            svc = XstreamService(config=cfg, cache_dir=tmp, provider=_StaticProvider())
            app = create_app(svc)
            client = app.test_client()

            live_cats = [c["name"] for c in client.get("/api/live/categories").get_json()["categories"]]
            self.assertIn("US | ADULT 18+", live_cats)

            live_names = [i["name"] for i in client.get("/api/live").get_json()["items"]]
            self.assertEqual(set(live_names), {"News HD", "Late Night", "Flagged Channel"})

            vod_names = [i["name"] for i in client.get("/api/search?type=movie").get_json()["items"]]
            self.assertEqual(set(vod_names), {"Space Action", "Secret Tape", "Flagged Movie"})


if __name__ == "__main__":
    unittest.main()
