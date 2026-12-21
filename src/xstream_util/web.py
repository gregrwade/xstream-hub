"""Server-rendered Flask web UI for navigating type -> categories -> lists -> items."""

from __future__ import annotations

import hashlib
import json
import logging
import mimetypes
import os
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from .downloader import format_bytes, format_speed
from .library import _parent_show_slug, get_bookmark
from .models import ContentType
from .provider import NotFoundError, ProviderError
from .service import (
    XstreamService,
    build_download_filename,
    canonical_slug,
    configure_logging,
)

_BASE_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{{ title }} - xstream-util</title>
  <style>
    body { font-family: system-ui, sans-serif; max-width: 960px; margin: 2rem auto; padding: 0 1rem; line-height: 1.5; color: #1f2937; }
    header { border-bottom: 1px solid #e5e7eb; padding-bottom: 0.75rem; margin-bottom: 1.5rem; display: flex; justify-content: space-between; align-items: baseline; }
    nav.breadcrumbs { font-size: 0.9rem; color: #4b5563; margin-bottom: 1rem; }
    nav.breadcrumbs a { color: #2563eb; text-decoration: none; }
    form.search { margin: 1rem 0; display: flex; gap: 0.5rem; }
    input[type="text"] { padding: 0.4rem 0.6rem; flex: 1; max-width: 360px; }
    button, .btn { padding: 0.4rem 0.8rem; background: #2563eb; color: #fff; border: none; border-radius: 4px; text-decoration: none; cursor: pointer; display: inline-block; font-size: 0.9rem; }
    ul.tree { list-style: none; padding: 0; }
    ul.tree li { padding: 0.45rem 0.6rem; border-bottom: 1px solid #f3f4f6; display: flex; justify-content: space-between; align-items: center; gap: 1rem; }
    ul.tree li a:not(.btn) { color: #1d4ed8; text-decoration: none; font-weight: 500; }
    .meta { color: #6b7280; font-size: 0.85rem; }
    .card { background: #f9fafb; border: 1px solid #e5e7eb; border-radius: 6px; padding: 1rem; margin: 1rem 0; }
    .downloaded { background: #ecfdf5; border-left: 4px solid #10b981; }
    .failed-row { background: #fef2f2; border-left: 4px solid #ef4444; }
    .badge { display: inline-block; padding: 0.1rem 0.45rem; border-radius: 999px; font-size: 0.78rem; font-weight: 600; background: #d1fae5; color: #065f46; }
    .tabs { display: flex; flex-wrap: wrap; gap: 0.4rem; margin: 1rem 0; }
    .tabs a { padding: 0.3rem 0.65rem; border: 1px solid #d1d5db; border-radius: 4px; text-decoration: none; color: #374151; }
    .tabs a.active { background: #2563eb; color: #fff; border-color: #2563eb; }
    code { background: #f3f4f6; padding: 0.15rem 0.35rem; border-radius: 3px; word-break: break-all; }
    .player-video { width: 100%; max-height: 75vh; background: #000; border-radius: 6px; display: block; }
    .player-controls { margin-bottom: 0; display: flex; gap: 0.5rem; align-items: center; flex-wrap: wrap; }
    .btn-secondary { background: #4b5563; }
    body.theater-mode { max-width: 100%; margin: 0; padding: 0; background: #0b0f14; color: #e5e7eb; }
    body.theater-mode header { padding: 0.65rem 1.25rem; margin-bottom: 0.5rem; border-bottom-color: #1f2937; }
    body.theater-mode nav.breadcrumbs { padding: 0 1.25rem; margin-bottom: 0.5rem; color: #9ca3af; }
    body.theater-mode nav.breadcrumbs a, body.theater-mode header a { color: #60a5fa !important; }
    body.theater-mode .meta { color: #9ca3af; }
    body.theater-mode code { background: #1f2937; color: #e5e7eb; }
    body.theater-mode h1, body.theater-mode .preview-heading { padding: 0 1.25rem; margin: 0.35rem 0; }
    body.theater-mode .player-card { background: #000; border: none; border-radius: 0; padding: 0; margin: 0.5rem 0 0; }
    body.theater-mode .player-video { max-height: calc(100vh - 9rem); border-radius: 0; }
    body.theater-mode .player-meta { padding: 0.75rem 1.25rem 1.25rem; background: #0b0f14; }
  </style>
</head>
<body{% if body_class %} class="{{ body_class }}"{% endif %}>
  <header>
    <strong><a href="/" style="color:inherit;text-decoration:none;">xstream-util</a>{% if app_version %} <span class="meta" style="font-weight:normal;">v{{ app_version }}</span>{% endif %}</strong>
    <span class="meta">
      <a href="/" style="color:#2563eb;text-decoration:none;margin-right:1rem;">Media Library</a>
      <a href="/iptv" style="color:#2563eb;text-decoration:none;margin-right:1rem;">Browse IPTV</a>
      <a href="/downloads" style="color:#2563eb;text-decoration:none;margin-right:1rem;">Downloads</a>
      <a href="/app/" style="color:#2563eb;text-decoration:none;margin-right:1rem;">SPA</a>
      <a href="/api-test" style="color:#2563eb;text-decoration:none;margin-right:1rem;">API Test</a>
      <form method="post" action="/cache/clear" style="display:inline;margin:0 0.75rem 0 0;">
        <button type="submit" style="background:#6b7280;padding:0.2rem 0.5rem;font-size:0.8rem;" title="Clear TVMaze, season/VOD, and IPTV metadata caches (keeps library and media files)">Clear Cache</button>
      </form>
      provider: {{ provider_name }}
    </span>
  </header>
  {% if breadcrumbs %}
  <nav class="breadcrumbs">
    {% for label, href in breadcrumbs %}
      {% if href %}<a href="{{ href }}">{{ label }}</a> / {% else %}<span>{{ label }}</span>{% endif %}
    {% endfor %}
  </nav>
  {% endif %}
  {{ body | safe }}
</body>
</html>
"""


def _get_app_version() -> str:
    env_ver = os.environ.get("XSTREAM_VERSION", "").strip()
    if env_ver:
        return env_ver
    for candidate in (
        Path(__file__).resolve().parents[2] / "VERSION",
        Path("/app/VERSION"),
        Path.cwd() / "VERSION",
    ):
        if candidate.is_file():
            txt = candidate.read_text(encoding="utf-8").strip()
            if txt:
                return txt
    try:
        from importlib.metadata import version

        return version("xstream-util")
    except Exception:
        return ""


_THEATER_MODE_SCRIPT = """
<script>
(function () {
  var STORAGE_KEY = "xstream_theater_mode";
  var btn = document.getElementById("theater-toggle");
  function apply(enabled, persist) {
    document.body.classList.toggle("theater-mode", enabled);
    if (btn) {
      btn.textContent = enabled ? "Exit Theater Mode" : "Theater Mode";
      btn.setAttribute("aria-pressed", enabled ? "true" : "false");
    }
    if (persist) {
      try { localStorage.setItem(STORAGE_KEY, enabled ? "1" : "0"); } catch (e) {}
    }
  }
  var initial = document.body.classList.contains("theater-mode");
  if (!initial) {
    try { initial = localStorage.getItem(STORAGE_KEY) === "1"; } catch (e) {}
  }
  apply(initial, false);
  if (btn) {
    btn.addEventListener("click", function () {
      apply(!document.body.classList.contains("theater-mode"), true);
    });
  }
  document.addEventListener("keydown", function (ev) {
    var tag = (ev.target && ev.target.tagName) ? ev.target.tagName.toLowerCase() : "";
    if (tag === "input" || tag === "textarea" || tag === "select") return;
    if (ev.key === "t" || ev.key === "T") {
      apply(!document.body.classList.contains("theater-mode"), true);
    } else if (ev.key === "Escape" && document.body.classList.contains("theater-mode")) {
      apply(false, true);
    }
  });
})();
</script>
"""


def _render_page(
    render_template_string: Any,
    title: str,
    provider_name: str,
    breadcrumbs: list[tuple[str, str | None]],
    body_template: str,
    body_class: str = "",
    **context: Any,
) -> str:
    body = render_template_string(body_template, **context)
    return render_template_string(
        _BASE_TEMPLATE,
        title=title,
        provider_name=provider_name,
        app_version=_get_app_version(),
        breadcrumbs=breadcrumbs,
        body_class=body_class,
        body=body,
    )


def create_app(service: XstreamService | None = None) -> Any:
    """Create and configure the Flask WSGI application."""
    try:
        from flask import (
            Flask,
            Response,
            g,
            jsonify,
            redirect,
            render_template_string,
            request,
            send_file,
            send_from_directory,
        )
    except ImportError as exc:
        raise RuntimeError(
            "Flask is required for the web UI. Install with: pip install -e '.[web]'"
        ) from exc

    configure_logging()
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    web_logger = logging.getLogger("xstream_util.web")
    os.environ.setdefault("XSTREAM_WORKER_STDERR", "1")
    svc = service or XstreamService.from_config()
    log_root = Path(svc.config.data_dir) if svc.config.data_dir else svc.base_cache_dir
    log_file = log_root / "xstream.log"
    configure_logging(log_file=log_file)
    web_logger.info(
        "Startup config: file=%s provider=%s profile=%s data_dir=%s cache_dir=%s downloads_dir=%s log_file=%s",
        svc.config.config_path or "(none)",
        svc.provider_name,
        svc.config.profile or "(default)",
        svc.config.data_dir or str(svc.base_cache_dir.resolve()),
        str(svc.cache_dir.resolve()),
        str(Path(svc.config.downloads_dir).resolve()),
        str(log_file.resolve()),
    )
    svc.refresh_expired_caches_async()
    app = Flask(__name__)

    @app.before_request
    def _log_request_start() -> None:
        g._req_start = time.perf_counter()
        target = request.full_path.rstrip("?")
        web_logger.info("--> %s %s", request.method, target)

    @app.after_request
    def _log_request_end(response: Any) -> Any:
        start = getattr(g, "_req_start", None)
        elapsed_ms = (time.perf_counter() - start) * 1000.0 if start is not None else 0.0
        target = request.full_path.rstrip("?")
        web_logger.info("<-- %s %s %s (%.1fms)", request.method, target, response.status_code, elapsed_ms)
        return response

    @app.errorhandler(NotFoundError)
    def handle_not_found(exc: NotFoundError) -> tuple[str, int]:
        html = _render_page(
            render_template_string,
            title="Not Found",
            provider_name=svc.provider_name,
            breadcrumbs=[("Home", "/"), ("Not Found", None)],
            body_template="<h1>Not Found</h1><p>{{ error }}</p>",
            error=str(exc),
        )
        return html, 404

    @app.errorhandler(ProviderError)
    @app.errorhandler(ValueError)
    def handle_provider_error(exc: Exception) -> tuple[str, int]:
        html = _render_page(
            render_template_string,
            title="Error",
            provider_name=svc.provider_name,
            breadcrumbs=[("Home", "/"), ("Error", None)],
            body_template="<h1>Error</h1><p>{{ error }}</p>",
            error=str(exc),
        )
        return html, 400

    @app.get("/")
    def index() -> str:
        items = svc.list_library()
        tv_shows = [item for item in items if item.get("content_type") == ContentType.SERIES.value]
        movies = [item for item in items if item.get("content_type") == ContentType.VOD.value]
        other_items = [
            item
            for item in items
            if item.get("content_type") not in (ContentType.SERIES.value, ContentType.VOD.value)
        ]
        orphans = [
            {
                **o,
                "size_human": format_bytes(o.get("size")),
            }
            for o in svc.list_orphaned_media()
        ]
        importable_count = sum(1 for o in orphans if o.get("can_import"))
        invalid_count = len(orphans) - importable_count
        body = """
        <h1>Media Library</h1>
        <p class="meta">Bookmarked movies and series (matched by canonical slug across IPTV services).</p>
        {% if not items %}
        <div class="card">
          <p>Your Media Library is empty.</p>
          <p><a class="btn" href="/iptv">Browse IPTV</a> to bookmark shows and movies.</p>
        </div>
        {% else %}
        <h2>TV Shows ({{ tv_shows | length }})</h2>
        <ul class="tree">
          {% if not tv_shows %}
          <li><span class="meta">No TV shows in your library.</span></li>
          {% endif %}
          {% for item in tv_shows %}
          <li>
            <span>
              <a href="/library/{{ item.slug }}">{{ item.name }}</a>
              <span class="meta">(slug: <code>{{ item.slug }}</code>)</span>
            </span>
            <span class="meta">
              {% if item.local_count %}<span class="badge">{{ item.local_count }} downloaded</span>{% else %}0 downloaded{% endif %}
            </span>
          </li>
          {% endfor %}
        </ul>

        <h2>Movies ({{ movies | length }})</h2>
        <ul class="tree">
          {% if not movies %}
          <li><span class="meta">No movies in your library.</span></li>
          {% endif %}
          {% for item in movies %}
          <li>
            <span>
              <a href="/library/{{ item.slug }}">{{ item.name }}</a>
              <span class="meta">(slug: <code>{{ item.slug }}</code>)</span>
            </span>
            <span class="meta">
              {% if item.local_count %}<span class="badge">{{ item.local_count }} downloaded</span>{% else %}0 downloaded{% endif %}
            </span>
          </li>
          {% endfor %}
        </ul>

        {% if other_items %}
        <h2>Other ({{ other_items | length }})</h2>
        <ul class="tree">
          {% for item in other_items %}
          <li>
            <span>
              <a href="/library/{{ item.slug }}">{{ item.name }}</a>
              <span class="meta">({{ item.content_type }} &middot; slug: <code>{{ item.slug }}</code>)</span>
            </span>
            <span class="meta">
              {% if item.local_count %}<span class="badge">{{ item.local_count }} downloaded</span>{% else %}0 downloaded{% endif %}
            </span>
          </li>
          {% endfor %}
        </ul>
        {% endif %}
        {% endif %}

        <h2>Orphaned Files ({{ orphans | length }})</h2>
        <p class="meta">Downloaded files not currently linked to a bookmarked library entry.</p>
        {% if importable_count or invalid_count %}
        <div style="display:flex;gap:0.5rem;align-items:center;margin:0.5rem 0;">
          {% if importable_count %}
          <form method="post" action="/orphans/bookmark-all" style="margin:0;">
            <input type="hidden" name="next" value="/">
            <button type="submit">Add All ({{ importable_count }})</button>
          </form>
          {% endif %}
          {% if invalid_count %}
          <form method="post" action="/orphans/delete-invalid" style="margin:0;">
            <input type="hidden" name="next" value="/">
            <button type="submit" style="background:#dc2626;">Delete All Invalid ({{ invalid_count }})</button>
          </form>
          {% endif %}
        </div>
        {% endif %}
        <ul class="tree">
          {% if not orphans %}
          <li><span class="meta">No orphaned files.</span></li>
          {% endif %}
          {% for o in orphans %}
          <li>
            <div style="min-width:0;">
              <div>
                <code>{{ o.rel_path or o.filename }}</code>
                <span class="meta">({{ o.size_human }})</span>
              </div>
              {% if o.can_import %}
              <div class="meta">
                Import as: <code>{{ o.proposed_rel_path }}</code>
                ({{ o.guessed_type }} &middot; &ldquo;{{ o.guessed_title }}&rdquo;{% if o.guessed_season is not none %} &middot; S{{ '%02d' % o.guessed_season }}E{{ '%02d' % o.guessed_episode }}{% endif %}{% if o.guessed_language %} &middot; lang: {{ o.guessed_language }}{% endif %})
              </div>
              {% else %}
              <div class="meta" style="color:#b91c1c;">Cannot add to library: {{ o.guess_reason }}</div>
              {% endif %}
            </div>
            <span style="display:flex;gap:0.4rem;align-items:center;flex-shrink:0;white-space:nowrap;">
              {% if o.can_import %}
              <form method="post" action="/orphans/bookmark" style="margin:0;">
                <input type="hidden" name="rel_path" value="{{ o.rel_path }}">
                <input type="hidden" name="next" value="/">
                <button type="submit">Add to Library</button>
              </form>
              {% endif %}
              <a class="btn" style="background:#0f766e;" href="/preview?path={{ o.rel_path | urlencode }}&amp;next=/">Preview</a>
              <form method="post" action="/orphans/delete" style="margin:0;">
                <input type="hidden" name="rel_path" value="{{ o.rel_path }}">
                <input type="hidden" name="next" value="/">
                <button type="submit" style="background:#dc2626;">Delete File</button>
              </form>
            </span>
          </li>
          {% endfor %}
        </ul>
        """
        return _render_page(
            render_template_string,
            title="Media Library",
            provider_name=svc.provider_name,
            breadcrumbs=[("Media Library", None)],
            body_template=body,
            items=items,
            tv_shows=tv_shows,
            movies=movies,
            other_items=other_items,
            orphans=orphans,
            importable_count=importable_count,
            invalid_count=invalid_count,
        )

    @app.get("/iptv")
    def browse_iptv() -> str:
        body = """
        <h1>Browse IPTV</h1>
        <p class="meta">Select a content type to browse categories and shows.</p>
        <ul class="tree">
          {% for ct in content_types %}
          <li>
            <a href="/browse/{{ ct.value }}">{{ ct.value | upper }}</a>
            <span class="meta">Browse {{ ct.value }} categories</span>
          </li>
          {% endfor %}
        </ul>
        """
        return _render_page(
            render_template_string,
            title="Browse IPTV",
            provider_name=svc.provider_name,
            breadcrumbs=[("Media Library", "/"), ("Browse IPTV", None)],
            body_template=body,
            content_types=list(ContentType),
        )

    @app.post("/library/bookmark")
    def web_bookmark_item() -> Any:
        raw_type = (request.form.get("content_type") or "").strip()
        item_id = (request.form.get("item_id") or "").strip()
        if not raw_type or not item_id:
            raise ValueError("Missing content_type or item_id")
        entry = svc.bookmark_item(ContentType(raw_type), item_id)
        return redirect(f"/library/{entry['slug']}", code=303)

    @app.post("/library/<slug>/remove")
    def web_remove_bookmark(slug: str) -> Any:
        svc.remove_bookmark(slug)
        return redirect("/", code=303)

    @app.post("/media/<item_slug>/delete")
    def web_delete_media(item_slug: str) -> Any:
        svc.delete_media(item_slug)
        next_url = (request.form.get("next") or "/").strip()
        if not next_url.startswith("/"):
            next_url = "/"
        return redirect(next_url, code=303)

    @app.post("/media/<item_slug>/bookmark")
    def web_bookmark_orphan(item_slug: str) -> Any:
        svc.bookmark_orphan(item_slug)
        next_url = (request.form.get("next") or request.referrer or "/").strip()
        if not next_url.startswith("/"):
            next_url = "/"
        return redirect(next_url, code=303)

    @app.post("/orphans/bookmark")
    def web_bookmark_orphan_by_path() -> Any:
        rel_path = (request.form.get("rel_path") or "").strip()
        if not rel_path:
            raise ValueError("Missing rel_path")
        svc.bookmark_orphan(rel_path)
        next_url = (request.form.get("next") or "/").strip()
        if not next_url.startswith("/"):
            next_url = "/"
        return redirect(next_url, code=303)

    @app.post("/orphans/delete")
    def web_delete_orphan_by_path() -> Any:
        rel_path = (request.form.get("rel_path") or "").strip()
        if not rel_path:
            raise ValueError("Missing rel_path")
        svc.delete_orphan_file(rel_path)
        next_url = (request.form.get("next") or "/").strip()
        if not next_url.startswith("/"):
            next_url = "/"
        return redirect(next_url, code=303)

    @app.post("/orphans/bookmark-all")
    def web_bookmark_all_orphans() -> Any:
        svc.bookmark_all_importable_orphans()
        next_url = (request.form.get("next") or "/").strip()
        if not next_url.startswith("/"):
            next_url = "/"
        return redirect(next_url, code=303)

    def _resolve_media_file(rel_path: str) -> Path:
        if not rel_path:
            raise ValueError("Missing 'path'")
        root = Path(svc.config.downloads_dir).resolve()
        target = (root / rel_path).resolve()
        if target == root or root not in target.parents:
            raise ValueError(f"Invalid media path: {rel_path!r}")
        if not target.is_file():
            raise NotFoundError(f"Media file not found: {rel_path!r}")
        return target

    def _parse_start_seconds(raw: str | None) -> float:
        if not raw:
            return 0.0
        try:
            val = float(raw.strip())
            return val if val > 0.0 else 0.0
        except ValueError:
            return 0.0

    def _probe_media_duration(target: Path) -> float | None:
        ffprobe_bin = shutil.which("ffprobe")
        if not ffprobe_bin:
            return None
        try:
            res = subprocess.run(
                [
                    ffprobe_bin,
                    "-v",
                    "error",
                    "-show_entries",
                    "format=duration",
                    "-of",
                    "default=noprint_wrappers=1:nokey=1",
                    str(target),
                ],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            if res.returncode == 0 and res.stdout.strip():
                val = float(res.stdout.strip())
                return val if val > 0.0 else None
        except (OSError, ValueError, subprocess.TimeoutExpired):
            return None
        return None

    def _stream_via_ffmpeg(cmd: list[str]) -> Response:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=0,
        )

        def _generate() -> Any:
            try:
                assert proc.stdout is not None
                while True:
                    chunk = proc.stdout.read(65536)
                    if not chunk:
                        break
                    yield chunk
            finally:
                if proc.stdout is not None:
                    proc.stdout.close()
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        proc.kill()

        return Response(_generate(), mimetype="video/mp4")

    def _stream_live_token(token: str) -> Response:
        target = svc.resolve_stream_target(token)
        ffmpeg_bin = shutil.which("ffmpeg")
        if not ffmpeg_bin:
            raise ProviderError("ffmpeg is required for live stream preview")
        cmd = [ffmpeg_bin, "-hide_banner", "-loglevel", "error"]
        if target.get("user_agent"):
            cmd.extend(["-user_agent", str(target["user_agent"])])
        cmd.extend(
            [
                "-i",
                target["url"],
                "-map",
                "0:v:0",
                "-map",
                "0:a:0?",
                "-c:v",
                "copy",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-ac",
                "2",
                "-f",
                "mp4",
                "-movflags",
                "frag_keyframe+empty_moov+default_base_moof",
                "pipe:1",
            ]
        )
        return _stream_via_ffmpeg(cmd)

    @app.get("/preview")
    def preview_media() -> str:
        token = (request.args.get("token") or "").strip()
        next_url = (request.args.get("next") or "/").strip()
        if not next_url.startswith("/"):
            next_url = "/"
        theater_mode = (request.args.get("theater") or "").strip() == "1"
        body_class = "theater-mode" if theater_mode else ""

        if token:
            target = svc.resolve_stream_target(token)
            body = """
            <h1>Live Preview</h1>
            <p class="meta preview-heading">Stream token: <code>{{ token }}</code>{% if item_id %} &middot; Channel ID: <code>{{ item_id }}</code>{% endif %}</p>
            <div class="card player-card">
              <video controls autoplay class="player-video">
                <source src="/api/streams/{{ token | urlencode }}" type="video/mp4">
                Your browser does not support HTML5 video playback.
              </video>
              <div class="player-meta">
                <p class="meta" style="margin-top:0.25rem;">
                  Proxying live stream as fragmented MP4 via <code>ffmpeg</code> (credentials stay server-side).
                </p>
                <p class="player-controls">
                  <a class="btn" href="{{ next_url }}">Back</a>
                  <button type="button" id="theater-toggle" class="btn btn-secondary" aria-pressed="{{ 'true' if theater_mode else 'false' }}">{{ 'Exit Theater Mode' if theater_mode else 'Theater Mode' }}</button>
                </p>
              </div>
            </div>
            {{ theater_script | safe }}
            """
            return _render_page(
                render_template_string,
                title="Live Preview",
                provider_name=svc.provider_name,
                breadcrumbs=[("Live", "/browse/live"), ("Preview", None)],
                body_template=body,
                body_class=body_class,
                token=token,
                item_id=target.get("item_id"),
                next_url=next_url,
                theater_mode=theater_mode,
                theater_script=_THEATER_MODE_SCRIPT,
            )

        rel_path = (request.args.get("path") or "").strip()
        target = _resolve_media_file(rel_path)
        transcode_param = request.args.get("transcode")
        start_sec = _parse_start_seconds(request.args.get("start"))
        ext = target.suffix.lower()
        will_transcode = bool(
            shutil.which("ffmpeg")
            and transcode_param != "0"
            and (transcode_param == "1" or ext in (".mkv", ".avi", ".mov", ".ts"))
        )
        duration_sec = _probe_media_duration(target) if will_transcode else None
        if transcode_param in ("0", "1"):
            stream_qs_suffix = transcode_param
        else:
            stream_qs_suffix = None
        body = """
        <h1>Preview</h1>
        <p class="meta preview-heading">File: <code>{{ rel_path }}</code></p>
        <div class="card player-card">
          <video id="preview-video" controls preload="metadata" class="player-video">
            <source src="/media/stream?path={{ rel_path | urlencode }}{% if transcode_param %}&amp;transcode={{ transcode_param }}{% endif %}{% if start_sec > 0 %}&amp;start={{ '%.1f' % start_sec }}{% endif %}">
            Your browser does not support HTML5 video playback.
          </video>
          {% if will_transcode %}
          <div class="seek-bar" style="display:flex;align-items:center;gap:0.5rem;flex-wrap:wrap;margin-top:0.5rem;">
            <button type="button" class="btn btn-secondary jump-btn" data-jump="-300">-5m</button>
            <button type="button" class="btn btn-secondary jump-btn" data-jump="-30">-30s</button>
            {% if duration_sec %}
            <input type="range" id="seek-slider" min="0" max="{{ duration_sec | int }}" value="{{ start_sec | int }}" step="1" style="flex:1;min-width:160px;">
            {% endif %}
            <span id="seek-time" class="meta" style="min-width:90px;text-align:center;">0:00{% if duration_sec %} / {{ duration_label }}{% endif %}</span>
            <button type="button" class="btn btn-secondary jump-btn" data-jump="30">+30s</button>
            <button type="button" class="btn btn-secondary jump-btn" data-jump="300">+5m</button>
          </div>
          {% endif %}
          <div class="player-meta">
            <p class="meta" style="margin-top:0.25rem;">
              {% if will_transcode %}
                Streaming with live AAC audio transcoding via <code>ffmpeg</code> (video stream copied untouched).
                <a href="/preview?path={{ rel_path | urlencode }}&amp;transcode=0&amp;next={{ next_url | urlencode }}">Switch to direct stream</a>
              {% else %}
                Direct stream (no transcoding).
                {% if has_ffmpeg %}
                <a href="/preview?path={{ rel_path | urlencode }}&amp;transcode=1&amp;next={{ next_url | urlencode }}">Try live AAC audio transcode</a>
                {% endif %}
              {% endif %}
            </p>
            <p class="player-controls">
              <a class="btn" href="{{ next_url }}">Back</a>
              <button type="button" id="theater-toggle" class="btn btn-secondary" aria-pressed="{{ 'true' if theater_mode else 'false' }}">{{ 'Exit Theater Mode' if theater_mode else 'Theater Mode' }}</button>
            </p>
          </div>
        </div>
        {% if will_transcode %}
        <script>
        (function() {
          var video = document.getElementById('preview-video');
          var slider = document.getElementById('seek-slider');
          var timeEl = document.getElementById('seek-time');
          var baseOffset = {{ start_sec }};
          var totalDuration = {{ duration_sec if duration_sec else 'null' }};
          var baseStreamUrl = '/media/stream?path=' + encodeURIComponent({{ rel_path | tojson }}) +
            ({{ (transcode_param or '') | tojson }} ? '&transcode=' + encodeURIComponent({{ (transcode_param or '') | tojson }}) : '');
          var dragging = false;

          function fmt(sec) {
            sec = Math.max(0, Math.floor(sec || 0));
            var h = Math.floor(sec / 3600);
            var m = Math.floor((sec % 3600) / 60);
            var s = sec % 60;
            var mm = h > 0 ? String(m).padStart(2, '0') : String(m);
            var ss = String(s).padStart(2, '0');
            return h > 0 ? (h + ':' + mm + ':' + ss) : (mm + ':' + ss);
          }

          function updateDisplay(pos) {
            if (timeEl) {
              timeEl.textContent = totalDuration ? (fmt(pos) + ' / ' + fmt(totalDuration)) : fmt(pos);
            }
            if (slider && !dragging) {
              slider.value = Math.min(Number(slider.max), Math.max(0, Math.floor(pos)));
            }
          }

          function seekTo(targetSec) {
            targetSec = Math.max(0, targetSec);
            if (totalDuration) {
              targetSec = Math.min(totalDuration - 1, targetSec);
            }
            baseOffset = targetSec;
            updateDisplay(baseOffset);
            video.src = baseStreamUrl + '&start=' + targetSec.toFixed(1);
            video.load();
            video.play().catch(function() {});
          }

          video.addEventListener('timeupdate', function() {
            updateDisplay(baseOffset + (video.currentTime || 0));
          });

          if (slider) {
            slider.addEventListener('input', function() {
              dragging = true;
              if (timeEl) {
                timeEl.textContent = fmt(Number(slider.value)) + ' / ' + fmt(totalDuration);
              }
            });
            slider.addEventListener('change', function() {
              dragging = false;
              seekTo(Number(slider.value));
            });
          }

          document.querySelectorAll('.jump-btn').forEach(function(btn) {
            btn.addEventListener('click', function() {
              var delta = Number(btn.getAttribute('data-jump') || 0);
              seekTo(baseOffset + (video.currentTime || 0) + delta);
            });
          });

          updateDisplay(baseOffset);
        })();
        </script>
        {% endif %}
        {{ theater_script | safe }}
        """
        duration_label = ""
        if duration_sec:
            total_s = int(duration_sec)
            h, rem = divmod(total_s, 3600)
            m, s = divmod(rem, 60)
            duration_label = f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"
        return _render_page(
            render_template_string,
            title=f"Preview: {Path(rel_path).name}",
            provider_name=svc.provider_name,
            breadcrumbs=[("Media Library", "/"), ("Preview", None)],
            body_template=body,
            body_class=body_class,
            rel_path=rel_path,
            next_url=next_url,
            will_transcode=will_transcode,
            has_ffmpeg=bool(shutil.which("ffmpeg")),
            transcode_param=stream_qs_suffix,
            start_sec=start_sec,
            duration_sec=duration_sec,
            duration_label=duration_label,
            theater_mode=theater_mode,
            theater_script=_THEATER_MODE_SCRIPT,
        )

    @app.get("/live/stream")
    def stream_live_by_query() -> Response:
        token = (request.args.get("token") or "").strip()
        return _stream_live_token(token)

    @app.get("/media/stream")
    def stream_media_file() -> Any:
        rel_path = (request.args.get("path") or "").strip()
        target = _resolve_media_file(rel_path)
        ext = target.suffix.lower()
        transcode_param = request.args.get("transcode")
        start_sec = _parse_start_seconds(request.args.get("start"))
        ffmpeg_bin = shutil.which("ffmpeg")
        should_transcode = bool(
            ffmpeg_bin
            and transcode_param != "0"
            and (transcode_param == "1" or ext in (".mkv", ".avi", ".mov", ".ts"))
        )
        if should_transcode and ffmpeg_bin:
            cmd = [ffmpeg_bin, "-hide_banner", "-loglevel", "error"]
            if start_sec > 0:
                cmd.extend(["-noaccurate_seek", "-ss", f"{start_sec:.3f}"])
            cmd.extend(
                [
                    "-i",
                    str(target),
                    "-map",
                    "0:v:0",
                    "-map",
                    "0:a:0?",
                    "-c:v",
                    "copy",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "192k",
                    "-ac",
                    "2",
                    "-avoid_negative_ts",
                    "make_zero",
                    "-f",
                    "mp4",
                    "-movflags",
                    "frag_keyframe+empty_moov+default_base_moof",
                    "pipe:1",
                ]
            )
            return _stream_via_ffmpeg(cmd)

        if ext == ".mkv":
            mime = "video/x-matroska"
        elif ext == ".mp4":
            mime = "video/mp4"
        else:
            mime = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        return send_file(target, mimetype=mime, conditional=True)

    @app.post("/orphans/delete-invalid")
    def web_delete_invalid_orphans() -> Any:
        svc.delete_all_invalid_orphans()
        next_url = (request.form.get("next") or "/").strip()
        if not next_url.startswith("/"):
            next_url = "/"
        return redirect(next_url, code=303)

    @app.get("/library/<slug>")
    def library_detail(slug: str) -> str:
        bookmark = svc.get_library_bookmark(slug)
        if bookmark.get("content_type") == ContentType.VOD.value:
            refresh = request.args.get("refresh") == "1"
            data = svc.get_library_vod(slug, refresh=refresh)
            body = """
            <h1>{{ bookmark.name }}</h1>
            <div class="card">
              <div><strong>Slug:</strong> <code>{{ bookmark.slug }}</code> &middot; <strong>Type:</strong> vod
              {% if data.downloaded %} &middot; <span class="badge">Downloaded</span>{% endif %}</div>
              {% set vod_rating = data.bookmark.rating or bookmark.rating %}
              {% if vod_rating %}<div><strong>Rating:</strong> &#9733; {{ '%.1f' % (vod_rating | float) }} / 10</div>{% endif %}
              {% if bookmark.genre %}<div><strong>Genre:</strong> {{ bookmark.genre }}</div>{% endif %}
              {% if bookmark.release_date %}<div><strong>Released:</strong> {{ bookmark.release_date }}</div>{% endif %}
              {% if bookmark.plot %}<p>{{ bookmark.plot }}</p>{% endif %}
              <div style="display:flex;gap:0.5rem;align-items:center;margin-top:0.5rem;">
                <form method="post" action="/library/{{ bookmark.slug }}/remove" style="margin:0;">
                  <button type="submit">Remove from Library</button>
                </form>
                {% if not data.downloaded %}
                <a class="btn" style="background:#6b7280;" href="/library/{{ bookmark.slug }}?refresh=1">Refresh Sources</a>
                {% endif %}
              </div>
            </div>
            {% if data.local %}
            <div class="downloaded" style="padding:0.6rem;display:flex;justify-content:space-between;align-items:center;gap:0.5rem;">
              <span>Local file: <code>{{ data.local.rel_path or data.local.filename }}</code></span>
              <span style="display:flex;gap:0.4rem;align-items:center;flex-shrink:0;">
                <a class="btn" style="background:#0f766e;" href="/preview?path={{ (data.local.rel_path or data.local.filename) | urlencode }}&amp;next={{ ('/library/' + bookmark.slug) | urlencode }}">Preview</a>
                <form method="post" action="/media/{{ bookmark.slug }}/delete" style="margin:0;">
                  <input type="hidden" name="next" value="/library/{{ bookmark.slug }}">
                  <button type="submit" style="background:#dc2626;">Delete File</button>
                </form>
              </span>
            </div>
            {% endif %}
            {% if not data.downloaded %}
            <h2>IPTV Sources ({{ data.sources | length }})</h2>
            <ul class="tree">
              {% if not data.sources %}
              <li><span class="meta">No matching VOD streams found on active IPTV provider.</span></li>
              {% endif %}
              {% for src in data.sources %}
              <li>
                <span>[{{ src.service }}] {{ src.name }} &middot; <code>{{ src.slug_filename }}</code></span>
                <form method="post" action="/downloads/start" style="margin:0;">
                  <input type="hidden" name="token" value="{{ src.token }}">
                  <button type="submit">Download</button>
                </form>
              </li>
              {% endfor %}
            </ul>
            {% endif %}
            """
            return _render_page(
                render_template_string,
                title=bookmark.get("name", slug),
                provider_name=svc.provider_name,
                breadcrumbs=[("Media Library", "/"), (bookmark.get("name", slug), None)],
                body_template=body,
                bookmark=bookmark,
                data=data,
            )

        raw_season = request.args.get("season")
        season_num = int(raw_season) if raw_season and raw_season.isdigit() else None
        refresh = request.args.get("refresh") == "1"
        data = svc.get_library_series(slug, season=season_num, refresh=refresh)
        body = """
        <h1>{{ bookmark.name }}</h1>
        <div class="card">
          <div><strong>Slug:</strong> <code>{{ bookmark.slug }}</code> &middot; <strong>Type:</strong> series</div>
          {% if data.average_rating or bookmark.rating %}<div><strong>Rating:</strong> &#9733; {{ data.average_rating or bookmark.rating }} / 10</div>{% endif %}
          {% if bookmark.genre %}<div><strong>Genre:</strong> {{ bookmark.genre }}</div>{% endif %}
          {% if bookmark.release_date %}<div><strong>Released:</strong> {{ bookmark.release_date }}</div>{% endif %}
          {% if bookmark.plot %}<p>{{ bookmark.plot }}</p>{% endif %}
          <div style="display:flex;gap:0.5rem;align-items:center;margin-top:0.5rem;">
            <form method="post" action="/library/{{ bookmark.slug }}/remove" style="margin:0;">
              <button type="submit">Remove from Library</button>
            </form>
            <a class="btn" style="background:#6b7280;" href="/library/{{ bookmark.slug }}?{% if data.selected_season is not none %}season={{ data.selected_season }}&amp;{% endif %}refresh=1">Refresh Episodes</a>
          </div>
        </div>
        {% if data.seasons %}
        <div class="tabs">
          {% for s in data.seasons %}
          <a href="/library/{{ bookmark.slug }}?season={{ s }}" class="{% if s == data.selected_season %}active{% endif %}">Season {{ s }}</a>
          {% endfor %}
        </div>
        {% endif %}
        <h2>Season {{ data.selected_season if data.selected_season is not none else '?' }} ({{ data.episodes | length }} episodes)</h2>
        <ul class="tree">
          {% if not data.episodes %}
          <li><span class="meta">No episodes found for this season.</span></li>
          {% endif %}
          {% for ep in data.episodes %}
          <li class="{% if ep.downloaded %}downloaded{% endif %}" style="flex-direction:column;align-items:flex-start;gap:0.4rem;">
            <div>
              <strong>S{{ '%02d' % ep.season_num }}E{{ '%02d' % ep.episode_num }}</strong> {{ ep.title }}
              {% if ep.rating %}<span class="meta">&middot; &#9733; {{ ep.rating }}/10</span>{% endif %}
              {% if ep.downloaded %}<span class="badge">Downloaded: {{ ep.local.filename }}</span>{% endif %}
            </div>
            <div style="display:flex;gap:0.4rem;align-items:center;flex-wrap:wrap;">
              {% if ep.downloaded %}
                {% if ep.local %}
                <a class="btn" style="background:#0f766e;" href="/preview?path={{ (ep.local.rel_path or ep.local.filename) | urlencode }}&amp;next={{ ('/library/' + bookmark.slug + '?season=' + (data.selected_season | string)) | urlencode }}">Preview</a>
                {% endif %}
                <form method="post" action="/media/{{ ep.episode_slug }}/delete" style="margin:0;">
                  <input type="hidden" name="next" value="/library/{{ bookmark.slug }}?season={{ data.selected_season }}">
                  <button type="submit" style="background:#dc2626;">Delete File</button>
                </form>
              {% elif ep.sources %}
                {% for src in ep.sources %}
                <form method="post" action="/downloads/start" style="margin:0;">
                  <input type="hidden" name="token" value="{{ src.token }}">
                  <button type="submit" title="{{ src.service }}: {{ src.show_name }} ({{ src.slug_filename }})">
                    {% if ep.sources | length > 1 %}Download ({{ src.show_name }}){% else %}Download{% endif %}
                  </button>
                </form>
                {% endfor %}
              {% else %}
                <span class="meta">Unavailable on active IPTV</span>
              {% endif %}
            </div>
          </li>
          {% endfor %}
        </ul>
        """
        return _render_page(
            render_template_string,
            title=bookmark.get("name", slug),
            provider_name=svc.provider_name,
            breadcrumbs=[("Media Library", "/"), (bookmark.get("name", slug), None)],
            body_template=body,
            bookmark=bookmark,
            data=data,
        )

    @app.get("/browse/<content_type>")
    def browse_categories(content_type: str) -> str:
        ct = ContentType(content_type)
        search = request.args.get("search", "").strip() or None
        categories = svc.get_categories(ct, search=search)
        body = """
        <h1>{{ ct.value | upper }} Categories</h1>
        <form class="search" method="get" action="/browse/{{ ct.value }}">
          <input type="text" name="search" value="{{ search or '' }}" placeholder="Filter categories...">
          <button type="submit">Filter</button>
          {% if search %}<a class="btn" href="/browse/{{ ct.value }}">Clear</a>{% endif %}
        </form>
        <ul class="tree">
          {% for cat in categories %}
          <li>
            <a href="/browse/{{ ct.value }}/{{ cat.name | urlencode }}">{{ cat.name }}</a>
          </li>
          {% endfor %}
        </ul>
        """
        return _render_page(
            render_template_string,
            title=f"{ct.value.upper()} Categories",
            provider_name=svc.provider_name,
            breadcrumbs=[("Home", "/"), (ct.value.upper(), None)],
            body_template=body,
            ct=ct,
            categories=categories,
            search=search,
        )

    @app.get("/browse/<content_type>/<path:category>")
    def browse_items(content_type: str, category: str) -> str:
        ct = ContentType(content_type)
        search = request.args.get("search", "").strip() or None
        items = svc.list_shows(ct, category=category, search=search)
        category_label = category
        body = """
        <h1>{{ ct.value | upper }} Shows ({{ category_label }})</h1>
        <form class="search" method="get" action="/browse/{{ ct.value }}/{{ category_label | urlencode }}">
          <input type="text" name="search" value="{{ search or '' }}" placeholder="Search titles...">
          <button type="submit">Search</button>
          {% if search %}<a class="btn" href="/browse/{{ ct.value }}/{{ category_label | urlencode }}">Clear</a>{% endif %}
        </form>
        <p class="meta">{{ items | length }} item(s)</p>
        <ul class="tree">
          {% for item in items %}
          <li>
            <a href="/item/{{ ct.value }}/{{ item.id }}">{{ item.name }}</a>
            <span class="meta">
              {% if item.container_extension %}[{{ item.container_extension }}]{% endif %}
              {% if item.category %} &middot; {{ item.category }}{% endif %}
            </span>
          </li>
          {% endfor %}
        </ul>
        """
        return _render_page(
            render_template_string,
            title=f"{ct.value.upper()} - {category_label}",
            provider_name=svc.provider_name,
            breadcrumbs=[
                ("Home", "/"),
                (ct.value.upper(), f"/browse/{ct.value}"),
                (category_label, None),
            ],
            body_template=body,
            ct=ct,
            category_label=category_label,
            items=items,
            search=search,
        )

    @app.get("/item/<content_type>/<item_id>")
    def item_detail(content_type: str, item_id: str) -> str:
        ct = ContentType(content_type)
        meta = svc.get_metadata(ct, item_id)
        links = svc.get_stream_links(ct, item_id)
        tokens = svc.authorize_links(links, item_id=item_id)
        show_slug = canonical_slug(meta.name or item_id)
        bookmarked = svc.is_bookmarked(show_slug)
        link_rows = [
            (link, build_download_filename(link), tok)
            for link, tok in zip(links, tokens)
        ]
        body = """
        <h1>{{ meta.name or ('Item ' + meta.id) }}</h1>
        <div class="card">
          <div><strong>ID:</strong> {{ meta.id }} &middot; <strong>Type:</strong> {{ ct.value }} &middot; <strong>Slug:</strong> <code>{{ show_slug }}</code></div>
          {% if meta.genre %}<div><strong>Genre:</strong> {{ meta.genre }}</div>{% endif %}
          {% if meta.release_date %}<div><strong>Released:</strong> {{ meta.release_date }}</div>{% endif %}
          {% if meta.rating %}<div><strong>Rating:</strong> {{ meta.rating }}</div>{% endif %}
          {% if meta.duration %}<div><strong>Duration:</strong> {{ meta.duration }}</div>{% endif %}
          {% if meta.plot %}<p>{{ meta.plot }}</p>{% endif %}
          <p style="display:flex;gap:0.5rem;align-items:center;flex-wrap:wrap;">
            {% if ct.value in ('vod', 'series') %}
              {% if bookmarked %}
              <a class="btn" href="/library/{{ show_slug }}">View in Media Library</a>
              {% else %}
              <form method="post" action="/library/bookmark" style="margin:0;">
                <input type="hidden" name="content_type" value="{{ ct.value }}">
                <input type="hidden" name="item_id" value="{{ meta.id }}">
                <button type="submit">Add to Media Library</button>
              </form>
              {% endif %}
            {% endif %}
          </p>
        </div>
        <h2>Stream / Download Links ({{ links | length }})</h2>
        <ul class="tree">
          {% for link, link_slug, link_token in link_rows %}
          <li>
            <span>{{ link.title }} &middot; <code>{{ link_slug }}</code></span>
            <span style="display:flex;align-items:center;gap:0.5rem;">
              <code>{{ link_token }}</code>
              {% if ct.value == 'live' %}
              <a class="btn" href="/preview?token={{ link_token | urlencode }}&amp;next={{ ('/item/live/' + meta.id) | urlencode }}">Watch Live</a>
              {% else %}
              <form method="post" action="/downloads/start" style="margin:0;">
                <input type="hidden" name="token" value="{{ link_token }}">
                <button type="submit">Download</button>
              </form>
              {% endif %}
            </span>
          </li>
          {% endfor %}
        </ul>
        """
        return _render_page(
            render_template_string,
            title=meta.name or item_id,
            provider_name=svc.provider_name,
            breadcrumbs=[
                ("Home", "/"),
                (ct.value.upper(), f"/browse/{ct.value}"),
                (meta.name or item_id, None),
            ],
            body_template=body,
            ct=ct,
            meta=meta,
            links=links,
            show_slug=show_slug,
            bookmarked=bookmarked,
            link_rows=link_rows,
        )

    def _build_download_rows(jobs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for job in jobs:
            total = job.get("total_size")
            done_bytes = int(job.get("resumed_from") or 0) + int(job.get("bytes_written") or 0)
            if job.get("status") == "completed":
                pct_num = 100
                pct_str = "100%"
            elif total and int(total) > 0:
                pct_num = min(100, int((done_bytes / int(total)) * 100))
                pct_str = f"{pct_num}%"
            else:
                pct_num = 0
                pct_str = "?%"
            item_slug = Path(str(job.get("slug_filename") or "")).stem
            show_slug, _ = _parent_show_slug(item_slug) if item_slug else ("", None)
            in_library = bool(show_slug and svc.is_bookmarked(show_slug))
            rel_path = ""
            if show_slug and job.get("slug_filename"):
                rel_path = f"{show_slug}/{job['slug_filename']}"
            elif job.get("slug_filename"):
                rel_path = str(job["slug_filename"])
            rows.append(
                {
                    **job,
                    "done_bytes": done_bytes,
                    "percent": pct_num,
                    "item_slug": item_slug,
                    "show_slug": show_slug,
                    "rel_path": rel_path,
                    "in_library": in_library,
                    "written_human": format_bytes(done_bytes),
                    "total_human": format_bytes(total),
                    "speed_human": format_speed(job.get("speed_bps")),
                    "percent_human": pct_str,
                }
            )
        return rows

    @app.get("/downloads")
    def downloads_page() -> str:
        job_rows = _build_download_rows(svc.list_downloads())
        main_jobs = [j for j in job_rows if j.get("status") not in ("cancelled", "failed")]
        stopped_jobs = [j for j in job_rows if j.get("status") in ("cancelled", "failed")]
        body = """
        <h1>Downloads</h1>
        <p class="meta" style="display:flex;gap:0.5rem;align-items:center;flex-wrap:wrap;">
          <a class="btn" href="/downloads">Refresh</a>
          <a class="btn btn-secondary" href="/downloads-v2">Try Live Download Manager (SSE Beta)</a>
        </p>
        <ul class="tree">
          {% if not main_jobs %}
          <li><span class="meta">No active or completed downloads.</span></li>
          {% endif %}
          {% for job in main_jobs %}
          <li>
            <div style="min-width:0;">
              <div><strong>{{ job.slug_filename }}</strong></div>
              <div class="meta">
                {{ job.status }} &middot; {{ job.percent_human }} &middot; {{ job.written_human }}{% if job.total_size %} / {{ job.total_human }}{% endif %} &middot; {{ job.speed_human }} &middot; token: <code>{{ job.token }}</code>
              </div>
            </div>
            <span style="display:flex;gap:0.4rem;align-items:center;flex-wrap:nowrap;flex-shrink:0;white-space:nowrap;">
              {% if job.status in ('queued', 'downloading') %}
              <form method="post" action="/downloads/{{ job.token }}/cancel" style="margin:0;">
                <button type="submit">Cancel</button>
              </form>
              {% elif job.status == 'completed' and job.item_slug %}
                {% if job.in_library %}
                <a class="btn" href="/library/{{ job.show_slug }}">In Library</a>
                {% else %}
                <form method="post" action="/media/{{ job.item_slug }}/bookmark" style="margin:0;">
                  <button type="submit">Add to Library</button>
                </form>
                {% endif %}
                <form method="post" action="/downloads/{{ job.token }}/dismiss" style="margin:0;">
                  <button type="submit" style="background:#6b7280;" title="Remove from Downloads list without deleting the file">Dismiss</button>
                </form>
                <form method="post" action="/downloads/{{ job.token }}/delete" style="margin:0;">
                  <button type="submit" style="background:#dc2626;">Delete File</button>
                </form>
              {% endif %}
            </span>
          </li>
          {% endfor %}
        </ul>

        <h2>Cancelled &amp; Failed ({{ stopped_jobs | length }})</h2>
        <ul class="tree">
          {% if not stopped_jobs %}
          <li><span class="meta">No cancelled or failed downloads.</span></li>
          {% endif %}
          {% for job in stopped_jobs %}
          <li class="failed-row">
            <div style="min-width:0;">
              <div><strong>{{ job.slug_filename }}</strong></div>
              <div class="meta">
                {{ job.status }} &middot; {{ job.percent_human }} &middot; {{ job.written_human }}{% if job.total_size %} / {{ job.total_human }}{% endif %} &middot; token: <code>{{ job.token }}</code>{% if job.error %} &middot; {{ job.error }}{% endif %}
              </div>
            </div>
            <span style="display:flex;gap:0.4rem;align-items:center;flex-wrap:nowrap;flex-shrink:0;white-space:nowrap;">
              <form method="post" action="/downloads/{{ job.token }}/resume" style="margin:0;">
                <button type="submit">Resume</button>
              </form>
              <form method="post" action="/downloads/{{ job.token }}/delete" style="margin:0;">
                <button type="submit" style="background:#dc2626;">Delete</button>
              </form>
            </span>
          </li>
          {% endfor %}
        </ul>
        """
        return _render_page(
            render_template_string,
            title="Downloads",
            provider_name=svc.provider_name,
            breadcrumbs=[("Home", "/"), ("Downloads", None)],
            body_template=body,
            main_jobs=main_jobs,
            stopped_jobs=stopped_jobs,
        )

    @app.get("/downloads-v2")
    def downloads_v2_page() -> str:
        body = """
        <style>
          .dm-header { display: flex; justify-content: space-between; align-items: center; gap: 0.75rem; flex-wrap: wrap; margin-bottom: 1rem; }
          .dm-pill { display: inline-flex; align-items: center; gap: 0.4rem; padding: 0.25rem 0.65rem; border-radius: 999px; font-size: 0.8rem; font-weight: 600; background: #e5e7eb; color: #374151; }
          .dm-pill.live { background: #dcfce7; color: #166534; }
          .dm-pill.reconnecting { background: #fef3c7; color: #92400e; }
          .dm-dot { width: 8px; height: 8px; border-radius: 50%; background: currentColor; }
          .dm-stats { display: grid; grid-template-columns: repeat(auto-fit, minmax(130px, 1fr)); gap: 0.75rem; margin-bottom: 1rem; }
          .dm-stat { background: #f9fafb; border: 1px solid #e5e7eb; border-radius: 8px; padding: 0.75rem; }
          .dm-stat-label { font-size: 0.75rem; color: #6b7280; text-transform: uppercase; letter-spacing: 0.04em; }
          .dm-stat-value { font-size: 1.25rem; font-weight: 700; color: #111827; margin-top: 0.15rem; }
          .dm-toolbar { display: flex; justify-content: space-between; align-items: center; gap: 0.75rem; flex-wrap: wrap; margin-bottom: 1rem; }
          .dm-tabs { display: flex; gap: 0.4rem; flex-wrap: wrap; }
          .dm-tab { border: 1px solid #d1d5db; background: #fff; color: #374151; padding: 0.35rem 0.75rem; border-radius: 6px; cursor: pointer; font-size: 0.85rem; }
          .dm-tab.active { background: #2563eb; border-color: #2563eb; color: #fff; }
          .dm-search { padding: 0.4rem 0.65rem; border: 1px solid #d1d5db; border-radius: 6px; font-size: 0.9rem; min-width: 200px; }
          .dm-list { display: grid; gap: 0.75rem; }
          .dm-card { background: #fff; border: 1px solid #e5e7eb; border-radius: 8px; padding: 0.9rem 1rem; }
          .dm-card.failed { border-left: 4px solid #dc2626; }
          .dm-card.completed { border-left: 4px solid #16a34a; }
          .dm-card.downloading { border-left: 4px solid #2563eb; }
          .dm-card-top { display: flex; justify-content: space-between; align-items: flex-start; gap: 0.75rem; flex-wrap: wrap; }
          .dm-title { font-weight: 600; color: #111827; word-break: break-word; }
          .dm-badge { font-size: 0.75rem; font-weight: 600; padding: 0.15rem 0.5rem; border-radius: 999px; background: #e5e7eb; color: #374151; text-transform: uppercase; }
          .dm-badge.downloading { background: #dbeafe; color: #1d4ed8; }
          .dm-badge.queued { background: #fef3c7; color: #92400e; }
          .dm-badge.completed { background: #dcfce7; color: #166534; }
          .dm-badge.failed, .dm-badge.cancelled { background: #fee2e2; color: #991b1b; }
          .dm-progress-wrap { height: 8px; background: #e5e7eb; border-radius: 999px; overflow: hidden; margin: 0.6rem 0; }
          .dm-progress-bar { height: 100%; background: #2563eb; transition: width 0.25s ease; }
          .dm-progress-bar.completed { background: #16a34a; }
          .dm-progress-bar.stopped { background: #dc2626; }
          .dm-meta { font-size: 0.85rem; color: #4b5563; display: flex; gap: 0.75rem; flex-wrap: wrap; }
          .dm-actions { display: flex; gap: 0.4rem; flex-wrap: wrap; margin-top: 0.65rem; }
          .dm-btn { border: 0; border-radius: 6px; padding: 0.35rem 0.7rem; font-size: 0.82rem; cursor: pointer; text-decoration: none; color: #fff; background: #2563eb; display: inline-block; }
          .dm-btn.secondary { background: #4b5563; }
          .dm-btn.danger { background: #dc2626; }
          .dm-btn.success { background: #16a34a; }
        </style>
        <div class="dm-header">
          <h1 style="margin:0;">Download Manager <span style="font-size:0.8rem;font-weight:500;color:#6b7280;">(SSE Beta)</span></h1>
          <span id="sse-status" class="dm-pill"><span class="dm-dot"></span><span>Connecting...</span></span>
        </div>
        <div class="dm-stats">
          <div class="dm-stat"><div class="dm-stat-label">Active</div><div id="stat-active" class="dm-stat-value">0</div></div>
          <div class="dm-stat"><div class="dm-stat-label">Queued</div><div id="stat-queued" class="dm-stat-value">0</div></div>
          <div class="dm-stat"><div class="dm-stat-label">Completed</div><div id="stat-completed" class="dm-stat-value">0</div></div>
          <div class="dm-stat"><div class="dm-stat-label">Total Speed</div><div id="stat-speed" class="dm-stat-value">0 B/s</div></div>
        </div>
        <div class="dm-toolbar">
          <div class="dm-tabs" role="tablist">
            <button type="button" class="dm-tab active" data-filter="all">All</button>
            <button type="button" class="dm-tab" data-filter="active">Active &amp; Queued</button>
            <button type="button" class="dm-tab" data-filter="completed">Completed</button>
            <button type="button" class="dm-tab" data-filter="stopped">Cancelled &amp; Failed</button>
          </div>
          <input id="dm-filter-text" class="dm-search" type="search" placeholder="Filter by filename or token...">
        </div>
        <div id="dm-list" class="dm-list">
          <div class="dm-card"><span class="meta">Waiting for live event stream...</span></div>
        </div>
        <script>
        (function() {
          var statusEl = document.getElementById('sse-status');
          var listEl = document.getElementById('dm-list');
          var searchEl = document.getElementById('dm-filter-text');
          var currentFilter = 'all';
          var latestJobs = [];

          function setConn(state, text) {
            statusEl.className = 'dm-pill ' + state;
            statusEl.querySelector('span:last-child').textContent = text;
          }

          function esc(val) {
            return String(val == null ? '' : val)
              .replace(/&/g, '&amp;').replace(/</g, '&lt;')
              .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
          }

          function fmtSpeed(bps) {
            var v = Number(bps || 0);
            if (v <= 0) return '0 B/s';
            var units = ['B/s', 'KB/s', 'MB/s', 'GB/s'];
            var i = 0;
            while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
            return (i === 0 ? Math.round(v) : v.toFixed(1)) + ' ' + units[i];
          }

          function matchesFilter(job) {
            var st = job.status || '';
            if (currentFilter === 'active' && st !== 'downloading' && st !== 'queued') return false;
            if (currentFilter === 'completed' && st !== 'completed') return false;
            if (currentFilter === 'stopped' && st !== 'cancelled' && st !== 'failed') return false;
            var q = (searchEl.value || '').trim().toLowerCase();
            if (q) {
              var hay = ((job.slug_filename || '') + ' ' + (job.token || '') + ' ' + st).toLowerCase();
              if (hay.indexOf(q) === -1) return false;
            }
            return true;
          }

          async function runAction(url, method) {
            try {
              var res = await fetch(url, { method: method || 'POST' });
              if (!res.ok) {
                var err = await res.json().catch(function() { return {}; });
                alert(err.error || ('Action failed: HTTP ' + res.status));
              }
            } catch (e) {
              alert('Request error: ' + e);
            }
          }

          function render() {
            var active = 0, queued = 0, completed = 0, totalSpeed = 0;
            latestJobs.forEach(function(j) {
              if (j.status === 'downloading') { active++; totalSpeed += Number(j.speed_bps || 0); }
              else if (j.status === 'queued') queued++;
              else if (j.status === 'completed') completed++;
            });
            document.getElementById('stat-active').textContent = active;
            document.getElementById('stat-queued').textContent = queued;
            document.getElementById('stat-completed').textContent = completed;
            document.getElementById('stat-speed').textContent = fmtSpeed(totalSpeed);

            var visible = latestJobs.filter(matchesFilter);
            if (!visible.length) {
              listEl.innerHTML = '<div class="dm-card"><span class="meta">No matching downloads.</span></div>';
              return;
            }

            listEl.innerHTML = visible.map(function(j) {
              var st = j.status || 'unknown';
              var cardCls = 'dm-card ' + (st === 'failed' || st === 'cancelled' ? 'failed' : st);
              var barCls = 'dm-progress-bar ' + (st === 'completed' ? 'completed' : (st === 'failed' || st === 'cancelled' ? 'stopped' : ''));
              var pct = Number(j.percent || 0);
              var sizeStr = esc(j.written_human) + (j.total_size ? (' / ' + esc(j.total_human)) : '');
              var actions = '';
              if (st === 'queued' || st === 'downloading') {
                actions += '<button type="button" class="dm-btn danger" data-act="cancel" data-token="' + esc(j.token) + '">Cancel</button>';
              } else if (st === 'completed') {
                if (j.rel_path) {
                  actions += '<a class="dm-btn success" href="/preview?path=' + encodeURIComponent(j.rel_path) + '&next=/downloads-v2">Preview</a>';
                }
                if (j.in_library && j.show_slug) {
                  actions += '<a class="dm-btn" href="/library/' + encodeURIComponent(j.show_slug) + '">In Library</a>';
                }
                actions += '<button type="button" class="dm-btn secondary" data-act="dismiss" data-token="' + esc(j.token) + '">Dismiss</button>';
                actions += '<button type="button" class="dm-btn danger" data-act="delete" data-token="' + esc(j.token) + '">Delete File</button>';
              } else {
                actions += '<button type="button" class="dm-btn" data-act="resume" data-token="' + esc(j.token) + '">Resume</button>';
                actions += '<button type="button" class="dm-btn danger" data-act="delete" data-token="' + esc(j.token) + '">Delete</button>';
              }
              return '<div class="' + cardCls + '">' +
                '<div class="dm-card-top">' +
                  '<div class="dm-title">' + esc(j.slug_filename || j.token) + '</div>' +
                  '<span class="dm-badge ' + esc(st) + '">' + esc(st) + '</span>' +
                '</div>' +
                '<div class="dm-progress-wrap"><div class="' + barCls + '" style="width:' + pct + '%;"></div></div>' +
                '<div class="dm-meta">' +
                  '<span>' + esc(j.percent_human) + '</span>' +
                  '<span>' + sizeStr + '</span>' +
                  '<span>' + esc(j.speed_human) + '</span>' +
                  '<span>token: <code>' + esc(j.token) + '</code></span>' +
                  (j.error ? ('<span style="color:#dc2626;">' + esc(j.error) + '</span>') : '') +
                '</div>' +
                '<div class="dm-actions">' + actions + '</div>' +
              '</div>';
            }).join('');
          }

          listEl.addEventListener('click', function(ev) {
            var btn = ev.target.closest('button[data-act]');
            if (!btn) return;
            var act = btn.getAttribute('data-act');
            var tok = btn.getAttribute('data-token');
            if (!tok) return;
            runAction('/api/v1/downloads/' + encodeURIComponent(tok) + '/' + act, 'POST');
          });

          document.querySelectorAll('.dm-tab').forEach(function(tab) {
            tab.addEventListener('click', function() {
              document.querySelectorAll('.dm-tab').forEach(function(t) { t.classList.remove('active'); });
              tab.classList.add('active');
              currentFilter = tab.getAttribute('data-filter') || 'all';
              render();
            });
          });

          searchEl.addEventListener('input', render);

          var es = new EventSource('/api/v1/events?topics=downloads');
          es.onopen = function() { setConn('live', 'Live (SSE)'); };
          es.onerror = function() { setConn('reconnecting', 'Reconnecting...'); };
          es.addEventListener('downloads', function(ev) {
            setConn('live', 'Live (SSE)');
            try {
              var data = JSON.parse(ev.data);
              latestJobs = Array.isArray(data.downloads) ? data.downloads : [];
              render();
            } catch (e) {}
          });
        })();
        </script>
        """
        return _render_page(
            render_template_string,
            title="Download Manager (Beta)",
            provider_name=svc.provider_name,
            breadcrumbs=[("Home", "/"), ("Downloads", "/downloads"), ("Live Manager", None)],
            body_template=body,
        )

    @app.post("/downloads/start")
    def web_start_download() -> Any:
        token = (request.form.get("token") or "").strip()
        if not token:
            raise ValueError("Missing required 'token'")
        svc.start_download(token)
        return redirect("/downloads", code=303)

    @app.post("/downloads/<token>/cancel")
    def web_cancel_download(token: str) -> Any:
        svc.cancel_download(token)
        return redirect("/downloads", code=303)

    @app.post("/downloads/<token>/resume")
    def web_resume_download(token: str) -> Any:
        svc.resume_download(token)
        return redirect("/downloads", code=303)

    @app.post("/downloads/<token>/delete")
    def web_delete_download(token: str) -> Any:
        svc.delete_download_and_file(token)
        return redirect("/downloads", code=303)

    @app.post("/downloads/<token>/dismiss")
    def web_dismiss_download(token: str) -> Any:
        svc.dismiss_download(token)
        return redirect("/downloads", code=303)

    @app.post("/cache/clear")
    def web_clear_cache() -> Any:
        svc.clear_non_media_caches()
        target = request.referrer or "/"
        return redirect(target, code=303)

    @app.post("/api/v1/downloads")
    def api_start_download() -> tuple[Any, int]:
        payload = request.get_json(silent=True) or {}
        token = str(payload.get("token") or "").strip()
        if not token:
            return jsonify({"error": "Missing required 'token' field"}), 400
        output = payload.get("output")
        job = svc.start_download(token, output=output)
        return jsonify(job), 202

    @app.get("/api/v1/downloads")
    def api_list_downloads() -> Any:
        status = request.args.get("status")
        return jsonify(svc.list_downloads(status=status))

    @app.get("/api/v1/downloads/<token>")
    def api_get_download(token: str) -> Any:
        return jsonify(svc.get_download(token))

    @app.post("/api/v1/downloads/<token>/cancel")
    @app.delete("/api/v1/downloads/<token>")
    def api_cancel_download(token: str) -> Any:
        return jsonify(svc.cancel_download(token))

    @app.post("/api/v1/downloads/<token>/resume")
    def api_resume_download(token: str) -> Any:
        return jsonify(svc.resume_download(token))

    @app.post("/api/v1/downloads/<token>/dismiss")
    def api_dismiss_download(token: str) -> Any:
        return jsonify(svc.dismiss_download(token))

    @app.post("/api/v1/downloads/<token>/delete")
    def api_delete_download(token: str) -> Any:
        return jsonify(svc.delete_download_and_file(token))

    @app.post("/api/library/bookmark")
    def api_bookmark_item() -> Any:
        payload = request.get_json(silent=True) or {}
        raw_type = str(payload.get("content_type") or "").strip().lower()
        item_id = str(payload.get("item_id") or "").strip()
        if not raw_type or not item_id:
            return jsonify({"error": "Missing 'content_type' or 'item_id'"}), 400
        if raw_type in ("movie", "movies", "vod"):
            ct = ContentType.VOD
        elif raw_type in ("show", "shows", "series"):
            ct = ContentType.SERIES
        else:
            return jsonify({"error": f"Unsupported content_type: {raw_type!r}"}), 400
        entry = svc.bookmark_item(ct, item_id)
        return jsonify(entry), 201

    @app.delete("/api/library/<slug>")
    @app.post("/api/library/<slug>/remove")
    def api_remove_bookmark(slug: str) -> Any:
        svc.remove_bookmark(slug)
        return jsonify({"removed": True, "slug": slug})

    @app.delete("/api/media/<item_slug>")
    @app.post("/api/media/<item_slug>/delete")
    def api_delete_media(item_slug: str) -> Any:
        deleted = svc.delete_media(item_slug)
        return jsonify({"deleted": deleted, "item_slug": item_slug})

    @app.get("/api/orphans")
    def api_list_orphans() -> Any:
        items = svc.list_orphaned_media()
        return jsonify({"total": len(items), "items": items})

    @app.post("/api/orphans/bookmark")
    def api_bookmark_orphan() -> Any:
        payload = request.get_json(silent=True) or {}
        rel_path = str(payload.get("rel_path") or "").strip()
        if not rel_path:
            return jsonify({"error": "Missing 'rel_path'"}), 400
        svc.bookmark_orphan(rel_path)
        return jsonify({"bookmarked": True, "rel_path": rel_path})

    @app.post("/api/orphans/bookmark-all")
    def api_bookmark_all_orphans() -> Any:
        count = svc.bookmark_all_importable_orphans()
        return jsonify({"imported": count})

    @app.post("/api/orphans/delete")
    def api_delete_orphan() -> Any:
        payload = request.get_json(silent=True) or {}
        rel_path = str(payload.get("rel_path") or "").strip()
        if not rel_path:
            return jsonify({"error": "Missing 'rel_path'"}), 400
        svc.delete_orphan_file(rel_path)
        return jsonify({"deleted": True, "rel_path": rel_path})

    @app.post("/api/orphans/delete-invalid")
    def api_delete_invalid_orphans() -> Any:
        count = svc.delete_all_invalid_orphans()
        return jsonify({"deleted": count})

    @app.post("/api/cache/clear")
    def api_clear_cache() -> Any:
        svc.clear_non_media_caches()
        return jsonify({"cleared": True})

    @app.get("/api/links")
    def api_get_authorized_links() -> Any:
        raw_type = (request.args.get("type") or "").strip().lower()
        item_id = (request.args.get("id") or "").strip()
        if not raw_type or not item_id:
            return jsonify({"error": "Missing 'type' or 'id' query parameter"}), 400
        if raw_type in ("movie", "movies", "vod"):
            ct = ContentType.VOD
        elif raw_type in ("show", "shows", "series"):
            ct = ContentType.SERIES
        elif raw_type == "live":
            ct = ContentType.LIVE
        else:
            return jsonify({"error": f"Unsupported type: {raw_type!r}"}), 400
        season_raw = request.args.get("season")
        episode_raw = request.args.get("episode")
        try:
            season = int(season_raw) if season_raw and season_raw.strip() else None
            episode = int(episode_raw) if episode_raw and episode_raw.strip() else None
        except ValueError:
            return jsonify({"error": "Invalid season or episode parameter"}), 400
        links = svc.get_stream_links(ct, item_id, season=season, episode=episode)
        tokens = svc.authorize_links(links, item_id=item_id)
        return jsonify(
            {
                "links": [
                    {
                        "title": link.title,
                        "token": tok,
                        "slug_filename": build_download_filename(link),
                        "season_num": link.season_num,
                        "episode_num": link.episode_num,
                    }
                    for link, tok in zip(links, tokens)
                ]
            }
        )

    @app.get("/api/v1/events")
    def api_event_stream() -> Response:
        raw_topics = (request.args.get("topics") or "downloads").strip()
        topics = [t.strip().lower() for t in raw_topics.split(",") if t.strip()]
        if not topics:
            topics = ["downloads"]

        topic_collectors: dict[str, Any] = {
            "downloads": lambda: {"downloads": _build_download_rows(svc.list_downloads(log=False))},
        }
        unknown = [t for t in topics if t not in topic_collectors]
        if unknown:
            raise ValueError(f"Unsupported event topic(s): {', '.join(unknown)}")

        once = _parse_bool(request.args.get("once"))

        def _format_sse(event_name: str, payload: Any) -> str:
            return f"event: {event_name}\ndata: {json.dumps(payload)}\n\n"

        def _generate() -> Any:
            last_serialized: dict[str, str] = {}
            idle_ticks = 0
            while True:
                emitted = False
                for topic in topics:
                    payload = topic_collectors[topic]()
                    encoded = json.dumps(payload, sort_keys=True)
                    if last_serialized.get(topic) != encoded:
                        last_serialized[topic] = encoded
                        emitted = True
                        yield f"event: {topic}\ndata: {encoded}\n\n"
                if once:
                    break
                if emitted:
                    idle_ticks = 0
                else:
                    idle_ticks += 1
                    if idle_ticks >= 15:
                        idle_ticks = 0
                        yield ": keepalive\n\n"
                time.sleep(1.0)

        return Response(
            _generate(),
            mimetype="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    def _parse_api_content_type(raw: str | None) -> ContentType | None:
        val = (raw or "").strip().lower()
        if not val or val == "all":
            return None
        if val in ("movie", "movies", "vod"):
            return ContentType.VOD
        if val in ("show", "shows", "series"):
            return ContentType.SERIES
        return ContentType(val)

    def _parse_bool(raw: str | None) -> bool:
        return (raw or "").strip().lower() in ("1", "true", "yes", "on")

    @app.get("/api/search")
    def api_search() -> Any:
        try:
            ct = _parse_api_content_type(request.args.get("type"))
            year_raw = request.args.get("year")
            year = int(year_raw) if year_raw and year_raw.strip() else None
            limit = max(1, min(int(request.args.get("limit", "50")), 500))
            offset = max(0, int(request.args.get("offset", "0")))
            result = svc.search_catalog(
                q=request.args.get("q") or None,
                content_type=ct,
                category=request.args.get("category") or None,
                cast=request.args.get("cast") or None,
                plot=request.args.get("plot") or None,
                director=request.args.get("director") or None,
                genre=request.args.get("genre") or None,
                year=year,
                released_from=request.args.get("released_from") or None,
                released_to=request.args.get("released_to") or None,
                in_library=_parse_bool(request.args.get("in_library")),
                limit=limit,
                offset=offset,
            )
            return jsonify(result)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    @app.get("/api/facets")
    def api_available_facets() -> Any:
        try:
            ct = _parse_api_content_type(request.args.get("type"))
            in_lib = _parse_bool(request.args.get("in_library"))
            return jsonify(
                {
                    "type": ct.value if ct else "all",
                    "in_library": in_lib,
                    "fields": svc.available_facets(content_type=ct, in_library=in_lib),
                }
            )
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    @app.get("/api/facets/<field>")
    def api_list_facets(field: str) -> Any:
        try:
            ct = _parse_api_content_type(request.args.get("type"))
            in_lib = _parse_bool(request.args.get("in_library"))
            limit = max(1, min(int(request.args.get("limit", "100")), 1000))
            offset = max(0, int(request.args.get("offset", "0")))
            sort = request.args.get("sort", "count").strip().lower()
            result = svc.list_facets(
                field,
                content_type=ct,
                in_library=in_lib,
                q=request.args.get("q") or None,
                sort=sort,
                limit=limit,
                offset=offset,
            )
            return jsonify(result)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    @app.get("/api/library/episodes/search")
    def api_search_library_episodes() -> Any:
        try:
            q = (request.args.get("q") or "").strip()
            limit = max(1, min(int(request.args.get("limit", "50")), 500))
            offset = max(0, int(request.args.get("offset", "0")))
            return jsonify(svc.search_library_episodes(q, limit=limit, offset=offset))
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    @app.get("/api/shows/<id_or_slug>")
    def api_show_details(id_or_slug: str) -> Any:
        return jsonify(svc.get_show_details(id_or_slug))

    @app.get("/api/shows/<id_or_slug>/episodes")
    def api_show_episodes(id_or_slug: str) -> Any:
        season_raw = request.args.get("season")
        season = int(season_raw) if season_raw and season_raw.strip() else None
        return jsonify(svc.get_show_episodes(id_or_slug, season=season))

    @app.get("/api/movies/<id_or_slug>")
    def api_movie_details(id_or_slug: str) -> Any:
        return jsonify(svc.get_movie_details(id_or_slug))

    covers_cache_dir = svc.base_cache_dir / "covers"
    _max_cover_bytes = 5 * 1024 * 1024  # 5 MB safety cap
    _cover_ext_by_mime = {
        "image/jpeg": ".jpg",
        "image/jpg": ".jpg",
        "image/png": ".png",
        "image/webp": ".webp",
        "image/gif": ".gif",
        "image/avif": ".avif",
    }

    @app.get("/api/cover")
    def api_cover_proxy() -> Any:
        raw_url = (request.args.get("url") or "").strip()
        if not raw_url or not raw_url.lower().startswith(("http://", "https://")):
            return jsonify({"error": "Invalid or missing http(s) 'url' parameter"}), 400

        digest = hashlib.sha256(raw_url.encode("utf-8")).hexdigest()[:24]
        meta_path = covers_cache_dir / f"{digest}.json"
        cache_headers = {"Cache-Control": "public, max-age=604800"}

        if meta_path.is_file():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                img_file = covers_cache_dir / str(meta.get("file") or "")
                content_type = str(meta.get("content_type") or "image/jpeg")
                if img_file.is_file() and covers_cache_dir.resolve() in img_file.resolve().parents:
                    resp = send_file(img_file, mimetype=content_type, conditional=True)
                    resp.headers["Cache-Control"] = cache_headers["Cache-Control"]
                    resp.headers["X-Cover-Cache"] = "HIT"
                    return resp
            except (OSError, json.JSONDecodeError, ValueError):
                pass

        req = urllib.request.Request(
            raw_url,
            headers={"User-Agent": svc.config.user_agent or "xstream-util/1.0"},
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as upstream:
                raw_ct = (upstream.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
                if not raw_ct.startswith("image/"):
                    return jsonify({"error": f"Upstream returned non-image content type: {raw_ct or 'unknown'}"}), 502
                data = upstream.read(_max_cover_bytes + 1)
                if len(data) > _max_cover_bytes:
                    return jsonify({"error": "Cover image exceeds maximum allowed size (5 MB)"}), 502
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            return jsonify({"error": f"Failed to fetch cover image: {exc}"}), 502

        ext = _cover_ext_by_mime.get(raw_ct, ".img")
        img_filename = f"{digest}{ext}"
        img_path = covers_cache_dir / img_filename
        try:
            covers_cache_dir.mkdir(parents=True, exist_ok=True)
            tmp_img = img_path.with_suffix(f"{ext}.tmp")
            tmp_img.write_bytes(data)
            tmp_img.replace(img_path)
            tmp_meta = meta_path.with_suffix(".json.tmp")
            tmp_meta.write_text(
                json.dumps({"file": img_filename, "content_type": raw_ct, "url": raw_url}),
                encoding="utf-8",
            )
            tmp_meta.replace(meta_path)
        except OSError:
            pass

        return Response(
            data,
            mimetype=raw_ct,
            headers={**cache_headers, "X-Cover-Cache": "MISS"},
        )

    @app.get("/api/media/info")
    def api_media_info() -> Any:
        rel_path = (request.args.get("path") or "").strip()
        target = _resolve_media_file(rel_path)
        ext = target.suffix.lower()
        transcode_param = request.args.get("transcode")
        has_ffmpeg = bool(shutil.which("ffmpeg"))
        will_transcode = bool(
            has_ffmpeg
            and transcode_param != "0"
            and (transcode_param == "1" or ext in (".mkv", ".avi", ".mov", ".ts"))
        )
        duration_sec = _probe_media_duration(target) if will_transcode else None
        return jsonify(
            {
                "rel_path": rel_path,
                "filename": target.name,
                "ext": ext,
                "has_ffmpeg": has_ffmpeg,
                "will_transcode": will_transcode,
                "duration_sec": duration_sec,
            }
        )

    @app.get("/api/live/categories")
    def api_live_categories() -> Any:
        search = (request.args.get("search") or "").strip() or None
        cats = svc.get_categories(ContentType.LIVE, search=search)
        return jsonify({"categories": [c.to_dict() for c in cats]})

    @app.get("/api/live")
    def api_live_list() -> Any:
        category = (request.args.get("category") or "").strip() or None
        search = (request.args.get("search") or "").strip() or None
        try:
            limit = max(1, min(int(request.args.get("limit", "48")), 200))
            offset = max(0, int(request.args.get("offset", "0")))
        except ValueError:
            return jsonify({"error": "Invalid limit or offset parameter"}), 400
        items = svc.list_shows(ContentType.LIVE, category=category, search=search)
        total = len(items)
        page = items[offset : offset + limit]
        return jsonify(
            {
                "total": total,
                "limit": limit,
                "offset": offset,
                "items": [item.to_dict() for item in page],
            }
        )

    @app.get("/api/live/<item_id>")
    def api_live_details(item_id: str) -> Any:
        return jsonify(svc.get_live_stream_details(item_id))

    @app.get("/api/streams/<token>")
    def api_stream_by_token(token: str) -> Response:
        return _stream_live_token(token)

    @app.get("/api-test")
    def api_test_page() -> str:
        body = """
        <h1>REST API Test</h1>
        <p class="meta">Run live requests against the JSON API and inspect the exact URL, status, timing, and payload.</p>

        <div class="card">
          <strong>Quick Presets:</strong>
          <div style="display:flex;flex-wrap:wrap;gap:0.4rem;margin-top:0.4rem;">
            <button type="button" onclick="callApi('/api/facets?type=series')">Available Facets (series)</button>
            <button type="button" onclick="callApi('/api/facets/genres?type=series&limit=15')">Top Genres</button>
            <button type="button" onclick="callApi('/api/search?type=series&genre=Sci-Fi&limit=10')">Search Sci-Fi</button>
            <button type="button" onclick="callApi('/api/search?in_library=true&limit=25')">Library Items</button>
            <button type="button" onclick="callApi('/api/library/episodes/search?q=Dulcinea')">Episode: Dulcinea</button>
            <button type="button" onclick="callApi('/api/shows/the_expanse')">Show: the_expanse</button>
            <button type="button" onclick="callApi('/api/v1/downloads')">Downloads</button>
          </div>
        </div>

        <div class="card">
          <h3 style="margin-top:0;">1. Search (<code>/api/search</code>)</h3>
          <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:0.5rem;">
            <input id="s_q" type="text" placeholder="q (2+ chars)">
            <select id="s_type" style="padding:0.4rem;">
              <option value="all">type: all</option>
              <option value="series" selected>type: series</option>
              <option value="movie">type: movie</option>
            </select>
            <input id="s_cat" type="text" placeholder="category">
            <input id="s_genre" type="text" placeholder="genre (e.g. Drama)">
            <input id="s_cast" type="text" placeholder="cast">
            <input id="s_dir" type="text" placeholder="director">
            <input id="s_plot" type="text" placeholder="plot">
            <input id="s_year" type="text" placeholder="year (e.g. 2015)">
            <input id="s_limit" type="text" value="20" placeholder="limit">
          </div>
          <div style="margin-top:0.5rem;display:flex;gap:1rem;align-items:center;">
            <label><input id="s_lib" type="checkbox"> in_library only</label>
            <button type="button" onclick="runSearch()">Run Search</button>
          </div>
        </div>

        <div class="card">
          <h3 style="margin-top:0;">2. Facets (<code>/api/facets</code> &amp; <code>/api/facets/&lt;field&gt;</code>)</h3>
          <div style="display:flex;flex-wrap:wrap;gap:0.5rem;align-items:center;">
            <select id="f_field" style="padding:0.4rem;">
              <option value="categories">categories</option>
              <option value="genres" selected>genres</option>
              <option value="directors">directors</option>
              <option value="cast">cast</option>
              <option value="years">years</option>
            </select>
            <select id="f_type" style="padding:0.4rem;">
              <option value="all">type: all</option>
              <option value="series" selected>type: series</option>
              <option value="movie">type: movie</option>
            </select>
            <input id="f_q" type="text" placeholder="filter q" style="max-width:160px;">
            <select id="f_sort" style="padding:0.4rem;">
              <option value="count">sort: count</option>
              <option value="name">sort: name</option>
            </select>
            <label><input id="f_lib" type="checkbox"> in_library</label>
            <button type="button" onclick="runFacets()">List Facets</button>
            <button type="button" style="background:#6b7280;" onclick="runAvailableFacets()">Available Fields</button>
          </div>
        </div>

        <div class="card">
          <h3 style="margin-top:0;">3. Library Episode Search &amp; Show/Movie Details</h3>
          <div style="display:flex;flex-wrap:wrap;gap:0.5rem;align-items:center;margin-bottom:0.6rem;">
            <input id="ep_q" type="text" placeholder="episode title/plot (e.g. Dulcinea)" style="max-width:260px;">
            <button type="button" onclick="runEpSearch()">Search Library Episodes</button>
          </div>
          <div style="display:flex;flex-wrap:wrap;gap:0.5rem;align-items:center;">
            <input id="item_key" type="text" value="the_expanse" placeholder="id or slug" style="max-width:220px;">
            <input id="item_season" type="text" placeholder="season (optional)" style="max-width:130px;">
            <button type="button" onclick="runItem('/api/shows/')">Show Details</button>
            <button type="button" onclick="runShowEpisodes()">Show Episodes</button>
            <button type="button" style="background:#6b7280;" onclick="runItem('/api/movies/')">Movie Details</button>
          </div>
        </div>

        <div class="card">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:0.5rem;flex-wrap:wrap;">
            <div>
              <strong>Request:</strong> <a id="req_url" href="#" target="_blank" style="word-break:break-all;">(none)</a>
            </div>
            <span id="req_meta" class="meta"></span>
          </div>
          <pre id="api_out" style="background:#111827;color:#e5e7eb;padding:0.85rem;border-radius:6px;overflow:auto;max-height:480px;margin-top:0.6rem;font-size:0.82rem;">Click any button above to run an API call.</pre>
        </div>

        <script>
        async function callApi(url) {
          const urlEl = document.getElementById('req_url');
          const metaEl = document.getElementById('req_meta');
          const outEl = document.getElementById('api_out');
          urlEl.textContent = url;
          urlEl.href = url;
          metaEl.textContent = 'Loading...';
          const t0 = performance.now();
          try {
            const res = await fetch(url);
            const ms = (performance.now() - t0).toFixed(1);
            const text = await res.text();
            let formatted = text;
            try { formatted = JSON.stringify(JSON.parse(text), null, 2); } catch (e) {}
            metaEl.textContent = `HTTP ${res.status} (${ms} ms)`;
            outEl.textContent = formatted;
          } catch (err) {
            metaEl.textContent = 'Network error';
            outEl.textContent = String(err);
          }
        }
        function buildParams(pairs) {
          const p = new URLSearchParams();
          for (const [k, v] of pairs) {
            if (v !== null && v !== undefined && String(v).trim() !== '') p.set(k, String(v).trim());
          }
          const qs = p.toString();
          return qs ? '?' + qs : '';
        }
        function runSearch() {
          const qs = buildParams([
            ['q', document.getElementById('s_q').value],
            ['type', document.getElementById('s_type').value],
            ['category', document.getElementById('s_cat').value],
            ['genre', document.getElementById('s_genre').value],
            ['cast', document.getElementById('s_cast').value],
            ['director', document.getElementById('s_dir').value],
            ['plot', document.getElementById('s_plot').value],
            ['year', document.getElementById('s_year').value],
            ['limit', document.getElementById('s_limit').value],
            ['in_library', document.getElementById('s_lib').checked ? 'true' : ''],
          ]);
          callApi('/api/search' + qs);
        }
        function runFacets() {
          const field = encodeURIComponent(document.getElementById('f_field').value);
          const qs = buildParams([
            ['type', document.getElementById('f_type').value],
            ['q', document.getElementById('f_q').value],
            ['sort', document.getElementById('f_sort').value],
            ['in_library', document.getElementById('f_lib').checked ? 'true' : ''],
          ]);
          callApi('/api/facets/' + field + qs);
        }
        function runAvailableFacets() {
          const qs = buildParams([
            ['type', document.getElementById('f_type').value],
            ['in_library', document.getElementById('f_lib').checked ? 'true' : ''],
          ]);
          callApi('/api/facets' + qs);
        }
        function runEpSearch() {
          const qs = buildParams([['q', document.getElementById('ep_q').value]]);
          callApi('/api/library/episodes/search' + qs);
        }
        function runItem(prefix) {
          const key = encodeURIComponent(document.getElementById('item_key').value.trim());
          if (key) callApi(prefix + key);
        }
        function runShowEpisodes() {
          const key = encodeURIComponent(document.getElementById('item_key').value.trim());
          const qs = buildParams([['season', document.getElementById('item_season').value]]);
          if (key) callApi('/api/shows/' + key + '/episodes' + qs);
        }
        </script>
        """
        return _render_page(
            render_template_string,
            title="REST API Test",
            provider_name=svc.provider_name,
            breadcrumbs=[("Home", "/"), ("API Test", None)],
            body_template=body,
        )

    spa_dist_dir = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    if not spa_dist_dir.is_dir():
        alt_dist = Path("/app/frontend/dist")
        if alt_dist.is_dir():
            spa_dist_dir = alt_dist

    @app.get("/app")
    def spa_redirect() -> Any:
        return redirect("/app/", code=302)

    @app.get("/app/")
    @app.get("/app/<path:asset_path>")
    def serve_spa(asset_path: str = "") -> Any:
        if not (spa_dist_dir / "index.html").is_file():
            return (
                "SPA build not found. Run: npm --prefix frontend install && npm --prefix frontend run build",
                503,
            )
        if asset_path:
            candidate = (spa_dist_dir / asset_path).resolve()
            if (
                candidate.is_file()
                and spa_dist_dir.resolve() in candidate.parents
            ):
                return send_from_directory(spa_dist_dir, asset_path)
        return send_from_directory(spa_dist_dir, "index.html")

    return app
