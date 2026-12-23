"""SQLite-backed local catalog, facets, and provider-independent Media Library."""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .library import canonical_slug
from .models import ContentType, Episode, ShowItem, ShowMetadata

FACET_FIELDS = ("categories", "genres", "directors", "cast", "years")
_YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")
_FTS_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _extract_year(release_date: str | None, name: str | None = None) -> int | None:
    if release_date:
        m = _YEAR_RE.search(release_date)
        if m:
            return int(m.group(1))
    if name:
        matches = _YEAR_RE.findall(name)
        if matches:
            return int(matches[-1])
    return None


def _split_multi_values(raw: str | None, *, split_slash: bool = False) -> list[str]:
    if not raw:
        return []
    pattern = r"[,/]" if split_slash else r","
    seen: set[str] = set()
    values: list[str] = []
    for part in re.split(pattern, raw):
        val = " ".join(part.split()).strip()
        if not val:
            continue
        key = val.casefold()
        if key in seen:
            continue
        seen.add(key)
        values.append(val)
    return values


def _item_facets_from_values(
    *,
    category: str | None,
    genre: str | None,
    director: str | None,
    cast_text: str | None,
    year: int | None,
) -> list[tuple[str, str]]:
    facets: list[tuple[str, str]] = []
    if category and category.strip():
        facets.append(("categories", category.strip()))
    for g in _split_multi_values(genre, split_slash=True):
        facets.append(("genres", g))
    for d in _split_multi_values(director, split_slash=False):
        facets.append(("directors", d))
    for c in _split_multi_values(cast_text, split_slash=False):
        facets.append(("cast", c))
    if year is not None:
        facets.append(("years", str(year)))
    return facets


def _fts_query(raw_q: str) -> str | None:
    tokens = _FTS_TOKEN_RE.findall(raw_q.strip())
    if not tokens:
        return None
    return " AND ".join(f'"{tok}"*' for tok in tokens)


class CatalogDB:
    """Thread-safe SQLite store (WAL mode) for catalog, facets, and library data."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS catalog_items (
                    provider TEXT NOT NULL,
                    content_type TEXT NOT NULL,
                    provider_item_id TEXT NOT NULL,
                    slug TEXT NOT NULL,
                    name TEXT NOT NULL,
                    category TEXT,
                    plot TEXT,
                    cast_text TEXT,
                    director TEXT,
                    genre TEXT,
                    release_date TEXT,
                    year INTEGER,
                    rating TEXT,
                    cover_url TEXT,
                    container_extension TEXT,
                    tmdb_id TEXT,
                    added TEXT,
                    is_adult INTEGER NOT NULL DEFAULT 0,
                    duration TEXT,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (provider, content_type, provider_item_id)
                );

                CREATE INDEX IF NOT EXISTS idx_catalog_type_slug
                    ON catalog_items (content_type, slug);
                CREATE INDEX IF NOT EXISTS idx_catalog_type_category
                    ON catalog_items (content_type, category);
                CREATE INDEX IF NOT EXISTS idx_catalog_year
                    ON catalog_items (year);
                CREATE INDEX IF NOT EXISTS idx_catalog_name
                    ON catalog_items (name);

                CREATE TABLE IF NOT EXISTS catalog_facets (
                    provider TEXT NOT NULL,
                    content_type TEXT NOT NULL,
                    provider_item_id TEXT NOT NULL,
                    field TEXT NOT NULL,
                    value TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_facets_lookup
                    ON catalog_facets (field, content_type, value);
                CREATE INDEX IF NOT EXISTS idx_facets_item
                    ON catalog_facets (provider, content_type, provider_item_id);

                CREATE VIRTUAL TABLE IF NOT EXISTS catalog_fts USING fts5(
                    provider UNINDEXED,
                    content_type UNINDEXED,
                    provider_item_id UNINDEXED,
                    name,
                    cast_text,
                    plot,
                    director,
                    genre
                );

                CREATE TABLE IF NOT EXISTS library_items (
                    content_type TEXT NOT NULL,
                    slug TEXT NOT NULL,
                    name TEXT NOT NULL,
                    category TEXT,
                    plot TEXT,
                    cast_text TEXT,
                    director TEXT,
                    genre TEXT,
                    release_date TEXT,
                    year INTEGER,
                    rating TEXT,
                    cover_url TEXT,
                    tmdb_id TEXT,
                    tvmaze_id TEXT,
                    added_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (content_type, slug)
                );

                CREATE TABLE IF NOT EXISTS library_episodes (
                    slug TEXT NOT NULL,
                    season_num INTEGER NOT NULL,
                    episode_num INTEGER NOT NULL,
                    title TEXT NOT NULL,
                    air_date TEXT,
                    runtime INTEGER,
                    plot TEXT,
                    rating TEXT,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (slug, season_num, episode_num)
                );

                CREATE INDEX IF NOT EXISTS idx_library_ep_title
                    ON library_episodes (title);

                CREATE TABLE IF NOT EXISTS provider_episodes (
                    provider TEXT NOT NULL,
                    series_id TEXT NOT NULL,
                    season_num INTEGER NOT NULL,
                    episode_num INTEGER NOT NULL,
                    episode_id TEXT NOT NULL,
                    title TEXT,
                    container_extension TEXT,
                    duration TEXT,
                    plot TEXT,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (provider, series_id, season_num, episode_num)
                );

                CREATE TABLE IF NOT EXISTS sync_state (
                    provider TEXT NOT NULL,
                    scope TEXT NOT NULL,
                    synced_at TEXT NOT NULL,
                    item_count INTEGER NOT NULL DEFAULT 0,
                    error TEXT,
                    PRIMARY KEY (provider, scope)
                );

                CREATE TABLE IF NOT EXISTS catalog_categories (
                    provider TEXT NOT NULL,
                    content_type TEXT NOT NULL,
                    category_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    parent_id TEXT,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (provider, content_type, category_id, name)
                );

                CREATE TABLE IF NOT EXISTS library_sources_cache (
                    provider TEXT NOT NULL,
                    content_type TEXT NOT NULL,
                    slug TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (provider, content_type, slug)
                );

                CREATE TABLE IF NOT EXISTS episode_guide_cache (
                    slug TEXT NOT NULL,
                    source TEXT NOT NULL,
                    external_show_id TEXT,
                    rating TEXT,
                    not_found INTEGER NOT NULL DEFAULT 0,
                    episodes_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (slug, source)
                );
                """
            )
            for tbl in ("library_episodes", "episode_guide_cache"):
                cols = {
                    str(r["name"])
                    for r in conn.execute(f"PRAGMA table_info({tbl})").fetchall()
                }
                if "rating" not in cols:
                    conn.execute(f"ALTER TABLE {tbl} ADD COLUMN rating TEXT")
            cat_cols = {
                str(r["name"])
                for r in conn.execute("PRAGMA table_info(catalog_items)").fetchall()
            }
            if "is_adult" not in cat_cols:
                conn.execute(
                    "ALTER TABLE catalog_items ADD COLUMN is_adult INTEGER NOT NULL DEFAULT 0"
                )
            if "duration" not in cat_cols:
                conn.execute(
                    "ALTER TABLE catalog_items ADD COLUMN duration TEXT"
                )

    def get_sync_state(self, provider: str, scope: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT provider, scope, synced_at, item_count, error FROM sync_state WHERE provider = ? AND scope = ?",
                (provider, scope),
            ).fetchone()
            return dict(row) if row is not None else None

    def set_sync_state(
        self,
        provider: str,
        scope: str,
        item_count: int,
        error: str | None = None,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO sync_state (provider, scope, synced_at, item_count, error)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(provider, scope) DO UPDATE SET
                    synced_at = excluded.synced_at,
                    item_count = excluded.item_count,
                    error = excluded.error
                """,
                (provider, scope, _utc_now_iso(), item_count, error),
            )

    def clear_catalog(self, provider: str | None = None) -> None:
        with self._connect() as conn:
            if provider:
                conn.execute("DELETE FROM catalog_items WHERE provider = ?", (provider,))
                conn.execute("DELETE FROM catalog_facets WHERE provider = ?", (provider,))
                conn.execute("DELETE FROM catalog_fts WHERE provider = ?", (provider,))
                conn.execute("DELETE FROM catalog_categories WHERE provider = ?", (provider,))
                conn.execute("DELETE FROM provider_episodes WHERE provider = ?", (provider,))
                conn.execute("DELETE FROM library_sources_cache WHERE provider = ?", (provider,))
                conn.execute("DELETE FROM sync_state WHERE provider = ?", (provider,))
            else:
                conn.execute("DELETE FROM catalog_items")
                conn.execute("DELETE FROM catalog_facets")
                conn.execute("DELETE FROM catalog_fts")
                conn.execute("DELETE FROM catalog_categories")
                conn.execute("DELETE FROM provider_episodes")
                conn.execute("DELETE FROM library_sources_cache")
                conn.execute("DELETE FROM episode_guide_cache")
                conn.execute("DELETE FROM sync_state")

    def replace_catalog(
        self,
        provider: str,
        content_type: ContentType,
        items: list[ShowItem],
    ) -> int:
        now = _utc_now_iso()
        ct_val = content_type.value
        item_rows: list[tuple[Any, ...]] = []
        facet_rows: list[tuple[Any, ...]] = []
        fts_rows: list[tuple[Any, ...]] = []

        for item in items:
            slug = item.slug or canonical_slug(item.name)
            year = _extract_year(item.release_date, item.name)
            item_rows.append(
                (
                    provider,
                    ct_val,
                    str(item.id),
                    slug,
                    item.name,
                    item.category,
                    item.plot,
                    item.cast,
                    item.director,
                    item.genre,
                    item.release_date,
                    year,
                    item.rating,
                    item.stream_icon,
                    item.container_extension,
                    item.tmdb_id,
                    item.added,
                    1 if item.is_adult else 0,
                    now,
                )
            )
            for field_name, val in _item_facets_from_values(
                category=item.category,
                genre=item.genre,
                director=item.director,
                cast_text=item.cast,
                year=year,
            ):
                facet_rows.append((provider, ct_val, str(item.id), field_name, val))
            fts_rows.append(
                (
                    provider,
                    ct_val,
                    str(item.id),
                    item.name or "",
                    item.cast or "",
                    item.plot or "",
                    item.director or "",
                    item.genre or "",
                )
            )

        with self._connect() as conn:
            conn.execute(
                "DELETE FROM catalog_items WHERE provider = ? AND content_type = ?",
                (provider, ct_val),
            )
            conn.execute(
                "DELETE FROM catalog_facets WHERE provider = ? AND content_type = ?",
                (provider, ct_val),
            )
            conn.execute(
                "DELETE FROM catalog_fts WHERE provider = ? AND content_type = ?",
                (provider, ct_val),
            )
            if item_rows:
                conn.executemany(
                    """
                    INSERT INTO catalog_items (
                        provider, content_type, provider_item_id, slug, name, category,
                        plot, cast_text, director, genre, release_date, year, rating,
                        cover_url, container_extension, tmdb_id, added, is_adult, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    item_rows,
                )
            if facet_rows:
                conn.executemany(
                    """
                    INSERT INTO catalog_facets (
                        provider, content_type, provider_item_id, field, value
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    facet_rows,
                )
            if fts_rows:
                conn.executemany(
                    """
                    INSERT INTO catalog_fts (
                        provider, content_type, provider_item_id, name, cast_text, plot, director, genre
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    fts_rows,
                )
            conn.execute(
                """
                INSERT INTO sync_state (provider, scope, synced_at, item_count, error)
                VALUES (?, ?, ?, ?, NULL)
                ON CONFLICT(provider, scope) DO UPDATE SET
                    synced_at = excluded.synced_at,
                    item_count = excluded.item_count,
                    error = NULL
                """,
                (provider, f"catalog_{ct_val}", now, len(item_rows)),
            )
        return len(item_rows)

    def enrich_catalog_item(
        self,
        provider: str,
        content_type: ContentType,
        provider_item_id: str,
        meta: ShowMetadata,
    ) -> None:
        ct_val = content_type.value
        item_id = str(provider_item_id)
        now = _utc_now_iso()
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT slug, name, category FROM catalog_items
                WHERE provider = ? AND content_type = ? AND provider_item_id = ?
                """,
                (provider, ct_val, item_id),
            ).fetchone()
            if row is None:
                return
            name = meta.name or str(row["name"])
            category = row["category"]
            year = _extract_year(meta.release_date, name)
            conn.execute(
                """
                UPDATE catalog_items SET
                    plot = COALESCE(?, plot),
                    cast_text = COALESCE(?, cast_text),
                    director = COALESCE(?, director),
                    genre = COALESCE(?, genre),
                    release_date = COALESCE(?, release_date),
                    year = COALESCE(?, year),
                    rating = COALESCE(?, rating),
                    cover_url = COALESCE(?, cover_url),
                    container_extension = COALESCE(?, container_extension),
                    duration = COALESCE(?, duration),
                    updated_at = ?
                WHERE provider = ? AND content_type = ? AND provider_item_id = ?
                """,
                (
                    meta.plot,
                    meta.cast,
                    meta.director,
                    meta.genre,
                    meta.release_date,
                    year,
                    meta.rating,
                    meta.cover_url,
                    meta.container_extension,
                    meta.duration,
                    now,
                    provider,
                    ct_val,
                    item_id,
                ),
            )
            updated = conn.execute(
                """
                SELECT name, category, plot, cast_text, director, genre, year
                FROM catalog_items
                WHERE provider = ? AND content_type = ? AND provider_item_id = ?
                """,
                (provider, ct_val, item_id),
            ).fetchone()
            if updated is None:
                return
            conn.execute(
                "DELETE FROM catalog_facets WHERE provider = ? AND content_type = ? AND provider_item_id = ?",
                (provider, ct_val, item_id),
            )
            facet_rows = [
                (provider, ct_val, item_id, f, v)
                for f, v in _item_facets_from_values(
                    category=updated["category"],
                    genre=updated["genre"],
                    director=updated["director"],
                    cast_text=updated["cast_text"],
                    year=updated["year"],
                )
            ]
            if facet_rows:
                conn.executemany(
                    "INSERT INTO catalog_facets (provider, content_type, provider_item_id, field, value) VALUES (?, ?, ?, ?, ?)",
                    facet_rows,
                )
            conn.execute(
                "DELETE FROM catalog_fts WHERE provider = ? AND content_type = ? AND provider_item_id = ?",
                (provider, ct_val, item_id),
            )
            conn.execute(
                """
                INSERT INTO catalog_fts (
                    provider, content_type, provider_item_id, name, cast_text, plot, director, genre
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    provider,
                    ct_val,
                    item_id,
                    updated["name"] or "",
                    updated["cast_text"] or "",
                    updated["plot"] or "",
                    updated["director"] or "",
                    updated["genre"] or "",
                ),
            )

    def get_catalog_items(
        self,
        *,
        content_type: ContentType,
        provider: str | None = None,
        category: str | None = None,
        search: str | None = None,
        exclude_categories: set[str] | frozenset[str] | None = None,
        exclude_adult: bool = False,
    ) -> list[ShowItem]:
        clauses = ["content_type = ?"]
        params: list[Any] = [content_type.value]
        if provider:
            clauses.append("provider = ?")
            params.append(provider)
        if category and category.lower() != "all":
            clauses.append("LOWER(category) = LOWER(?)")
            params.append(category)
        if search:
            clauses.append("LOWER(name) LIKE ?")
            params.append(f"%{search.lower()}%")
        if exclude_adult:
            clauses.append("COALESCE(is_adult, 0) = 0")
        if exclude_categories:
            sorted_exc = sorted(c.lower() for c in exclude_categories)
            placeholders = ", ".join("?" for _ in sorted_exc)
            clauses.append(
                f"(category IS NULL OR LOWER(category) NOT IN ({placeholders}))"
            )
            params.extend(sorted_exc)

        sql = f"""
            SELECT provider_item_id, slug, name, category, plot, cast_text, director,
                   genre, release_date, rating, cover_url, container_extension, tmdb_id,
                   added, COALESCE(is_adult, 0) AS is_adult
            FROM catalog_items
            WHERE {' AND '.join(clauses)}
            ORDER BY name COLLATE NOCASE ASC
        """
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [
            ShowItem(
                id=str(r["provider_item_id"]),
                name=str(r["name"]),
                content_type=content_type,
                category=r["category"],
                slug=str(r["slug"]),
                stream_icon=r["cover_url"],
                container_extension=r["container_extension"],
                rating=r["rating"],
                added=r["added"],
                plot=r["plot"],
                cast=r["cast_text"],
                director=r["director"],
                genre=r["genre"],
                release_date=r["release_date"],
                tmdb_id=r["tmdb_id"],
                is_adult=bool(r["is_adult"]),
            )
            for r in rows
        ]

    def get_catalog_item_by_id_or_slug(
        self,
        id_or_slug: str,
        *,
        content_type: ContentType | None = None,
        provider: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses = ["(provider_item_id = ? OR slug = ?)"]
        params: list[Any] = [str(id_or_slug), str(id_or_slug)]
        if content_type is not None:
            clauses.append("content_type = ?")
            params.append(content_type.value)
        if provider:
            clauses.append("provider = ?")
            params.append(provider)
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM catalog_items WHERE {' AND '.join(clauses)} ORDER BY name COLLATE NOCASE ASC",
                params,
            ).fetchall()
        return [dict(r) for r in rows]

    def replace_provider_episodes(
        self,
        provider: str,
        series_id: str,
        episodes: list[Episode],
    ) -> None:
        now = _utc_now_iso()
        rows = [
            (
                provider,
                str(series_id),
                int(ep.season_num),
                int(ep.episode_num),
                str(ep.id),
                ep.title,
                ep.container_extension,
                ep.duration,
                ep.plot,
                now,
            )
            for ep in episodes
        ]
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM provider_episodes WHERE provider = ? AND series_id = ?",
                (provider, str(series_id)),
            )
            if rows:
                conn.executemany(
                    """
                    INSERT OR REPLACE INTO provider_episodes (
                        provider, series_id, season_num, episode_num, episode_id,
                        title, container_extension, duration, plot, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    rows,
                )

    def get_provider_episodes(
        self,
        provider: str,
        series_id: str,
        *,
        season_num: int | None = None,
    ) -> list[Episode]:
        clauses = ["provider = ?", "series_id = ?"]
        params: list[Any] = [provider, str(series_id)]
        if season_num is not None:
            clauses.append("season_num = ?")
            params.append(int(season_num))
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT episode_id, episode_num, season_num, title, container_extension, duration, plot
                FROM provider_episodes
                WHERE {' AND '.join(clauses)}
                ORDER BY season_num ASC, episode_num ASC
                """,
                params,
            ).fetchall()
        return [
            Episode(
                id=str(r["episode_id"]),
                episode_num=int(r["episode_num"]),
                season_num=int(r["season_num"]),
                title=str(r["title"] or f"Episode {r['episode_num']}"),
                container_extension=r["container_extension"],
                duration=r["duration"],
                plot=r["plot"],
            )
            for r in rows
        ]

    # ------------------------------------------------------------------
    # Provider-independent Media Library
    # ------------------------------------------------------------------

    def migrate_json_bookmarks(self, library_dir: Path) -> int:
        if not library_dir.is_dir():
            return 0
        migrated = 0
        for path in sorted(library_dir.glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(data, dict):
                continue
            slug = str(data.get("slug") or path.stem).strip()
            name = str(data.get("name") or slug).strip()
            ct_val = str(data.get("content_type") or "series")
            if ct_val not in ("series", "vod", "movie", "live"):
                ct_val = "series"
            if ct_val == "movie":
                ct_val = "vod"
            self.upsert_library_item(
                content_type=ContentType(ct_val),
                slug=slug,
                name=name,
                category=data.get("category"),
                plot=data.get("plot"),
                cast_text=data.get("cast"),
                director=data.get("director"),
                genre=data.get("genre"),
                release_date=data.get("release_date"),
                rating=data.get("rating"),
                cover_url=data.get("cover_url"),
                tmdb_id=data.get("tmdb_id"),
                tvmaze_id=str(data["tvmaze_id"]) if data.get("tvmaze_id") is not None else None,
            )
            migrated += 1
        return migrated

    def upsert_library_item(
        self,
        *,
        content_type: ContentType,
        slug: str,
        name: str,
        category: str | None = None,
        plot: str | None = None,
        cast_text: str | None = None,
        director: str | None = None,
        genre: str | None = None,
        release_date: str | None = None,
        rating: str | None = None,
        cover_url: str | None = None,
        tmdb_id: str | None = None,
        tvmaze_id: str | None = None,
    ) -> dict[str, Any]:
        now = _utc_now_iso()
        year = _extract_year(release_date, name)
        with self._connect() as conn:
            if (
                cover_url is None
                or category is None
                or plot is None
                or cast_text is None
                or director is None
                or genre is None
                or release_date is None
                or rating is None
                or tmdb_id is None
            ):
                cat_row = conn.execute(
                    """
                    SELECT category, plot, cast_text, director, genre, release_date, year, rating, cover_url, tmdb_id
                    FROM catalog_items
                    WHERE content_type = ? AND slug = ?
                    ORDER BY (cover_url IS NOT NULL) DESC
                    LIMIT 1
                    """,
                    (content_type.value, slug),
                ).fetchone()
                if cat_row is not None:
                    category = category if category is not None else cat_row["category"]
                    plot = plot if plot is not None else cat_row["plot"]
                    cast_text = cast_text if cast_text is not None else cat_row["cast_text"]
                    director = director if director is not None else cat_row["director"]
                    genre = genre if genre is not None else cat_row["genre"]
                    release_date = release_date if release_date is not None else cat_row["release_date"]
                    if year is None and cat_row["year"] is not None:
                        year = cat_row["year"]
                    rating = rating if rating is not None else cat_row["rating"]
                    cover_url = cover_url if cover_url is not None else cat_row["cover_url"]
                    tmdb_id = tmdb_id if tmdb_id is not None else cat_row["tmdb_id"]
            existing = conn.execute(
                "SELECT added_at FROM library_items WHERE content_type = ? AND slug = ?",
                (content_type.value, slug),
            ).fetchone()
            added_at = str(existing["added_at"]) if existing is not None else now
            conn.execute(
                """
                INSERT INTO library_items (
                    content_type, slug, name, category, plot, cast_text, director, genre,
                    release_date, year, rating, cover_url, tmdb_id, tvmaze_id, added_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(content_type, slug) DO UPDATE SET
                    name = COALESCE(NULLIF(excluded.name, ''), library_items.name),
                    category = COALESCE(excluded.category, library_items.category),
                    plot = COALESCE(excluded.plot, library_items.plot),
                    cast_text = COALESCE(excluded.cast_text, library_items.cast_text),
                    director = COALESCE(excluded.director, library_items.director),
                    genre = COALESCE(excluded.genre, library_items.genre),
                    release_date = COALESCE(excluded.release_date, library_items.release_date),
                    year = COALESCE(excluded.year, library_items.year),
                    rating = COALESCE(excluded.rating, library_items.rating),
                    cover_url = COALESCE(excluded.cover_url, library_items.cover_url),
                    tmdb_id = COALESCE(excluded.tmdb_id, library_items.tmdb_id),
                    tvmaze_id = COALESCE(excluded.tvmaze_id, library_items.tvmaze_id),
                    updated_at = excluded.updated_at
                """,
                (
                    content_type.value,
                    slug,
                    name,
                    category,
                    plot,
                    cast_text,
                    director,
                    genre,
                    release_date,
                    year,
                    rating,
                    cover_url,
                    tmdb_id,
                    tvmaze_id,
                    added_at,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM library_items WHERE content_type = ? AND slug = ?",
                (content_type.value, slug),
            ).fetchone()
        return dict(row) if row is not None else {}

    def remove_library_item(self, content_type: ContentType | None, slug: str) -> bool:
        with self._connect() as conn:
            if content_type is None:
                cur = conn.execute("DELETE FROM library_items WHERE slug = ?", (slug,))
            else:
                cur = conn.execute(
                    "DELETE FROM library_items WHERE content_type = ? AND slug = ?",
                    (content_type.value, slug),
                )
            conn.execute("DELETE FROM library_episodes WHERE slug = ?", (slug,))
            return cur.rowcount > 0

    def get_library_item(self, slug: str, content_type: ContentType | None = None) -> dict[str, Any] | None:
        with self._connect() as conn:
            if content_type is None:
                row = conn.execute(
                    "SELECT * FROM library_items WHERE slug = ?",
                    (slug,),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT * FROM library_items WHERE content_type = ? AND slug = ?",
                    (content_type.value, slug),
                ).fetchone()
            if row is None:
                return None
            d = dict(row)
            d.setdefault("cast", d.get("cast_text"))
            return d

    def list_library_items(self, content_type: ContentType | None = None) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if content_type is None:
                rows = conn.execute(
                    "SELECT * FROM library_items ORDER BY name COLLATE NOCASE ASC"
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM library_items WHERE content_type = ? ORDER BY name COLLATE NOCASE ASC",
                    (content_type.value,),
                ).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                d.setdefault("cast", d.get("cast_text"))
                out.append(d)
            return out

    def backfill_library(
        self,
        library_dir: Path,
        seasons_dirs: list[Path] | None = None,
        tvmaze_dir: Path | None = None,
    ) -> dict[str, int]:
        """Migrate legacy JSON bookmarks, enrich from catalog_items, and backfill episodes."""
        bookmarks_imported = self.migrate_json_bookmarks(library_dir)
        episodes_backfilled = 0
        enriched = 0

        with self._connect() as conn:
            lib_rows = conn.execute("SELECT * FROM library_items").fetchall()
            for r in lib_rows:
                slug = str(r["slug"])
                ct_val = str(r["content_type"])
                # Enrich missing metadata from catalog_items if available
                if (
                    not r["cover_url"]
                    or not r["plot"]
                    or not r["cast_text"]
                    or not r["genre"]
                    or not r["director"]
                    or not r["category"]
                ):
                    cat_row = conn.execute(
                        """
                        SELECT category, plot, cast_text, director, genre, release_date, year, rating, cover_url, tmdb_id
                        FROM catalog_items
                        WHERE content_type = ? AND slug = ?
                        ORDER BY (cover_url IS NOT NULL) DESC
                        LIMIT 1
                        """,
                        (ct_val, slug),
                    ).fetchone()
                    if cat_row is not None:
                        conn.execute(
                            """
                            UPDATE library_items SET
                                category = COALESCE(category, ?),
                                plot = COALESCE(plot, ?),
                                cast_text = COALESCE(cast_text, ?),
                                director = COALESCE(director, ?),
                                genre = COALESCE(genre, ?),
                                release_date = COALESCE(release_date, ?),
                                year = COALESCE(year, ?),
                                rating = COALESCE(rating, ?),
                                cover_url = COALESCE(cover_url, ?),
                                tmdb_id = COALESCE(tmdb_id, ?)
                            WHERE content_type = ? AND slug = ?
                            """,
                            (
                                cat_row["category"],
                                cat_row["plot"],
                                cat_row["cast_text"],
                                cat_row["director"],
                                cat_row["genre"],
                                cat_row["release_date"],
                                cat_row["year"],
                                cat_row["rating"],
                                cat_row["cover_url"],
                                cat_row["tmdb_id"],
                                ct_val,
                                slug,
                            ),
                        )
                        enriched += 1

        # Backfill episodes for bookmarked series that don't have any rows in library_episodes yet
        for item in self.list_library_items(ContentType.SERIES):
            slug = str(item["slug"])
            with self._connect() as conn:
                cnt_row = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM library_episodes WHERE slug = ?",
                    (slug,),
                ).fetchone()
                if cnt_row is not None and int(cnt_row["cnt"]) > 0:
                    continue

            eps: list[dict[str, Any]] = []
            for sdir in (seasons_dirs or []):
                season_file = sdir / f"{slug}.json"
                if not season_file.is_file():
                    continue
                try:
                    raw = json.loads(season_file.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    continue
                raw_eps = raw.get("episodes") if isinstance(raw, dict) else None
                if isinstance(raw_eps, list) and raw_eps:
                    eps = [
                        {
                            "season_num": e.get("season_num"),
                            "episode_num": e.get("episode_num"),
                            "title": e.get("title"),
                            "air_date": e.get("air_date"),
                            "runtime": e.get("runtime"),
                            "plot": e.get("plot"),
                        }
                        for e in raw_eps
                        if isinstance(e, dict)
                    ]
                    break

            if not eps and tvmaze_dir is not None:
                tv_file = tvmaze_dir / f"{slug}.json"
                if tv_file.is_file():
                    try:
                        raw_tv = json.loads(tv_file.read_text(encoding="utf-8"))
                    except (OSError, json.JSONDecodeError):
                        raw_tv = None
                    tv_eps = (
                        raw_tv.get("episodes")
                        if isinstance(raw_tv, dict)
                        else (raw_tv if isinstance(raw_tv, list) else None)
                    )
                    if isinstance(tv_eps, list):
                        eps = [
                            {
                                "season_num": e.get("season") if e.get("season") is not None else e.get("season_num"),
                                "episode_num": e.get("number") if e.get("number") is not None else e.get("episode_num"),
                                "title": e.get("name") or e.get("title"),
                                "air_date": e.get("airdate") or e.get("air_date"),
                                "runtime": e.get("runtime"),
                                "plot": e.get("summary") or e.get("plot"),
                            }
                            for e in tv_eps
                            if isinstance(e, dict)
                        ]

            if eps:
                self.replace_library_episodes(slug, eps)
                episodes_backfilled += len(eps)

        # Also migrate any legacy tvmaze/*.json files into episode_guide_cache
        if tvmaze_dir is not None and tvmaze_dir.is_dir():
            for tv_file in sorted(tvmaze_dir.glob("*.json")):
                slug = tv_file.stem
                if self.get_episode_guide(slug, source="tvmaze", max_age=None) is not None:
                    continue
                try:
                    raw_tv = json.loads(tv_file.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    continue
                if not isinstance(raw_tv, dict):
                    continue
                if raw_tv.get("_not_found"):
                    self.save_episode_guide(slug, [], source="tvmaze", not_found=True)
                    continue
                tv_eps = (
                    raw_tv.get("_embedded", {}).get("episodes")
                    if isinstance(raw_tv.get("_embedded"), dict)
                    else raw_tv.get("episodes")
                )
                if isinstance(tv_eps, list):
                    norm_eps = [
                        {
                            "season_num": int(e.get("season") if e.get("season") is not None else e.get("season_num") or 0),
                            "episode_num": int(e.get("number") if e.get("number") is not None else e.get("episode_num") or 0),
                            "title": str(e.get("name") or e.get("title") or ""),
                            "duration": (
                                f"{e['runtime']}m"
                                if e.get("runtime")
                                else e.get("duration")
                            ),
                            "air_date": e.get("airdate") or e.get("air_date"),
                            "plot": e.get("summary") or e.get("plot"),
                        }
                        for e in tv_eps
                        if isinstance(e, dict)
                        and (e.get("season") is not None or e.get("season_num") is not None)
                        and (e.get("number") is not None or e.get("episode_num") is not None)
                    ]
                    ext_id = str(raw_tv["id"]) if raw_tv.get("id") is not None else None
                    self.save_episode_guide(
                        slug, norm_eps, source="tvmaze", external_show_id=ext_id
                    )

        return {
            "bookmarks_imported": bookmarks_imported,
            "enriched": enriched,
            "episodes_backfilled": episodes_backfilled,
        }

    def replace_library_episodes(self, slug: str, episodes: list[dict[str, Any]]) -> None:
        now = _utc_now_iso()
        rows = [
            (
                slug,
                int(ep["season_num"]),
                int(ep["episode_num"]),
                str(ep.get("title") or f"Episode {ep['episode_num']}"),
                ep.get("air_date"),
                ep.get("runtime"),
                ep.get("plot"),
                str(ep["rating"]) if ep.get("rating") is not None else None,
                now,
            )
            for ep in episodes
            if ep.get("season_num") is not None and ep.get("episode_num") is not None
        ]
        with self._connect() as conn:
            conn.execute("DELETE FROM library_episodes WHERE slug = ?", (slug,))
            if rows:
                conn.executemany(
                    """
                    INSERT OR REPLACE INTO library_episodes (
                        slug, season_num, episode_num, title, air_date, runtime, plot, rating, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    rows,
                )

    def list_library_episodes(
        self,
        slug: str,
        *,
        season_num: int | None = None,
    ) -> list[dict[str, Any]]:
        clauses = ["slug = ?"]
        params: list[Any] = [slug]
        if season_num is not None:
            clauses.append("season_num = ?")
            params.append(int(season_num))
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT season_num, episode_num, title, air_date, runtime, plot, rating
                FROM library_episodes
                WHERE {' AND '.join(clauses)}
                ORDER BY season_num ASC, episode_num ASC
                """,
                params,
            ).fetchall()
        return [dict(r) for r in rows]

    def search_library_episodes(
        self,
        q: str,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        needle = f"%{q.strip().lower()}%"
        with self._connect() as conn:
            total_row = conn.execute(
                """
                SELECT COUNT(*) AS cnt
                FROM library_episodes e
                JOIN library_items l ON l.slug = e.slug AND l.content_type = 'series'
                WHERE LOWER(e.title) LIKE ? OR LOWER(COALESCE(e.plot, '')) LIKE ?
                """,
                (needle, needle),
            ).fetchone()
            total = int(total_row["cnt"]) if total_row is not None else 0
            rows = conn.execute(
                """
                SELECT e.slug, l.name AS show_name, e.season_num, e.episode_num,
                       e.title, e.air_date, e.runtime, e.plot, e.rating
                FROM library_episodes e
                JOIN library_items l ON l.slug = e.slug AND l.content_type = 'series'
                WHERE LOWER(e.title) LIKE ? OR LOWER(COALESCE(e.plot, '')) LIKE ?
                ORDER BY l.name COLLATE NOCASE ASC, e.season_num ASC, e.episode_num ASC
                LIMIT ? OFFSET ?
                """,
                (needle, needle, int(limit), int(offset)),
            ).fetchall()
        return {
            "query": q,
            "total": total,
            "limit": int(limit),
            "offset": int(offset),
            "items": [dict(r) for r in rows],
        }

    # ------------------------------------------------------------------
    # Composable Search & Facets
    # ------------------------------------------------------------------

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
        provider: str | None = None,
        exclude_categories: set[str] | frozenset[str] | None = None,
        exclude_adult: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        table = "library_items" if in_library else "catalog_items"
        alias = "t"
        clauses: list[str] = []
        params: list[Any] = []
        joins: list[str] = []

        if not in_library and provider:
            clauses.append(f"{alias}.provider = ?")
            params.append(provider)

        if not in_library and exclude_adult:
            clauses.append(f"COALESCE({alias}.is_adult, 0) = 0")

        if not in_library and exclude_categories:
            sorted_exc = sorted(c.lower() for c in exclude_categories)
            placeholders = ", ".join("?" for _ in sorted_exc)
            clauses.append(
                f"({alias}.category IS NULL OR LOWER({alias}.category) NOT IN ({placeholders}))"
            )
            params.extend(sorted_exc)

        if content_type is not None:
            clauses.append(f"{alias}.content_type = ?")
            params.append(content_type.value)

        if category and category.lower() != "all":
            clauses.append(f"LOWER(COALESCE({alias}.category, '')) = LOWER(?)")
            params.append(category.strip())

        if cast:
            clauses.append(f"LOWER(COALESCE({alias}.cast_text, '')) LIKE ?")
            params.append(f"%{cast.strip().lower()}%")

        if plot:
            clauses.append(f"LOWER(COALESCE({alias}.plot, '')) LIKE ?")
            params.append(f"%{plot.strip().lower()}%")

        if director:
            clauses.append(f"LOWER(COALESCE({alias}.director, '')) LIKE ?")
            params.append(f"%{director.strip().lower()}%")

        if genre:
            clauses.append(f"LOWER(COALESCE({alias}.genre, '')) LIKE ?")
            params.append(f"%{genre.strip().lower()}%")

        if year is not None:
            clauses.append(f"{alias}.year = ?")
            params.append(int(year))

        if released_from:
            clauses.append(f"{alias}.release_date >= ?")
            params.append(released_from.strip())

        if released_to:
            clauses.append(f"{alias}.release_date <= ?")
            params.append(released_to.strip())

        if q and q.strip():
            q_clean = q.strip()
            fts = _fts_query(q_clean)
            if not in_library and fts and len(q_clean) >= 3:
                joins.append(
                    f"""
                    JOIN catalog_fts f ON f.provider = {alias}.provider
                     AND f.content_type = {alias}.content_type
                     AND f.provider_item_id = {alias}.provider_item_id
                    """
                )
                clauses.append("catalog_fts MATCH ?")
                params.append(fts)
            else:
                needle = f"%{q_clean.lower()}%"
                clauses.append(
                    f"""(
                        LOWER({alias}.name) LIKE ?
                        OR LOWER(COALESCE({alias}.cast_text, '')) LIKE ?
                        OR LOWER(COALESCE({alias}.plot, '')) LIKE ?
                        OR LOWER(COALESCE({alias}.director, '')) LIKE ?
                        OR LOWER(COALESCE({alias}.genre, '')) LIKE ?
                    )"""
                )
                params.extend([needle, needle, needle, needle, needle])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        join_sql = "\n".join(joins)

        with self._connect() as conn:
            total_row = conn.execute(
                f"SELECT COUNT(*) AS cnt FROM {table} {alias} {join_sql} {where_sql}",
                params,
            ).fetchone()
            total = int(total_row["cnt"]) if total_row is not None else 0

            rows = conn.execute(
                f"""
                SELECT {alias}.*
                FROM {table} {alias}
                {join_sql}
                {where_sql}
                ORDER BY {alias}.name COLLATE NOCASE ASC
                LIMIT ? OFFSET ?
                """,
                [*params, int(limit), int(offset)],
            ).fetchall()

            lib_keys = {
                (str(r["content_type"]), str(r["slug"]))
                for r in conn.execute("SELECT content_type, slug FROM library_items").fetchall()
            }

        items: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            if "cast_text" in d:
                d["cast"] = d.pop("cast_text")
            if "provider_item_id" in d:
                d["id"] = d.pop("provider_item_id")
            else:
                d["id"] = d["slug"]
            if "is_adult" in d:
                d["is_adult"] = bool(d["is_adult"])
            d["in_library"] = (str(d["content_type"]), str(d["slug"])) in lib_keys
            items.append(d)

        return {
            "total": total,
            "limit": int(limit),
            "offset": int(offset),
            "in_library": in_library,
            "items": items,
        }

    def list_facets(
        self,
        field: str,
        *,
        content_type: ContentType | None = None,
        in_library: bool = False,
        q: str | None = None,
        sort: str = "count",
        limit: int = 100,
        offset: int = 0,
        provider: str | None = None,
        exclude_categories: set[str] | frozenset[str] | None = None,
        exclude_adult: bool = False,
    ) -> dict[str, Any]:
        norm_field = field.strip().lower()
        if norm_field not in FACET_FIELDS:
            raise ValueError(
                f"Unsupported facet field {field!r}. Choose from: {', '.join(FACET_FIELDS)}"
            )

        if in_library:
            return self._list_library_facets(
                norm_field,
                content_type=content_type,
                q=q,
                sort=sort,
                limit=limit,
                offset=offset,
            )

        needs_item_join = bool(exclude_adult or (exclude_categories and norm_field != "categories"))
        prefix = "cf." if needs_item_join else ""
        clauses = [f"{prefix}field = ?"]
        params: list[Any] = [norm_field]
        if provider:
            clauses.append(f"{prefix}provider = ?")
            params.append(provider)
        if content_type is not None:
            clauses.append(f"{prefix}content_type = ?")
            params.append(content_type.value)
        if q and q.strip():
            clauses.append(f"LOWER({prefix}value) LIKE ?")
            params.append(f"%{q.strip().lower()}%")

        if needs_item_join:
            from_sql = (
                "catalog_facets cf JOIN catalog_items ci "
                "ON ci.provider = cf.provider "
                "AND ci.content_type = cf.content_type "
                "AND ci.provider_item_id = cf.provider_item_id"
            )
            if exclude_adult:
                clauses.append("COALESCE(ci.is_adult, 0) = 0")
            if exclude_categories:
                sorted_exc = sorted(c.lower() for c in exclude_categories)
                placeholders = ", ".join("?" for _ in sorted_exc)
                clauses.append(
                    f"(ci.category IS NULL OR LOWER(ci.category) NOT IN ({placeholders}))"
                )
                params.extend(sorted_exc)
            value_expr = "cf.value"
        else:
            from_sql = "catalog_facets"
            if exclude_categories and norm_field == "categories":
                sorted_exc = sorted(c.lower() for c in exclude_categories)
                placeholders = ", ".join("?" for _ in sorted_exc)
                clauses.append(f"LOWER(value) NOT IN ({placeholders})")
                params.extend(sorted_exc)
            value_expr = "value"

        order_sql = (
            "val COLLATE NOCASE ASC"
            if sort == "name"
            else "cnt DESC, val COLLATE NOCASE ASC"
        )
        where_sql = " AND ".join(clauses)

        with self._connect() as conn:
            total_row = conn.execute(
                f"SELECT COUNT(DISTINCT {value_expr}) AS cnt FROM {from_sql} WHERE {where_sql}",
                params,
            ).fetchone()
            total = int(total_row["cnt"]) if total_row is not None else 0
            rows = conn.execute(
                f"""
                SELECT {value_expr} AS val, COUNT(*) AS cnt
                FROM {from_sql}
                WHERE {where_sql}
                GROUP BY {value_expr}
                ORDER BY {order_sql}
                LIMIT ? OFFSET ?
                """,
                [*params, int(limit), int(offset)],
            ).fetchall()

        return {
            "field": norm_field,
            "type": content_type.value if content_type else "all",
            "in_library": False,
            "total": total,
            "limit": int(limit),
            "offset": int(offset),
            "items": [{"value": str(r["val"]), "count": int(r["cnt"])} for r in rows],
        }

    def _list_library_facets(
        self,
        field: str,
        *,
        content_type: ContentType | None = None,
        q: str | None = None,
        sort: str = "count",
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        rows = self.list_library_items(content_type=content_type)
        counts: dict[str, int] = {}
        display_names: dict[str, str] = {}
        q_lower = q.strip().lower() if q and q.strip() else None

        for row in rows:
            vals: list[str]
            if field == "categories":
                vals = [str(row["category"]).strip()] if row.get("category") else []
            elif field == "genres":
                vals = _split_multi_values(row.get("genre"), split_slash=True)
            elif field == "directors":
                vals = _split_multi_values(row.get("director"), split_slash=False)
            elif field == "cast":
                vals = _split_multi_values(row.get("cast_text"), split_slash=False)
            else:
                vals = [str(row["year"])] if row.get("year") is not None else []

            for val in vals:
                if q_lower and q_lower not in val.lower():
                    continue
                key = val.casefold()
                display_names.setdefault(key, val)
                counts[key] = counts.get(key, 0) + 1

        items = [{"value": display_names[k], "count": c} for k, c in counts.items()]
        if sort == "name":
            items.sort(key=lambda x: str(x["value"]).casefold())
        else:
            items.sort(key=lambda x: (-int(x["count"]), str(x["value"]).casefold()))

        total = len(items)
        sliced = items[int(offset) : int(offset) + int(limit)]
        return {
            "field": field,
            "type": content_type.value if content_type else "all",
            "in_library": True,
            "total": total,
            "limit": int(limit),
            "offset": int(offset),
            "items": sliced,
        }

    def available_facets(
        self,
        *,
        content_type: ContentType | None = None,
        in_library: bool = False,
        provider: str | None = None,
        exclude_categories: set[str] | frozenset[str] | None = None,
        exclude_adult: bool = False,
    ) -> list[str]:
        available: list[str] = []
        for field in FACET_FIELDS:
            res = self.list_facets(
                field,
                content_type=content_type,
                in_library=in_library,
                limit=1,
                provider=provider,
                exclude_categories=exclude_categories,
                exclude_adult=exclude_adult,
            )
            if res["total"] > 0:
                available.append(field)
        return available

    # ------------------------------------------------------------------
    # Categories, Metadata & Library Sources Cache
    # ------------------------------------------------------------------

    def replace_categories(
        self,
        provider: str,
        content_type: ContentType,
        categories: list[Any],
    ) -> int:
        now = _utc_now_iso()
        ct_val = content_type.value
        rows = [
            (provider, ct_val, str(c.id), str(c.name), c.parent_id, now)
            for c in categories
        ]
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM catalog_categories WHERE provider = ? AND content_type = ?",
                (provider, ct_val),
            )
            if rows:
                conn.executemany(
                    """
                    INSERT OR REPLACE INTO catalog_categories (
                        provider, content_type, category_id, name, parent_id, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    rows,
                )
            conn.execute(
                """
                INSERT INTO sync_state (provider, scope, synced_at, item_count, error)
                VALUES (?, ?, ?, ?, NULL)
                ON CONFLICT(provider, scope) DO UPDATE SET
                    synced_at = excluded.synced_at,
                    item_count = excluded.item_count,
                    error = NULL
                """,
                (provider, f"categories_{ct_val}", now, len(rows)),
            )
        return len(rows)

    def get_categories(
        self,
        provider: str,
        content_type: ContentType,
    ) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT category_id, name, content_type, parent_id
                FROM catalog_categories
                WHERE provider = ? AND content_type = ?
                ORDER BY rowid ASC
                """,
                (provider, content_type.value),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_distinct_item_categories(
        self,
        provider: str,
        content_type: ContentType,
    ) -> list[str]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT DISTINCT category
                FROM catalog_items
                WHERE provider = ? AND content_type = ? AND category IS NOT NULL AND category != ''
                """,
                (provider, content_type.value),
            ).fetchall()
            return [str(r["category"]) for r in rows]

    def get_cached_metadata(
        self,
        provider: str,
        content_type: ContentType,
        item_id: str,
        *,
        max_age: float | None = None,
    ) -> ShowMetadata | None:
        ct_val = content_type.value
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM catalog_items
                WHERE provider = ? AND content_type = ? AND provider_item_id = ?
                """,
                (provider, ct_val, str(item_id)),
            ).fetchone()
            if row is None:
                return None
            if max_age is not None and max_age >= 0:
                try:
                    age = (datetime.now(timezone.utc) - datetime.fromisoformat(str(row["updated_at"]))).total_seconds()
                    if age > max_age:
                        return None
                except ValueError:
                    return None
            episodes: list[Episode] = []
            if content_type == ContentType.SERIES:
                episodes = self.get_provider_episodes(provider, str(item_id))
                if not episodes:
                    return None
            elif not row["plot"] and not row["container_extension"] and not row["duration"]:
                return None
            return ShowMetadata(
                id=str(row["provider_item_id"]),
                name=str(row["name"]),
                content_type=content_type,
                plot=row["plot"],
                cast=row["cast_text"],
                director=row["director"],
                genre=row["genre"],
                release_date=row["release_date"],
                rating=row["rating"],
                duration=row["duration"],
                cover_url=row["cover_url"],
                container_extension=row["container_extension"],
                episodes=episodes,
            )

    def save_library_sources(
        self,
        provider: str,
        content_type: ContentType,
        slug: str,
        payload: dict[str, Any],
    ) -> None:
        now = _utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO library_sources_cache (
                    provider, content_type, slug, payload_json, updated_at
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(provider, content_type, slug) DO UPDATE SET
                    payload_json = excluded.payload_json,
                    updated_at = excluded.updated_at
                """,
                (provider, content_type.value, slug, json.dumps(payload), now),
            )

    def get_library_sources(
        self,
        provider: str,
        content_type: ContentType,
        slug: str,
        *,
        max_age: float = 86400.0,
    ) -> tuple[dict[str, Any], bool] | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT payload_json, updated_at FROM library_sources_cache
                WHERE provider = ? AND content_type = ? AND slug = ?
                """,
                (provider, content_type.value, slug),
            ).fetchone()
            if row is None:
                return None
            try:
                payload = json.loads(str(row["payload_json"]))
            except json.JSONDecodeError:
                return None
            is_expired = False
            try:
                age = (datetime.now(timezone.utc) - datetime.fromisoformat(str(row["updated_at"]))).total_seconds()
                is_expired = age > max_age
            except ValueError:
                is_expired = True
            return payload, is_expired

    def delete_library_sources(self, slug: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM library_sources_cache WHERE slug = ?", (slug,))

    def list_expired_library_sources(
        self,
        provider: str,
        *,
        max_age: float = 86400.0,
    ) -> list[tuple[str, str]]:
        now = datetime.now(timezone.utc)
        expired: list[tuple[str, str]] = []
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT content_type, slug, updated_at FROM library_sources_cache WHERE provider = ?",
                (provider,),
            ).fetchall()
            for r in rows:
                try:
                    age = (now - datetime.fromisoformat(str(r["updated_at"]))).total_seconds()
                    if age > max_age:
                        expired.append((str(r["content_type"]), str(r["slug"])))
                except ValueError:
                    expired.append((str(r["content_type"]), str(r["slug"])))
        return expired

    # ------------------------------------------------------------------
    # Provider-Agnostic Episode Guide Cache (e.g. TVMaze / TMDB / etc.)
    # ------------------------------------------------------------------

    def save_episode_guide(
        self,
        slug: str,
        episodes: list[dict[str, Any]],
        *,
        source: str = "tvmaze",
        external_show_id: str | None = None,
        rating: str | None = None,
        not_found: bool = False,
    ) -> None:
        now = _utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO episode_guide_cache (
                    slug, source, external_show_id, rating, not_found, episodes_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(slug, source) DO UPDATE SET
                    external_show_id = excluded.external_show_id,
                    rating = excluded.rating,
                    not_found = excluded.not_found,
                    episodes_json = excluded.episodes_json,
                    updated_at = excluded.updated_at
                """,
                (
                    slug,
                    source,
                    external_show_id,
                    rating,
                    1 if not_found else 0,
                    json.dumps(episodes),
                    now,
                ),
            )

    def get_episode_guide(
        self,
        slug: str,
        *,
        source: str = "tvmaze",
        max_age: float | None = 86400.0,
    ) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT external_show_id, rating, not_found, episodes_json, updated_at
                FROM episode_guide_cache
                WHERE slug = ? AND source = ?
                """,
                (slug, source),
            ).fetchone()
            if row is None:
                return None
            if max_age is not None and max_age >= 0:
                try:
                    age = (datetime.now(timezone.utc) - datetime.fromisoformat(str(row["updated_at"]))).total_seconds()
                    if age > max_age:
                        return None
                except ValueError:
                    return None
            try:
                eps = json.loads(str(row["episodes_json"]))
            except json.JSONDecodeError:
                return None
            return {
                "source": source,
                "external_show_id": row["external_show_id"],
                "rating": row["rating"],
                "not_found": bool(row["not_found"]),
                "episodes": eps if isinstance(eps, list) else [],
            }
