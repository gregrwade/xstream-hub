# Virtual Media Library — Vision Summary

## 1. Navigation & Home Page
- **Home (`/`)**: The **Virtual Media Library** (initially empty), listing all bookmarked movies and series.
- **Top Nav (`Browse IPTV`)**: Leads to the existing IPTV catalog browser (`Live / VOD / Series` → categories → shows → items).

## 2. Bookmarking & Slug-Based Identity
- While browsing IPTV, a **Bookmark / Add to Library** action saves the movie or series into the Media Library.
- **Provider-independent identity**: Library entries are keyed and matched by **canonical slug** (e.g. `the_expanse`), not Xtream IDs, so they remain decoupled from any single IPTV service.

## 3. File System Layout
Follows the existing local JSON-file convention:
- **Library bookmarks**: `.cache/library/<show_slug>.json` (bookmarked series & movies)
- **Completed downloads metadata**: `.cache/media/<item_slug>.json` (1:1 with downloaded files)
- **Downloaded media files**: `downloads/<item_slug>.<ext>`

## 4. Season Breakdown & Dynamic Episode Availability
- **By season**: Series pages group episodes **by season** rather than a single flat list.
- **All episodes shown**: Every episode in the season is listed, whether downloaded or not.
- **Local availability highlight**: Episodes already present in `downloads/` / `.cache/media/` are highlighted as locally available.
- **Dynamic IPTV lookup**: Opening a bookmarked series/season in the Media Library dynamically searches/checks the IPTV provider (by canonical slug) for matching streams so any missing episode can be queued for download immediately.
