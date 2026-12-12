"""Dynamic caching meta-provider delegating to LocalCacheProvider with XtreamClient fallback."""

from __future__ import annotations

from collections.abc import Callable
import logging
from pathlib import Path
import threading
import time
from typing import Any, TypeVar

from .cache import (
    DEFAULT_CACHE_DIR,
    cache_filename_categories,
    cache_filename_list,
    cache_filename_metadata,
    write_cache_json,
)
from .local_cache import LocalCacheProvider
from .models import Category, ContentType, ShowItem, ShowMetadata, StreamLink
from .provider import (
    CacheExpiredError,
    NotFoundError,
    StreamProvider,
    register_provider,
)
from .xtream import XtreamClient

DEFAULT_MAX_AGE = 86400.0
_T = TypeVar("_T")
logger = logging.getLogger("xstream_util.auto_cache")


class AutoCacheProvider(StreamProvider):
    """Meta-provider: serves fresh local cache, refreshing from remote on miss or expiry."""

    def __init__(
        self,
        url: str = "",
        username: str = "",
        password: str = "",
        user_agent: str | None = None,
        timeout: int = 30,
        cache_dir: str | Path | None = None,
        max_age: float = DEFAULT_MAX_AGE,
        remote_provider: StreamProvider | None = None,
        cache_provider: LocalCacheProvider | None = None,
        stale_while_revalidate: bool = True,
        **_: Any,
    ) -> None:
        self.cache_dir = Path(cache_dir) if cache_dir is not None else DEFAULT_CACHE_DIR
        self.max_age = max_age
        self.stale_while_revalidate = stale_while_revalidate
        self._refresh_lock = threading.Lock()
        self._refreshing: set[str] = set()
        self.cache = cache_provider or LocalCacheProvider(
            cache_dir=self.cache_dir,
            url=url,
            username=username,
            password=password,
            max_age=max_age,
        )
        self.remote = remote_provider or XtreamClient(
            url=url,
            username=username,
            password=password,
            user_agent=user_agent,
            timeout=timeout,
        )

    def _resolve_age(self, max_age: float | None) -> float:
        return self.max_age if max_age is None else max_age

    def _trigger_bg_refresh(
        self,
        cache_filename: str,
        remote_fn: Callable[[], _T],
        serialize: Callable[[_T], Any],
    ) -> None:
        with self._refresh_lock:
            if cache_filename in self._refreshing:
                return
            self._refreshing.add(cache_filename)

        def _worker() -> None:
            try:
                t_remote = time.perf_counter()
                result = remote_fn()
                remote_ms = (time.perf_counter() - t_remote) * 1000.0
                serialized = serialize(result)
                target_path = self.cache_dir / cache_filename
                if serialized == [] and target_path.is_file() and target_path.stat().st_size > 10:
                    logger.warning(
                        "[auto] bg_refresh %s returned empty list; keeping existing non-empty cache",
                        cache_filename,
                    )
                    return
                t_write = time.perf_counter()
                write_cache_json(self.cache_dir, cache_filename, serialized)
                write_ms = (time.perf_counter() - t_write) * 1000.0
                logger.info(
                    "[auto] bg_refresh %s -> remote=%.1fms write=%.1fms",
                    cache_filename,
                    remote_ms,
                    write_ms,
                )
            except Exception as exc:
                logger.warning("[auto] bg_refresh %s failed: %s", cache_filename, exc)
            finally:
                with self._refresh_lock:
                    self._refreshing.discard(cache_filename)

        thread = threading.Thread(
            target=_worker,
            name=f"auto-refresh-{cache_filename}",
            daemon=True,
        )
        thread.start()

    def _get_or_refresh(
        self,
        cache_fn: Callable[[float], _T],
        remote_fn: Callable[[], _T],
        cache_filename: str,
        serialize: Callable[[_T], Any],
        max_age: float | None,
    ) -> _T:
        effective_age = self._resolve_age(max_age)
        t0 = time.perf_counter()
        try:
            result = cache_fn(effective_age)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            logger.info("[auto] cache HIT %s (%.1fms)", cache_filename, elapsed_ms)
            return result
        except CacheExpiredError:
            if self.stale_while_revalidate and max_age is None:
                try:
                    stale_result = cache_fn(float("inf"))
                    elapsed_ms = (time.perf_counter() - t0) * 1000.0
                    logger.info(
                        "[auto] cache STALE %s (%.1fms) -> serving stale & refreshing in background",
                        cache_filename,
                        elapsed_ms,
                    )
                    self._trigger_bg_refresh(cache_filename, remote_fn, serialize)
                    return stale_result
                except (NotFoundError, CacheExpiredError):
                    pass
            reason = "expired"
        except NotFoundError:
            reason = "miss"

        t_remote = time.perf_counter()
        result = remote_fn()
        remote_ms = (time.perf_counter() - t_remote) * 1000.0
        t_write = time.perf_counter()
        write_cache_json(self.cache_dir, cache_filename, serialize(result))
        write_ms = (time.perf_counter() - t_write) * 1000.0
        logger.info(
            "[auto] cache %s %s -> remote=%.1fms write=%.1fms",
            reason,
            cache_filename,
            remote_ms,
            write_ms,
        )
        return result

    def authenticate(self) -> dict[str, Any]:
        return self.remote.authenticate()

    def get_categories(
        self,
        content_type: ContentType,
        max_age: float | None = None,
    ) -> list[Category]:
        return self._get_or_refresh(
            cache_fn=lambda age: self.cache.get_categories(content_type, max_age=age),
            remote_fn=lambda: self.remote.get_categories(content_type),
            cache_filename=cache_filename_categories(content_type),
            serialize=lambda cats: [c.to_dict() for c in cats],
            max_age=max_age,
        )

    def list_shows(
        self,
        content_type: ContentType,
        category_id: str | None = None,
        search: str | None = None,
        max_age: float | None = None,
    ) -> list[ShowItem]:
        if search and category_id is None:
            all_items = self.list_shows(
                content_type,
                category_id=None,
                search=None,
                max_age=max_age,
            )
            q = search.lower()
            return [item for item in all_items if q in item.name.lower()]

        return self._get_or_refresh(
            cache_fn=lambda age: self.cache.list_shows(
                content_type,
                category_id=category_id,
                search=search,
                max_age=age,
            ),
            remote_fn=lambda: self.remote.list_shows(
                content_type,
                category_id=category_id,
                search=search,
            ),
            cache_filename=cache_filename_list(
                content_type,
                category_id=category_id,
                search=search,
            ),
            serialize=lambda items: [i.to_dict() for i in items],
            max_age=max_age,
        )

    def get_metadata(
        self,
        content_type: ContentType,
        item_id: str,
        max_age: float | None = None,
    ) -> ShowMetadata:
        return self._get_or_refresh(
            cache_fn=lambda age: self.cache.get_metadata(
                content_type,
                item_id,
                max_age=age,
            ),
            remote_fn=lambda: self.remote.get_metadata(content_type, item_id),
            cache_filename=cache_filename_metadata(content_type, item_id),
            serialize=lambda meta: meta.to_dict(),
            max_age=max_age,
        )

    def get_stream_links(
        self,
        content_type: ContentType,
        item_id: str,
        season: int | None = None,
        episode: int | None = None,
        ext: str | None = None,
        max_age: float | None = None,
    ) -> list[StreamLink]:
        if content_type == ContentType.LIVE:
            return self.remote.get_stream_links(
                content_type,
                item_id,
                season=season,
                episode=episode,
                ext=ext,
            )

        # Ensure metadata is present and fresh in cache, then build links locally
        self.get_metadata(content_type, item_id, max_age=max_age)
        return self.cache.get_stream_links(
            content_type,
            item_id,
            season=season,
            episode=episode,
            ext=ext,
        )


register_provider("auto", AutoCacheProvider)
