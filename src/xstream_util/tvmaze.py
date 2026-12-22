"""Zero-dependency TVMaze client with local JSON TTL caching."""

from __future__ import annotations

import html
import json
import logging
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from .models import Episode

DEFAULT_TVMAZE_TTL = 86400.0  # 24 hours
DEFAULT_USER_AGENT = "xstream-util/0.1.0"
TVMAZE_SINGLESEARCH_URL = "https://api.tvmaze.com/singlesearch/shows"
logger = logging.getLogger("xstream_util.tvmaze")


def _extract_tvmaze_rating(obj: dict[str, Any]) -> str | None:
    rating = obj.get("rating")
    if isinstance(rating, dict):
        avg = rating.get("average")
        if avg is not None:
            return str(avg)
    return None


def _strip_html(text: str | None) -> str | None:
    if not text:
        return None
    cleaned = re.sub(r"<\s*br\s*/?\s*>", " ", text, flags=re.IGNORECASE)
    cleaned = re.sub(r"</\s*p\s*>\s*<\s*p[^>]*>", " ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"<[^>]+>", "", cleaned)
    cleaned = html.unescape(cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned or None


def _parse_tvmaze_episodes(data: dict[str, Any]) -> list[Episode]:
    embedded = data.get("_embedded")
    if not isinstance(embedded, dict):
        return []
    raw_episodes = embedded.get("episodes")
    if not isinstance(raw_episodes, list):
        return []

    episodes: list[Episode] = []
    for ep in raw_episodes:
        if not isinstance(ep, dict):
            continue
        season = ep.get("season")
        number = ep.get("number")
        if season is None or number is None:
            continue
        runtime = ep.get("runtime")
        episodes.append(
            Episode(
                id=str(ep.get("id", "")),
                episode_num=int(number),
                season_num=int(season),
                title=str(ep.get("name") or f"Episode {number}"),
                duration=f"{runtime}m" if runtime else None,
                plot=_strip_html(ep.get("summary")),
                rating=_extract_tvmaze_rating(ep),
            )
        )
    episodes.sort(key=lambda e: (e.season_num, e.episode_num))
    return episodes


def _episodes_from_guide(entry: dict[str, Any]) -> list[Episode]:
    if entry.get("not_found"):
        return []
    episodes: list[Episode] = []
    for ep in entry.get("episodes", []):
        if not isinstance(ep, dict):
            continue
        s_num = ep.get("season_num")
        e_num = ep.get("episode_num")
        if s_num is None or e_num is None:
            continue
        episodes.append(
            Episode(
                id="",
                episode_num=int(e_num),
                season_num=int(s_num),
                title=str(ep.get("title") or f"Episode {e_num}"),
                duration=ep.get("duration"),
                plot=_strip_html(ep.get("plot")),
                rating=str(ep["rating"]) if ep.get("rating") is not None else None,
            )
        )
    episodes.sort(key=lambda e: (e.season_num, e.episode_num))
    return episodes


def fetch_show_guide(
    query: str,
    cache_dir: Path | None,
    slug: str,
    max_age: float = DEFAULT_TVMAZE_TTL,
    timeout: int = 10,
    catalog_db: Any | None = None,
) -> dict[str, Any]:
    """Fetch show rating and canonical episodes from TVMaze, caching in catalog_db or cache_dir."""
    t0 = time.perf_counter()
    if catalog_db is not None:
        cached_guide = catalog_db.get_episode_guide(slug, source="tvmaze", max_age=max_age)
        if cached_guide is not None:
            eps = _episodes_from_guide(cached_guide)
            logger.info(
                "[tvmaze] db cache HIT %s (%d eps, %.1fms)",
                slug,
                len(eps),
                (time.perf_counter() - t0) * 1000.0,
            )
            return {"rating": cached_guide.get("rating"), "episodes": eps}

    cache_file = (cache_dir / f"{slug}.json") if cache_dir is not None else None
    if catalog_db is None and cache_file is not None and cache_file.is_file():
        age = time.time() - cache_file.stat().st_mtime
        if age <= max_age:
            try:
                cached = json.loads(cache_file.read_text(encoding="utf-8"))
                if isinstance(cached, dict):
                    eps = _parse_tvmaze_episodes(cached)
                    logger.info(
                        "[tvmaze] cache HIT %s (%d eps, %.1fms)",
                        slug,
                        len(eps),
                        (time.perf_counter() - t0) * 1000.0,
                    )
                    return {"rating": _extract_tvmaze_rating(cached), "episodes": eps}
            except (OSError, json.JSONDecodeError):
                pass

    params = urllib.parse.urlencode({"q": query, "embed": "episodes"})
    url = f"{TVMAZE_SINGLESEARCH_URL}?{params}"
    request = urllib.request.Request(
        url,
        headers={"User-Agent": DEFAULT_USER_AGENT, "Accept": "application/json"},
    )
    t_http = time.perf_counter()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", errors="replace")
        data = json.loads(raw)
    except urllib.error.HTTPError as exc:
        http_ms = (time.perf_counter() - t_http) * 1000.0
        logger.info("[tvmaze] HTTP %r -> %d (%.1fms)", query, exc.code, http_ms)
        if exc.code == 404:
            if catalog_db is not None:
                catalog_db.save_episode_guide(slug, [], source="tvmaze", not_found=True)
            elif cache_dir is not None and cache_file is not None:
                cache_dir.mkdir(parents=True, exist_ok=True)
                tmp = cache_file.with_suffix(".json.tmp")
                tmp.write_text('{"_not_found": true}\n', encoding="utf-8")
                tmp.replace(cache_file)
            return {"rating": None, "episodes": []}
        if catalog_db is not None:
            stale = catalog_db.get_episode_guide(slug, source="tvmaze", max_age=None)
            if stale is not None:
                return {"rating": stale.get("rating"), "episodes": _episodes_from_guide(stale)}
        elif cache_file is not None and cache_file.is_file():
            try:
                cached = json.loads(cache_file.read_text(encoding="utf-8"))
                if isinstance(cached, dict):
                    return {"rating": _extract_tvmaze_rating(cached), "episodes": _parse_tvmaze_episodes(cached)}
            except (OSError, json.JSONDecodeError):
                pass
        return {"rating": None, "episodes": []}
    except (urllib.error.URLError, json.JSONDecodeError, TimeoutError, OSError) as exc:
        http_ms = (time.perf_counter() - t_http) * 1000.0
        logger.info("[tvmaze] HTTP %r -> error after %.1fms: %s", query, http_ms, exc)
        if catalog_db is not None:
            stale = catalog_db.get_episode_guide(slug, source="tvmaze", max_age=None)
            if stale is not None:
                return {"rating": stale.get("rating"), "episodes": _episodes_from_guide(stale)}
        elif cache_file is not None and cache_file.is_file():
            try:
                cached = json.loads(cache_file.read_text(encoding="utf-8"))
                if isinstance(cached, dict):
                    return {"rating": _extract_tvmaze_rating(cached), "episodes": _parse_tvmaze_episodes(cached)}
            except (OSError, json.JSONDecodeError):
                pass
        return {"rating": None, "episodes": []}

    if not isinstance(data, dict):
        return {"rating": None, "episodes": []}

    show_rating = _extract_tvmaze_rating(data)
    eps = _parse_tvmaze_episodes(data)
    if catalog_db is not None:
        ext_id = str(data["id"]) if data.get("id") is not None else None
        catalog_db.save_episode_guide(
            slug,
            [
                {
                    "season_num": e.season_num,
                    "episode_num": e.episode_num,
                    "title": e.title,
                    "duration": e.duration,
                    "plot": e.plot,
                    "rating": e.rating,
                }
                for e in eps
            ],
            source="tvmaze",
            external_show_id=ext_id,
            rating=show_rating,
        )
    elif cache_dir is not None and cache_file is not None:
        cache_dir.mkdir(parents=True, exist_ok=True)
        tmp = cache_file.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        tmp.replace(cache_file)
    logger.info(
        "[tvmaze] HTTP %r -> %d eps in %.1fms",
        query,
        len(eps),
        (time.perf_counter() - t_http) * 1000.0,
    )
    return {"rating": show_rating, "episodes": eps}


def fetch_show_episodes(
    query: str,
    cache_dir: Path | None,
    slug: str,
    max_age: float = DEFAULT_TVMAZE_TTL,
    timeout: int = 10,
    catalog_db: Any | None = None,
) -> list[Episode]:
    """Fetch canonical episodes for a show from TVMaze, caching in catalog_db or cache_dir."""
    return list(
        fetch_show_guide(
            query=query,
            cache_dir=cache_dir,
            slug=slug,
            max_age=max_age,
            timeout=timeout,
            catalog_db=catalog_db,
        )["episodes"]
    )
