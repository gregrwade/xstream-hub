# `xstream-hub`

A Python 3.11+ console CLI utility, REST/SSE API server, and React web UI for browsing Xtream Codes IPTV catalogs, managing a provider-independent Media Library, downloading media with HTTP Range resume, and streaming live TV, VOD, and series in the browser.

## Features
- **Zero third-party dependencies for CLI**: Uses only the Python standard library (optional `flask>=3.0` for the web UI and REST API).
- **React SPA Web UI** (`frontend/`): Tabbed interface with **Library**, **Live**, **Search**, and **Downloads** views.
  - Tabs stay mounted across switches so filters, search queries, pagination, and SSE connections persist (with silent background library refreshes when bookmarks or downloads change, and automatic live-stream teardown when leaving the Live tab).
  - Embedded HTML5 player with **Theater Mode**, **Full Screen**, cached-duration seek bar on both local and remote VOD/series streams, codec probing at download completion, and automatic AAC transcode fallback on playback error or silence.
- **Auto-pause downloads while streaming**: Remote streaming (live channels and un-downloaded VOD/series) automatically pauses active downloads, closes their provider connection, and resumes via HTTP Range after the stream closes and a brief cooldown (`5s`). Local file playback never pauses downloads.
- **Category & adult content exclusion with PIN unlock**: Query-time hiding of excluded categories and `is_adult=1` items in **Live** and **Search**, temporarily unlockable via a PIN dialog.
- **Pluggable provider architecture**: `XtreamClient` implements `StreamProvider`; alternate backends can be registered via `register_provider(name, factory)` and selected with `--provider`.
- **Layered configuration**: Resolves settings in order `CLI flags > Environment variables > config.toml`.

## Running Locally

Run the CLI directly without installing:

```bash
PYTHONPATH=src python3 -m xstream_util --help
```

Or install locally in editable mode:

```bash
pip install -e '.[web]'
xstream --help
```

To run the web UI locally, build the frontend SPA once and start the Flask server:

```bash
npm --prefix frontend install && npm --prefix frontend run build
PYTHONPATH=src python3 -m xstream_util serve --host 127.0.0.1 --port 5000
```

*(Internal Python package/module name remains `xstream-util` / `src/xstream_util/`.)*

## Configuration

By default, `xstream-hub` looks for `config.toml` in:
1. `<data-dir>/config.toml` (when `--data-dir` or `XTREAM_DATA_DIR` is set)
2. `./config.toml` in the current directory
3. `~/.config/xstream-util/config.toml`
4. A custom path via `--config PATH`

See [config.example.toml](../config.example.toml) for a full template. Top-level settings **must stay above** the first `[profiles.*]` section header in TOML. Multiple IPTV services are configured under `[profiles.*]` (selected via `default_profile`, `XTREAM_PROFILE`, or `--profile NAME`), and `downloads_dir` sets the root directory for downloaded media (default `./downloads`).

### Environment Variables
- `XTREAM_DATA_DIR`
- `XTREAM_CACHE_DIR`
- `XTREAM_DOWNLOADS_DIR`
- `XTREAM_PROFILE`
- `XTREAM_URL`
- `XTREAM_USER`
- `XTREAM_PASS`
- `XTREAM_USER_AGENT`
- `XTREAM_PROVIDER`
- `XTREAM_TIMEOUT`
- `XTREAM_MAX_AGE`
- `XTREAM_SKIP_LANGUAGES`
- `XTREAM_ENABLE_CATEGORY_EXCLUSION`
- `XTREAM_EXCLUDE_CATEGORIES`
- `XTREAM_EXCLUDE_ADULT_FLAG`
- `XTREAM_UNLOCK_PIN`
- `XTREAM_UNLOCK_TTL_SECONDS`

## Adult Mode (Category & `is_adult` Exclusion)

By default, `xstream-hub` hides excluded categories and streams flagged with `is_adult=1` in **Live** and **Search** at **query time** (rows stay indexed in `catalog.db`, so unlocking/locking takes effect immediately with no re-sync). Already-bookmarked items in **Library** remain unaffected.

### Configure in `config.toml`
Place these top-level keys **above** `[profiles.*]`:

```toml
# Enable/disable category and is_adult filtering (default: true)
enable_category_exclusion = true
# Case-insensitive substring patterns matched against category names
exclude_categories = ["ADULT", "XXX", "18+", "PORN"]
# Also hide items flagged with is_adult=1 by the Xtream provider (default: true)
exclude_adult_flag = true
# PIN used to temporarily unlock filtered categories (default: "1234")
unlock_pin = "1234"
# Unlock session duration in seconds before auto-locking (3600 = 1 hour)
unlock_ttl_seconds = 3600
```

- **Disable filtering completely:** Set `enable_category_exclusion = false` (or `XTREAM_ENABLE_CATEGORY_EXCLUSION=false`) and restart the server.
- **Filter by category names only (ignore Xtream's `is_adult` flag):** Set `exclude_adult_flag = false` (or `XTREAM_EXCLUDE_ADULT_FLAG=false`).
- **Customize matched categories:** Edit `exclude_categories` (comma-separated via `XTREAM_EXCLUDE_CATEGORIES`). Matching is case-insensitive substring matching (e.g. `"ADULT"` matches `US | ADULT 18+`).

### Temporarily Unlock / Re-lock in the Web UI
- **Unlock:** Tap/click the **already-selected `Live` or `Search` tab** to open the PIN dialog, enter `unlock_pin` (default `1234`), and submit. This sets an expiring `HttpOnly` session cookie on the server (`POST /api/adult/unlock`) and immediately refreshes **Live** and **Search**.
- **Unlocked indicator:** A small amber dot appears on the `Live` and `Search` tabs while excluded categories are unlocked.
- **Re-lock:** Tap/click the active `Live` or `Search` tab again and click **Lock Now** (`POST /api/adult/lock`). Any active live stream stops immediately when re-locking, and excluded categories disappear from **Live** and **Search** right away (or wait for `unlock_ttl_seconds` to expire).

*(After upgrading from an earlier version, run a cache refresh/clear once so `is_adult` flags from Xtream are populated in `catalog.db`.)*

## CLI Examples

```bash
# Verify account credentials
PYTHONPATH=src python3 -m xstream_util info-account

# List VOD categories
PYTHONPATH=src python3 -m xstream_util categories --type vod

# Search series
PYTHONPATH=src python3 -m xstream_util list --type series --search "expanse"

# Inspect metadata (and episodes for series)
PYTHONPATH=src python3 -m xstream_util metadata --type series --id 301

# Get stream/download links (default format: URLs)
PYTHONPATH=src python3 -m xstream_util links --type series --id 301 --season 1 --episode 1

# Generate a wget download script using links --format script
PYTHONPATH=src python3 -m xstream_util links --type series --id 301 --format script > download.sh

# Download and cache categories and show list for a given type
PYTHONPATH=src python3 -m xstream_util cache --type series

# Query strictly from local JSON cache files (zero network calls)
PYTHONPATH=src python3 -m xstream_util --provider cache list --type series --search "expanse"

# Search categories and pipe the matched ID into list (fails if 0 or >1 match)
PYTHONPATH=src python3 -m xstream_util categories --type series --search "REALITY SHOWS" --id-only \
  | PYTHONPATH=src python3 -m xstream_util list --type series --category-id -

# Default 'auto' provider: uses local cache if younger than --max-age (default 86400s), else fetches & caches
PYTHONPATH=src python3 -m xstream_util --max-age 1800 list --type series --search "expanse"

# Show all languages (override skip_languages filter)
PYTHONPATH=src python3 -m xstream_util --all-languages list --type series --search "expanse"

# Start an async (resumable) download using an authorized link token from `links`
PYTHONPATH=src python3 -m xstream_util download <LINK_TOKEN> -o the_expanse_s01e01

# List all downloads, filter by status (queued/downloading/paused/completed/failed/cancelled), poll, or cancel
PYTHONPATH=src python3 -m xstream_util downloads
PYTHONPATH=src python3 -m xstream_util downloads --status paused
PYTHONPATH=src python3 -m xstream_util downloads --token <TOKEN>
PYTHONPATH=src python3 -m xstream_util download-cancel <TOKEN>

# Virtual Media Library (bookmark, list, inspect by season)
PYTHONPATH=src python3 -m xstream_util bookmark --type series --id 44545
PYTHONPATH=src python3 -m xstream_util library
PYTHONPATH=src python3 -m xstream_util library-show the_expanse --season 1
```

## Local Cache & Catalog Database

`categories`, `list`, and `metadata` persist normalized data under `<cache-dir>` (default `./.cache/`, or `<data-dir>/cache/` when `XTREAM_DATA_DIR` / `--data-dir` is set, overridable via `--cache-dir` or `XTREAM_CACHE_DIR`):
- **SQLite catalog (`catalog.db`)**: Stores indexed categories, shows (including `is_adult` and VOD `duration`), episode metadata (`provider_episodes`), FTS5 search indexes, and the provider-independent Media Library (`library_items` / `library_episodes`).
- **Completed media metadata (`<cache-dir>/media/`)**: Stores completion records including probed video/audio codecs and duration (used to avoid blocking playback startup).
- **Download worker state (`<cache-dir>/downloads/`)**: Stores active/paused/stopped download jobs, `.download.lock`, active remote stream leases (`.active_streams/`), and resume cooldown state (`.stream_cooldown`).
- **Profile-isolated JSON cache (`<cache-dir>/<profile>/`)**: Stores normalized JSON files per profile (`categories_<type>.json`, `list_<type>[_cat_<id>][_search_<query>].json`, `metadata_<type>_<id>.json`).

## Web UI & REST API

When running `xstream serve`, the server serves the React SPA (`/`), the REST & SSE API (`/api/*`), media/live streaming endpoints (`/media/stream`, `/live/stream`, `/api/streams/<token>`), and a browser sanity-test page at `/api-test`. See [rest_api_design.md](./rest_api_design.md) for endpoint details.

## Docker

The included `Dockerfile` builds the React frontend and packages `xstream-hub` (Python package `xstream-util[web]`) with `ffmpeg`, exposes port `5000`, and mounts `/data` (`XTREAM_DATA_DIR=/data`) and `/downloads` (`XTREAM_DOWNLOADS_DIR=/downloads`):

```bash
# Pull the published image
docker run -d -p 5000:5000 -v ./data:/data -v ./downloads:/downloads gregrw/xstream-hub:latest

# Or build locally
docker build -t xstream-hub:latest .
docker run -d -p 5000:5000 -v ./data:/data -v ./downloads:/downloads xstream-hub:latest
```

To bump `VERSION`, build, and push `:VERSION` and `:latest` to Docker Hub (`gregrw/xstream-hub`), run `./deploy.sh`.

## Running Tests

```bash
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -v
npm --prefix frontend run build
```
