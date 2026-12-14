# Implementation Plan: Virtual Media Library

## Overview
Evolve `xstream-util` so the home page (`/`) is a **slug-based Virtual Media Library** of bookmarked movies and series, while **Browse IPTV** (`/iptv`) houses the existing `Live / VOD / Series` catalog browser. Series are broken down **by season**, using **TVMaze** (zero-config, no API key) for canonical episode lists, `.cache/media/` + `downloads/` for local availability highlights, and dynamic IPTV provider search (matched by `canonical_slug`) to queue missing episodes for download.

---

## 1. File System Layout
- `.cache/library/<show_slug>.json` — Bookmarked movies & series (`slug`, `name`, `content_type`, `plot`, `genre`, `release_date`, `rating`, `cover_url`, `bookmarked_at`).
- `.cache/tvmaze/<show_slug>.json` — Cached TVMaze show + episodes response (TTL-cached, stdlib `urllib.request`).
- `.cache/media/<item_slug>.json` — Existing 1:1 completed download metadata.
- `downloads/<item_slug>.<ext>` — Existing downloaded media files.

---

## 2. New & Updated Modules

### A. `src/xstream_util/library.py`
- `bookmark_show(library_dir, meta: ShowMetadata, slug: str) -> dict`
- `remove_bookmark(library_dir, slug: str) -> bool`
- `list_bookmarks(library_dir) -> list[dict]`
- `get_bookmark(library_dir, slug: str) -> dict`
- `find_local_media(media_dir, downloads_dir) -> dict[str, dict]` — indexes locally downloaded files by extensionless `slug` (e.g. `the_expanse_s01e01`).

### B. `src/xstream_util/tvmaze.py`
- Zero-dependency client using `urllib.request` + `json`:
  - `fetch_show_episodes(query: str, cache_dir: Path, slug: str, max_age: float = 86400) -> list[Episode]`
  - Calls `https://api.tvmaze.com/singlesearch/shows?q=<query>&embed=episodes`.
  - Graceful fallback (returns `[]` if offline or show not found on TVMaze, falling back to IPTV metadata + local files).

### C. `src/xstream_util/service.py` (`XstreamService`)
- `bookmark_item(content_type, item_id)` / `remove_bookmark(slug)` / `list_library()`
- `get_library_series(slug, season: int | None = None)`:
  1. Loads bookmark from `.cache/library/<slug>.json`.
  2. Fetches canonical episode list from TVMaze (cached in `.cache/tvmaze/<slug>.json`).
  3. Checks local availability in `.cache/media/` + `downloads/`.
  4. Dynamically searches the active IPTV provider's series list for `canonical_slug(show.name) == slug`, fetches matching `StreamLink`s, and authorizes tokens for any available episodes.
  5. Groups everything **by season** (`{season_num: [episode_rows...]}`), marking each episode as `downloaded: true/false` and attaching `download_token` if available from IPTV.
- `get_library_vod(slug)`: Checks local `.cache/media/<slug>.json` + dynamic IPTV VOD search by `canonical_slug`.

### D. `src/xstream_util/web.py`
- **Top Nav**: `Media Library` (`/`), `Browse IPTV` (`/iptv`), `Downloads` (`/downloads`).
- **`/`**: Virtual Media Library (lists bookmarked series & movies; empty state with link to `/iptv`).
- **`/iptv`**: Existing `Live / VOD / Series` browser (previously at `/`).
- **`/item/<type>/<id>`**: Adds **Add to Library** / **In Library (Remove)** `<form>` button.
- **`/library/<slug>`**:
  - For **series**: Season selector (`/library/<slug>?season=1`) + season-grouped episode table showing **all** episodes, **highlighting** locally downloaded episodes, and offering **Download** buttons for missing episodes found on IPTV.
  - For **VOD**: Shows local availability status or **Download** button from IPTV.

### E. `src/xstream_util/cli.py`
- `library` — list bookmarked items
- `bookmark --type {vod,series} --id ID` — bookmark an item
- `library-show <slug> [--season N]` — show season/episode availability & tokens

---

## 3. Verification Plan
- Unit tests with mocked TVMaze responses + `MockXtreamServer`:
  - Bookmarking and listing `.cache/library/<slug>.json`
  - Season grouping with partial local downloads (e.g., S01E01 downloaded, S01E02 missing on disk but available on IPTV)
  - Dynamic slug matching across IPTV shows
  - TVMaze offline/not-found graceful fallback
