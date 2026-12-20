- **Build a new JS client page using our API**
  - Single-page frontend consuming `/api/*` exclusively (search, facet filters, library management, episode browser, download queue).
  - Mobile-friendly responsive layout.
  - Show all REST functionality.
  - Proper download manager with realtime updates.
- **Add show subscriptions per season to auto-download in the background**
  - Let bookmarked series subscribe to specific seasons (or all/new episodes) and have a background scheduler poll for newly available IPTV episodes and queue downloads automatically.
- **Add notifications via WhatsApp and/or Gmail**
  - Send alerts when queued downloads complete/fail or when subscribed shows get new episodes.
- **Add login/logout & access control**
  - Decide whether user accounts are needed (e.g., per-user Media Library bookmarks sharing `catalog.db` & `/downloads`) or if a single-admin login + API keys for MCP/agent access is enough. Consider
  a list of pre-approved email addresses, and google/gmail based login.
- **Add cache versioning**
  - Add `schema_version` / `cache_version` on cached rows so a startup background process can scan for out-of-date cache rows with missing fields (e.g., newly added ratings) and automatically upgrade/refresh them in the background.
- ~~**REST API test page (`/api-test`)**~~
  - ~~Minimal browser sanity-test page showing the exact `GET /api/...` URL, HTTP status, timing, and formatted JSON output for `/api/search`, `/api/facets`, `/api/library/episodes/search`, `/api/shows/*`, `/api/movies/*`, and `/api/v1/downloads`.~~
- ~~**Validate existing documentation validity**~~
  - ~~Audit `docs/README.md`, `docs/rest_api_design.md`, and `docs/media_library_architecture.md` against the current SQLite `catalog.db`, Docker `/data` & `/downloads` layout, and CLI flags; remove very old and out-of-date sections.~~
- ~~**Add a live stream preview**~~
  - ~~Extend `/preview` + `ffmpeg` to proxy/transcode live channels (`ContentType.LIVE`) into browser-playable fragmented MP4 or HLS without exposing raw provider credentials.~~
- ~~**Add git integration into ai**~~
  - ~~Investigate reduced privileges git access for MCP / AI agent use.~~
  - ~~investigate MCP use for GIT integration into ai and tools~~
  - ~~give permissions to deploy docker build as well. directly instead of script?~~
- ~~**Add theater mode**~~
  - ~~Add theater mode for movies and TV shows (web client) with full browser width playback.~~




FUTURE AI
- investigate MCP servers and how to use them
- ask AI questions about 
- ai-agent work
    - list my shows
    - download a show    
- find related shows by actor/genre
- re-organize and/or import existing media files
    - analyze and suggest moves
    - process a folder of files and move them to subfolders
- find best matching episode across providers






