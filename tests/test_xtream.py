"""Unit and integration tests for XtreamClient and pluggable providers."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from xstream_util import (  # noqa: E402
    AuthenticationError,
    Category,
    ContentType,
    NotFoundError,
    ShowItem,
    ShowMetadata,
    StreamLink,
    StreamProvider,
    XtreamClient,
    get_provider,
    list_providers,
    register_provider,
)
from tests.mock_server import MockXtreamHandler, MockXtreamServer  # noqa: E402


class DummyProvider(StreamProvider):
    """Minimal alternate provider to verify pluggability."""

    def __init__(self, **_: object) -> None:
        pass

    def authenticate(self) -> dict[str, object]:
        return {"ok": True}

    def get_categories(self, content_type: ContentType) -> list[Category]:
        return [Category(id="d1", name="Dummy", content_type=content_type)]

    def list_shows(
        self,
        content_type: ContentType,
        category_id: str | None = None,
        search: str | None = None,
    ) -> list[ShowItem]:
        return [ShowItem(id="s1", name="Dummy Show", content_type=content_type)]

    def get_metadata(self, content_type: ContentType, item_id: str) -> ShowMetadata:
        return ShowMetadata(id=item_id, name="Dummy Show", content_type=content_type)

    def get_stream_links(
        self,
        content_type: ContentType,
        item_id: str,
        season: int | None = None,
        episode: int | None = None,
        ext: str | None = None,
    ) -> list[StreamLink]:
        return [
            StreamLink(
                id=item_id,
                title="Dummy",
                url=f"http://local/{item_id}",
                content_type=content_type,
            )
        ]


class TestXtreamClient(unittest.TestCase):
    server: MockXtreamServer

    @classmethod
    def setUpClass(cls) -> None:
        cls.server = MockXtreamServer()
        cls.server.__enter__()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.__exit__(None, None, None)

    def _client(self, user: str = "testuser", password: str = "testpass", ua: str | None = None) -> XtreamClient:
        return XtreamClient(
            url=self.server.url,
            username=user,
            password=password,
            user_agent=ua,
        )

    def test_authenticate_success_and_user_agent(self) -> None:
        client = self._client(ua="CustomAgent/2.0")
        info = client.authenticate()
        self.assertEqual(info["user_info"]["status"], "Active")
        self.assertEqual(MockXtreamHandler.last_user_agent, "CustomAgent/2.0")

    def test_authenticate_invalid_credentials(self) -> None:
        client = self._client(password="wrong")
        with self.assertRaises(AuthenticationError):
            client.authenticate()

    def test_categories_and_listings(self) -> None:
        client = self._client()
        cats = client.get_categories(ContentType.LIVE)
        self.assertEqual(len(cats), 1)
        self.assertEqual(cats[0].name, "News")

        live_all = client.list_shows(ContentType.LIVE)
        self.assertEqual(len(live_all), 2)

        live_filtered = client.list_shows(ContentType.LIVE, category="News")
        self.assertEqual([i.name for i in live_filtered], ["Local News HD"])

        live_search = client.list_shows(ContentType.LIVE, search="sports")
        self.assertEqual([i.id for i in live_search], ["102"])

    def test_vod_metadata_and_links(self) -> None:
        client = self._client()
        meta = client.get_metadata(ContentType.VOD, "201")
        self.assertEqual(meta.name, "The Matrix")
        self.assertEqual(meta.container_extension, "mkv")

        links = client.get_stream_links(ContentType.VOD, "201")
        self.assertEqual(len(links), 1)
        self.assertEqual(
            links[0].url,
            f"{self.server.url}/movie/testuser/testpass/201.mkv",
        )

        with self.assertRaises(NotFoundError):
            client.get_metadata(ContentType.VOD, "999")

    def test_series_metadata_sorting_and_links(self) -> None:
        client = self._client()
        meta = client.get_metadata(ContentType.SERIES, "301")
        self.assertEqual(meta.name, "The Expanse")
        self.assertEqual([(e.season_num, e.episode_num) for e in meta.episodes], [(1, 1), (1, 2), (2, 1)])

        s1_links = client.get_stream_links(ContentType.SERIES, "301", season=1)
        self.assertEqual(len(s1_links), 2)
        self.assertEqual(
            s1_links[0].url,
            f"{self.server.url}/series/testuser/testpass/30101.mp4",
        )

        ep_override = client.get_stream_links(ContentType.SERIES, "301", season=1, episode=2, ext="mp4")
        self.assertEqual(len(ep_override), 1)
        self.assertEqual(
            ep_override[0].url,
            f"{self.server.url}/series/testuser/testpass/30102.mp4",
        )

    def test_live_links(self) -> None:
        client = self._client()
        links = client.get_stream_links(ContentType.LIVE, "101", ext="m3u8")
        self.assertEqual(links[0].url, f"{self.server.url}/live/testuser/testpass/101.m3u8")

    def test_pluggable_provider_registry(self) -> None:
        self.assertIn("xtream", list_providers())
        register_provider("dummy", DummyProvider)
        provider = get_provider("dummy")
        self.assertIsInstance(provider, DummyProvider)
        self.assertEqual(provider.get_categories(ContentType.VOD)[0].name, "Dummy")

        with self.assertRaises(ValueError):
            get_provider("nonexistent-provider")


if __name__ == "__main__":
    unittest.main()
