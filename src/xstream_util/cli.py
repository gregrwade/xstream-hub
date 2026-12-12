"""Console CLI for xstream-util."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections.abc import Sequence
from typing import Any, TextIO

from . import auto_cache as _auto_cache  # noqa: F401
from . import local_cache as _local_cache  # noqa: F401
from . import xtream as _xtream  # noqa: F401
from .cache import DEFAULT_CACHE_DIR
from .config import ConfigError
from .models import Category, ContentType, ShowItem, ShowMetadata, StreamLink
from .provider import ProviderError, list_providers
from .service import (
    XstreamService,
    build_download_filename,
    build_link_slug,
    canonical_slug,
    configure_logging,
    render_wget_script,
)

__all__ = ["build_download_filename", "build_parser", "main"]


def _add_link_target_args(subparser: argparse.ArgumentParser) -> None:
    subparser.add_argument(
        "--type",
        required=True,
        choices=[t.value for t in ContentType],
        help="Content type",
    )
    subparser.add_argument(
        "--id",
        required=False,
        help="Show/stream ID (prompted interactively if omitted)",
    )
    subparser.add_argument("--search", help="Case-insensitive substring filter to find item when --id is omitted")
    subparser.add_argument("--season", type=int, help="Season number (series only)")
    subparser.add_argument("--episode", type=int, help="Episode number (series only)")
    subparser.add_argument("--ext", help="Override container extension (e.g. mp4, mkv, ts)")


def build_parser() -> argparse.ArgumentParser:
    """Construct the top-level CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="xstream",
        description="Query IPTV show listings, metadata, and stream download links.",
    )
    parser.add_argument("--config", help="Path to JSON config file")
    parser.add_argument("--profile", help="Named IPTV service profile from config.json")
    parser.add_argument("--url", help="Provider base URL (overrides env/config)")
    parser.add_argument("--username", help="Provider username (overrides env/config)")
    parser.add_argument("--password", help="Provider password (overrides env/config)")
    parser.add_argument("--user-agent", help="Custom HTTP User-Agent header")
    parser.add_argument("--provider", help="Stream provider backend name (default: auto)")
    parser.add_argument("--timeout", type=int, help="HTTP timeout in seconds")
    parser.add_argument(
        "--max-age",
        type=float,
        help="Maximum cache age in seconds for auto/cache providers (default: 86400)",
    )
    parser.add_argument(
        "--data-dir",
        help="Root data directory for config.toml and cache (or set XTREAM_DATA_DIR)",
    )
    parser.add_argument(
        "--cache-dir",
        default=None,
        help="Directory for normalized JSON cache files (default: <data-dir>/cache or .cache)",
    )
    parser.add_argument(
        "--downloads-dir",
        help="Root directory for downloaded media (default from config: ./downloads)",
    )
    parser.add_argument(
        "--skip-languages",
        help="Comma-separated language prefixes/tags to hide (e.g. FR,ES,DE)",
    )
    parser.add_argument(
        "--all-languages",
        action="store_true",
        help="Disable skip-languages filtering and show all languages",
    )
    parser.add_argument("--json", action="store_true", help="Output raw JSON")
    parser.add_argument("-v", "--verbose", action="store_true", help="Enable INFO logging")

    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("providers", help="List registered stream providers")
    subparsers.add_parser("info-account", help="Verify credentials and show account info")

    cat_parser = subparsers.add_parser("categories", help="List content categories")
    cat_parser.add_argument(
        "--type",
        required=True,
        choices=[t.value for t in ContentType],
        help="Content type",
    )
    cat_parser.add_argument("--search", help="Case-insensitive substring filter on category name")
    cat_parser.add_argument(
        "--id-only",
        action="store_true",
        help="Print only the matched ID (fails if 0 or more than 1 match)",
    )

    list_parser = subparsers.add_parser("list", help="List shows, movies, or live channels")
    list_parser.add_argument(
        "--type",
        required=True,
        choices=[t.value for t in ContentType],
        help="Content type",
    )
    list_parser.add_argument(
        "--category-id",
        help="Filter by category ID (use '-' to read from stdin)",
    )
    list_parser.add_argument("--search", help="Case-insensitive substring filter on title")
    list_parser.add_argument(
        "--id-only",
        action="store_true",
        help="Print only the matched ID (fails if 0 or more than 1 match)",
    )

    meta_parser = subparsers.add_parser("metadata", help="Show detailed metadata")
    meta_parser.add_argument(
        "--type",
        required=True,
        choices=[t.value for t in ContentType],
        help="Content type",
    )
    meta_parser.add_argument("--id", required=True, help="Show/stream ID")

    links_parser = subparsers.add_parser("links", help="Get stream/download URLs")
    _add_link_target_args(links_parser)
    links_parser.add_argument(
        "--format",
        choices=["urls", "script"],
        default="urls",
        help="Output format: 'urls' for link list, 'script' for wget download script (default: urls)",
    )
    links_parser.add_argument(
        "--limit",
        type=int,
        default=10,
        help="Max number of matching shows to fetch links for when --id is omitted (default: 10)",
    )

    cache_parser = subparsers.add_parser(
        "cache",
        help="Fetch and cache categories and show listings for a given type",
    )
    cache_parser.add_argument(
        "--type",
        required=True,
        choices=[t.value for t in ContentType],
        help="Content type",
    )
    cache_parser.add_argument("--category-id", help="Filter by category ID")
    cache_parser.add_argument("--search", help="Case-insensitive substring filter on title")

    serve_parser = subparsers.add_parser(
        "serve",
        help="Start the server-rendered Flask web UI",
    )
    serve_parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    serve_parser.add_argument("--port", type=int, default=5000, help="Bind port (default: 5000)")
    serve_parser.add_argument("--debug", action="store_true", help="Enable Flask debug mode")

    download_parser = subparsers.add_parser(
        "download",
        help="Start an asynchronous (and resumable) download by authorized link token",
    )
    download_parser.add_argument("token", help="Authorized link token from 'links'")
    download_parser.add_argument(
        "-o",
        "--output",
        help="Slug filename inside downloads_dir (no subpaths, e.g. the_expanse_s01e01.mp4)",
    )

    downloads_parser = subparsers.add_parser(
        "downloads",
        help="List all downloads or poll a specific download by --token",
    )
    downloads_parser.add_argument("--token", help="Poll a single download by token")
    downloads_parser.add_argument(
        "--status",
        choices=["queued", "downloading", "completed", "failed", "cancelled"],
        help="Filter downloads by status",
    )

    cancel_parser = subparsers.add_parser(
        "download-cancel",
        help="Cancel an active download by token",
    )
    cancel_parser.add_argument("token", help="Download token to cancel")

    subparsers.add_parser("library", help="List bookmarked shows and movies in the Media Library")

    bookmark_parser = subparsers.add_parser(
        "bookmark",
        help="Bookmark a VOD movie or series into the Media Library",
    )
    bookmark_parser.add_argument(
        "--type",
        required=True,
        choices=[ContentType.VOD.value, ContentType.SERIES.value],
        help="Content type",
    )
    bookmark_parser.add_argument("--id", required=True, help="Show/movie ID")

    lib_show_parser = subparsers.add_parser(
        "library-show",
        help="Inspect a bookmarked library item by slug (grouped by season for series)",
    )
    lib_show_parser.add_argument("slug", help="Canonical slug (e.g. the_expanse)")
    lib_show_parser.add_argument("--season", type=int, help="Season number (series only)")

    return parser


def _print_json(data: Any, out: TextIO) -> None:
    print(json.dumps(data, indent=2), file=out)


def _format_categories(categories: list[Category], out: TextIO) -> None:
    if not categories:
        print("No categories found.", file=out)
        return
    for cat in categories:
        print(f"{cat.id}\t{cat.name}", file=out)


def _load_category_names(service: XstreamService, content_type: ContentType) -> dict[str, str]:
    try:
        return {c.id: c.name for c in service.get_categories(content_type)}
    except ProviderError:
        return {}


def _format_shows(
    items: list[ShowItem],
    out: TextIO,
    category_names: dict[str, str] | None = None,
) -> None:
    if not items:
        print("No items found.", file=out)
        return
    names = category_names or {}
    for item in items:
        slug = canonical_slug(item.name)
        ext = f" [{item.container_extension}]" if item.container_extension else ""
        if item.category_id:
            cat_name = names.get(item.category_id)
            cat = (
                f" (cat:{item.category_id} - {cat_name})"
                if cat_name
                else f" (cat:{item.category_id})"
            )
        else:
            cat = ""
        print(f"{item.id}\t{slug}\t{item.name}{ext}{cat}", file=out)


def _format_metadata(meta: ShowMetadata, out: TextIO) -> None:
    print(f"Title:    {meta.name} (ID: {meta.id})", file=out)
    print(f"Type:     {meta.content_type.value}", file=out)
    if meta.genre:
        print(f"Genre:    {meta.genre}", file=out)
    if meta.release_date:
        print(f"Released: {meta.release_date}", file=out)
    if meta.rating:
        print(f"Rating:   {meta.rating}", file=out)
    if meta.duration:
        print(f"Duration: {meta.duration}", file=out)
    if meta.director:
        print(f"Director: {meta.director}", file=out)
    if meta.cast:
        print(f"Cast:     {meta.cast}", file=out)
    if meta.container_extension:
        print(f"Format:   {meta.container_extension}", file=out)
    if meta.plot:
        print(f"Plot:     {meta.plot}", file=out)
    if meta.episodes:
        print(f"\nEpisodes ({len(meta.episodes)}):", file=out)
        for ep in meta.episodes:
            ext = f" [{ep.container_extension}]" if ep.container_extension else ""
            print(
                f"  S{ep.season_num:02d}E{ep.episode_num:02d} (id:{ep.id}) {ep.title}{ext}",
                file=out,
            )


def _serialize_links(links: list[StreamLink], tokens: list[str]) -> list[dict[str, Any]]:
    return [
        {
            "slug": build_link_slug(lnk),
            "slug_filename": build_download_filename(lnk),
            "token": tok,
            **{k: v for k, v in lnk.to_dict().items() if k != "url"},
        }
        for lnk, tok in zip(links, tokens)
    ]


def _format_links(links: list[StreamLink], tokens: list[str], out: TextIO) -> None:
    if not links:
        print("No stream links found.", file=out)
        return
    for link, token in zip(links, tokens):
        slug_filename = build_download_filename(link)
        print(f"{link.title}\t{slug_filename}\t{token}", file=out)


def _resolve_id_or_stdin(value: str | None, stdin_stream: TextIO, label: str) -> str | None:
    if value != "-":
        return value
    lines = [line.strip() for line in stdin_stream.read().splitlines() if line.strip()]
    if len(lines) != 1:
        raise ValueError(f"Expected exactly 1 {label} from stdin, got {len(lines)}")
    return lines[0].split()[0]


def _print_single_id(items: Sequence[Any], label: str, out: TextIO) -> None:
    if len(items) != 1:
        raise ValueError(f"Expected exactly 1 {label}, got {len(items)}")
    print(items[0].id, file=out)


def _create_service(args: argparse.Namespace) -> XstreamService:
    return XstreamService.from_config(
        config_path=args.config,
        cli_overrides={
            "profile": args.profile,
            "url": args.url,
            "username": args.username,
            "password": args.password,
            "user_agent": args.user_agent,
            "provider": args.provider,
            "timeout": args.timeout,
            "max_age": args.max_age,
            "downloads_dir": args.downloads_dir,
            "skip_languages": args.skip_languages,
            "all_languages": args.all_languages,
        },
        cache_dir=args.cache_dir,
        data_dir=args.data_dir,
    )


def main(
    argv: Sequence[str] | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
    stdin: TextIO | None = None,
) -> int:
    """CLI entry point."""
    out = stdout or sys.stdout
    err = stderr or sys.stderr
    inp = stdin or sys.stdin
    parser = build_parser()
    args = parser.parse_args(argv)

    configure_logging(logging.INFO if args.verbose else logging.WARNING)

    try:
        if args.command == "providers":
            providers = list_providers()
            if args.json:
                _print_json(providers, out)
            else:
                for name in providers:
                    print(name, file=out)
            return 0

        service = _create_service(args)

        if args.command == "serve":
            from .web import create_app

            configure_logging(logging.INFO)
            app = create_app(service=service)
            app.run(host=args.host, port=args.port, debug=args.debug)
            return 0

        if args.command == "info-account":
            info = service.authenticate()
            if args.json:
                _print_json(info, out)
            else:
                user_info = info.get("user_info", {})
                server_info = info.get("server_info", {})
                print(f"User:   {user_info.get('username', 'N/A')}", file=out)
                print(f"Status: {user_info.get('status', 'N/A')}", file=out)
                print(f"Server: {server_info.get('url', 'N/A')}", file=out)
            return 0

        if args.command == "download":
            job = service.start_download(args.token, output=args.output)
            if args.json:
                _print_json(job, out)
            else:
                print(
                    f"Started download {job['token']} -> {job['slug_filename']} "
                    f"(pid: {job['pid']})",
                    file=out,
                )
            return 0

        if args.command == "downloads":
            if args.token:
                job = service.get_download(args.token)
                if args.json:
                    _print_json(job, out)
                else:
                    total = job["total_size"] if job["total_size"] is not None else "?"
                    print(
                        f"{job['token']}\t{job['status']}\t{job['bytes_written']}/{total}\t{job['slug_filename']}",
                        file=out,
                    )
            else:
                jobs = service.list_downloads(status=args.status)
                if args.json:
                    _print_json(jobs, out)
                elif not jobs:
                    print("No downloads found.", file=out)
                else:
                    for job in jobs:
                        total = job["total_size"] if job["total_size"] is not None else "?"
                        print(
                            f"{job['token']}\t{job['status']}\t{job['bytes_written']}/{total}\t{job['slug_filename']}",
                            file=out,
                        )
            return 0

        if args.command == "download-cancel":
            job = service.cancel_download(args.token)
            if args.json:
                _print_json(job, out)
            else:
                print(
                    f"Download {job['token']} status: {job['status']}",
                    file=out,
                )
            return 0

        if args.command == "library":
            entries = service.list_library()
            if args.json:
                _print_json(entries, out)
            elif not entries:
                print("Media Library is empty.", file=out)
            else:
                for entry in entries:
                    print(
                        f"{entry['slug']}\t{entry['content_type']}\t{entry['name']}\t"
                        f"(downloaded: {entry.get('local_count', 0)})",
                        file=out,
                    )
            return 0

        if args.command == "bookmark":
            entry = service.bookmark_item(ContentType(args.type), args.id)
            if args.json:
                _print_json(entry, out)
            else:
                print(f"Bookmarked {entry['name']} as {entry['slug']}", file=out)
            return 0

        if args.command == "library-show":
            from .library import get_bookmark

            bm = get_bookmark(service.library_dir, args.slug)
            if bm.get("content_type") == ContentType.VOD.value:
                data = service.get_library_vod(args.slug)
                if args.json:
                    _print_json(data, out)
                else:
                    status = "DOWNLOADED" if data["downloaded"] else "MISSING"
                    print(f"{bm['name']} ({args.slug}) [{status}]", file=out)
                    for src in data["sources"]:
                        print(f"  [{src['service']}] {src['slug_filename']}\t{src['token']}", file=out)
            else:
                data = service.get_library_series(args.slug, season=args.season)
                if args.json:
                    _print_json(data, out)
                else:
                    seasons_str = ", ".join(str(s) for s in data["seasons"]) or "none"
                    print(f"{bm['name']} ({args.slug}) | Seasons: {seasons_str}", file=out)
                    print(f"Season {data['selected_season']}:", file=out)
                    for ep in data["episodes"]:
                        mark = "[LOCAL]" if ep["downloaded"] else "[     ]"
                        toks = ", ".join(s["token"] for s in ep["sources"]) or "-"
                        print(
                            f"  {mark} S{ep['season_num']:02d}E{ep['episode_num']:02d} "
                            f"{ep['title']}\t{ep['episode_slug']}\t{toks}",
                            file=out,
                        )
            return 0

        content_type = ContentType(args.type)

        if args.command == "categories":
            categories = service.get_categories(content_type, search=args.search)
            if args.id_only:
                _print_single_id(categories, "category", out)
            elif args.json:
                _print_json([c.to_dict() for c in categories], out)
            else:
                _format_categories(categories, out)
        elif args.command == "list":
            category_id = _resolve_id_or_stdin(args.category_id, inp, "category ID")
            items = service.list_shows(
                content_type,
                category_id=category_id,
                search=args.search,
            )
            if args.id_only:
                _print_single_id(items, "show", out)
            elif args.json:
                _print_json(
                    [{"slug": canonical_slug(i.name), **i.to_dict()} for i in items],
                    out,
                )
            else:
                category_names = _load_category_names(service, content_type)
                _format_shows(items, out, category_names=category_names)
        elif args.command == "metadata":
            item_id = _resolve_id_or_stdin(args.id, inp, "item ID") or args.id
            meta = service.get_metadata(content_type, item_id)
            if args.json:
                _print_json(meta.to_dict(), out)
            else:
                _format_metadata(meta, out)
        elif args.command == "cache":
            category_id = _resolve_id_or_stdin(args.category_id, inp, "category ID")
            summary = service.sync_cache(
                content_type,
                category_id=category_id,
                search=args.search,
            )
            if args.json:
                _print_json(summary, out)
            else:
                print(
                    f"Cached {summary['categories']} {summary['type']} categories and "
                    f"{summary['items']} list items to {summary['cache_dir']}.",
                    file=out,
                )
        elif args.command == "links":
            raw_id = _resolve_id_or_stdin(args.id, inp, "item ID") if args.id else None
            as_script = getattr(args, "format", "urls") == "script"

            if not raw_id:
                items = service.list_shows(content_type, search=args.search)
                if not items:
                    msg = f"No {content_type.value} items found"
                    if args.search:
                        msg += f" matching search {args.search!r}"
                    raise ValueError(msg)
                if len(items) == 1:
                    raw_id = items[0].id
                else:
                    if args.limit <= 0:
                        raise ValueError("--limit must be positive")
                    if len(items) > args.limit:
                        print(
                            f"Warning: limiting results to first {args.limit} of {len(items)} "
                            f"matching {content_type.value} items (use --search or --limit to adjust).",
                            file=err,
                        )
                        items = items[: args.limit]
                    service_label = (
                        service.config.title
                        or service.config.profile
                        or service.provider_name
                    )
                    grouped: list[dict[str, Any]] = []
                    all_links: list[StreamLink] = []
                    for item in items:
                        try:
                            item_links = service.get_stream_links(
                                content_type,
                                item.id,
                                season=args.season,
                                episode=args.episode,
                                ext=args.ext,
                            )
                        except ProviderError:
                            item_links = []
                        item_tokens = service.authorize_links(item_links, item_id=item.id)
                        all_links.extend(item_links)
                        grouped.append(
                            {
                                "service": service_label,
                                "slug": canonical_slug(item.name),
                                **item.to_dict(),
                                "links": _serialize_links(item_links, item_tokens),
                            }
                        )

                    if args.json:
                        _print_json(grouped, out)
                    elif as_script:
                        out.write(
                            render_wget_script(all_links, user_agent=service.config.user_agent)
                        )
                    else:
                        category_names = _load_category_names(service, content_type)
                        print(f"=== Service: {service_label} ===", file=out)
                        for item, entry in zip(items, grouped):
                            cat_label = (
                                f" (cat:{item.category_id} - {category_names[item.category_id]})"
                                if item.category_id and item.category_id in category_names
                                else (f" (cat:{item.category_id})" if item.category_id else "")
                            )
                            print(f"[{service_label}] {item.id}\t{item.name}{cat_label}", file=out)
                            for lnk_dict in entry["links"]:
                                print(
                                    f"  {lnk_dict['title']}\t{lnk_dict['slug_filename']}\t{lnk_dict['token']}",
                                    file=out,
                                )
                    return 0

            links = service.get_stream_links(
                content_type,
                raw_id,
                season=args.season,
                episode=args.episode,
                ext=args.ext,
            )
            tokens = service.authorize_links(links, item_id=raw_id)
            if args.json:
                _print_json(_serialize_links(links, tokens), out)
            elif as_script:
                out.write(render_wget_script(links, user_agent=service.config.user_agent))
            else:
                _format_links(links, tokens, out)
        return 0
    except (ConfigError, ProviderError, RuntimeError, ValueError) as exc:
        print(f"Error: {exc}", file=err)
        return 1
