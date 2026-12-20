# REST API Design (`xstream-util`)

A JSON REST API built into `web.py` on top of `XstreamService` and `CatalogDB` (`catalog.db`), sharing the same execution, caching, and logging layer as the CLI and server-rendered Flask UI.

## Architecture Diagram

```mermaid
flowchart LR
    CLI["CLI (cli.py)"] --> SVC["XstreamService (service.py)"]
    WEB["Web UI (web.py)"] --> SVC
    REST["REST API (/api/*)"] --> SVC

    SVC --> DB["CatalogDB (catalog.db)\nSQLite WAL + FTS5 + Library"]
    SVC -->|cache miss / background sync| XTREAM["XtreamClient (xtream.py)"]
    SVC -->|episode guide| TVMAZE["TVMaze -> episode_guide_cache"]
    XTREAM --> SERVER["Xtream Server (player_api.php)"]
```

- **Flattened categories:** `category_id` stays strictly internal to `xtream.py`; all API inputs and responses use human-readable `category` names.
- **Provider-independent Media Library:** `library_items` and `library_episodes` are keyed by canonical `(content_type, slug)`, completely independent of IPTV provider IDs.

---

## Search & Facets Endpoints

| HTTP Method & Path | Maps to (`XstreamService`) | Query Parameters | Response |
| :--- | :--- | :--- | :--- |
| `GET /api/search` | `search_catalog(...)` | `q`, `type` (`series\|movie\|all`), `category`, `cast`, `plot`, `director`, `genre`, `year`, `released_from`, `released_to`, `in_library` (`true\|false`), `limit` (`1..500`, default `50`), `offset` | `200` `{total, limit, offset, in_library, items}` |
| `GET /api/facets` | `available_facets(...)` | `type` (`series\|movie\|all`), `in_library` (`true\|false`) | `200` `{type, in_library, fields}` |
| `GET /api/facets/<field>` | `list_facets(...)` | `field` (`categories\|genres\|directors\|cast\|years`), `type`, `in_library`, `q`, `sort` (`count\|name`), `limit` (`1..1000`, default `100`), `offset` | `200` `{field, type, in_library, total, limit, offset, items: [{value, count}]}` |
| `GET /api/library/episodes/search` | `search_library_episodes(...)` | `q` (min 2 chars), `limit` (`1..500`, default `50`), `offset` | `200` `{query, total, limit, offset, items}` |

> [!NOTE]
> For `/api/search`, when `q` is provided without narrower filters (`category`, `cast`, `plot`, `director`, `genre`, `year`, `released_from`, `released_to`) and `in_library=false`, `q` must be at least 2 characters (`400 Bad Request` otherwise).

---

## Show & Movie Detail Endpoints

| HTTP Method & Path | Maps to (`XstreamService`) | Query Parameters | Response |
| :--- | :--- | :--- | :--- |
| `GET /api/shows/<id_or_slug>` | `get_show_details(id_or_slug)` | — | `200` Show metadata JSON (`id`, `slug`, `name`, `category`, `plot`, `cast`, `director`, `genre`, `release_date`, `rating`, `cover_url`, `in_library`, `seasons`, `season_count`, `episode_count`) |
| `GET /api/shows/<id_or_slug>/episodes` | `get_show_episodes(id_or_slug, season)` | `?season=<int>` | `200` `{show, season, seasons, season_count, episode_count, episodes}` |
| `GET /api/movies/<id_or_slug>` | `get_movie_details(id_or_slug)` | — | `200` Movie metadata JSON (`in_library` included) |
| `GET /api/live/<item_id>` | `get_live_stream_details(item_id)` | — | `200` `{id, name, content_type, cover_url, streams: [{title, token, stream_url, preview_url}]}` |
| `GET /api/streams/<token>` | `resolve_stream_target(token)` | — | `200` Fragmented MP4 (`video/mp4`) proxied via `ffmpeg` (credentials kept server-side) |

---

## Downloads Endpoints (`/api/v1/downloads`)

| HTTP Method & Path | Maps to (`XstreamService`) | Query / Body Parameters | Response |
| :--- | :--- | :--- | :--- |
| `POST /api/v1/downloads` | `start_download(token, output)` | JSON `{"token": "<authorized_token>", "output": "<optional_slug_filename>"}` | `202` Download job JSON |
| `GET /api/v1/downloads` | `list_downloads(status)` | `?status=` | `200` JSON array of download jobs |
| `GET /api/v1/downloads/<token>` | `get_download(token)` | — | `200` Download job JSON |
| `POST /api/v1/downloads/<token>/cancel` | `cancel_download(token)` | — | `200` Updated download job JSON |
| `DELETE /api/v1/downloads/<token>` | `cancel_download(token)` | — | `200` Updated download job JSON |
| `POST /api/v1/downloads/<token>/resume` | `resume_download(token)` | — | `200` Updated download job JSON |
| `POST /api/v1/downloads/<token>/dismiss` | `dismiss_download(token)` | — | `200` Dismissed download job JSON |
| `POST /api/v1/downloads/<token>/delete` | `delete_download_and_file(token)` | — | `200` Deleted download job & file JSON |
| `GET /api/v1/events` | SSE event stream (`topics=downloads`) | `?topics=`, `?once=1` | `200` `text/event-stream` (`event: <topic>`, `data: <json>`) |

> [!TIP]
> A minimal browser sanity-test page is also available at `GET /api-test` for exercising these endpoints interactively.

---

## Error Mapping

- `ValueError` / `ConfigError` → `400 Bad Request` (`{"error": "..."}`)
- `AuthenticationError` → `401 Unauthorized` (`{"error": "..."}`)
- `NotFoundError` → `404 Not Found` (`{"error": "..."}`)
- `ProviderError` → `502 Bad Gateway` (`{"error": "..."}`)

---

## Example Flows (`curl`)

1. **Discover available facets and list top TV show genres:**
   ```bash
   curl -s "http://127.0.0.1:5000/api/facets?type=series"
   curl -s "http://127.0.0.1:5000/api/facets/genres?type=series&limit=10"
   ```

2. **Composable search across all shows (or only your Media Library):**
   ```bash
   curl -s "http://127.0.0.1:5000/api/search?type=series&genre=Sci-Fi&plot=conspiracy"
   curl -s "http://127.0.0.1:5000/api/search?in_library=true&director=Steinberg"
   ```

3. **Search episode titles across your bookmarked Media Library:**
   ```bash
   curl -s "http://127.0.0.1:5000/api/library/episodes/search?q=dulcinea"
   ```

4. **Fetch show details and Season 1 episodes by slug:**
   ```bash
   curl -s "http://127.0.0.1:5000/api/shows/the_expanse/episodes?season=1"
   ```
