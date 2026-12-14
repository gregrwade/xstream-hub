"""Local JSON-backed Virtual Media Library bookmarks and local media indexing."""

from __future__ import annotations

import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .models import ContentType, ShowMetadata
from .provider import NotFoundError

_ITEM_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_]*$")
_EPISODE_SUFFIX_RE = re.compile(r"_s\d{2}e\d{2}$")
_LEADING_TAG_RE = re.compile(
    r"^(?:[|\[(][A-Za-z0-9+_-]{1,8}[|\])]\s*|[A-Za-z0-9+]{1,6}\s*[-:|]\s*)"
)
_YEAR_TAG_RE = re.compile(
    r"[\(\[]\s*(?:19|20)\d{2}(?:\s*[-–—]\s*(?:(?:19|20)\d{2}|present)?)?\s*[\)\]]",
    re.IGNORECASE,
)
_REGION_TAG_RE = re.compile(r"[\(\[]\s*[A-Z]{2,3}\s*[\)\]]")
_QUALITY_TOKEN_RE = re.compile(
    r"\b(?:4k|uhd|fhd|hd|sd|2160p|1080p|720p|hdr|hevc|x264|x265)\b",
    re.IGNORECASE,
)


_VIDEO_EXTENSIONS = {".mkv", ".mp4", ".avi", ".mov", ".m4v", ".ts", ".webm"}
_EPISODE_SE_RE = re.compile(r"(?:^|[._\s-])s(\d{1,2})e(\d{1,2})(?=$|[._\s-])", re.IGNORECASE)
_EPISODE_X_RE = re.compile(r"(?:^|[._\s-])(\d{1,2})x(\d{1,2})(?=$|[._\s-])", re.IGNORECASE)
_SEASON_FOLDER_RE = re.compile(r"^(?:season|s)\s*\d{1,2}$", re.IGNORECASE)
_LANG_CODE_RE = re.compile(
    r"(?:^|[|\[(\._\s-])(EN|ENG|FR|FRE|FRA|ES|SPA|DE|GER|IT|ITA|PT|POR|NL|RU|JP|JPN|KO|KOR|ZH|AR|LA|LAT|MULTI)(?=$|[|\])\._\s-])",
    re.IGNORECASE,
)
_SCENE_CUTOFF_RE = re.compile(
    r"(?:^|[._\s-])(?:4k|uhd|fhd|hd|sd|2160p|1080p|720p|480p|bluray|bdrip|brrip|web[-_.\s]?dl|webrip|hdtv|dvdrip|x264|x265|h\.?264|h\.?265|hevc|hdr10?|dv|aac|ac3|dts|atmos|remux|proper|repack|extended|unrated)\b",
    re.IGNORECASE,
)
_INLINE_YEAR_CUTOFF_RE = re.compile(r"[._\s-]+[\(\[]?(19|20)\d{2}[\)\]]?(?=$|[._\s-])")
_JUNK_SLUGS = {
    "",
    "stream",
    "video",
    "movie",
    "series",
    "episode",
    "sample",
    "trailer",
    "unknown",
    "download",
    "file",
    "clip",
    "test",
}


def _extract_language(*texts: str) -> str | None:
    for txt in texts:
        if not txt:
            continue
        m = _LANG_CODE_RE.search(txt)
        if m:
            return m.group(1).upper()
    return None


def _clean_guessed_title(raw: str) -> str:
    text = raw.replace(".", " ").replace("_", " ").strip()
    text = clean_display_title(text)
    m_scene = _SCENE_CUTOFF_RE.search(text)
    if m_scene and m_scene.start() > 0:
        text = text[: m_scene.start()].strip()
    m_year = _INLINE_YEAR_CUTOFF_RE.search(text)
    if m_year and m_year.start() > 0:
        text = text[: m_year.start()].strip()
    text = re.sub(r"[-:|]+$", "", text).strip()
    text = re.sub(r"\s+", " ", text).strip()
    if text and text == text.lower():
        text = text.title()
    return text


def guess_media_info(rel_path: str) -> dict[str, Any]:
    """Guess type, title, season/episode, language, and canonical target path from a relative path."""
    p = Path(rel_path)
    ext = p.suffix.lower()
    stem = p.stem
    parent_parts = [part for part in p.parent.parts if part not in ("", ".")]
    non_season_parents = [part for part in parent_parts if not _SEASON_FOLDER_RE.match(part)]
    parent_hint = non_season_parents[-1] if non_season_parents else ""

    language = _extract_language(stem, parent_hint)

    if ext not in _VIDEO_EXTENSIONS:
        return {
            "can_import": False,
            "guess_reason": f"Unsupported file extension '{ext or '(none)'}'",
            "guessed_type": "unknown",
            "guessed_title": "",
            "guessed_season": None,
            "guessed_episode": None,
            "guessed_language": language,
            "show_slug": "",
            "proposed_filename": "",
            "proposed_rel_path": "",
        }

    season_num: int | None = None
    episode_num: int | None = None
    raw_title = ""
    ct = ContentType.VOD

    m_ep = _EPISODE_SE_RE.search(stem) or _EPISODE_X_RE.search(stem)
    if m_ep:
        ct = ContentType.SERIES
        season_num = int(m_ep.group(1))
        episode_num = int(m_ep.group(2))
        raw_title = stem[: m_ep.start()].strip(" ._-")
        if not raw_title and parent_hint:
            raw_title = parent_hint
    else:
        raw_title = stem

    title = _clean_guessed_title(raw_title)
    show_slug = re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_")

    alpha_count = sum(1 for ch in title if ch.isalpha())
    if (
        not show_slug
        or show_slug in _JUNK_SLUGS
        or show_slug.isdigit()
        or alpha_count < 2
    ):
        return {
            "can_import": False,
            "guess_reason": "Cannot accurately determine title from filename",
            "guessed_type": ct.value,
            "guessed_title": title,
            "guessed_season": season_num,
            "guessed_episode": episode_num,
            "guessed_language": language,
            "show_slug": "",
            "proposed_filename": "",
            "proposed_rel_path": "",
        }

    if ct == ContentType.SERIES and (season_num == 0 and episode_num == 0):
        return {
            "can_import": False,
            "guess_reason": "Invalid season/episode numbers (S00E00)",
            "guessed_type": ct.value,
            "guessed_title": title,
            "guessed_season": season_num,
            "guessed_episode": episode_num,
            "guessed_language": language,
            "show_slug": "",
            "proposed_filename": "",
            "proposed_rel_path": "",
        }

    if ct == ContentType.SERIES and season_num is not None and episode_num is not None:
        proposed_filename = f"{show_slug}_s{season_num:02d}e{episode_num:02d}{ext}"
    else:
        proposed_filename = f"{show_slug}{ext}"

    return {
        "can_import": True,
        "guess_reason": None,
        "guessed_type": ct.value,
        "guessed_title": title,
        "guessed_season": season_num,
        "guessed_episode": episode_num,
        "guessed_language": language,
        "show_slug": show_slug,
        "proposed_filename": proposed_filename,
        "proposed_rel_path": f"{show_slug}/{proposed_filename}",
    }


def clean_display_title(name: str) -> str:
    """Strip IPTV language prefixes, year/region tags, and quality tokens from a title."""
    cleaned = name.strip()
    while True:
        updated = _LEADING_TAG_RE.sub("", cleaned, count=1).strip()
        if updated == cleaned:
            break
        cleaned = updated
    cleaned = _YEAR_TAG_RE.sub(" ", cleaned)
    cleaned = _REGION_TAG_RE.sub(" ", cleaned)
    cleaned = _QUALITY_TOKEN_RE.sub(" ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned or name.strip()


def canonical_slug(name: str) -> str:
    """Normalize a show/movie title into a durable canonical slug."""
    return re.sub(r"[^a-z0-9]+", "_", clean_display_title(name).lower()).strip("_") or "stream"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _write_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    tmp_path.replace(path)


def bookmark_show(
    library_dir: Path,
    meta: ShowMetadata,
    slug: str,
) -> dict[str, Any]:
    """Save or update a bookmarked movie/series in library_dir/<slug>.json."""
    cleaned_name = clean_display_title(meta.name) if meta.name else ""
    entry: dict[str, Any] = {
        "slug": slug,
        "name": cleaned_name or slug.replace("_", " ").title(),
        "content_type": meta.content_type.value,
        "plot": meta.plot,
        "cast": meta.cast,
        "director": meta.director,
        "genre": meta.genre,
        "release_date": meta.release_date,
        "rating": meta.rating,
        "duration": meta.duration,
        "cover_url": meta.cover_url,
        "bookmarked_at": _utc_now_iso(),
    }
    _write_json_atomic(library_dir / f"{slug}.json", entry)
    return entry


def remove_bookmark(library_dir: Path, slug: str) -> bool:
    """Remove a bookmarked show/movie by slug. Returns True if removed."""
    target = library_dir / f"{slug}.json"
    if not target.is_file():
        return False
    target.unlink()
    return True


def get_bookmark(library_dir: Path, slug: str) -> dict[str, Any]:
    """Load a single bookmark by slug or raise NotFoundError."""
    target = library_dir / f"{slug}.json"
    if not target.is_file():
        raise NotFoundError(f"Library item not found: {slug!r}")
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise NotFoundError(f"Unable to read library item {slug!r}: {exc}") from exc
    if not isinstance(data, dict):
        raise NotFoundError(f"Invalid library entry for {slug!r}")
    if data.get("name"):
        data["name"] = clean_display_title(str(data["name"])) or str(data["name"])
    return data


def list_bookmarks(library_dir: Path) -> list[dict[str, Any]]:
    """Return all bookmarked library entries sorted by name."""
    if not library_dir.is_dir():
        return []
    entries: list[dict[str, Any]] = []
    for path in sorted(library_dir.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(data, dict) and data.get("slug"):
            if data.get("name"):
                data["name"] = clean_display_title(str(data["name"])) or str(data["name"])
            entries.append(data)
    entries.sort(key=lambda e: str(e.get("name", "")).lower())
    return entries


def find_local_media(media_dir: Path, downloads_dir: Path) -> dict[str, dict[str, Any]]:
    """Index locally downloaded media files by extensionless slug."""
    local: dict[str, dict[str, Any]] = {}

    if downloads_dir.is_dir():
        candidates: list[Path] = []
        for file_path in sorted(downloads_dir.rglob("*")):
            if not file_path.is_file():
                continue
            try:
                rel_parts = file_path.relative_to(downloads_dir).parts
            except ValueError:
                continue
            if any(part.startswith(".") for part in rel_parts):
                continue
            candidates.append(file_path)
        for file_path in candidates:
            slug = file_path.stem
            rel_path = str(file_path.relative_to(downloads_dir))
            local[slug] = {
                "slug": slug,
                "filename": file_path.name,
                "rel_path": rel_path,
                "path": str(file_path),
                "size": file_path.stat().st_size,
            }

    if media_dir.is_dir():
        for meta_path in sorted(media_dir.glob("*.json")):
            try:
                data = json.loads(meta_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(data, dict):
                continue
            slug = meta_path.stem
            disk_path = Path(str(data.get("path") or ""))
            if not disk_path.is_file() and slug not in local:
                continue
            existing = local.get(slug, {})
            active_path = disk_path if disk_path.is_file() else (Path(existing["path"]) if existing.get("path") else None)
            rel_path = existing.get("rel_path")
            if rel_path is None and active_path is not None:
                try:
                    rel_path = str(active_path.relative_to(downloads_dir))
                except ValueError:
                    rel_path = active_path.name
            local[slug] = {
                "slug": slug,
                "filename": data.get("slug_filename") or existing.get("filename"),
                "rel_path": rel_path or data.get("slug_filename") or existing.get("filename"),
                "path": str(disk_path) if disk_path.is_file() else existing.get("path"),
                "size": disk_path.stat().st_size if disk_path.is_file() else existing.get("size"),
                "metadata": data.get("metadata"),
            }

    return local


def _prune_empty_parents(start_dir: Path, root_dir: Path) -> None:
    """Remove empty directories from start_dir up to (but not including) root_dir."""
    root_resolved = root_dir.resolve()
    current = start_dir.resolve()
    while current != root_resolved and root_resolved in current.parents:
        if current.is_dir() and not any(current.iterdir()):
            current.rmdir()
            current = current.parent
        else:
            break


def delete_local_media(
    media_dir: Path,
    downloads_dir: Path,
    item_slug: str,
) -> bool:
    """Delete downloaded video file(s) and .cache/media/<item_slug>.json for a slug."""
    if not _ITEM_SLUG_RE.match(item_slug):
        raise ValueError(f"Invalid media slug: {item_slug!r}")

    deleted = False
    if downloads_dir.is_dir():
        for file_path in list(downloads_dir.rglob("*")):
            if file_path.is_file() and file_path.stem == item_slug:
                parent = file_path.parent
                file_path.unlink()
                deleted = True
                _prune_empty_parents(parent, downloads_dir)

    meta_file = media_dir / f"{item_slug}.json"
    if meta_file.is_file():
        meta_file.unlink()
        deleted = True

    return deleted


def delete_local_file_by_rel_path(
    media_dir: Path,
    downloads_dir: Path,
    rel_path: str,
) -> bool:
    """Safely delete a file inside downloads_dir by its relative path."""
    root = downloads_dir.resolve()
    target = (root / rel_path).resolve()
    if target == root or root not in target.parents:
        raise ValueError(f"Invalid relative media path: {rel_path!r}")

    deleted = False
    old_stem = target.stem
    if target.is_file():
        parent = target.parent
        target.unlink()
        deleted = True
        _prune_empty_parents(parent, root)

    if _ITEM_SLUG_RE.match(old_stem):
        meta_file = media_dir / f"{old_stem}.json"
        if meta_file.is_file():
            meta_file.unlink()
            deleted = True
    return deleted


def _parent_show_slug(item_slug: str) -> tuple[str, ContentType]:
    if _EPISODE_SUFFIX_RE.search(item_slug):
        return _EPISODE_SUFFIX_RE.sub("", item_slug), ContentType.SERIES
    return item_slug, ContentType.VOD


def find_orphaned_media(
    library_dir: Path,
    media_dir: Path,
    downloads_dir: Path,
    *,
    exclude_paths: set[Path] | None = None,
    bookmarked_slugs: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Return downloaded media items whose show/movie is not in the Media Library."""
    if bookmarked_slugs is None:
        bookmarked_slugs = {str(b["slug"]) for b in list_bookmarks(library_dir)}
    local = find_local_media(media_dir, downloads_dir)
    excluded = {p.resolve() for p in exclude_paths} if exclude_paths else set()
    orphans: list[dict[str, Any]] = []
    for item_slug, info in local.items():
        raw_path = info.get("path")
        if excluded and raw_path:
            try:
                if Path(str(raw_path)).resolve() in excluded:
                    continue
            except OSError:
                pass
        rel_path = str(info.get("rel_path") or info.get("filename") or item_slug)
        guess = guess_media_info(rel_path)
        show_slug = guess["show_slug"] or _parent_show_slug(item_slug)[0]
        ct_val = guess["guessed_type"] if guess["can_import"] else _parent_show_slug(item_slug)[1].value
        if guess["can_import"]:
            # Already bookmarked AND already conformed to canonical <slug>/<filename> -> not orphaned
            if show_slug in bookmarked_slugs and rel_path == guess["proposed_rel_path"]:
                continue
        elif _parent_show_slug(item_slug)[0] in bookmarked_slugs:
            continue
        orphans.append(
            {
                **info,
                "rel_path": rel_path,
                "show_slug": show_slug,
                "content_type": ct_val,
                **guess,
            }
        )
    return orphans


def bookmark_from_orphan(
    library_dir: Path,
    media_dir: Path,
    downloads_dir: Path,
    item_key: str,
) -> dict[str, Any]:
    """Import an orphaned local media file: conform filename/folder and bookmark it."""
    local = find_local_media(media_dir, downloads_dir)
    info = local.get(item_key)
    if info is None:
        for candidate in local.values():
            if candidate.get("rel_path") == item_key:
                info = candidate
                break
    if info is None:
        raise NotFoundError(f"Orphaned media file not found: {item_key!r}")

    rel_path = str(info.get("rel_path") or info.get("filename") or "")
    guess = guess_media_info(rel_path)
    if not guess["can_import"]:
        raise ValueError(guess.get("guess_reason") or f"Cannot import {rel_path!r}")

    show_slug = str(guess["show_slug"])
    ct = ContentType(str(guess["guessed_type"]))
    proposed_filename = str(guess["proposed_filename"])
    old_slug = str(info["slug"])
    new_item_slug = Path(proposed_filename).stem

    src_path_str = info.get("path")
    if src_path_str:
        src_path = Path(str(src_path_str))
        if src_path.is_file():
            target_dir = downloads_dir / show_slug
            target_path = target_dir / proposed_filename
            if src_path.resolve() != target_path.resolve():
                old_parent = src_path.parent
                target_dir.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src_path), str(target_path))
                _prune_empty_parents(old_parent, downloads_dir)

                old_meta = media_dir / f"{old_slug}.json"
                new_meta = media_dir / f"{new_item_slug}.json"
                if old_meta.is_file():
                    try:
                        mdata = json.loads(old_meta.read_text(encoding="utf-8"))
                        if isinstance(mdata, dict):
                            mdata["slug_filename"] = proposed_filename
                            mdata["path"] = str(target_path.resolve())
                            _write_json_atomic(new_meta, mdata)
                            if old_meta != new_meta:
                                old_meta.unlink()
                    except (OSError, json.JSONDecodeError):
                        pass

    embedded = info.get("metadata") if isinstance(info.get("metadata"), dict) else {}
    name = str(embedded.get("name") or guess["guessed_title"] or show_slug.replace("_", " ").title())
    meta = ShowMetadata(
        id=str(embedded.get("id") or show_slug),
        name=name,
        content_type=ct,
        plot=embedded.get("plot"),
        cast=embedded.get("cast"),
        director=embedded.get("director"),
        genre=embedded.get("genre"),
        release_date=embedded.get("release_date"),
        rating=embedded.get("rating"),
        duration=embedded.get("duration"),
        cover_url=embedded.get("cover_url"),
    )
    entry = bookmark_show(library_dir, meta, show_slug)
    if guess.get("guessed_language") and not entry.get("language"):
        entry["language"] = guess["guessed_language"]
        _write_json_atomic(library_dir / f"{show_slug}.json", entry)
    return entry
