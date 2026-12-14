# Implementation Plan: `xstream-util`

A zero-dependency Python 3.12+ console CLI utility for interacting with Xtream Codes IPTV APIs to retrieve show listings, metadata, and stream download links, designed around a pluggable provider interface so alternate stream parsing/fetching backends can be added later.

## Goals & Constraints
- **Zero third-party runtime dependencies**: Uses only the Python standard library (`urllib`, `json`, `argparse`, `dataclasses`, `typing`/`abc`, `http.server`, `unittest`).
- **Pluggable architecture**: Define a clear `StreamProvider` interface and registry so `XtreamClient` is the initial backend, and future backends (e.g., M3U, Stalker, or local JSON) can be plugged in without touching CLI or domain logic.
- **Local-first & self-contained**: Standard `src/` layout with `pyproject.toml`, runnable directly via `python3 -m xstream_util` or installed locally (`pip install -e .` / `xstream`). Includes a zero-dependency local mock Xtream HTTP server for offline testing.
- **Documentation**: All project documents (including this plan and README files) are stored under `docs/`.

---

## Proposed File Structure

```text
xstream-util/
├── pyproject.toml
├── docs/
│   ├── implementation_plan.md
│   └── README.md
├── src/
│   └── xstream_util/
│       ├── __init__.py
│       ├── __main__.py
│       ├── models.py        # Normalized dataclasses & enums
│       ├── provider.py      # StreamProvider protocol/ABC + provider registry
│       ├── xtream.py        # XtreamClient implementation (stdlib HTTP/JSON)
│       └── cli.py           # argparse CLI & output formatters
└── tests/
    ├── __init__.py
    ├── mock_server.py       # Local stdlib http.server mock Xtream API
    ├── test_xtream.py       # XtreamClient & pluggable provider tests
    └── test_cli.py          # CLI subcommands & formatting tests
```

---

## Component Design

### 1. Domain Models (`models.py`)
Normalized, provider-agnostic dataclasses:
- `ContentType(Enum)`: `LIVE`, `VOD`, `SERIES`
- `Category`: `id`, `name`, `parent_id`, `content_type`
- `ShowItem`: `id`, `name`, `content_type`, `category_id`, `stream_icon`, `container_extension`, `rating`, `added`
- `Episode`: `id`, `episode_num`, `season_num`, `title`, `container_extension`, `duration`, `plot`
- `ShowMetadata`: `id`, `name`, `content_type`, `plot`, `cast`, `director`, `genre`, `release_date`, `rating`, `duration`, `cover_url`, `container_extension`, `seasons` (mapping/list of `Episode` for series)
- `StreamLink`: `id`, `title`, `url`, `container_extension`, `content_type`

### 2. Pluggable Provider Interface (`provider.py`)
- `StreamProvider` (ABC / Protocol) defining:
  - `authenticate() -> dict` (account/server status)
  - `get_categories(content_type: ContentType) -> list[Category]`
  - `list_shows(content_type: ContentType, category_id: str | None = None, search: str | None = None) -> list[ShowItem]`
  - `get_metadata(content_type: ContentType, item_id: str) -> ShowMetadata`
  - `get_stream_links(content_type: ContentType, item_id: str, season: int | None = None, episode: int | None = None, ext: str | None = None) -> list[StreamLink]`
- Provider registry (`register_provider(name, factory)`, `get_provider(name, **config)`) pre-registered with `"xtream": XtreamClient`, allowing new implementations to be plugged in via registration or `--provider`.

### 3. `XtreamClient` (`xtream.py`)
Implements `StreamProvider` using `urllib.request`, `urllib.parse`, and `json`:
- Calls `{base_url}/player_api.php?username=...&password=...&action=...`:
  - `get_live_categories`, `get_vod_categories`, `get_series_categories`
  - `get_live_streams`, `get_vod_streams`, `get_series`
  - `get_vod_info` (`vod_id`), `get_series_info` (`series_id`)
- Builds direct stream/download URLs:
  - **Live**: `{base_url}/live/{username}/{password}/{stream_id}.{ext}` (default `ts` or `m3u8`)
  - **VOD**: `{base_url}/movie/{username}/{password}/{stream_id}.{ext}`
  - **Series episode**: `{base_url}/series/{username}/{password}/{episode_id}.{ext}`
- Configurable timeout, custom `User-Agent`, and clean error types (`XtreamError`, `AuthenticationError`, `NotFoundError`).

### 4. Configuration & Console CLI (`config.py`, `cli.py`)
Connection parameters are resolved in priority order:
1. **CLI flags**: `--url`, `--username`, `--password`, `--user-agent`, `--timeout`, `--provider`
2. **Environment variables**: `XTREAM_URL`, `XTREAM_USER`, `XTREAM_PASS`, `XTREAM_USER_AGENT`, `XTREAM_PROVIDER`
3. **JSON config file** (`--config PATH`, or default lookup: `./config.json` then `~/.config/xstream-util/config.json`)

`argparse`-based CLI:
- Global options: `--config`, `--url`, `--username`, `--password`, `--user-agent`, `--provider` (default `xtream`), `--json` (raw JSON output), `--timeout`
- Subcommands:
  - `info-account` — verify credentials and print server/account status
  - `categories --type {live,vod,series}` — list categories
  - `list --type {live,vod,series} [--category-id ID] [--search QUERY]` — list shows/channels
  - `metadata --type {vod,series} --id ID` — show metadata (and seasons/episodes for series)
  - `links --type {live,vod,series} --id ID [--season N] [--episode N] [--ext EXT]` — output stream/download URLs

---

## Verification Plan
- **Unit & Integration Tests** (`python3 -m unittest discover -s tests`):
  - Spin up the local stdlib `http.server` mock Xtream API in `tests/mock_server.py`.
  - Verify `XtreamClient` against all endpoints (auth, categories, listings, VOD/series metadata, stream link generation, error handling).
  - Verify a custom/dummy `StreamProvider` can be registered and selected via the provider registry.
  - Verify CLI subcommands and `--json` vs text output.
- **Zero-dependency check**: Run directly with `PYTHONPATH=src python3 -m xstream_util --help` using only system Python 3.12.
