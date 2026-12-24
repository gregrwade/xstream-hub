"""Server-rendered Flask web UI for navigating type -> categories -> lists -> items."""

from __future__ import annotations

import hashlib
import json
import logging
import mimetypes
import os
import secrets
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .downloader import (
    acquire_stream_lease,
    format_bytes,
    format_speed,
    pause_active_downloads_for_stream,
    probe_media_codecs,
    release_stream_lease,
    should_remux_hevc_to_hvc1,
)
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
  <title>{{ title }} - xstream-hub</title>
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
    <strong><a href="/" style="color:inherit;text-decoration:none;">xstream-hub</a>{% if app_version %} <span class="meta" style="font-weight:normal;">v{{ app_version }}</span>{% endif %}</strong>
    <span class="meta">
      <a href="/" style="color:#2563eb;text-decoration:none;margin-right:1rem;">Back to App</a>
      <a href="/api-test" style="color:#2563eb;text-decoration:none;margin-right:1rem;">API Test</a>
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

    _ADULT_COOKIE_NAME = "xstream_adult_unlock"
    _unlock_lock = threading.Lock()
    _unlock_sessions: dict[str, float] = {}

    def _prune_expired_unlocks(now: float) -> None:
        expired = [tok for tok, exp in _unlock_sessions.items() if exp <= now]
        for tok in expired:
            _unlock_sessions.pop(tok, None)

    def _is_adult_unlocked() -> bool:
        if not svc.adult_exclusion_enabled:
            return True
        token = request.cookies.get(_ADULT_COOKIE_NAME)
        if not token:
            return False
        now = time.time()
        with _unlock_lock:
            _prune_expired_unlocks(now)
            exp = _unlock_sessions.get(token)
            return bool(exp is not None and exp > now)

    @app.get("/api/adult/status")
    def api_adult_status() -> Any:
        return jsonify(
            {
                "enabled": svc.adult_exclusion_enabled,
                "unlocked": _is_adult_unlocked(),
                "ttl_seconds": int(svc.config.unlock_ttl_seconds),
            }
        )

    @app.post("/api/adult/unlock")
    def api_adult_unlock() -> Any:
        payload = request.get_json(silent=True) or {}
        pin = str(payload.get("pin") or "")
        if not svc.verify_unlock_pin(pin):
            return jsonify({"error": "Invalid PIN", "unlocked": False}), 403
        ttl = int(svc.config.unlock_ttl_seconds)
        token = secrets.token_urlsafe(32)
        expires_at = time.time() + ttl
        with _unlock_lock:
            _prune_expired_unlocks(time.time())
            _unlock_sessions[token] = expires_at
        resp = jsonify(
            {
                "enabled": svc.adult_exclusion_enabled,
                "unlocked": True,
                "ttl_seconds": ttl,
                "expires_at": expires_at,
            }
        )
        resp.set_cookie(
            _ADULT_COOKIE_NAME,
            token,
            max_age=ttl,
            httponly=True,
            samesite="Lax",
            path="/",
        )
        return resp

    @app.post("/api/adult/lock")
    def api_adult_lock() -> Any:
        token = request.cookies.get(_ADULT_COOKIE_NAME)
        if token:
            with _unlock_lock:
                _unlock_sessions.pop(token, None)
        resp = jsonify(
            {
                "enabled": svc.adult_exclusion_enabled,
                "unlocked": not svc.adult_exclusion_enabled,
            }
        )
        resp.delete_cookie(_ADULT_COOKIE_NAME, path="/")
        return resp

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

    def _stream_via_ffmpeg(
        cmd: list[str],
        *,
        on_close: Callable[[], None] | None = None,
    ) -> Response:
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
                if on_close is not None:
                    on_close()

        return Response(_generate(), mimetype="video/mp4")

    def _stream_live_token(
        token: str,
        *,
        transcode_param: str | None = None,
        start_sec: float = 0.0,
    ) -> Response:
        target = svc.resolve_stream_target(token)
        ffmpeg_bin = shutil.which("ffmpeg")
        if not ffmpeg_bin:
            raise ProviderError("ffmpeg is required for live stream preview")
        cmd = [
            ffmpeg_bin,
            "-hide_banner",
            "-loglevel",
            "error",
            "-probesize",
            "2M",
            "-analyzeduration",
            "1500000",
        ]
        if target.get("user_agent"):
            cmd.extend(["-user_agent", str(target["user_agent"])])
        if start_sec > 0:
            cmd.extend(["-noaccurate_seek", "-ss", f"{start_sec:.3f}"])
        cmd.extend(["-i", target["url"], "-map", "0:v:0", "-map", "0:a:0?", "-c:v", "copy"])
        if transcode_param == "0":
            cmd.extend(["-c:a", "copy"])
        else:
            cmd.extend(["-c:a", "aac", "-b:a", "192k", "-ac", "2"])
        if start_sec > 0:
            cmd.extend(["-avoid_negative_ts", "make_zero"])
        cmd.extend(
            [
                "-f",
                "mp4",
                "-movflags",
                "frag_keyframe+empty_moov+default_base_moof",
                "pipe:1",
            ]
        )
        # Prioritize user-requested remote streaming over any active background download.
        stream_id = acquire_stream_lease(svc.downloads_state_dir, token=token)
        paused_tokens = pause_active_downloads_for_stream(svc.downloads_state_dir)
        if paused_tokens:
            web_logger.info(
                "Paused active download(s) %s for remote stream token=%s",
                paused_tokens,
                token,
            )

        def _release() -> None:
            release_stream_lease(svc.downloads_state_dir, stream_id)
            web_logger.info("Released remote stream lease %s (token=%s)", stream_id, token)

        try:
            return _stream_via_ffmpeg(cmd, on_close=_release)
        except Exception:
            release_stream_lease(svc.downloads_state_dir, stream_id, cooldown_seconds=0.0)
            raise

    @app.get("/live/stream")
    def stream_live_by_query() -> Response:
        token = (request.args.get("token") or "").strip()
        transcode_param = request.args.get("transcode")
        start_sec = _parse_start_seconds(request.args.get("start"))
        return _stream_live_token(
            token,
            transcode_param=transcode_param,
            start_sec=start_sec,
        )

    _BROWSER_SAFE_AUDIO_CODECS = frozenset({"aac", "mp3", "opus", "vorbis", "flac"})

    def _load_cached_media_codecs(target: Path) -> dict[str, Any]:
        meta_file = svc.media_dir / f"{target.stem}.json"
        if not meta_file.is_file():
            return {}
        try:
            data = json.loads(meta_file.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (OSError, json.JSONDecodeError):
            pass
        return {}

    def _cache_missing_media_codecs(target: Path, existing: dict[str, Any]) -> dict[str, Any]:
        """Probe a local MP4-family file once if video_tag is missing, persisting to media cache."""
        if target.suffix.lower() not in (".mp4", ".m4v", ".mov"):
            return existing
        if existing.get("video_tag"):
            return existing
        probed = probe_media_codecs(target)
        if not probed:
            return existing
        merged = {**existing, **probed}
        try:
            svc.media_dir.mkdir(parents=True, exist_ok=True)
            meta_file = svc.media_dir / f"{target.stem}.json"
            tmp_file = meta_file.with_suffix(".json.tmp")
            tmp_file.write_text(json.dumps(merged, indent=2) + "\n", encoding="utf-8")
            tmp_file.replace(meta_file)
        except OSError:
            pass
        return merged

    def _local_playback_plan(
        target: Path,
        *,
        transcode_param: str | None,
        has_ffmpeg: bool,
        cached: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        ext = target.suffix.lower()
        if cached is None:
            cached = _load_cached_media_codecs(target)
        audio_codec = cached.get("audio_codec")
        audio_channels = cached.get("audio_channels")
        duration_sec = cached.get("duration_sec")
        video_codec = cached.get("video_codec")
        is_hevc = str(video_codec or "").lower() == "hevc"
        needs_hvc1_tag = should_remux_hevc_to_hvc1(target, cached)

        if not has_ffmpeg or transcode_param == "0":
            return {
                "will_transcode": False,
                "copy_audio": False,
                "tag_hvc1": False,
                "mode": "direct",
                "audio_codec": audio_codec,
                "audio_channels": audio_channels,
                "duration_sec": duration_sec,
            }
        if transcode_param == "1":
            return {
                "will_transcode": True,
                "copy_audio": False,
                "tag_hvc1": is_hevc,
                "mode": "transcode",
                "audio_codec": audio_codec,
                "audio_channels": audio_channels,
                "duration_sec": duration_sec,
            }

        remux_ext = ext in (".mkv", ".avi", ".mov", ".ts")
        if audio_codec:
            audio_ok = str(audio_codec).lower() in _BROWSER_SAFE_AUDIO_CODECS and (
                audio_channels is None or int(audio_channels) <= 2
            )
            if not audio_ok:
                return {
                    "will_transcode": True,
                    "copy_audio": False,
                    "tag_hvc1": is_hevc,
                    "mode": "transcode",
                    "audio_codec": audio_codec,
                    "audio_channels": audio_channels,
                    "duration_sec": duration_sec,
                }
            if remux_ext or needs_hvc1_tag:
                return {
                    "will_transcode": True,
                    "copy_audio": True,
                    "tag_hvc1": is_hevc,
                    "mode": "remux",
                    "audio_codec": audio_codec,
                    "audio_channels": audio_channels,
                    "duration_sec": duration_sec,
                }
            return {
                "will_transcode": False,
                "copy_audio": False,
                "tag_hvc1": False,
                "mode": "direct",
                "audio_codec": audio_codec,
                "audio_channels": audio_channels,
                "duration_sec": duration_sec,
            }

        # No cached codec info yet: fall back instantly to extension rule (plus hvc1 tag if known).
        if remux_ext:
            return {
                "will_transcode": True,
                "copy_audio": False,
                "tag_hvc1": is_hevc,
                "mode": "transcode",
                "audio_codec": None,
                "audio_channels": None,
                "duration_sec": duration_sec,
            }
        if needs_hvc1_tag:
            return {
                "will_transcode": True,
                "copy_audio": True,
                "tag_hvc1": True,
                "mode": "remux",
                "audio_codec": None,
                "audio_channels": None,
                "duration_sec": duration_sec,
            }
        return {
            "will_transcode": False,
            "copy_audio": False,
            "tag_hvc1": False,
            "mode": "direct",
            "audio_codec": None,
            "audio_channels": None,
            "duration_sec": duration_sec,
        }

    @app.get("/media/stream")
    def stream_media_file() -> Any:
        rel_path = (request.args.get("path") or "").strip()
        target = _resolve_media_file(rel_path)
        ext = target.suffix.lower()
        transcode_param = request.args.get("transcode")
        start_sec = _parse_start_seconds(request.args.get("start"))
        ffmpeg_bin = shutil.which("ffmpeg")
        plan = _local_playback_plan(
            target,
            transcode_param=transcode_param,
            has_ffmpeg=bool(ffmpeg_bin),
        )
        if plan["will_transcode"] and ffmpeg_bin:
            cmd = [
            ffmpeg_bin,
            "-hide_banner",
            "-loglevel",
            "error",
            "-probesize",
            "2M",
            "-analyzeduration",
            "1500000",
        ]
            if start_sec > 0:
                cmd.extend(["-noaccurate_seek", "-ss", f"{start_sec:.3f}"])
            cmd.extend(["-i", str(target), "-map", "0:v:0", "-map", "0:a:0?", "-c:v", "copy"])
            if plan["copy_audio"]:
                cmd.extend(["-c:a", "copy"])
            else:
                cmd.extend(["-c:a", "aac", "-b:a", "192k", "-ac", "2"])
            if plan["tag_hvc1"]:
                cmd.extend(["-tag:v", "hvc1"])
            cmd.extend(
                [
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
                include_excluded=_is_adult_unlocked(),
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
                    "fields": svc.available_facets(
                        content_type=ct,
                        in_library=in_lib,
                        include_excluded=_is_adult_unlocked(),
                    ),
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
                include_excluded=_is_adult_unlocked(),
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
        cached = _load_cached_media_codecs(target)
        if has_ffmpeg and transcode_param != "0":
            cached = _cache_missing_media_codecs(target, cached)
        plan = _local_playback_plan(
            target,
            transcode_param=transcode_param,
            has_ffmpeg=has_ffmpeg,
            cached=cached,
        )
        duration_sec = plan["duration_sec"]
        if duration_sec is None and plan["will_transcode"]:
            duration_sec = _probe_media_duration(target)
        return jsonify(
            {
                "rel_path": rel_path,
                "filename": target.name,
                "ext": ext,
                "has_ffmpeg": has_ffmpeg,
                "will_transcode": plan["will_transcode"],
                "mode": plan["mode"],
                "audio_codec": plan["audio_codec"],
                "audio_channels": plan["audio_channels"],
                "duration_sec": duration_sec,
            }
        )

    @app.get("/api/streams/info")
    def api_stream_info() -> Any:
        token = (request.args.get("token") or "").strip()
        target = svc.resolve_stream_target(token)
        transcode_param = request.args.get("transcode")
        has_ffmpeg = bool(shutil.which("ffmpeg"))
        filename = str(target.get("slug_filename") or token)
        ext = Path(filename).suffix.lower()
        will_transcode = bool(has_ffmpeg and transcode_param != "0")
        duration_sec = svc.resolve_stream_duration_sec(target)
        return jsonify(
            {
                "token": token,
                "filename": filename,
                "ext": ext,
                "has_ffmpeg": has_ffmpeg,
                "will_transcode": will_transcode,
                "duration_sec": duration_sec,
            }
        )

    @app.get("/api/live/categories")
    def api_live_categories() -> Any:
        search = (request.args.get("search") or "").strip() or None
        cats = svc.get_categories(
            ContentType.LIVE,
            search=search,
            include_excluded=_is_adult_unlocked(),
        )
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
        items = svc.list_shows(
            ContentType.LIVE,
            category=category,
            search=search,
            include_excluded=_is_adult_unlocked(),
        )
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

    @app.get("/api/version")
    def api_version() -> Any:
        return jsonify({"version": _get_app_version()})

    @app.get("/app")
    @app.get("/app/")
    def spa_legacy_redirect() -> Any:
        return redirect("/", code=302)

    @app.get("/")
    @app.get("/assets/<path:asset_path>")
    def serve_spa(asset_path: str = "") -> Any:
        if not (spa_dist_dir / "index.html").is_file():
            return (
                "SPA build not found. Run: npm --prefix frontend install && npm --prefix frontend run build",
                503,
            )
        if asset_path:
            rel = f"assets/{asset_path}"
            candidate = (spa_dist_dir / rel).resolve()
            if candidate.is_file() and spa_dist_dir.resolve() in candidate.parents:
                return send_from_directory(spa_dist_dir, rel)
            return jsonify({"error": "Asset not found"}), 404
        return send_from_directory(spa_dist_dir, "index.html")

    return app
