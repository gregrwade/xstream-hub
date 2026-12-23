"""Xtream Codes API client implementing StreamProvider using only Python stdlib."""

from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from .library import canonical_slug
from .models import (
    Category,
    ContentType,
    Episode,
    ShowItem,
    ShowMetadata,
    StreamLink,
)
from .provider import (
    AuthenticationError,
    NotFoundError,
    ProviderError,
    StreamProvider,
    register_provider,
)

logger = logging.getLogger("xstream_util.xtream")

DEFAULT_USER_AGENT = "xstream-util/0.1.0"

_CATEGORY_ACTIONS: dict[ContentType, str] = {
    ContentType.LIVE: "get_live_categories",
    ContentType.VOD: "get_vod_categories",
    ContentType.SERIES: "get_series_categories",
}

_LIST_ACTIONS: dict[ContentType, str] = {
    ContentType.LIVE: "get_live_streams",
    ContentType.VOD: "get_vod_streams",
    ContentType.SERIES: "get_series",
}


def _opt_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text if text else None


def _to_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _to_bool_flag(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in ("1", "true", "yes")


class XtreamClient(StreamProvider):
    """Xtream Codes player_api.php client."""

    def __init__(
        self,
        url: str,
        username: str,
        password: str,
        user_agent: str | None = None,
        timeout: int = 30,
        **_: Any,
    ) -> None:
        if not url or not username or not password:
            raise AuthenticationError("XtreamClient requires url, username, and password")
        self.base_url = url.rstrip("/")
        self.username = username
        self.password = password
        self.user_agent = user_agent or DEFAULT_USER_AGENT
        self.timeout = timeout

    def _request_json(self, action: str | None = None, **params: Any) -> Any:
        query: dict[str, Any] = {
            "username": self.username,
            "password": self.password,
        }
        if action:
            query["action"] = action
        for key, value in params.items():
            if value is not None:
                query[key] = value

        encoded = urllib.parse.urlencode(query)
        endpoint = f"{self.base_url}/player_api.php?{encoded}"
        request = urllib.request.Request(
            endpoint,
            headers={
                "User-Agent": self.user_agent,
                "Accept": "application/json",
            },
        )

        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            logger.info("[xtream] HTTP %s -> HTTP %d (%.1fms)", action or "auth", exc.code, elapsed_ms)
            if exc.code in (401, 403):
                raise AuthenticationError(f"Authentication failed (HTTP {exc.code})") from exc
            if exc.code == 404:
                raise NotFoundError(f"Endpoint not found: {endpoint}") from exc
            raise ProviderError(f"HTTP error {exc.code} from server: {exc.reason}") from exc
        except urllib.error.URLError as exc:
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            logger.info("[xtream] HTTP %s -> error after %.1fms: %s", action or "auth", elapsed_ms, exc.reason)
            raise ProviderError(f"Connection error: {exc.reason}") from exc

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        logger.info(
            "[xtream] HTTP %s -> %d bytes in %.1fms",
            action or "auth",
            len(raw),
            elapsed_ms,
        )

        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ProviderError(f"Invalid JSON response from server: {exc}") from exc

    def authenticate(self) -> dict[str, Any]:
        data = self._request_json()
        if not isinstance(data, dict):
            raise ProviderError("Unexpected authentication response format")
        user_info = data.get("user_info")
        if not isinstance(user_info, dict) or str(user_info.get("auth", 0)) != "1":
            raise AuthenticationError("Invalid Xtream credentials or inactive account")
        return data

    def get_categories(self, content_type: ContentType) -> list[Category]:
        action = _CATEGORY_ACTIONS[content_type]
        data = self._request_json(action)
        if not isinstance(data, list):
            return []
        return [
            Category(
                id=str(item.get("category_id", "")),
                name=str(item.get("category_name", "")),
                content_type=content_type,
                parent_id=_opt_str(item.get("parent_id")),
            )
            for item in data
            if isinstance(item, dict)
        ]

    def list_shows(
        self,
        content_type: ContentType,
        category: str | None = None,
        search: str | None = None,
    ) -> list[ShowItem]:
        action = _LIST_ACTIONS[content_type]
        cat_map = {c.id: c.name for c in self.get_categories(content_type)}
        params: dict[str, Any] = {}
        if category:
            matched_ids = [
                cid for cid, cname in cat_map.items() if cname.casefold() == category.strip().casefold()
            ]
            if len(matched_ids) == 1:
                params["category_id"] = matched_ids[0]
        data = self._request_json(action, **params)
        if not isinstance(data, list):
            raise ProviderError(
                f"Unexpected response for {action}: expected list, got {type(data).__name__}"
            )

        items: list[ShowItem] = []
        id_key = "series_id" if content_type == ContentType.SERIES else "stream_id"
        icon_key = "cover" if content_type == ContentType.SERIES else "stream_icon"
        added_key = "last_modified" if content_type == ContentType.SERIES else "added"
        cat_target = category.strip().casefold() if category else None

        for entry in data:
            if not isinstance(entry, dict):
                continue
            raw_cat_id = _opt_str(entry.get("category_id"))
            if not raw_cat_id and isinstance(entry.get("category_ids"), list) and entry["category_ids"]:
                raw_cat_id = _opt_str(entry["category_ids"][0])
            cat_name = cat_map.get(raw_cat_id) if raw_cat_id else None
            if cat_target and (not cat_name or cat_name.casefold() != cat_target):
                continue
            name = str(entry.get("name", ""))
            if search and search.lower() not in name.lower():
                continue
            items.append(
                ShowItem(
                    id=str(entry.get(id_key, "")),
                    name=name,
                    content_type=content_type,
                    category=cat_name,
                    slug=canonical_slug(name),
                    stream_icon=_opt_str(entry.get(icon_key)),
                    container_extension=_opt_str(entry.get("container_extension")),
                    rating=_opt_str(entry.get("rating")),
                    added=_opt_str(entry.get(added_key)),
                    plot=_opt_str(entry.get("plot")),
                    cast=_opt_str(entry.get("cast")),
                    director=_opt_str(entry.get("director")),
                    genre=_opt_str(entry.get("genre")),
                    release_date=_opt_str(entry.get("releaseDate") or entry.get("release_date")),
                    tmdb_id=_opt_str(entry.get("tmdb")),
                    is_adult=_to_bool_flag(entry.get("is_adult")),
                )
            )
        return items

    def get_metadata(self, content_type: ContentType, item_id: str) -> ShowMetadata:
        if content_type == ContentType.VOD:
            return self._get_vod_metadata(item_id)
        if content_type == ContentType.SERIES:
            return self._get_series_metadata(item_id)
        return self._get_live_metadata(item_id)

    def _get_live_metadata(self, stream_id: str) -> ShowMetadata:
        for item in self.list_shows(ContentType.LIVE):
            if item.id == str(stream_id):
                return ShowMetadata(
                    id=item.id,
                    name=item.name,
                    content_type=ContentType.LIVE,
                    cover_url=item.stream_icon,
                    container_extension=item.container_extension or "ts",
                )
        raise NotFoundError(f"Live stream {stream_id!r} not found")

    def _get_vod_metadata(self, vod_id: str) -> ShowMetadata:
        data = self._request_json("get_vod_info", vod_id=vod_id)
        if not isinstance(data, dict) or (not data.get("info") and not data.get("movie_data")):
            raise NotFoundError(f"VOD item {vod_id!r} not found")

        info = data.get("info") if isinstance(data.get("info"), dict) else {}
        movie_data = data.get("movie_data") if isinstance(data.get("movie_data"), dict) else {}

        return ShowMetadata(
            id=str(movie_data.get("stream_id") or vod_id),
            name=str(movie_data.get("name") or info.get("name") or ""),
            content_type=ContentType.VOD,
            plot=_opt_str(info.get("plot") or info.get("description")),
            cast=_opt_str(info.get("cast") or info.get("actors")),
            director=_opt_str(info.get("director")),
            genre=_opt_str(info.get("genre")),
            release_date=_opt_str(info.get("releasedate") or info.get("release_date")),
            rating=_opt_str(info.get("rating")),
            duration=_opt_str(info.get("duration_secs") or info.get("duration")),
            cover_url=_opt_str(info.get("movie_image") or info.get("cover_big")),
            container_extension=_opt_str(movie_data.get("container_extension")),
        )

    def _get_series_metadata(self, series_id: str) -> ShowMetadata:
        data = self._request_json("get_series_info", series_id=series_id)
        if not isinstance(data, dict) or (not data.get("info") and not data.get("episodes")):
            raise NotFoundError(f"Series {series_id!r} not found")

        info = data.get("info") if isinstance(data.get("info"), dict) else {}
        raw_episodes = data.get("episodes")
        episodes: list[Episode] = []

        if isinstance(raw_episodes, dict):
            for season_key, ep_list in raw_episodes.items():
                if not isinstance(ep_list, list):
                    continue
                for ep in ep_list:
                    if isinstance(ep, dict):
                        episodes.append(self._parse_episode(ep, _to_int(season_key)))
        elif isinstance(raw_episodes, list):
            for ep in raw_episodes:
                if isinstance(ep, dict):
                    episodes.append(self._parse_episode(ep, _to_int(ep.get("season"))))

        episodes.sort(key=lambda e: (e.season_num, e.episode_num))

        return ShowMetadata(
            id=str(series_id),
            name=str(info.get("name") or ""),
            content_type=ContentType.SERIES,
            plot=_opt_str(info.get("plot")),
            cast=_opt_str(info.get("cast")),
            director=_opt_str(info.get("director")),
            genre=_opt_str(info.get("genre")),
            release_date=_opt_str(info.get("releaseDate") or info.get("release_date")),
            rating=_opt_str(info.get("rating")),
            cover_url=_opt_str(info.get("cover")),
            episodes=episodes,
        )

    @staticmethod
    def _parse_episode(ep: dict[str, Any], default_season: int) -> Episode:
        ep_info = ep.get("info") if isinstance(ep.get("info"), dict) else {}
        return Episode(
            id=str(ep.get("id", "")),
            episode_num=_to_int(ep.get("episode_num")),
            season_num=_to_int(ep.get("season"), default=default_season),
            title=str(ep.get("title") or f"Episode {ep.get('episode_num', '')}"),
            container_extension=_opt_str(ep.get("container_extension")),
            duration=_opt_str(ep_info.get("duration_secs") or ep_info.get("duration")),
            plot=_opt_str(ep_info.get("plot")),
        )

    def build_stream_links_from_cache(
        self,
        content_type: ContentType,
        item_id: str,
        *,
        name: str | None = None,
        container_extension: str | None = None,
        episodes: list[Episode] | None = None,
        season: int | None = None,
        episode: int | None = None,
        ext: str | None = None,
    ) -> list[StreamLink] | None:
        """Build StreamLink entries from cached metadata without calling the provider."""
        if content_type == ContentType.VOD:
            resolved_ext = ext or container_extension
            if not resolved_ext:
                return None
            url = f"{self.base_url}/movie/{self.username}/{self.password}/{item_id}.{resolved_ext}"
            return [
                StreamLink(
                    id=str(item_id),
                    title=name or f"VOD {item_id}",
                    url=url,
                    content_type=ContentType.VOD,
                    container_extension=resolved_ext,
                    show_name=name or f"vod_{item_id}",
                )
            ]

        if content_type == ContentType.SERIES:
            if not episodes:
                return None
            matched = [
                ep
                for ep in episodes
                if (season is None or ep.season_num == season)
                and (episode is None or ep.episode_num == episode)
            ]
            if not matched:
                return None
            if not ext and any(not ep.container_extension for ep in matched):
                return None
            show_name = name or f"series_{item_id}"
            links: list[StreamLink] = []
            for ep in matched:
                resolved_ext = ext or ep.container_extension or "mp4"
                url = f"{self.base_url}/series/{self.username}/{self.password}/{ep.id}.{resolved_ext}"
                links.append(
                    StreamLink(
                        id=ep.id,
                        title=f"S{ep.season_num:02d}E{ep.episode_num:02d} - {ep.title}",
                        url=url,
                        content_type=ContentType.SERIES,
                        container_extension=resolved_ext,
                        show_name=show_name,
                        season_num=ep.season_num,
                        episode_num=ep.episode_num,
                    )
                )
            return links

        return None

    def get_stream_links(
        self,
        content_type: ContentType,
        item_id: str,
        season: int | None = None,
        episode: int | None = None,
        ext: str | None = None,
    ) -> list[StreamLink]:
        if content_type == ContentType.LIVE:
            resolved_ext = ext or "ts"
            url = f"{self.base_url}/live/{self.username}/{self.password}/{item_id}.{resolved_ext}"
            return [
                StreamLink(
                    id=str(item_id),
                    title=f"Live Stream {item_id}",
                    url=url,
                    content_type=ContentType.LIVE,
                    container_extension=resolved_ext,
                )
            ]

        if content_type == ContentType.VOD:
            meta = self._get_vod_metadata(item_id)
            resolved_ext = ext or meta.container_extension or "mp4"
            url = f"{self.base_url}/movie/{self.username}/{self.password}/{item_id}.{resolved_ext}"
            return [
                StreamLink(
                    id=meta.id,
                    title=meta.name or f"VOD {item_id}",
                    url=url,
                    content_type=ContentType.VOD,
                    container_extension=resolved_ext,
                    show_name=meta.name or f"vod_{item_id}",
                )
            ]

        meta = self._get_series_metadata(item_id)
        matched = [
            ep
            for ep in meta.episodes
            if (season is None or ep.season_num == season)
            and (episode is None or ep.episode_num == episode)
        ]
        if not matched:
            raise NotFoundError(
                f"No episodes found for series {item_id!r} (season={season}, episode={episode})"
            )

        links: list[StreamLink] = []
        show_name = meta.name or f"series_{item_id}"
        for ep in matched:
            resolved_ext = ext or ep.container_extension or "mp4"
            url = f"{self.base_url}/series/{self.username}/{self.password}/{ep.id}.{resolved_ext}"
            links.append(
                StreamLink(
                    id=ep.id,
                    title=f"S{ep.season_num:02d}E{ep.episode_num:02d} - {ep.title}",
                    url=url,
                    content_type=ContentType.SERIES,
                    container_extension=resolved_ext,
                    show_name=show_name,
                    season_num=ep.season_num,
                    episode_num=ep.episode_num,
                )
            )
        return links


register_provider("xtream", XtreamClient)
