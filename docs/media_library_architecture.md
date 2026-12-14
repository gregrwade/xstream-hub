# Media Library & Multi-Service Architecture

## Goals & Design Decisions

1. **Xtream IDs Are Ephemeral**
   - IPTV providers can renumber or replace `stream_id`, `series_id`, and `episode_id` during library re-imports, and IDs are unrelated across different IPTV services.
   - The local media library must **not** rely on Xtream IDs as durable primary keys; Xtream `(profile, id)` pairs are treated only as temporary source references.

2. **Multi-Service Profiles & Isolated Caching**
   - `config.toml` stores multiple named IPTV services under `[profiles.*]` (selected via `default_profile`, `XTREAM_PROFILE`, or `--profile <name>`).
   - Local JSON cache files are isolated per profile under `<cache-dir>/<profile>/` (default `.cache/<profile>/`, or `<data-dir>/cache/<profile>/` when `XTREAM_DATA_DIR` is set) so catalogs from different services never overwrite each other.
   - `catalog.db` (SQLite with WAL + FTS5) indexes catalog entries per profile alongside the provider-independent Media Library (`library_items` and `library_episodes` keyed by `(content_type, slug)`).

3. **Canonical Show Identity & In-Place Upgrades**
   - Downloaded filenames use a canonical show slug (e.g., `the_expanse_s01e01.mkv`), stripping source/language prefixes (`EN -`, `D+ -`, `NF -`) and quality tags (`4K`, `UHD`, `1080p`, `HDR`).
   - Only one copy of an episode/movie is kept; upgrading quality from any service replaces the same canonical filename in place.

4. **Data & Downloads Volume Locations**
   - `XTREAM_DATA_DIR` / `--data-dir` (mapped to `/data` in Docker) sets the persistent root for `config.toml` and `cache/`.
   - `downloads_dir` in `config.toml` (default `./downloads`, overridable via `XTREAM_DOWNLOADS_DIR` or `--downloads-dir`, mapped to `/downloads` in Docker) specifies the root directory / volume mount for downloaded media.
