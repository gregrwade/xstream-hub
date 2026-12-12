"""Zero-dependency TVMaze client with local JSON TTL caching."""

from __future__ import annotations

import json
import logging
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
                plot=ep.get("summary"),
            )
        )
    episodes.sort(key=lambda e: (e.season_num, e.episode_num))
    return episodes


def fetch_show_episodes(
    query: str,
    cache_dir: Path,
    slug: str,
    max_age: float = DEFAULT_TVMAZE_TTL,
    timeout: int = 10,
) -> list[Episode]:
    """Fetch canonical episodes for a show from TVMaze, caching under cache_dir/<slug>.json."""
    cache_file = cache_dir / f"{slug}.json"
    t0 = time.perf_counter()
    if cache_file.is_file():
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
                    return eps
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
            cache_dir.mkdir(parents=True, exist_ok=True)
            tmp = cache_file.with_suffix(".json.tmp")
            tmp.write_text('{"_not_found": true}\n', encoding="utf-8")
            tmp.replace(cache_file)
            return []
        if cache_file.is_file():
            try:
                cached = json.loads(cache_file.read_text(encoding="utf-8"))
                if isinstance(cached, dict):
                    return _parse_tvmaze_episodes(cached)
            except (OSError, json.JSONDecodeError):
                pass
        return []
    except (urllib.error.URLError, json.JSONDecodeError, TimeoutError, OSError) as exc:
        http_ms = (time.perf_counter() - t_http) * 1000.0
        logger.info("[tvmaze] HTTP %r -> error after %.1fms: %s", query, http_ms, exc)
        # Fallback to stale cache if available
        if cache_file.is_file():
            try:
                cached = json.loads(cache_file.read_text(encoding="utf-8"))
                if isinstance(cached, dict):
                    return _parse_tvmaze_episodes(cached)
            except (OSError, json.JSONDecodeError):
                pass
        return []

    if not isinstance(data, dict):
        return []

    cache_dir.mkdir(parents=True, exist_ok=True)
    tmp = cache_file.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    tmp.replace(cache_file)
    eps = _parse_tvmaze_episodes(data)
    logger.info(
        "[tvmaze] HTTP %r -> %d eps in %.1fms",
        query,
        len(eps),
        (time.perf_counter() - t_http) * 1000.0,
    )
    return eps
