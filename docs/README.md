# `xstream-hub`

A zero-dependency Python 3.11+ console CLI utility and optional Flask web/REST server for querying Xtream Codes IPTV APIs for show listings, metadata, and stream download links, built around a pluggable `StreamProvider` interface.

## Features
- **Zero third-party dependencies for CLI**: Uses only the Python standard library (optional `flask>=3.0` for the web UI and REST API).
- **Pluggable provider architecture**: `XtreamClient` implements `StreamProvider`; alternate backends can be registered via `register_provider(name, factory)` and selected with `--provider`.
- **Layered configuration**: Resolves settings in order `CLI flags > Environment variables > config.toml`.

## Running Locally

Run directly without installing:

```bash
PYTHONPATH=src python3 -m xstream_util --help
```

Or install locally in editable mode:

```bash
pip install -e .
xstream --help
```

To enable the server-rendered Flask web UI (requires Flask, e.g. `pip install flask` or `sudo apt install python3-flask`):

```bash
PYTHONPATH=src python3 -m xstream_util serve --host 127.0.0.1 --port 5000
```

## Configuration

By default, the CLI looks for `config.toml` in `<data-dir>/config.toml` (when `--data-dir` or `XTREAM_DATA_DIR` is set), then `./config.toml` in the current directory, then `~/.config/xstream-util/config.toml`, or a custom path via `--config PATH`. Multiple IPTV services are configured under `[profiles.*]` (selected via `default_profile`, `XTREAM_PROFILE`, or `--profile NAME`), and `downloads_dir` sets the root directory for downloaded media (default `./downloads`).

Environment variables:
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

# Show all languages (override default non-EN skip-languages filter)
PYTHONPATH=src python3 -m xstream_util --all-languages list --type series --search "expanse"

# Start an async (resumable) download using an authorized link token from `links`
PYTHONPATH=src python3 -m xstream_util download <LINK_TOKEN> -o the_expanse_s01e01

# List all downloads or poll by token, and cancel by token
PYTHONPATH=src python3 -m xstream_util downloads
PYTHONPATH=src python3 -m xstream_util downloads --token <TOKEN>
PYTHONPATH=src python3 -m xstream_util download-cancel <TOKEN>

# Virtual Media Library (bookmark, list, inspect by season)
PYTHONPATH=src python3 -m xstream_util bookmark --type series --id 44545
PYTHONPATH=src python3 -m xstream_util library
PYTHONPATH=src python3 -m xstream_util library-show the_expanse --season 1
```

## Local Cache & Catalog Database

`categories`, `list`, and `metadata` automatically persist normalized data under `<cache-dir>` (default `./.cache/`, or `<data-dir>/cache/` when `XTREAM_DATA_DIR` / `--data-dir` is set, overridable via `--cache-dir` or `XTREAM_CACHE_DIR`):
- **SQLite catalog (`catalog.db`)**: Stores indexed categories, shows, metadata, FTS5 search indexes, and the provider-independent Media Library (`library_items` / `library_episodes`).
- **Profile-isolated JSON cache (`<cache-dir>/<profile>/`)**: Stores normalized JSON files per profile (`categories_<type>.json`, `list_<type>[_cat_<id>][_search_<query>].json`, `metadata_<type>_<id>.json`).

## Web UI & REST API

When running `xstream serve`, the server exposes both the server-rendered Flask web UI (`/`) and the JSON REST API (`/api/*`, plus a browser sanity-test page at `/api-test`). See [rest_api_design.md](./rest_api_design.md) for endpoint details.

## Docker

The included `Dockerfile` packages `xstream-hub` (Python package `xstream-util[web]`) with `ffmpeg`, exposes port `5000`, and mounts `/data` (`XTREAM_DATA_DIR=/data`) and `/downloads` (`XTREAM_DOWNLOADS_DIR=/downloads`):

```bash
docker build -t xstream-hub:latest .
docker run -d -p 5000:5000 -v ./data:/data -v ./downloads:/downloads xstream-hub:latest
```

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```
