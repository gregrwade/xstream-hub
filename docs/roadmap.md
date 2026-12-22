VERSION 1.0 (initial release)
- add ability to exclude certain categories (intended to hide adult content)
  - add shows falling under that category must be exluded
  - add a magic way to unlock the functionality for now
  - is there an adult content flag already present in media?
  - a config value configurations this exclusion or not

- add intelligence to stop multiple shows showing up in media library
  - only begin this task after generating a plan and having it approved!
  - e.g. expanse and expanse 4k, and any number of other filename additions
  - study existing examples from media library and streaming service
- add a way to login and limit to specific users by name or email address
- add external access to the home network (reverse proxy, gui, etc)

VERSION 1.1 (add subscription and scheduling)
- add per user history of what has been played back (little red line overlay under thumbnails)
- add notifications via gmail and/or github
- add series and season subscription buttons
- add background discovery of new episodes
- add multiple stream support
  - which stream have the currently desired show?
  - which is the best quality?
  - auto pause downloads feature continues if downloader's service must be used for the requested stream.

VERSION 1.2 (add gui based configuration)
- add download ordering
- add a config editor screen and operation without manually editing a config file

VERSION 1.3 (future ai playground)
- investigate MCP servers
- ai-agent work
  - list my shows
  - download a show
- find related shows by actor/genre
- re-organize and/or import existing media files
  - analyze and suggest moves
  - process a folder of files and move them to subfolders
- find best matching episode across providers
- ask requests like "please download the missing seasons of the expanse".

IDEAS
- add optional LRU concept
  - use no more than X gigabytes of download space. 
  - user marks shows/series as "important" to prevent deletion.
  - add a page showing the visual representation of disk usage and what can be deleted.

DONE
- add auto pause of downloads when playing back a stream
- keep SPA tab state across navigation with silent library auto-refresh
- give the project a better name
- add a stream option next to download buttons
  - change "preview" button to show "watch".
- add intelligence about whether or not audio stream conversion will be needed (implemented and rolled back due to startup delay)

