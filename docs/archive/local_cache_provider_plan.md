# Plan: `LocalCacheProvider`

A read-only `StreamProvider` implementation (`"cache"`) that serves categories, show listings, metadata, and stream links strictly from local normalized JSON files under `.cache/` (or `--cache-dir PATH`) with zero network requests.

## Design
- **Module**: `src/xstream_util/local_cache.py`
- **Registered name**: `"cache"` via `register_provider("cache", LocalCacheProvider)`
- **Data source**: Normalized JSON files written by `cache.py` (`categories_<type>.json`, `list_<type>.json`, `metadata_<type>_<id>.json`).
- **Behavior**:
  - `authenticate()`: Verifies `cache_dir` exists and returns local status info.
  - `get_categories(content_type)`: Loads `categories_<type>.json`; raises `NotFoundError` if missing.
  - `list_shows(content_type, category_id, search)`: Loads `list_<type>.json` and filters in memory by `category_id` and `search`; falls back to exact filtered cache filename (`list_<type>[_cat_<id>][_search_<query>].json`) if the full list file is absent.
  - `get_metadata(content_type, item_id)`: Loads `metadata_<type>_<id>.json`; raises `NotFoundError` if missing.
  - `get_stream_links(...)`: Uses cached metadata (for VOD/series) and configured `url`/`username`/`password` to build direct stream URLs without contacting the server.
- **CLI Integration**:
  - Pass `cache_dir` into `get_provider(...)` from `cli.py`.
  - Skip redundant cache writes when `--provider cache` is active.
