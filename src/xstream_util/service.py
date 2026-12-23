"""Shared application service layer and common logging for CLI and web UI."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hmac
import json
import logging
from logging.handlers import RotatingFileHandler
import re
import shlex
import threading
import time
from pathlib import Path
from typing import Any

from . import auto_cache as _auto_cache  # noqa: F401
from . import local_cache as _local_cache  # noqa: F401
from . import xtream as _xtream  # noqa: F401
from .auto_cache import AutoCacheProvider
from .cache import (
    DEFAULT_CACHE_DIR,
    cache_filename_categories,
    cache_filename_list,
    cache_filename_metadata,
    write_cache_json,
)
from .catalog_db import CatalogDB
from .config import ConnectionConfig, load_config, resolve_cache_dir
from .downloader import (
    DownloadResult,
    cancel_download_job,
    delete_download_job,
    dismiss_download_job,
    download_file,
    get_download_job,
    list_download_jobs,
    resolve_download_path,
    resume_download_job,
    start_async_download,
)
from .library import (
    _parent_show_slug,
    bookmark_from_orphan,
    bookmark_show,
    clean_display_title,
    delete_local_file_by_rel_path,
    delete_local_media,
    find_local_media,
    find_orphaned_media,
    get_bookmark,
    list_bookmarks,
    remove_bookmark as delete_bookmark,
)
from .link_registry import register_authorized_links, resolve_authorized_link
from .models import Category, ContentType, Episode, ShowItem, ShowMetadata, StreamLink
from .provider import NotFoundError, ProviderError, StreamProvider, get_provider
from .tvmaze import fetch_show_episodes

logger = logging.getLogger("xstream_util")


def configure_logging(
    level: int = logging.INFO,
    log_file: str | Path | None = None,
) -> logging.Logger:
    """Configure common console and optional file logging for CLI and web controllers."""
    formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    if not any(isinstance(h, logging.StreamHandler) and not isinstance(h, logging.FileHandler) for h in logger.handlers):
        handler = logging.StreamHandler()
        handler.setFormatter(formatter)
        logger.addHandler(handler)
    if log_file is not None:
        log_path = Path(log_file).resolve()
        already_attached = any(
            isinstance(h, logging.FileHandler) and Path(getattr(h, "baseFilename", "")).resolve() == log_path
            for h in logger.handlers
        )
        if not already_attached:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            file_handler = RotatingFileHandler(
                log_path,
                maxBytes=10 * 1024 * 1024,
                backupCount=3,
                encoding="utf-8",
            )
            file_handler.setFormatter(formatter)
            logger.addHandler(file_handler)
    logger.setLevel(level)
    return logger


class XstreamService:
    """Unified execution layer shared by the CLI and Flask web controller."""

    def __init__(
        self,
        config: ConnectionConfig,
        cache_dir: str | Path = DEFAULT_CACHE_DIR,
        provider: StreamProvider | None = None,
    ) -> None:
        self.config = config
        base_cache_dir = Path(cache_dir)
        self.base_cache_dir = base_cache_dir
        self.cache_dir = (
            base_cache_dir / config.profile if config.profile else base_cache_dir
        )
        self.downloads_state_dir = base_cache_dir / "downloads"
        self.media_dir = base_cache_dir / "media"
        self.library_dir = base_cache_dir / "library"
        self.library_seasons_dir = self.cache_dir / "library_seasons"
        self.library_vod_dir = self.cache_dir / "library_vod"
        self.tvmaze_dir = base_cache_dir / "tvmaze"
        self.link_registry_path = base_cache_dir / "authorized_links.json"
        self.provider_name = config.provider.strip().lower()
        self._use_db_cache = self.provider_name == "auto"
        target_provider = "xtream" if (provider is None and self._use_db_cache) else config.provider
        self.provider = provider or get_provider(
            target_provider,
            url=config.url or "",
            username=config.username or "",
            password=config.password or "",
            user_agent=config.user_agent,
            timeout=config.timeout,
            cache_dir=self.cache_dir,
            max_age=config.max_age,
        )
        self._should_write_cache = self.provider_name not in ("cache", "auto")
        self._skip_pattern = _compile_skip_pattern(config.skip_languages)
        self._bg_refresh_lock = threading.Lock()
        self._bg_refreshing: set[str] = set()
        self.catalog_db = CatalogDB(base_cache_dir / "catalog.db")
        seasons_dirs = [self.library_seasons_dir]
        if base_cache_dir.is_dir():
            for child in base_cache_dir.iterdir():
                if child.is_dir() and child.name not in ("library", "media", "downloads", "tvmaze"):
                    cand = child / "library_seasons"
                    if cand not in seasons_dirs:
                        seasons_dirs.append(cand)
        backfill = self.catalog_db.backfill_library(
            self.library_dir,
            seasons_dirs=seasons_dirs,
            tvmaze_dir=self.tvmaze_dir,
        )
        if any(backfill.values()):
            logger.info(
                "[%s] startup library backfill: bookmarks=%d enriched=%d episodes=%d",
                self.provider_name,
                backfill["bookmarks_imported"],
                backfill["enriched"],
                backfill["episodes_backfilled"],
            )

    def _is_skipped_text(self, text: str | None) -> bool:
        return bool(text and self._skip_pattern and self._skip_pattern.search(text))

    @property
    def adult_exclusion_enabled(self) -> bool:
        return bool(
            self.config.enable_category_exclusion
            and (self.config.exclude_categories or self.config.exclude_adult_flag)
        )

    def verify_unlock_pin(self, pin: str) -> bool:
        expected = str(self.config.unlock_pin or "")
        if not expected:
            return False
        return hmac.compare_digest(str(pin or ""), expected)

    def _is_excluded_category(self, category_name: str | None) -> bool:
        if not category_name or not self.config.enable_category_exclusion:
            return False
        lowered = category_name.lower()
        return any(pat.lower() in lowered for pat in self.config.exclude_categories if pat.strip())

    def _excluded_category_names(
        self,
        content_type: ContentType | None,
        *,
        include_excluded: bool,
    ) -> set[str]:
        if (
            include_excluded
            or not self.config.enable_category_exclusion
            or not self.config.exclude_categories
        ):
            return set()
        types = [content_type] if content_type is not None else [ContentType.SERIES, ContentType.VOD]
        excluded: set[str] = set()
        for ct in types:
            for row in self.catalog_db.get_categories(self.provider_name, ct):
                name = str(row.get("name") or "")
                if self._is_excluded_category(name):
                    excluded.add(name.lower())
            for name in self.catalog_db.get_distinct_item_categories(self.provider_name, ct):
                if self._is_excluded_category(name):
                    excluded.add(name.lower())
        return excluded

    def _should_exclude_adult_flag(self, *, include_excluded: bool) -> bool:
        return bool(
            not include_excluded
            and self.config.enable_category_exclusion
            and self.config.exclude_adult_flag
        )

    @classmethod
    def from_config(
        cls,
        config_path: str | Path | None = None,
        cli_overrides: dict[str, Any] | None = None,
        cache_dir: str | Path | None = None,
        data_dir: str | Path | None = None,
    ) -> XstreamService:
        cfg = load_config(
            config_path=config_path,
            cli_overrides=cli_overrides,
            data_dir=data_dir,
        )
        resolved_cache = resolve_cache_dir(
            cache_dir=cache_dir,
            data_dir=data_dir,
            default_cache_dir=DEFAULT_CACHE_DIR,
        )
        return cls(config=cfg, cache_dir=resolved_cache)

    def authenticate(self) -> dict[str, Any]:
        logger.info("[%s] authenticate", self.provider_name)
        return self.provider.authenticate()

    def _is_sync_expired(self, scope: str, ttl: float) -> bool:
        state = self.catalog_db.get_sync_state(self.provider_name, scope)
        if state is None:
            return True
        if ttl < 0:
            return False
        try:
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(str(state["synced_at"]))).total_seconds()
            return age > ttl
        except ValueError:
            return True

    def _refresh_categories_from_remote(self, content_type: ContentType) -> list[Category]:
        categories = self.provider.get_categories(content_type)
        self.catalog_db.replace_categories(self.provider_name, content_type, categories)
        return categories

    def _refresh_catalog_from_remote(self, content_type: ContentType) -> list[ShowItem]:
        items = self.provider.list_shows(content_type)
        if self._skip_pattern:
            items = [
                i for i in items
                if not self._is_skipped_text(i.name)
                and not self._is_skipped_text(i.category)
            ]
        self.catalog_db.replace_catalog(self.provider_name, content_type, items)
        return items

    def get_categories(
        self,
        content_type: ContentType,
        search: str | None = None,
        *,
        include_excluded: bool = False,
    ) -> list[Category]:
        if self._use_db_cache:
            scope = f"categories_{content_type.value}"
            state = self.catalog_db.get_sync_state(self.provider_name, scope)
            if state is not None:
                rows = self.catalog_db.get_categories(self.provider_name, content_type)
                categories = [
                    Category(
                        id=str(r["category_id"]),
                        name=str(r["name"]),
                        content_type=content_type,
                        parent_id=r.get("parent_id"),
                    )
                    for r in rows
                ]
                if self._is_sync_expired(scope, float(self.config.max_age)):
                    self._trigger_library_bg_refresh(
                        f"cat:{content_type.value}",
                        lambda ct=content_type: self._refresh_categories_from_remote(ct),
                    )
            else:
                categories = self._refresh_categories_from_remote(content_type)
        else:
            categories = self.provider.get_categories(content_type)
            if self._should_write_cache:
                write_cache_json(
                    self.cache_dir,
                    cache_filename_categories(content_type),
                    [c.to_dict() for c in categories],
                )
        if not any(c.id.lower() == "all" for c in categories):
            categories = [
                Category(id="all", name="ALL", content_type=content_type),
                *categories,
            ]
        if self._skip_pattern:
            categories = [
                c for c in categories
                if c.id.lower() == "all" or not self._is_skipped_text(c.name)
            ]
        if not include_excluded and self.config.enable_category_exclusion and self.config.exclude_categories:
            categories = [
                c for c in categories
                if c.id.lower() == "all" or not self._is_excluded_category(c.name)
            ]
        if search:
            q = search.lower()
            categories = [c for c in categories if q in c.name.lower()]
        logger.info(
            "[%s] get_categories type=%s search=%r -> %d",
            self.provider_name,
            content_type.value,
            search,
            len(categories),
        )
        return categories

    def list_shows(
        self,
        content_type: ContentType,
        category: str | None = None,
        search: str | None = None,
        *,
        include_excluded: bool = False,
    ) -> list[ShowItem]:
        effective_category = (
            None if (category and category.lower() == "all") else category
        )
        exclude_adult = self._should_exclude_adult_flag(include_excluded=include_excluded)
        if self._use_db_cache:
            scope = f"catalog_{content_type.value}"
            state = self.catalog_db.get_sync_state(self.provider_name, scope)
            if state is None:
                self._refresh_catalog_from_remote(content_type)
            elif self._is_sync_expired(scope, float(self.config.max_age)):
                self._trigger_library_bg_refresh(
                    f"list:{content_type.value}",
                    lambda ct=content_type: self._refresh_catalog_from_remote(ct),
                )
            excluded_cats = self._excluded_category_names(
                content_type, include_excluded=include_excluded
            )
            items = self.catalog_db.get_catalog_items(
                content_type=content_type,
                provider=self.provider_name,
                category=effective_category,
                search=search,
                exclude_categories=excluded_cats or None,
                exclude_adult=exclude_adult,
            )
            if self._skip_pattern:
                items = [
                    i for i in items
                    if not self._is_skipped_text(i.name)
                    and not self._is_skipped_text(i.category)
                ]
            if not include_excluded and self.config.enable_category_exclusion and self.config.exclude_categories:
                items = [
                    i for i in items
                    if not self._is_excluded_category(i.category)
                ]
        else:
            items = self.provider.list_shows(
                content_type,
                category=effective_category,
                search=search,
            )
            if self._should_write_cache:
                write_cache_json(
                    self.cache_dir,
                    cache_filename_list(
                        content_type,
                        category=effective_category,
                        search=search,
                    ),
                    [i.to_dict() for i in items],
                )
            if self._skip_pattern:
                items = [
                    i for i in items
                    if not self._is_skipped_text(i.name)
                    and not self._is_skipped_text(i.category)
                ]
            if effective_category is None and search is None:
                self.catalog_db.replace_catalog(self.provider_name, content_type, items)
            if not include_excluded and self.config.enable_category_exclusion:
                items = [
                    i for i in items
                    if not (exclude_adult and i.is_adult)
                    and not self._is_excluded_category(i.category)
                ]
        logger.info(
            "[%s] list_shows type=%s category=%r search=%r -> %d",
            self.provider_name,
            content_type.value,
            category,
            search,
            len(items),
        )
        return items

    def get_metadata(self, content_type: ContentType, item_id: str) -> ShowMetadata:
        if self._use_db_cache:
            cached_meta = self.catalog_db.get_cached_metadata(
                self.provider_name, content_type, item_id, max_age=None
            )
            if cached_meta is not None:
                if self.catalog_db.get_cached_metadata(
                    self.provider_name,
                    content_type,
                    item_id,
                    max_age=float(self.config.max_age),
                ) is None:
                    self._trigger_library_bg_refresh(
                        f"meta:{content_type.value}:{item_id}",
                        lambda ct=content_type, iid=item_id: self._fetch_and_store_metadata(ct, iid),
                    )
                logger.info(
                    "[%s] get_metadata type=%s id=%s -> %r",
                    self.provider_name,
                    content_type.value,
                    item_id,
                    cached_meta.name,
                )
                return cached_meta
            meta = self._fetch_and_store_metadata(content_type, item_id)
        else:
            meta = self._fetch_and_store_metadata(content_type, item_id)
        logger.info(
            "[%s] get_metadata type=%s id=%s -> %r",
            self.provider_name,
            content_type.value,
            item_id,
            meta.name,
        )
        return meta

    def _fetch_and_store_metadata(self, content_type: ContentType, item_id: str) -> ShowMetadata:
        meta = self.provider.get_metadata(content_type, item_id)
        if self._should_write_cache:
            write_cache_json(
                self.cache_dir,
                cache_filename_metadata(content_type, item_id),
                meta.to_dict(),
            )
        self.catalog_db.enrich_catalog_item(self.provider_name, content_type, item_id, meta)
        if content_type == ContentType.SERIES and meta.episodes:
            self.catalog_db.replace_provider_episodes(self.provider_name, item_id, meta.episodes)
        return meta

    def get_stream_links(
        self,
        content_type: ContentType,
        item_id: str,
        season: int | None = None,
        episode: int | None = None,
        ext: str | None = None,
    ) -> list[StreamLink]:
        links: list[StreamLink] | None = None
        if self._use_db_cache and hasattr(self.provider, "build_stream_links_from_cache"):
            cached_builder = self.provider.build_stream_links_from_cache
            if content_type == ContentType.VOD:
                rows = self.catalog_db.get_catalog_item_by_id_or_slug(
                    str(item_id), content_type=ContentType.VOD, provider=self.provider_name
                )
                row = next((r for r in rows if str(r.get("provider_item_id")) == str(item_id)), None)
                if row is not None:
                    links = cached_builder(
                        content_type,
                        str(item_id),
                        name=row.get("name"),
                        container_extension=row.get("container_extension"),
                        ext=ext,
                    )
            elif content_type == ContentType.SERIES:
                cached_eps = self.catalog_db.get_provider_episodes(self.provider_name, str(item_id))
                if cached_eps:
                    rows = self.catalog_db.get_catalog_item_by_id_or_slug(
                        str(item_id), content_type=ContentType.SERIES, provider=self.provider_name
                    )
                    row = next((r for r in rows if str(r.get("provider_item_id")) == str(item_id)), None)
                    links = cached_builder(
                        content_type,
                        str(item_id),
                        name=row.get("name") if row else None,
                        episodes=cached_eps,
                        season=season,
                        episode=episode,
                        ext=ext,
                    )

        from_cache = links is not None
        if links is None:
            links = self.provider.get_stream_links(
                content_type,
                item_id,
                season=season,
                episode=episode,
                ext=ext,
            )
        logger.info(
            "[%s] get_stream_links type=%s id=%s season=%r episode=%r cached=%s -> %d",
            self.provider_name,
            content_type.value,
            item_id,
            season,
            episode,
            from_cache,
            len(links),
        )
        return links

    def sync_cache(
        self,
        content_type: ContentType,
        category: str | None = None,
        search: str | None = None,
    ) -> dict[str, Any]:
        source = (
            self.provider.remote
            if isinstance(self.provider, AutoCacheProvider)
            else self.provider
        )
        categories = source.get_categories(content_type)
        write_cache_json(
            self.cache_dir,
            cache_filename_categories(content_type),
            [c.to_dict() for c in categories],
        )
        items = source.list_shows(
            content_type,
            category=category,
            search=search,
        )
        write_cache_json(
            self.cache_dir,
            cache_filename_list(
                content_type,
                category=category,
                search=search,
            ),
            [i.to_dict() for i in items],
        )
        if category is None and search is None:
            filtered = (
                [
                    i for i in items
                    if not self._is_skipped_text(i.name)
                    and not self._is_skipped_text(i.category)
                ]
                if self._skip_pattern
                else items
            )
            self.catalog_db.replace_catalog(self.provider_name, content_type, filtered)
        logger.info(
            "[%s] sync_cache type=%s categories=%d items=%d cache_dir=%s",
            self.provider_name,
            content_type.value,
            len(categories),
            len(items),
            self.cache_dir,
        )
        return {
            "type": content_type.value,
            "cache_dir": str(self.cache_dir),
            "categories": len(categories),
            "items": len(items),
        }

    def authorize_links(
        self,
        links: list[StreamLink],
        item_id: str | None = None,
    ) -> list[str]:
        return register_authorized_links(
            self.link_registry_path,
            links,
            filename_fn=build_download_filename,
            item_id=item_id,
        )

    def resolve_stream_target(self, token: str) -> dict[str, Any]:
        """Resolve an authorized link token to its upstream URL and user-agent."""
        tok = (token or "").strip()
        if not tok:
            raise ValueError("Missing stream token")
        entry = resolve_authorized_link(self.link_registry_path, tok)
        return {
            "token": tok,
            "url": str(entry["url"]),
            "content_type": entry.get("content_type"),
            "item_id": entry.get("item_id"),
            "season_num": entry.get("season_num"),
            "episode_num": entry.get("episode_num"),
            "slug_filename": entry.get("slug_filename"),
            "user_agent": self.config.user_agent,
        }

    def resolve_stream_duration_sec(self, target: dict[str, Any]) -> float | None:
        """Return cached duration in seconds for a remote VOD/series stream target (no network I/O)."""
        raw_type = str(target.get("content_type") or "").strip().lower()
        item_id = target.get("item_id")
        if raw_type == ContentType.LIVE.value or not item_id:
            return None

        if raw_type == ContentType.VOD.value:
            meta = self.catalog_db.get_cached_metadata(
                self.provider_name, ContentType.VOD, str(item_id), max_age=None
            )
            if meta and meta.duration:
                parsed = _parse_duration_seconds(meta.duration)
                if parsed is not None:
                    return parsed
            if self.provider_name != "cache":
                try:
                    fetched = self._fetch_and_store_metadata(ContentType.VOD, str(item_id))
                    if fetched.duration:
                        return _parse_duration_seconds(fetched.duration)
                except ProviderError:
                    pass
            return None

        if raw_type == ContentType.SERIES.value:
            season_num = target.get("season_num")
            episode_num = target.get("episode_num")
            if season_num is None or episode_num is None:
                return None
            try:
                s_num = int(season_num)
                e_num = int(episode_num)
            except (TypeError, ValueError):
                return None

            for ep in self.catalog_db.get_provider_episodes(self.provider_name, str(item_id)):
                if ep.season_num == s_num and ep.episode_num == e_num and ep.duration:
                    parsed = _parse_duration_seconds(ep.duration)
                    if parsed is not None:
                        return parsed

            slug_filename = str(target.get("slug_filename") or "")
            if slug_filename:
                show_slug, _ = _parent_show_slug(Path(slug_filename).stem)
                if show_slug:
                    for ep_row in self.catalog_db.list_library_episodes(show_slug, season_num=s_num):
                        if ep_row.get("episode_num") == e_num and ep_row.get("runtime"):
                            try:
                                runtime_min = float(ep_row["runtime"])
                                if runtime_min > 0:
                                    return runtime_min * 60.0
                            except (TypeError, ValueError):
                                pass
        return None

    def get_live_stream_details(self, item_id: str) -> dict[str, Any]:
        """Return live channel metadata and token-authorized stream/preview URLs."""
        meta = self.get_metadata(ContentType.LIVE, item_id)
        links = self.get_stream_links(ContentType.LIVE, item_id)
        tokens = self.authorize_links(links, item_id=item_id)
        streams = [
            {
                "title": link.title,
                "token": tok,
                "stream_url": f"/api/streams/{tok}",
                "preview_url": f"/preview?token={tok}",
            }
            for link, tok in zip(links, tokens)
        ]
        return {
            "id": meta.id or item_id,
            "name": meta.name,
            "content_type": ContentType.LIVE.value,
            "cover_url": meta.cover_url,
            "streams": streams,
        }

    def _fetch_download_metadata(self, entry: dict[str, Any]) -> dict[str, Any] | None:
        raw_type = entry.get("content_type")
        raw_id = entry.get("item_id")
        if not raw_type or not raw_id:
            return None
        try:
            ct = ContentType(raw_type)
            meta = self.get_metadata(ct, str(raw_id))
        except (ProviderError, ValueError):
            return None

        meta_dict = meta.to_dict()
        season_num = entry.get("season_num")
        episode_num = entry.get("episode_num")
        if ct == ContentType.SERIES and season_num is not None and episode_num is not None:
            matched_ep = next(
                (
                    ep
                    for ep in meta_dict.get("episodes", [])
                    if ep.get("season_num") == season_num and ep.get("episode_num") == episode_num
                ),
                None,
            )
            meta_dict.pop("episodes", None)
            if matched_ep is not None:
                meta_dict["episode"] = matched_ep
        return meta_dict

    def start_download(
        self,
        token: str,
        output: str | None = None,
    ) -> dict[str, Any]:
        entry = resolve_authorized_link(self.link_registry_path, token)
        stream_url = str(entry["url"])
        target_output = output or entry.get("slug_filename")
        dest_path = resolve_download_path(
            self.config.downloads_dir,
            target_output,
            fallback_url=stream_url,
        )
        metadata = self._fetch_download_metadata(entry)
        job = start_async_download(
            state_dir=self.downloads_state_dir,
            url=stream_url,
            dest_path=dest_path,
            user_agent=self.config.user_agent,
            timeout=self.config.timeout,
            metadata=metadata,
        )
        logger.info(
            "[%s] start_download link_token=%s job_token=%s path=%s pid=%s",
            self.provider_name,
            token,
            job["token"],
            job["path"],
            job["pid"],
        )
        return job

    def list_downloads(
        self,
        status: str | None = None,
        *,
        log: bool = True,
    ) -> list[dict[str, Any]]:
        jobs = list_download_jobs(self.downloads_state_dir)
        if status:
            target = status.strip().lower()
            jobs = [j for j in jobs if str(j.get("status", "")).lower() == target]
        if log:
            logger.info(
                "[%s] list_downloads status=%r -> %d",
                self.provider_name,
                status,
                len(jobs),
            )
        return jobs

    def get_download(self, token: str) -> dict[str, Any]:
        job = get_download_job(self.downloads_state_dir, token)
        logger.info(
            "[%s] get_download token=%s status=%s",
            self.provider_name,
            token,
            job.get("status"),
        )
        return job

    def cancel_download(self, token: str) -> dict[str, Any]:
        job = cancel_download_job(self.downloads_state_dir, token)
        logger.info(
            "[%s] cancel_download token=%s status=%s",
            self.provider_name,
            token,
            job.get("status"),
        )
        return job

    def resume_download(self, token: str) -> dict[str, Any]:
        job = resume_download_job(self.downloads_state_dir, token)
        logger.info(
            "[%s] resume_download old_token=%s new_token=%s path=%s",
            self.provider_name,
            token,
            job["token"],
            job["path"],
        )
        return job

    def delete_download_and_file(self, token: str) -> bool:
        job = get_download_job(self.downloads_state_dir, token)
        item_slug = Path(str(job.get("slug_filename") or "")).stem
        deleted_job = delete_download_job(self.downloads_state_dir, token)
        deleted_media = False
        if item_slug:
            deleted_media = delete_local_media(
                self.media_dir,
                Path(self.config.downloads_dir),
                item_slug,
            )
        logger.info(
            "[%s] delete_download_and_file token=%s slug=%s deleted_job=%s deleted_media=%s",
            self.provider_name,
            token,
            item_slug,
            deleted_job,
            deleted_media,
        )
        return deleted_job or deleted_media

    def dismiss_download(self, token: str) -> bool:
        dismissed = dismiss_download_job(self.downloads_state_dir, token)
        logger.info("[%s] dismiss_download token=%s dismissed=%s", self.provider_name, token, dismissed)
        return dismissed

    def download_stream(
        self,
        stream_url: str,
        output: str | None = None,
    ) -> DownloadResult:
        dest_path = resolve_download_path(
            self.config.downloads_dir,
            output,
            fallback_url=stream_url,
        )
        result = download_file(
            url=stream_url,
            dest_path=dest_path,
            user_agent=self.config.user_agent,
            timeout=self.config.timeout,
        )
        logger.info(
            "[%s] download_stream path=%s bytes_written=%d total_size=%d resumed=%s",
            self.provider_name,
            result.path,
            result.bytes_written,
            result.total_size,
            result.resumed,
        )
        return result

    # --- Virtual Media Library ---

    def bookmark_item(self, content_type: ContentType, item_id: str) -> dict[str, Any]:
        meta = self.get_metadata(content_type, item_id)
        slug = canonical_slug(meta.name or item_id)
        entry = bookmark_show(self.library_dir, meta, slug)
        cat_rows = self.catalog_db.get_catalog_item_by_id_or_slug(
            item_id, content_type=content_type, provider=self.provider_name
        )
        cat_name = cat_rows[0].get("category") if cat_rows else None
        tmdb_id = cat_rows[0].get("tmdb_id") if cat_rows else None
        self.catalog_db.upsert_library_item(
            content_type=content_type,
            slug=slug,
            name=clean_display_title(meta.name or slug),
            category=cat_name,
            plot=meta.plot,
            cast_text=meta.cast,
            director=meta.director,
            genre=meta.genre,
            release_date=meta.release_date,
            rating=meta.rating,
            cover_url=meta.cover_url,
            tmdb_id=tmdb_id,
        )
        if content_type == ContentType.SERIES and meta.episodes:
            self.catalog_db.replace_library_episodes(
                slug,
                [
                    {
                        "season_num": ep.season_num,
                        "episode_num": ep.episode_num,
                        "title": ep.title,
                        "plot": ep.plot,
                    }
                    for ep in meta.episodes
                ],
            )
        logger.info(
            "[%s] bookmark_item type=%s id=%s slug=%s",
            self.provider_name,
            content_type.value,
            item_id,
            slug,
        )
        return entry

    def remove_bookmark(self, slug: str) -> bool:
        removed = delete_bookmark(self.library_dir, slug)
        db_removed = self.catalog_db.remove_library_item(None, slug)
        self.catalog_db.delete_library_sources(slug)
        for cache_subdir in (self.library_seasons_dir, self.library_vod_dir):
            cache_file = cache_subdir / f"{slug}.json"
            if cache_file.is_file():
                cache_file.unlink()
        logger.info("[%s] remove_bookmark slug=%s removed=%s", self.provider_name, slug, removed or db_removed)
        return removed or db_removed

    def clear_non_media_caches(self) -> int:
        """Clear TVMaze, season/VOD metadata, and provider JSON caches; keep media/library/downloads."""
        removed = 0
        # 1. Clear tvmaze, library_seasons, library_vod directories
        dirs_to_clear: list[Path] = [self.tvmaze_dir, self.library_seasons_dir, self.library_vod_dir]
        if self.base_cache_dir.is_dir():
            for child in self.base_cache_dir.iterdir():
                if child.is_dir() and child.name not in ("library", "media", "downloads", "tvmaze"):
                    dirs_to_clear.extend([child / "library_seasons", child / "library_vod"])

        for d in dirs_to_clear:
            if not d.is_dir():
                continue
            for f in d.glob("*.json"):
                if f.is_file():
                    f.unlink()
                    removed += 1

        # 2. Clear provider cache files (categories_*, list_*, metadata_*) in cache_dir and profile dirs
        provider_cache_roots: list[Path] = [self.cache_dir]
        if self.base_cache_dir.is_dir():
            provider_cache_roots.append(self.base_cache_dir)
            for child in self.base_cache_dir.iterdir():
                if child.is_dir() and child.name not in ("library", "media", "downloads", "tvmaze"):
                    provider_cache_roots.append(child)

        seen_files: set[Path] = set()
        for root in provider_cache_roots:
            if not root.is_dir():
                continue
            for pattern in ("categories_*.json", "list_*.json", "metadata_*.json"):
                for f in root.glob(pattern):
                    if f.is_file() and f not in seen_files:
                        seen_files.add(f)
                        f.unlink()
                        removed += 1

        self.catalog_db.clear_catalog()
        logger.info("[%s] clear_non_media_caches -> removed %d files", self.provider_name, removed)
        return removed

    def get_library_bookmark(self, slug: str) -> dict[str, Any]:
        item = self.catalog_db.get_library_item(slug)
        if item is None:
            raise NotFoundError(f"Show {slug!r} is not in the Media Library")
        return item

    def is_bookmarked(self, slug: str) -> bool:
        return self.catalog_db.get_library_item(slug) is not None

    def list_library(self) -> list[dict[str, Any]]:
        bookmarks = self.catalog_db.list_library_items()
        local = find_local_media(self.media_dir, Path(self.config.downloads_dir))
        for entry in bookmarks:
            slug = str(entry["slug"])
            if entry.get("content_type") == ContentType.VOD.value:
                entry["local_count"] = 1 if slug in local else 0
            else:
                prefix = f"{slug}_s"
                entry["local_count"] = sum(1 for k in local if k.startswith(prefix))
        logger.info("[%s] list_library -> %d", self.provider_name, len(bookmarks))
        return bookmarks

    def list_orphaned_media(self) -> list[dict[str, Any]]:
        active_paths = {
            Path(str(job["path"]))
            for job in list_download_jobs(self.downloads_state_dir, include_dismissed=True)
            if job.get("status") in ("queued", "downloading", "paused") and job.get("path")
        }
        bookmarked_slugs = {str(b["slug"]) for b in self.catalog_db.list_library_items()}
        orphans = find_orphaned_media(
            self.library_dir,
            self.media_dir,
            Path(self.config.downloads_dir),
            exclude_paths=active_paths,
            bookmarked_slugs=bookmarked_slugs,
        )
        logger.info("[%s] list_orphaned_media -> %d", self.provider_name, len(orphans))
        return orphans

    def delete_media(self, item_slug: str) -> bool:
        deleted = delete_local_media(
            self.media_dir,
            Path(self.config.downloads_dir),
            item_slug,
        )
        logger.info("[%s] delete_media slug=%s deleted=%s", self.provider_name, item_slug, deleted)
        return deleted

    def delete_orphan_file(self, rel_path: str) -> bool:
        deleted = delete_local_file_by_rel_path(
            self.media_dir,
            Path(self.config.downloads_dir),
            rel_path,
        )
        logger.info("[%s] delete_orphan_file rel_path=%s deleted=%s", self.provider_name, rel_path, deleted)
        return deleted

    def bookmark_orphan(self, item_slug: str) -> dict[str, Any]:
        entry = bookmark_from_orphan(
            self.library_dir,
            self.media_dir,
            Path(self.config.downloads_dir),
            item_slug,
        )
        ct_val = str(entry.get("content_type") or ContentType.SERIES.value)
        ct = ContentType(ct_val) if ct_val in ("series", "vod", "live") else ContentType.SERIES
        self.catalog_db.upsert_library_item(
            content_type=ct,
            slug=str(entry["slug"]),
            name=str(entry.get("name") or entry["slug"]),
        )
        logger.info(
            "[%s] bookmark_orphan item_slug=%s show_slug=%s",
            self.provider_name,
            item_slug,
            entry["slug"],
        )
        return entry

    def bookmark_all_importable_orphans(self) -> int:
        orphans = self.list_orphaned_media()
        imported = 0
        for orphan in orphans:
            if not orphan.get("can_import"):
                continue
            rel_path = str(orphan.get("rel_path") or orphan.get("slug") or "")
            if not rel_path:
                continue
            try:
                self.bookmark_orphan(rel_path)
                imported += 1
            except (ProviderError, ValueError):
                continue
        logger.info("[%s] bookmark_all_importable_orphans -> imported %d", self.provider_name, imported)
        return imported

    def delete_all_invalid_orphans(self) -> int:
        orphans = self.list_orphaned_media()
        deleted = 0
        for orphan in orphans:
            if orphan.get("can_import"):
                continue
            rel_path = str(orphan.get("rel_path") or "")
            if not rel_path:
                continue
            try:
                if self.delete_orphan_file(rel_path):
                    deleted += 1
            except ValueError:
                continue
        logger.info("[%s] delete_all_invalid_orphans -> deleted %d", self.provider_name, deleted)
        return deleted

    def _trigger_library_bg_refresh(self, key: str, fn: Callable[[], Any]) -> None:
        with self._bg_refresh_lock:
            if key in self._bg_refreshing:
                return
            self._bg_refreshing.add(key)

        def _worker() -> None:
            try:
                fn()
            except Exception as exc:
                logger.warning("[%s] background refresh %s failed: %s", self.provider_name, key, exc)
            finally:
                with self._bg_refresh_lock:
                    self._bg_refreshing.discard(key)

        threading.Thread(target=_worker, name=f"lib-refresh-{key}", daemon=True).start()

    def refresh_expired_caches_async(self) -> threading.Thread | None:
        """Refresh existing expired provider and library caches in a background thread."""
        if self.provider_name != "auto":
            return None

        provider_ttl = float(self.config.max_age)
        expired_provider_tasks: list[tuple[str, Callable[[], Any]]] = []

        for ct in (ContentType.SERIES, ContentType.VOD):
            cat_scope = f"categories_{ct.value}"
            if self.catalog_db.get_sync_state(self.provider_name, cat_scope) is not None and self._is_sync_expired(cat_scope, provider_ttl):
                expired_provider_tasks.append(
                    (cat_scope, lambda c=ct: self._refresh_categories_from_remote(c))
                )
            cat_scope_list = f"catalog_{ct.value}"
            if self.catalog_db.get_sync_state(self.provider_name, cat_scope_list) is not None and self._is_sync_expired(cat_scope_list, provider_ttl):
                expired_provider_tasks.append(
                    (cat_scope_list, lambda c=ct: self._refresh_catalog_from_remote(c))
                )

        expired_sources = self.catalog_db.list_expired_library_sources(
            self.provider_name, max_age=86400.0
        )
        expired_series = [slug for ct_val, slug in expired_sources if ct_val == ContentType.SERIES.value]
        seen_series = set(expired_series)
        for lib_item in self.catalog_db.list_library_items(ContentType.SERIES):
            slug = str(lib_item["slug"])
            if slug not in seen_series and not self.catalog_db.list_library_episodes(slug):
                expired_series.append(slug)
                seen_series.add(slug)
        expired_vod = [slug for ct_val, slug in expired_sources if ct_val == ContentType.VOD.value]

        total_tasks = len(expired_provider_tasks) + len(expired_series) + len(expired_vod)
        if total_tasks == 0:
            logger.info("[%s] startup cache check: all existing caches are fresh", self.provider_name)
            return None

        def _worker() -> None:
            t0 = time.perf_counter()
            logger.info(
                "[%s] startup cache refresh: %d provider, %d series, %d vod expired",
                self.provider_name,
                len(expired_provider_tasks),
                len(expired_series),
                len(expired_vod),
            )
            for name, fn in expired_provider_tasks:
                try:
                    fn()
                except Exception as exc:
                    logger.warning("[%s] startup refresh %s failed: %s", self.provider_name, name, exc)
            for slug in expired_series:
                try:
                    self.get_library_series(slug, refresh=True)
                except Exception as exc:
                    logger.warning("[%s] startup refresh series=%s failed: %s", self.provider_name, slug, exc)
            for slug in expired_vod:
                try:
                    self.get_library_vod(slug, refresh=True)
                except Exception as exc:
                    logger.warning("[%s] startup refresh vod=%s failed: %s", self.provider_name, slug, exc)
            logger.info(
                "[%s] startup cache refresh finished %d items in %.1fms",
                self.provider_name,
                total_tasks,
                (time.perf_counter() - t0) * 1000.0,
            )

        thread = threading.Thread(target=_worker, name="xstream-startup-cache-refresh", daemon=True)
        thread.start()
        return thread

    def _load_cached_library_series(
        self,
        slug: str,
        max_age: float,
    ) -> tuple[
        dict[tuple[int, int], dict[str, Any]],
        list[dict[str, Any]],
        list[dict[str, Any]],
        bool,
    ] | None:
        loaded = self.catalog_db.get_library_sources(
            self.provider_name, ContentType.SERIES, slug, max_age=max_age
        )
        if loaded is None:
            return None
        data, is_expired = loaded
        if not isinstance(data, dict):
            return None
        raw_eps = data.get("episodes")
        raw_matches = data.get("iptv_matches")
        raw_links = data.get("iptv_links")
        if not isinstance(raw_eps, list) or not isinstance(raw_matches, list) or not isinstance(raw_links, list):
            return None
        ep_map: dict[tuple[int, int], dict[str, Any]] = {}
        for ep in raw_eps:
            if isinstance(ep, dict) and ep.get("season_num") is not None and ep.get("episode_num") is not None:
                key = (int(ep["season_num"]), int(ep["episode_num"]))
                ep_map[key] = ep
        return ep_map, raw_matches, raw_links, is_expired

    def _save_cached_library_series(
        self,
        slug: str,
        ep_map: dict[tuple[int, int], dict[str, Any]],
        iptv_matches: list[dict[str, Any]],
        iptv_links: list[dict[str, Any]],
    ) -> None:
        payload = {
            "episodes": [ep_map[k] for k in sorted(ep_map)],
            "iptv_matches": iptv_matches,
            "iptv_links": iptv_links,
        }
        self.catalog_db.save_library_sources(
            self.provider_name, ContentType.SERIES, slug, payload
        )

    def get_library_series(
        self,
        slug: str,
        season: int | None = None,
        *,
        refresh: bool = False,
        max_age: float = 86400.0,
    ) -> dict[str, Any]:
        t_total = time.perf_counter()
        bookmark = self.get_library_bookmark(slug)
        query = slug.replace("_", " ")
        t_local = time.perf_counter()
        local = find_local_media(self.media_dir, Path(self.config.downloads_dir))
        local_ms = (time.perf_counter() - t_local) * 1000.0

        t_cache = time.perf_counter()
        cached = None if refresh else self._load_cached_library_series(slug, max_age=max_age)
        cache_check_ms = (time.perf_counter() - t_cache) * 1000.0
        if cached is not None:
            ep_map, iptv_matches, raw_iptv_links, is_expired = cached
            if is_expired:
                logger.info(
                    "[%s] get_library_series slug=%s seasons_cache=STALE (%.1fms) local_scan=%.1fms -> serving stale & refreshing in background",
                    self.provider_name,
                    slug,
                    cache_check_ms,
                    local_ms,
                )
                self._trigger_library_bg_refresh(
                    f"series:{slug}",
                    lambda: self.get_library_series(slug, refresh=True),
                )
            else:
                logger.info(
                    "[%s] get_library_series slug=%s seasons_cache=HIT (%.1fms) local_scan=%.1fms",
                    self.provider_name,
                    slug,
                    cache_check_ms,
                    local_ms,
                )
        else:
            # 1 & 2. Fetch TVMaze episodes and IPTV show candidates in parallel
            def _fetch_tvmaze() -> tuple[list[Any], float]:
                t0 = time.perf_counter()
                eps = fetch_show_episodes(
                    query=query,
                    cache_dir=None,
                    slug=slug,
                    max_age=0.0 if refresh else 86400.0,
                    catalog_db=self.catalog_db,
                )
                return eps, (time.perf_counter() - t0) * 1000.0

            def _fetch_iptv_candidates() -> tuple[list[ShowItem], float]:
                t0 = time.perf_counter()
                try:
                    cands = self.list_shows(ContentType.SERIES, search=query)
                except ProviderError:
                    cands = []
                return cands, (time.perf_counter() - t0) * 1000.0

            with ThreadPoolExecutor(max_workers=2) as pool:
                tv_fut = pool.submit(_fetch_tvmaze)
                list_fut = pool.submit(_fetch_iptv_candidates)
                tvmaze_eps, tv_ms = tv_fut.result()
                candidates, list_ms = list_fut.result()

            ep_map = {}
            for ep in tvmaze_eps:
                ep_map[(ep.season_num, ep.episode_num)] = {
                    "season_num": ep.season_num,
                    "episode_num": ep.episode_num,
                    "title": ep.title,
                    "duration": ep.duration,
                    "rating": getattr(ep, "rating", None),
                }

            iptv_matches = []
            raw_iptv_links = []
            service_label = self.config.title or self.config.profile or self.provider_name

            seen_show_ids: set[str] = set()
            seen_ep_urls: dict[tuple[int, int], set[str]] = {}
            t_links_total = time.perf_counter()
            for show in candidates:
                if show.id in seen_show_ids or canonical_slug(show.name) != slug:
                    continue
                seen_show_ids.add(show.id)
                iptv_matches.append({"id": show.id, "name": show.name, "service": service_label})
                t_one = time.perf_counter()
                try:
                    links = self.get_stream_links(ContentType.SERIES, show.id)
                except ProviderError:
                    continue
                logger.info(
                    "[%s] get_library_series slug=%s iptv_match id=%s (%s) -> %d links in %.1fms",
                    self.provider_name,
                    slug,
                    show.id,
                    show.name,
                    len(links),
                    (time.perf_counter() - t_one) * 1000.0,
                )
                for lnk in links:
                    if lnk.season_num is None or lnk.episode_num is None:
                        continue
                    key = (lnk.season_num, lnk.episode_num)
                    if lnk.url in seen_ep_urls.setdefault(key, set()):
                        continue
                    seen_ep_urls[key].add(lnk.url)
                    if key not in ep_map:
                        ep_map[key] = {
                            "season_num": lnk.season_num,
                            "episode_num": lnk.episode_num,
                            "title": lnk.title,
                            "duration": None,
                        }
                    raw_iptv_links.append(
                        {
                            "service": service_label,
                            "show_id": show.id,
                            "show_name": show.name,
                            "link": lnk.to_dict(),
                        }
                    )
            links_ms = (time.perf_counter() - t_links_total) * 1000.0

            t_save = time.perf_counter()
            self._save_cached_library_series(slug, ep_map, iptv_matches, raw_iptv_links)
            self.catalog_db.replace_library_episodes(slug, list(ep_map.values()))
            save_ms = (time.perf_counter() - t_save) * 1000.0
            logger.info(
                "[%s] get_library_series slug=%s seasons_cache=%s tvmaze=%.1fms (%d eps) list_shows=%.1fms (%d cands) links=%.1fms (%d matches) save=%.1fms local_scan=%.1fms",
                self.provider_name,
                slug,
                "REFRESH" if refresh else "MISS",
                tv_ms,
                len(tvmaze_eps),
                list_ms,
                len(candidates),
                links_ms,
                len(iptv_matches),
                save_ms,
                local_ms,
            )

        # 3. Also include any locally downloaded episodes even if TVMaze/IPTV lacked them
        ep_re = re.compile(rf"^{re.escape(slug)}_s(\d{{2}})e(\d{{2}})$")
        for media_slug in local:
            m = ep_re.match(media_slug)
            if m:
                key = (int(m.group(1)), int(m.group(2)))
                if key not in ep_map:
                    ep_map[key] = {
                        "season_num": key[0],
                        "episode_num": key[1],
                        "title": f"Episode {key[1]}",
                        "duration": None,
                    }

        all_seasons = sorted({s for s, _ in ep_map})
        selected_season = season if season in all_seasons else (all_seasons[0] if all_seasons else None)

        # Authorize links only for the selected season to avoid unnecessary disk writes
        iptv_sources: dict[tuple[int, int], list[dict[str, Any]]] = {}
        season_link_items: list[tuple[tuple[int, int], dict[str, Any], StreamLink]] = []
        links_by_show: dict[str, list[StreamLink]] = {}
        for item in raw_iptv_links:
            ld = item.get("link")
            if not isinstance(ld, dict):
                continue
            s_num = ld.get("season_num")
            e_num = ld.get("episode_num")
            if s_num is None or e_num is None:
                continue
            if selected_season is not None and int(s_num) != selected_season:
                continue
            lnk = StreamLink(
                id=str(ld.get("id", "")),
                title=str(ld.get("title", "")),
                url=str(ld.get("url", "")),
                content_type=ContentType(str(ld.get("content_type", ContentType.SERIES.value))),
                container_extension=ld.get("container_extension"),
                show_name=ld.get("show_name"),
                season_num=int(s_num),
                episode_num=int(e_num),
            )
            show_id = str(item.get("show_id", ""))
            links_by_show.setdefault(show_id, []).append(lnk)
            season_link_items.append(((int(s_num), int(e_num)), item, lnk))

        t_auth = time.perf_counter()
        token_by_url: dict[tuple[str, str], str] = {}
        for show_id, show_links in links_by_show.items():
            tokens = self.authorize_links(show_links, item_id=show_id)
            for lnk, tok in zip(show_links, tokens):
                token_by_url[(show_id, lnk.url)] = tok
        auth_ms = (time.perf_counter() - t_auth) * 1000.0

        for key, item, lnk in season_link_items:
            show_id = str(item.get("show_id", ""))
            tok = token_by_url.get((show_id, lnk.url))
            if not tok:
                continue
            iptv_sources.setdefault(key, []).append(
                {
                    "service": item.get("service"),
                    "show_id": show_id,
                    "show_name": item.get("show_name"),
                    "token": tok,
                    "slug_filename": build_download_filename(lnk),
                }
            )

        episodes_out: list[dict[str, Any]] = []
        for (s_num, e_num) in sorted(ep_map):
            if selected_season is not None and s_num != selected_season:
                continue
            ep_slug = f"{slug}_s{s_num:02d}e{e_num:02d}"
            local_info = local.get(ep_slug)
            episodes_out.append(
                {
                    **ep_map[(s_num, e_num)],
                    "episode_slug": ep_slug,
                    "downloaded": local_info is not None,
                    "local": local_info,
                    "sources": iptv_sources.get((s_num, e_num), []),
                }
            )

        logger.info(
            "[%s] get_library_series slug=%s season=%r cached=%s authorize=%.1fms total=%.1fms -> %d seasons, %d episodes shown",
            self.provider_name,
            slug,
            selected_season,
            cached is not None,
            auth_ms,
            (time.perf_counter() - t_total) * 1000.0,
            len(all_seasons),
            len(episodes_out),
        )
        guide = self.catalog_db.get_episode_guide(slug, source="tvmaze", max_age=None)
        average_rating: str | None = guide.get("rating") if guide else None
        if not average_rating:
            ep_scores: list[float] = []
            for ep_val in ep_map.values():
                if ep_val.get("rating") is not None:
                    try:
                        ep_scores.append(float(ep_val["rating"]))
                    except (TypeError, ValueError):
                        pass
            if ep_scores:
                average_rating = f"{sum(ep_scores) / len(ep_scores):.1f}"
        if average_rating and average_rating != bookmark.get("rating"):
            self.catalog_db.upsert_library_item(
                content_type=ContentType.SERIES,
                slug=slug,
                name=str(bookmark.get("name") or slug),
                rating=average_rating,
            )
            bookmark["rating"] = average_rating
        elif not average_rating:
            average_rating = bookmark.get("rating")

        return {
            "bookmark": bookmark,
            "average_rating": average_rating,
            "seasons": all_seasons,
            "selected_season": selected_season,
            "episodes": episodes_out,
            "iptv_matches": iptv_matches,
        }

    def _load_cached_library_vod(
        self,
        slug: str,
        max_age: float,
    ) -> tuple[list[dict[str, Any]], bool] | None:
        loaded = self.catalog_db.get_library_sources(
            self.provider_name, ContentType.VOD, slug, max_age=max_age
        )
        if loaded is None:
            return None
        data, is_expired = loaded
        if not isinstance(data, dict) or not isinstance(data.get("vod_links"), list):
            return None
        return data["vod_links"], is_expired

    def _save_cached_library_vod(self, slug: str, vod_links: list[dict[str, Any]]) -> None:
        self.catalog_db.save_library_sources(
            self.provider_name, ContentType.VOD, slug, {"vod_links": vod_links}
        )

    def get_library_vod(
        self,
        slug: str,
        *,
        refresh: bool = False,
        max_age: float = 86400.0,
    ) -> dict[str, Any]:
        bookmark = self.get_library_bookmark(slug)
        if not bookmark.get("rating"):
            cat_matches = self.catalog_db.get_catalog_item_by_id_or_slug(
                slug, content_type=ContentType.VOD, provider=self.provider_name
            )
            for m in cat_matches:
                if m.get("rating"):
                    self.catalog_db.upsert_library_item(
                        content_type=ContentType.VOD,
                        slug=slug,
                        name=str(bookmark.get("name") or slug),
                        rating=str(m["rating"]),
                    )
                    bookmark["rating"] = str(m["rating"])
                    break
        query = slug.replace("_", " ")
        local = find_local_media(self.media_dir, Path(self.config.downloads_dir)).get(slug)
        service_label = self.config.title or self.config.profile or self.provider_name

        if local is not None and not refresh:
            return {
                "bookmark": bookmark,
                "downloaded": True,
                "local": local,
                "sources": [],
            }

        cached_vod = None if refresh else self._load_cached_library_vod(slug, max_age=max_age)
        if cached_vod is not None:
            raw_vod_links, is_expired = cached_vod
            if is_expired:
                self._trigger_library_bg_refresh(
                    f"vod:{slug}",
                    lambda: self.get_library_vod(slug, refresh=True),
                )
        else:
            raw_vod_links = None

        if raw_vod_links is None:
            raw_vod_links = []
            try:
                candidates = self.list_shows(ContentType.VOD, search=query)
            except ProviderError:
                candidates = []

            for item in candidates:
                if canonical_slug(item.name) != slug:
                    continue
                try:
                    links = self.get_stream_links(ContentType.VOD, item.id)
                except ProviderError:
                    continue
                for lnk in links:
                    raw_vod_links.append(
                        {
                            "service": service_label,
                            "item_id": item.id,
                            "name": item.name,
                            "link": lnk.to_dict(),
                        }
                    )
            self._save_cached_library_vod(slug, raw_vod_links)

        sources: list[dict[str, Any]] = []
        links_by_item: dict[str, list[StreamLink]] = {}
        vod_items: list[tuple[str, dict[str, Any], StreamLink]] = []
        for entry in raw_vod_links:
            ld = entry.get("link")
            if not isinstance(ld, dict):
                continue
            item_id = str(entry.get("item_id", ""))
            lnk = StreamLink(
                id=str(ld.get("id", "")),
                title=str(ld.get("title", "")),
                url=str(ld.get("url", "")),
                content_type=ContentType(str(ld.get("content_type", ContentType.VOD.value))),
                container_extension=ld.get("container_extension"),
                show_name=ld.get("show_name"),
                season_num=ld.get("season_num"),
                episode_num=ld.get("episode_num"),
            )
            links_by_item.setdefault(item_id, []).append(lnk)
            vod_items.append((item_id, entry, lnk))

        token_by_url: dict[tuple[str, str], str] = {}
        for item_id, item_links in links_by_item.items():
            tokens = self.authorize_links(item_links, item_id=item_id)
            for lnk, tok in zip(item_links, tokens):
                token_by_url[(item_id, lnk.url)] = tok

        for item_id, entry, lnk in vod_items:
            tok = token_by_url.get((item_id, lnk.url))
            if not tok:
                continue
            sources.append(
                {
                    "service": entry.get("service"),
                    "item_id": item_id,
                    "name": entry.get("name"),
                    "token": tok,
                    "slug_filename": build_download_filename(lnk),
                }
            )

        return {
            "bookmark": bookmark,
            "downloaded": local is not None,
            "local": local,
            "sources": sources,
        }

    # --- High-Level Search, Facets & Catalog API ---

    def _ensure_catalog_loaded(self, content_type: ContentType | None) -> None:
        types = [content_type] if content_type is not None else [ContentType.SERIES, ContentType.VOD]
        for ct in types:
            if self.catalog_db.get_sync_state(self.provider_name, f"catalog_{ct.value}") is None:
                try:
                    self.list_shows(ct)
                except ProviderError:
                    pass

    def search_catalog(
        self,
        *,
        q: str | None = None,
        content_type: ContentType | None = None,
        category: str | None = None,
        cast: str | None = None,
        plot: str | None = None,
        director: str | None = None,
        genre: str | None = None,
        year: int | None = None,
        released_from: str | None = None,
        released_to: str | None = None,
        in_library: bool = False,
        include_excluded: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        has_narrow_filter = any(
            v is not None and str(v).strip() != ""
            for v in (category, cast, plot, director, genre, year, released_from, released_to)
        )
        if q and len(q.strip()) < 2 and not has_narrow_filter and not in_library:
            raise ValueError("Search query 'q' must be at least 2 characters when no other filters are set")
        if not in_library:
            self._ensure_catalog_loaded(content_type)
        excluded_cats = (
            set()
            if in_library
            else self._excluded_category_names(content_type, include_excluded=include_excluded)
        )
        exclude_adult = (
            False
            if in_library
            else self._should_exclude_adult_flag(include_excluded=include_excluded)
        )
        result = self.catalog_db.search_catalog(
            q=q,
            content_type=content_type,
            category=category,
            cast=cast,
            plot=plot,
            director=director,
            genre=genre,
            year=year,
            released_from=released_from,
            released_to=released_to,
            in_library=in_library,
            provider=None if in_library else self.provider_name,
            exclude_categories=excluded_cats or None,
            exclude_adult=exclude_adult,
            limit=limit,
            offset=offset,
        )
        local = find_local_media(self.media_dir, Path(self.config.downloads_dir))
        for item in result["items"]:
            slug = str(item.get("slug") or "")
            if item.get("content_type") == ContentType.VOD.value:
                info = local.get(slug)
                item["local_count"] = 1 if info is not None else 0
                item["downloaded"] = info is not None
                item["rel_path"] = info.get("rel_path") if info else None
            else:
                prefix = f"{slug}_s"
                count = sum(1 for k in local if k.startswith(prefix)) if slug else 0
                item["local_count"] = count
                item["downloaded"] = count > 0
                item["rel_path"] = None
        logger.info(
            "[%s] search_catalog type=%s in_library=%s q=%r -> %d/%d",
            self.provider_name,
            content_type.value if content_type else "all",
            in_library,
            q,
            len(result["items"]),
            result["total"],
        )
        return result

    def list_facets(
        self,
        field: str,
        *,
        content_type: ContentType | None = None,
        in_library: bool = False,
        include_excluded: bool = False,
        q: str | None = None,
        sort: str = "count",
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        if not in_library:
            self._ensure_catalog_loaded(content_type)
        excluded_cats = (
            set()
            if in_library
            else self._excluded_category_names(content_type, include_excluded=include_excluded)
        )
        exclude_adult = (
            False
            if in_library
            else self._should_exclude_adult_flag(include_excluded=include_excluded)
        )
        return self.catalog_db.list_facets(
            field,
            content_type=content_type,
            in_library=in_library,
            q=q,
            sort=sort,
            limit=limit,
            offset=offset,
            provider=None if in_library else self.provider_name,
            exclude_categories=excluded_cats or None,
            exclude_adult=exclude_adult,
        )

    def available_facets(
        self,
        *,
        content_type: ContentType | None = None,
        in_library: bool = False,
        include_excluded: bool = False,
    ) -> list[str]:
        if not in_library:
            self._ensure_catalog_loaded(content_type)
        excluded_cats = (
            set()
            if in_library
            else self._excluded_category_names(content_type, include_excluded=include_excluded)
        )
        exclude_adult = (
            False
            if in_library
            else self._should_exclude_adult_flag(include_excluded=include_excluded)
        )
        return self.catalog_db.available_facets(
            content_type=content_type,
            in_library=in_library,
            provider=None if in_library else self.provider_name,
            exclude_categories=excluded_cats or None,
            exclude_adult=exclude_adult,
        )

    def search_library_episodes(
        self,
        q: str,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        if len(q.strip()) < 2:
            raise ValueError("Episode search query 'q' must be at least 2 characters")
        return self.catalog_db.search_library_episodes(q, limit=limit, offset=offset)

    def _collect_show_episodes(self, slug: str, item_id: str) -> list[dict[str, Any]]:
        ep_map: dict[tuple[int, int], dict[str, Any]] = {}

        lib_eps = self.catalog_db.list_library_episodes(slug)
        guide = self.catalog_db.get_episode_guide(slug, max_age=None)
        guide_eps = (
            guide.get("episodes", [])
            if (guide and not guide.get("not_found"))
            else []
        )
        # Seed from library_episodes first, then overlay cached TVMaze guide so
        # clean titles/plots/ratings and upcoming/unavailable episodes are never lost
        # after removing and re-bookmarking a show.
        for ep in (*lib_eps, *guide_eps):
            s_num = ep.get("season_num")
            e_num = ep.get("episode_num")
            if s_num is None or e_num is None:
                continue
            key = (int(s_num), int(e_num))
            existing = ep_map.get(key)
            if existing is None:
                ep_map[key] = {
                    "id": None,
                    "season_num": key[0],
                    "episode_num": key[1],
                    "title": ep.get("title") or f"Episode {key[1]}",
                    "container_extension": None,
                    "duration": ep.get("duration"),
                    "air_date": ep.get("air_date"),
                    "plot": ep.get("plot"),
                    "rating": ep.get("rating"),
                }
            else:
                if ep.get("title"):
                    existing["title"] = ep["title"]
                for field in ("duration", "air_date", "plot", "rating"):
                    if ep.get(field):
                        existing[field] = ep[field]

        if item_id and item_id != slug:
            prov_eps = self.catalog_db.get_provider_episodes(self.provider_name, item_id)
            if not prov_eps:
                try:
                    prov_eps = self.get_metadata(ContentType.SERIES, item_id).episodes
                except ProviderError:
                    prov_eps = []
            for ep in prov_eps:
                key = (int(ep.season_num), int(ep.episode_num))
                existing = ep_map.get(key)
                if existing is None:
                    ep_map[key] = ep.to_dict()
                else:
                    existing["id"] = ep.id
                    existing["container_extension"] = ep.container_extension
                    if not existing.get("duration") and ep.duration:
                        existing["duration"] = ep.duration
                    if not existing.get("plot") and ep.plot:
                        existing["plot"] = ep.plot

        local = find_local_media(self.media_dir, Path(self.config.downloads_dir))
        enriched: list[dict[str, Any]] = []
        for k in sorted(ep_map):
            ep = ep_map[k]
            ep_slug = f"{slug}_s{k[0]:02d}e{k[1]:02d}"
            local_info = local.get(ep_slug)
            ep["downloaded"] = local_info is not None
            ep["rel_path"] = local_info.get("rel_path") if local_info else None
            enriched.append(ep)
        return enriched

    def get_show_details(self, id_or_slug: str) -> dict[str, Any]:
        self._ensure_catalog_loaded(ContentType.SERIES)
        lib = self.catalog_db.get_library_item(id_or_slug, ContentType.SERIES)
        matches = self.catalog_db.get_catalog_item_by_id_or_slug(
            id_or_slug, content_type=ContentType.SERIES, provider=self.provider_name
        )
        if not matches and lib is None:
            meta = self.get_metadata(ContentType.SERIES, id_or_slug)
            eps = [e.to_dict() for e in meta.episodes]
            seasons = sorted({int(e.season_num) for e in meta.episodes})
            return {
                **meta.to_dict(),
                "slug": canonical_slug(meta.name or id_or_slug),
                "in_library": False,
                "seasons": seasons,
                "season_count": len(seasons),
                "episode_count": len(eps),
                "episodes": eps,
            }
        primary = matches[0] if matches else {}
        item_id = str(primary.get("provider_item_id") or "")
        if item_id and (not primary.get("plot") or not self.catalog_db.get_provider_episodes(self.provider_name, item_id)):
            try:
                meta = self.get_metadata(ContentType.SERIES, item_id)
                primary = self.catalog_db.get_catalog_item_by_id_or_slug(
                    item_id, content_type=ContentType.SERIES, provider=self.provider_name
                )[0]
                if lib is not None:
                    self.catalog_db.upsert_library_item(
                        content_type=ContentType.SERIES,
                        slug=str(lib["slug"]),
                        name=str(lib["name"]),
                        category=primary.get("category"),
                        plot=meta.plot,
                        cast_text=meta.cast,
                        director=meta.director,
                        genre=meta.genre,
                        release_date=meta.release_date,
                        rating=meta.rating,
                        cover_url=meta.cover_url,
                    )
            except ProviderError:
                pass
        base = dict(lib) if lib is not None else dict(primary)
        if "cast_text" in base:
            base["cast"] = base.pop("cast_text")
        slug = str(base.get("slug") or canonical_slug(str(base.get("name") or id_or_slug)))
        resolved_id = str(primary.get("provider_item_id") or slug or id_or_slug)
        all_eps = self._collect_show_episodes(slug, resolved_id)
        seasons = sorted({int(ep["season_num"]) for ep in all_eps if ep.get("season_num") is not None})
        base["id"] = resolved_id
        base["slug"] = slug
        base["in_library"] = lib is not None
        base["seasons"] = seasons
        base["season_count"] = len(seasons)
        base["episode_count"] = len(all_eps)
        local_count = sum(1 for ep in all_eps if ep.get("downloaded"))
        base["local_count"] = local_count
        base["downloaded"] = local_count > 0
        return base

    def get_show_episodes(self, id_or_slug: str, season: int | None = None) -> dict[str, Any]:
        details = self.get_show_details(id_or_slug)
        slug = str(details.get("slug") or id_or_slug)
        item_id = str(details.get("id") or "")
        all_eps = self._collect_show_episodes(slug, item_id)
        filtered = (
            [ep for ep in all_eps if int(ep["season_num"]) == int(season)]
            if season is not None
            else all_eps
        )
        return {
            "show": details,
            "season": season,
            "seasons": details["seasons"],
            "season_count": details["season_count"],
            "episode_count": len(filtered),
            "episodes": filtered,
        }

    def get_movie_details(self, id_or_slug: str) -> dict[str, Any]:
        self._ensure_catalog_loaded(ContentType.VOD)
        lib = self.catalog_db.get_library_item(id_or_slug, ContentType.VOD)
        matches = self.catalog_db.get_catalog_item_by_id_or_slug(
            id_or_slug, content_type=ContentType.VOD, provider=self.provider_name
        )
        if not matches and lib is None:
            meta = self.get_metadata(ContentType.VOD, id_or_slug)
            return {
                **meta.to_dict(),
                "slug": canonical_slug(meta.name or id_or_slug),
                "in_library": False,
            }
        primary = matches[0] if matches else {}
        item_id = str(primary.get("provider_item_id") or "")
        if item_id and not primary.get("plot"):
            try:
                meta = self.get_metadata(ContentType.VOD, item_id)
                primary = self.catalog_db.get_catalog_item_by_id_or_slug(
                    item_id, content_type=ContentType.VOD, provider=self.provider_name
                )[0]
                if lib is not None:
                    self.catalog_db.upsert_library_item(
                        content_type=ContentType.VOD,
                        slug=str(lib["slug"]),
                        name=str(lib["name"]),
                        category=primary.get("category"),
                        plot=meta.plot,
                        cast_text=meta.cast,
                        director=meta.director,
                        genre=meta.genre,
                        release_date=meta.release_date,
                        rating=meta.rating,
                        cover_url=meta.cover_url,
                    )
            except ProviderError:
                pass
        elif item_id and not primary.get("duration") and self.provider_name != "cache":
            # Backfill VOD duration in the background so opening Stream has the seek bar ready.
            self._trigger_library_bg_refresh(
                f"meta:vod:{item_id}",
                lambda iid=item_id: self._fetch_and_store_metadata(ContentType.VOD, iid),
            )
        base = dict(lib) if lib is not None else dict(primary)
        if "cast_text" in base:
            base["cast"] = base.pop("cast_text")
        if not base.get("rating") and primary.get("rating"):
            base["rating"] = primary["rating"]
        base["id"] = str(primary.get("provider_item_id") or base.get("slug") or id_or_slug)
        movie_slug = str(base.get("slug") or canonical_slug(str(base.get("name") or id_or_slug)))
        base["slug"] = movie_slug
        base["in_library"] = lib is not None
        local_info = find_local_media(self.media_dir, Path(self.config.downloads_dir)).get(movie_slug)
        base["downloaded"] = local_info is not None
        base["local_count"] = 1 if local_info is not None else 0
        base["rel_path"] = local_info.get("rel_path") if local_info else None
        return base


def _parse_duration_seconds(raw: Any) -> float | None:
    """Parse durations like '00:45:12', '45:30', '45 min', or seconds into float seconds."""
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        val = float(raw)
        return val if val > 0 else None
    text = str(raw).strip().lower()
    if not text:
        return None
    if ":" in text:
        parts = text.split(":")
        try:
            nums = [float(p) for p in parts]
        except ValueError:
            return None
        if len(nums) == 3:
            total = nums[0] * 3600.0 + nums[1] * 60.0 + nums[2]
        elif len(nums) == 2:
            total = nums[0] * 60.0 + nums[1]
        else:
            return None
        return total if total > 0 else None
    min_match = re.match(r"^(\d+(?:\.\d+)?)\s*(?:m|min|mins|minute|minutes)$", text)
    if min_match:
        val = float(min_match.group(1)) * 60.0
        return val if val > 0 else None
    sec_match = re.match(r"^(\d+(?:\.\d+)?)\s*(?:s|sec|secs|second|seconds)?$", text)
    if sec_match:
        val = float(sec_match.group(1))
        return val if val > 0 else None
    return None


def _compile_skip_pattern(skip_languages: tuple[str, ...]) -> re.Pattern[str] | None:
    """Compile a regex matching IPTV language prefixes/tags like 'FR -', '|FR|', '[FR]'."""
    codes = [re.escape(code.strip()) for code in skip_languages if code.strip()]
    if not codes:
        return None
    joined = "|".join(codes)
    return re.compile(rf"(?:^|[|\[(])\s*(?:{joined})\s*(?:[-:|\]\)]|$)", re.IGNORECASE)


def _sanitize_name(name: str) -> str:
    """Convert a show or stream title into lowercase underscore-separated words."""
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "stream"


def canonical_slug(name: str) -> str:
    """Normalize a show/movie title into a durable canonical slug (stripping source/quality/year)."""
    return _sanitize_name(clean_display_title(name))


def build_link_slug(link: StreamLink) -> str:
    """Build format-independent canonical slug like the_expanse_s01e01."""
    base = canonical_slug(link.show_name or link.title or link.id)
    if link.season_num is not None and link.episode_num is not None:
        return f"{base}_s{link.season_num:02d}e{link.episode_num:02d}"
    return base


def build_download_filename(link: StreamLink) -> str:
    """Build canonical slug filename like the_expanse_s01e01.mkv from a StreamLink."""
    slug = build_link_slug(link)
    ext = (link.container_extension or "mp4").lstrip(".")
    return f"{slug}.{ext}"
