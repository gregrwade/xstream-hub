"""Offline StreamProvider backed by local normalized JSON cache files."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from .cache import (
    DEFAULT_CACHE_DIR,
    cache_filename_categories,
    cache_filename_list,
    cache_filename_metadata,
)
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
    CacheExpiredError,
    NotFoundError,
    ProviderError,
    StreamProvider,
    register_provider,
)


class LocalCacheProvider(StreamProvider):
    """StreamProvider that reads exclusively from local JSON cache files."""

    def __init__(
        self,
        cache_dir: str | Path | None = None,
        url: str | None = None,
        username: str | None = None,
        password: str | None = None,
        max_age: float | None = None,
        **_: Any,
    ) -> None:
        self.cache_dir = Path(cache_dir) if cache_dir is not None else DEFAULT_CACHE_DIR
        self.base_url = url.rstrip("/") if url else None
        self.username = username
        self.password = password
        self.max_age = max_age

    def _read_json(self, filename: str, max_age: float | None = None) -> Any:
        path = self.cache_dir / filename
        if not path.is_file():
            raise NotFoundError(f"Cache file not found: {path}")

        effective_max_age = self.max_age if max_age is None else max_age
        if effective_max_age is not None:
            age_seconds = time.time() - path.stat().st_mtime
            if age_seconds > effective_max_age:
                raise CacheExpiredError(
                    f"Cache file expired (age {age_seconds:.1f}s > max_age {effective_max_age}s): {path}"
                )

        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except OSError as exc:
            raise ProviderError(f"Unable to read cache file {path}: {exc}") from exc
        except json.JSONDecodeError as exc:
            raise ProviderError(f"Invalid JSON in cache file {path}: {exc}") from exc

    def _require_credentials(self) -> tuple[str, str, str]:
        if not self.base_url or not self.username or not self.password:
            raise AuthenticationError(
                "Generating stream links requires url, username, and password"
            )
        return self.base_url, self.username, self.password

    def authenticate(self) -> dict[str, Any]:
        if not self.cache_dir.is_dir():
            raise ProviderError(f"Cache directory does not exist: {self.cache_dir}")
        return {
            "user_info": {
                "username": self.username or "local",
                "auth": 1,
                "status": "Active",
            },
            "server_info": {
                "url": str(self.cache_dir),
            },
        }

    def get_categories(
        self,
        content_type: ContentType,
        max_age: float | None = None,
    ) -> list[Category]:
        data = self._read_json(cache_filename_categories(content_type), max_age=max_age)
        if not isinstance(data, list):
            raise ProviderError("Cached categories file must contain a JSON array")
        return [
            Category(
                id=str(entry.get("id", "")),
                name=str(entry.get("name", "")),
                content_type=ContentType(entry.get("content_type", content_type.value)),
                parent_id=entry.get("parent_id"),
            )
            for entry in data
            if isinstance(entry, dict)
        ]

    def list_shows(
        self,
        content_type: ContentType,
        category: str | None = None,
        search: str | None = None,
        max_age: float | None = None,
    ) -> list[ShowItem]:
        full_file = cache_filename_list(content_type)
        data: Any = None
        if (self.cache_dir / full_file).is_file():
            candidate = self._read_json(full_file, max_age=max_age)
            if isinstance(candidate, list) and (candidate or (category is None and search is None)):
                data = candidate
        if data is None:
            fallback_file = cache_filename_list(
                content_type,
                category=category,
                search=search,
            )
            data = self._read_json(fallback_file, max_age=max_age)

        if not isinstance(data, list):
            raise ProviderError("Cached list file must contain a JSON array")

        cat_target = category.strip().casefold() if category else None
        items: list[ShowItem] = []
        for entry in data:
            if not isinstance(entry, dict):
                continue
            item_cat = entry.get("category")
            if cat_target and (not item_cat or str(item_cat).strip().casefold() != cat_target):
                continue
            name = str(entry.get("name", ""))
            if search and search.lower() not in name.lower():
                continue
            items.append(
                ShowItem(
                    id=str(entry.get("id", "")),
                    name=name,
                    content_type=ContentType(entry.get("content_type", content_type.value)),
                    category=item_cat,
                    slug=str(entry.get("slug") or ""),
                    stream_icon=entry.get("stream_icon"),
                    container_extension=entry.get("container_extension"),
                    rating=entry.get("rating"),
                    added=entry.get("added"),
                    plot=entry.get("plot"),
                    cast=entry.get("cast"),
                    director=entry.get("director"),
                    genre=entry.get("genre"),
                    release_date=entry.get("release_date"),
                    tmdb_id=entry.get("tmdb_id"),
                )
            )
        return items

    def get_metadata(
        self,
        content_type: ContentType,
        item_id: str,
        max_age: float | None = None,
    ) -> ShowMetadata:
        data = self._read_json(cache_filename_metadata(content_type, item_id), max_age=max_age)
        if not isinstance(data, dict):
            raise ProviderError("Cached metadata file must contain a JSON object")

        raw_episodes = data.get("episodes") or []
        episodes = [
            Episode(
                id=str(ep.get("id", "")),
                episode_num=int(ep.get("episode_num", 0)),
                season_num=int(ep.get("season_num", 0)),
                title=str(ep.get("title", "")),
                container_extension=ep.get("container_extension"),
                duration=ep.get("duration"),
                plot=ep.get("plot"),
            )
            for ep in raw_episodes
            if isinstance(ep, dict)
        ]

        return ShowMetadata(
            id=str(data.get("id", item_id)),
            name=str(data.get("name", "")),
            content_type=ContentType(data.get("content_type", content_type.value)),
            plot=data.get("plot"),
            cast=data.get("cast"),
            director=data.get("director"),
            genre=data.get("genre"),
            release_date=data.get("release_date"),
            rating=data.get("rating"),
            duration=data.get("duration"),
            cover_url=data.get("cover_url"),
            container_extension=data.get("container_extension"),
            episodes=episodes,
        )

    def get_stream_links(
        self,
        content_type: ContentType,
        item_id: str,
        season: int | None = None,
        episode: int | None = None,
        ext: str | None = None,
    ) -> list[StreamLink]:
        base_url, username, password = self._require_credentials()

        if content_type == ContentType.LIVE:
            resolved_ext = ext or "ts"
            return [
                StreamLink(
                    id=str(item_id),
                    title=f"Live Stream {item_id}",
                    url=f"{base_url}/live/{username}/{password}/{item_id}.{resolved_ext}",
                    content_type=ContentType.LIVE,
                    container_extension=resolved_ext,
                )
            ]

        meta = self.get_metadata(content_type, item_id)
        if content_type == ContentType.VOD:
            resolved_ext = ext or meta.container_extension or "mp4"
            return [
                StreamLink(
                    id=meta.id,
                    title=meta.name or f"VOD {item_id}",
                    url=f"{base_url}/movie/{username}/{password}/{item_id}.{resolved_ext}",
                    content_type=ContentType.VOD,
                    container_extension=resolved_ext,
                    show_name=meta.name or f"vod_{item_id}",
                )
            ]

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

        show_name = meta.name or f"series_{item_id}"
        return [
            StreamLink(
                id=ep.id,
                title=f"S{ep.season_num:02d}E{ep.episode_num:02d} - {ep.title}",
                url=f"{base_url}/series/{username}/{password}/{ep.id}.{ext or ep.container_extension or 'mp4'}",
                content_type=ContentType.SERIES,
                container_extension=ext or ep.container_extension or "mp4",
                show_name=show_name,
                season_num=ep.season_num,
                episode_num=ep.episode_num,
            )
            for ep in matched
        ]


register_provider("cache", LocalCacheProvider)
