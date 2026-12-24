"""Zero-dependency HTTP file downloader with Range resume and async background worker."""

from __future__ import annotations

import argparse
import fcntl
import json
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .provider import NotFoundError, ProviderError

CHUNK_SIZE = 64 * 1024
PROGRESS_FLUSH_INTERVAL = 0.25
DEFAULT_USER_AGENT = "xstream-util/0.1.0"
_SLUG_FILENAME_RE = re.compile(r"^[a-z0-9][a-z0-9_]*(?:\.[a-z0-9]+)?$")
TERMINAL_STATUSES = frozenset({"completed", "failed", "cancelled"})
STREAM_PAUSE_REASON = "stream"
STREAM_RESUME_COOLDOWN_SECONDS = 5.0
PAUSE_WAIT_TIMEOUT_SECONDS = 5.0
ACTIVE_STREAMS_DIR_NAME = ".active_streams"
STREAM_COOLDOWN_FILE = ".stream_cooldown"


class _StreamPausedError(Exception):
    """Raised inside a download worker when preempted by an active stream."""


@dataclass(frozen=True)
class DownloadResult:
    """Summary of a completed or resumed file download."""

    url: str
    path: str
    bytes_written: int
    resumed_from: int
    total_size: int
    resumed: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def format_bytes(num_bytes: int | float | None) -> str:
    """Format byte count into human-friendly units (B, KB, MB, GB)."""
    if num_bytes is None or num_bytes < 0:
        return "?"
    value = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024.0 or unit == "TB":
            return f"{int(value)} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024.0
    return f"{value:.1f} TB"


def format_speed(bps: float | None) -> str:
    """Format bytes/second into human-friendly transfer speed."""
    if bps is None or bps <= 0:
        return "0 B/s"
    return f"{format_bytes(bps)}/s"


def default_filename_from_url(url: str) -> str:
    """Derive a safe fallback filename from a stream URL."""
    parsed = urllib.parse.urlparse(url)
    name = Path(parsed.path).name
    return name or "download.bin"


_EPISODE_SUFFIX_RE = re.compile(r"_s\d{2}e\d{2}$")


def _media_folder_slug(filename: str) -> str:
    stem = Path(filename).stem
    if _EPISODE_SUFFIX_RE.search(stem):
        return _EPISODE_SUFFIX_RE.sub("", stem)
    return stem


def resolve_download_path(
    downloads_dir: str | Path,
    relative_path: str | Path | None,
    fallback_url: str | None = None,
) -> Path:
    """Resolve a slug filename into downloads_dir/<show_or_movie_slug>/<slug_filename>."""
    root = Path(downloads_dir).resolve()
    if relative_path is None or str(relative_path).strip() == "":
        if not fallback_url:
            raise ValueError("An output slug or source URL is required")
        name = default_filename_from_url(fallback_url).lower()
    else:
        name = str(relative_path).strip()

    if "/" in name or "\\" in name or Path(name).is_absolute():
        raise ValueError(
            f"Download output must be a slug filename with no subpaths: {name!r}"
        )
    if not _SLUG_FILENAME_RE.match(name):
        raise ValueError(
            f"Download output must be a lowercase slug (e.g. 'the_expanse_s01e01' or 'the_expanse_s01e01.mp4'): {name!r}"
        )
    if "." not in name and fallback_url:
        url_ext = Path(urllib.parse.urlparse(fallback_url).path).suffix.lower()
        if url_ext and re.match(r"^\.[a-z0-9]+$", url_ext):
            name = f"{name}{url_ext}"

    folder_slug = _media_folder_slug(name)
    target = (root / folder_slug / name).resolve()
    if target.parent.parent != root:
        raise ValueError(
            f"Download output path escapes downloads_dir ({downloads_dir}): {name!r}"
        )
    return target


def download_file(
    url: str,
    dest_path: Path,
    user_agent: str | None = None,
    timeout: int = 30,
    on_progress: Callable[[int, int, int | None, bool], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
    should_pause: Callable[[], bool] | None = None,
    set_read_interruptible: Callable[[bool], None] | None = None,
) -> DownloadResult:
    """Download url to dest_path, resuming with HTTP Range if dest_path exists."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    existing_size = dest_path.stat().st_size if dest_path.is_file() else 0

    headers: dict[str, str] = {
        "User-Agent": user_agent or DEFAULT_USER_AGENT,
    }
    if existing_size > 0:
        headers["Range"] = f"bytes={existing_size}-"

    request = urllib.request.Request(url, headers=headers)
    try:
        if should_pause and should_pause():
            raise _StreamPausedError("Download paused for active stream")
        if set_read_interruptible:
            set_read_interruptible(True)
        try:
            response_ctx = urllib.request.urlopen(request, timeout=timeout)
        finally:
            if set_read_interruptible:
                set_read_interruptible(False)
        with response_ctx as response:
            status = getattr(response, "status", 200)
            if existing_size > 0 and status == 206:
                mode = "ab"
                resumed = True
                resumed_from = existing_size
            else:
                mode = "wb"
                resumed = False
                resumed_from = 0

            content_length_raw = response.headers.get("Content-Length")
            expected_total: int | None = None
            if content_length_raw and content_length_raw.isdigit():
                expected_total = resumed_from + int(content_length_raw)

            written = 0
            last_flush = time.monotonic()
            with dest_path.open(mode) as fh:
                while True:
                    if should_cancel and should_cancel():
                        raise InterruptedError("Download cancelled")
                    if should_pause and should_pause():
                        raise _StreamPausedError("Download paused for active stream")
                    if set_read_interruptible:
                        set_read_interruptible(True)
                    try:
                        chunk = response.read(CHUNK_SIZE)
                    finally:
                        if set_read_interruptible:
                            set_read_interruptible(False)
                    if not chunk:
                        break
                    fh.write(chunk)
                    written += len(chunk)
                    now = time.monotonic()
                    if on_progress and (now - last_flush) >= PROGRESS_FLUSH_INTERVAL:
                        on_progress(written, resumed_from, expected_total, resumed)
                        last_flush = now

        total_size = dest_path.stat().st_size
        if total_size == 0:
            try:
                dest_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise ProviderError("Provider returned an empty file (0 bytes)")
        if on_progress:
            on_progress(written, resumed_from, total_size, resumed)
        return DownloadResult(
            url=url,
            path=str(dest_path),
            bytes_written=written,
            resumed_from=resumed_from,
            total_size=total_size,
            resumed=resumed,
        )
    except urllib.error.HTTPError as exc:
        if exc.code == 416 and existing_size > 0:
            if on_progress:
                on_progress(0, existing_size, existing_size, True)
            return DownloadResult(
                url=url,
                path=str(dest_path),
                bytes_written=0,
                resumed_from=existing_size,
                total_size=existing_size,
                resumed=True,
            )
        raise ProviderError(f"Download failed (HTTP {exc.code}): {exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise ProviderError(f"Download connection error: {exc.reason}") from exc


def probe_media_codecs(target: Path) -> dict[str, Any]:
    """Probe duration, video/audio codec, video tag, and audio channels once after download completes."""
    ffprobe_bin = shutil.which("ffprobe")
    if not ffprobe_bin or not target.is_file():
        return {}
    try:
        res = subprocess.run(
            [
                ffprobe_bin,
                "-v",
                "error",
                "-show_entries",
                "format=duration:stream=codec_type,codec_name,codec_tag_string,channels",
                "-of",
                "json",
                str(target),
            ],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if res.returncode != 0 or not res.stdout.strip():
            return {}
        data = json.loads(res.stdout)
        if not isinstance(data, dict):
            return {}
    except (OSError, TypeError, ValueError, json.JSONDecodeError, subprocess.TimeoutExpired):
        return {}

    out: dict[str, Any] = {}
    fmt_dur = (data.get("format") or {}).get("duration")
    if fmt_dur is not None:
        try:
            val = float(fmt_dur)
            if val > 0.0:
                out["duration_sec"] = val
        except (TypeError, ValueError):
            pass
    for st in data.get("streams") or []:
        st_type = str(st.get("codec_type") or "").lower()
        cname = str(st.get("codec_name") or "").lower() or None
        if st_type == "video" and "video_codec" not in out and cname:
            out["video_codec"] = cname
            vtag = str(st.get("codec_tag_string") or "").lower() or None
            if vtag:
                out["video_tag"] = vtag
        elif st_type == "audio" and "audio_codec" not in out and cname:
            out["audio_codec"] = cname
            ch = st.get("channels")
            if ch is not None:
                try:
                    out["audio_channels"] = int(ch)
                except (TypeError, ValueError):
                    pass
    return out


_HEVC_REMUX_EXTENSIONS = frozenset({".mp4", ".m4v", ".mov"})


def should_remux_hevc_to_hvc1(target: Path, codec_info: dict[str, Any]) -> bool:
    """Return True when an MP4-family file contains HEVC tagged as hev1 (breaks iOS WebKit)."""
    return (
        target.suffix.lower() in _HEVC_REMUX_EXTENSIONS
        and str(codec_info.get("video_codec") or "").lower() == "hevc"
        and str(codec_info.get("video_tag") or "").lower() == "hev1"
    )


def remux_hevc_mp4_to_hvc1(target: Path) -> bool:
    """Losslessly remux an HEVC/hev1 MP4-family file to hvc1 with faststart.

    Writes to a sibling temp file and atomically replaces ``target`` on success.
    Returns True if ``target`` was updated, False if skipped or failed.
    """
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin or not target.is_file():
        return False
    tmp_path = target.with_name(f".{target.stem}.hvc1.tmp{target.suffix}")
    cmd = [
        ffmpeg_bin,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(target),
        "-map",
        "0:v:0",
        "-map",
        "0:a?",
        "-map",
        "0:s?",
        "-c",
        "copy",
        "-tag:v",
        "hvc1",
        "-movflags",
        "+faststart",
        str(tmp_path),
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if res.returncode != 0 or not tmp_path.is_file() or tmp_path.stat().st_size <= 0:
            tmp_path.unlink(missing_ok=True)
            return False
        if not target.is_file():
            # File was deleted while remuxing; do not resurrect it.
            tmp_path.unlink(missing_ok=True)
            return False
        tmp_path.replace(target)
        return True
    except (OSError, subprocess.SubprocessError):
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        return False


def _write_job(job_file: Path, data: dict[str, Any]) -> None:
    job_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_file = job_file.with_suffix(".json.tmp")
    tmp_file.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    tmp_file.replace(job_file)


def _read_job(job_file: Path) -> dict[str, Any]:
    return json.loads(job_file.read_text(encoding="utf-8"))


def _is_pid_alive(pid: int | None) -> bool:
    if not pid or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _streams_dir(state_dir: Path) -> Path:
    return state_dir / ACTIVE_STREAMS_DIR_NAME


def _cooldown_file(state_dir: Path) -> Path:
    return state_dir / STREAM_COOLDOWN_FILE


def has_active_stream(state_dir: Path, *, include_cooldown: bool = True) -> bool:
    """Return True if any live remote stream lease (or post-stream cooldown) is active."""
    streams_dir = _streams_dir(state_dir)
    if streams_dir.is_dir():
        for lease_file in streams_dir.glob("*.json"):
            try:
                lease = _read_job(lease_file)
            except FileNotFoundError:
                continue
            except (OSError, json.JSONDecodeError):
                lease_file.unlink(missing_ok=True)
                continue
            pid = lease.get("pid")
            if _is_pid_alive(int(pid) if pid is not None else None):
                return True
            lease_file.unlink(missing_ok=True)

    if include_cooldown:
        cd_file = _cooldown_file(state_dir)
        if cd_file.is_file():
            try:
                until_ts = float(cd_file.read_text(encoding="utf-8").strip())
                if time.time() < until_ts:
                    return True
                cd_file.unlink(missing_ok=True)
            except (OSError, ValueError):
                cd_file.unlink(missing_ok=True)
    return False


def acquire_stream_lease(state_dir: Path, token: str = "") -> str:
    """Register an active remote stream lease so downloads yield the provider."""
    streams_dir = _streams_dir(state_dir)
    streams_dir.mkdir(parents=True, exist_ok=True)
    stream_id = uuid.uuid4().hex[:12]
    lease_file = streams_dir / f"{stream_id}.json"
    _write_job(
        lease_file,
        {
            "stream_id": stream_id,
            "pid": os.getpid(),
            "token": token,
            "started_at": _utc_now_iso(),
        },
    )
    _cooldown_file(state_dir).unlink(missing_ok=True)
    return stream_id


def release_stream_lease(
    state_dir: Path,
    stream_id: str,
    cooldown_seconds: float | None = None,
) -> None:
    """Release an active stream lease and start a brief resume cooldown if idle."""
    lease_file = _streams_dir(state_dir) / f"{stream_id}.json"
    lease_file.unlink(missing_ok=True)
    effective_cooldown = (
        STREAM_RESUME_COOLDOWN_SECONDS
        if cooldown_seconds is None
        else max(0.0, cooldown_seconds)
    )
    if effective_cooldown > 0 and not has_active_stream(
        state_dir, include_cooldown=False
    ):
        cd_file = _cooldown_file(state_dir)
        try:
            cd_file.parent.mkdir(parents=True, exist_ok=True)
            tmp_file = cd_file.with_suffix(".tmp")
            tmp_file.write_text(
                f"{time.time() + effective_cooldown:.6f}\n",
                encoding="utf-8",
            )
            tmp_file.replace(cd_file)
        except OSError:
            pass


def pause_active_downloads_for_stream(
    state_dir: Path,
    timeout: float = PAUSE_WAIT_TIMEOUT_SECONDS,
) -> list[str]:
    """Signal active downloading workers to pause and wait until the lock is released."""
    if not state_dir.is_dir():
        return []

    paused_tokens: list[str] = []
    for job_file in sorted(state_dir.glob("*.json")):
        try:
            job = _read_job(job_file)
        except (OSError, json.JSONDecodeError):
            continue
        if job.get("status") != "downloading":
            continue
        pid = job.get("pid")
        token = str(job.get("token") or job_file.stem)
        paused_tokens.append(token)
        if _is_pid_alive(int(pid) if pid is not None else None):
            try:
                os.kill(int(pid), signal.SIGUSR1)
            except OSError:
                pass

    if not paused_tokens:
        return []

    lock_file = state_dir / ".download.lock"
    deadline = time.monotonic() + max(0.1, timeout)
    while time.monotonic() < deadline:
        # Check lock release: once we can acquire .download.lock, no worker holds the provider.
        try:
            with lock_file.open("a+", encoding="utf-8") as lock_fd:
                try:
                    fcntl.flock(lock_fd.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    fcntl.flock(lock_fd.fileno(), fcntl.LOCK_UN)
                    return paused_tokens
                except BlockingIOError:
                    pass
        except OSError:
            pass
        time.sleep(0.05)

    return paused_tokens


def start_async_download(
    state_dir: Path,
    url: str,
    dest_path: Path,
    user_agent: str | None = None,
    timeout: int = 30,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Create a download job and launch a detached background worker process."""
    state_dir.mkdir(parents=True, exist_ok=True)
    token = uuid.uuid4().hex[:12]
    job_file = state_dir / f"{token}.json"
    existing_size = dest_path.stat().st_size if dest_path.is_file() else 0

    job: dict[str, Any] = {
        "token": token,
        "url": url,
        "path": str(dest_path),
        "slug_filename": dest_path.name,
        "status": "queued",
        "bytes_written": 0,
        "resumed_from": existing_size,
        "total_size": None,
        "speed_bps": 0.0,
        "resumed": existing_size > 0,
        "user_agent": user_agent,
        "timeout": timeout,
        "metadata": metadata,
        "pid": None,
        "created_at": _utc_now_iso(),
        "updated_at": _utc_now_iso(),
        "error": None,
    }
    _write_job(job_file, job)

    src_root = str(Path(__file__).resolve().parents[1])
    env = os.environ.copy()
    existing_pp = env.get("PYTHONPATH", "")
    if src_root not in existing_pp.split(os.pathsep):
        env["PYTHONPATH"] = f"{src_root}{os.pathsep}{existing_pp}" if existing_pp else src_root

    stderr_target = (
        None if os.environ.get("XSTREAM_WORKER_STDERR") == "1" else subprocess.DEVNULL
    )
    proc = subprocess.Popen(
        [sys.executable, "-m", "xstream_util.downloader", "--worker", str(job_file)],
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=stderr_target,
        start_new_session=True,
    )
    job["pid"] = proc.pid
    job["updated_at"] = _utc_now_iso()
    _write_job(job_file, job)
    return job


def list_download_jobs(state_dir: Path, *, include_dismissed: bool = False) -> list[dict[str, Any]]:
    """Return all recorded download jobs from active state_dir and completed media_dir."""
    media_dir = state_dir.parent / "media"
    search_dirs = [d for d in (state_dir, media_dir) if d.is_dir()]
    if not search_dirs:
        return []
    jobs_by_token: dict[str, dict[str, Any]] = {}
    for directory in search_dirs:
        for job_file in sorted(directory.glob("*.json")):
            try:
                job = _read_job(job_file)
            except (OSError, json.JSONDecodeError):
                continue
            if not include_dismissed and job.get("dismissed"):
                continue
            if job.get("status") in ("queued", "downloading", "paused") and not _is_pid_alive(job.get("pid")):
                # Re-read once in case worker just finished and wrote terminal status
                try:
                    job = _read_job(job_file)
                except (OSError, json.JSONDecodeError):
                    continue
                if job.get("status") in ("queued", "downloading", "paused") and not _is_pid_alive(job.get("pid")):
                    job["status"] = "failed"
                    job["error"] = job.get("error") or "Worker process exited unexpectedly"
                    job["updated_at"] = _utc_now_iso()
                    _write_job(job_file, job)
            token = str(job.get("token") or job_file.stem)
            jobs_by_token[token] = job
    status_order = {
        "downloading": 0,
        "paused": 1,
        "queued": 2,
        "completed": 3,
        "failed": 4,
        "cancelled": 5,
    }
    jobs = list(jobs_by_token.values())
    jobs.sort(key=lambda j: str(j.get("created_at") or ""), reverse=True)
    jobs.sort(key=lambda j: status_order.get(str(j.get("status") or ""), 9))
    return jobs


def get_download_job(state_dir: Path, token: str) -> dict[str, Any]:
    """Return a single download job by token."""
    for job in list_download_jobs(state_dir, include_dismissed=True):
        if job.get("token") == token:
            return job
    raise NotFoundError(f"Download token not found: {token!r}")


def cancel_download_job(state_dir: Path, token: str) -> dict[str, Any]:
    """Cancel an active download job by token and terminate its worker."""
    job_file = state_dir / f"{token}.json"
    if not job_file.is_file():
        raise NotFoundError(f"Download token not found: {token!r}")
    job = _read_job(job_file)
    if job.get("status") in TERMINAL_STATUSES:
        return job

    pid = job.get("pid")
    was_queued = job.get("status") == "queued"
    dest_path = Path(str(job["path"])) if job.get("path") else None
    has_partial_file = bool(
        job.get("bytes_written")
        or job.get("resumed_from")
        or (dest_path is not None and dest_path.exists())
    )
    job["status"] = "cancelled"
    job["updated_at"] = _utc_now_iso()

    if was_queued and not has_partial_file:
        # Never started downloading: remove queued record immediately instead of leaving Resume/Delete.
        job_file.unlink(missing_ok=True)
        job["removed"] = True
    else:
        _write_job(job_file, job)

    if _is_pid_alive(pid):
        try:
            os.kill(int(pid), signal.SIGTERM)
        except OSError:
            pass
    return job


def delete_download_job(state_dir: Path, token: str) -> bool:
    """Remove a download job JSON record from state_dir."""
    job_file = state_dir / f"{token}.json"
    if not job_file.is_file():
        return False
    job_file.unlink()
    return True


def dismiss_download_job(state_dir: Path, token: str) -> bool:
    """Hide a completed download job from list_download_jobs without deleting the media file."""
    job_file = state_dir / f"{token}.json"
    if job_file.is_file():
        job = _read_job(job_file)
        if job.get("status") != "completed":
            raise ValueError(
                f"Only completed downloads can be dismissed (status={job.get('status')!r})"
            )
        job_file.unlink()
        return True

    media_dir = state_dir.parent / "media"
    if media_dir.is_dir():
        for media_file in sorted(media_dir.glob("*.json")):
            try:
                job = _read_job(media_file)
            except (OSError, json.JSONDecodeError):
                continue
            if str(job.get("token") or media_file.stem) == token:
                if job.get("status") != "completed":
                    raise ValueError(
                        f"Only completed downloads can be dismissed (status={job.get('status')!r})"
                    )
                job["dismissed"] = True
                job["updated_at"] = _utc_now_iso()
                _write_job(media_file, job)
                return True
    return False


def resume_download_job(state_dir: Path, token: str) -> dict[str, Any]:
    """Resume a cancelled or failed download job from its partial file."""
    job = get_download_job(state_dir, token)
    status = str(job.get("status") or "")
    if status not in ("cancelled", "failed"):
        raise ValueError(
            f"Only cancelled or failed downloads can be resumed (status={status!r})"
        )
    new_job = start_async_download(
        state_dir=state_dir,
        url=str(job["url"]),
        dest_path=Path(str(job["path"])),
        user_agent=job.get("user_agent"),
        timeout=int(job.get("timeout") or 30),
        metadata=job.get("metadata"),
    )
    delete_download_job(state_dir, token)
    return new_job


def _setup_worker_logger(state_dir: Path) -> logging.Logger:
    worker_logger = logging.getLogger("xstream_util.downloader")
    worker_logger.setLevel(logging.INFO)
    if not worker_logger.handlers:
        fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
        file_handler = logging.FileHandler(state_dir / "downloads.log", encoding="utf-8")
        file_handler.setFormatter(fmt)
        worker_logger.addHandler(file_handler)
        if os.environ.get("XSTREAM_WORKER_STDERR") == "1":
            stream_handler = logging.StreamHandler()
            stream_handler.setFormatter(fmt)
            worker_logger.addHandler(stream_handler)
    return worker_logger


def _run_worker(job_file: Path) -> int:
    job = _read_job(job_file)
    state_dir = job_file.parent
    worker_logger = _setup_worker_logger(state_dir)
    cancelled_flag = False
    pause_requested = False
    allow_pause_interrupt = False

    def _handle_sigterm(_signum: int, _frame: Any) -> None:
        nonlocal cancelled_flag
        cancelled_flag = True

    def _handle_sigusr1(_signum: int, _frame: Any) -> None:
        nonlocal pause_requested
        pause_requested = True
        if allow_pause_interrupt:
            raise _StreamPausedError("Download paused for active stream")

    def _set_read_interruptible(flag: bool) -> None:
        nonlocal allow_pause_interrupt
        allow_pause_interrupt = flag

    signal.signal(signal.SIGTERM, _handle_sigterm)
    signal.signal(signal.SIGUSR1, _handle_sigusr1)

    if job.get("status") == "cancelled":
        return 0

    def _should_cancel() -> bool:
        if cancelled_flag or not job_file.is_file():
            return True
        try:
            latest = _read_job(job_file)
            return latest.get("status") == "cancelled"
        except FileNotFoundError:
            return True
        except (OSError, json.JSONDecodeError):
            return False

    def _should_pause() -> bool:
        return pause_requested or has_active_stream(state_dir)

    # Enforce one active download at a time via a lockfile in state_dir,
    # yielding automatically whenever a remote stream holds a lease.
    lock_file = state_dir / ".download.lock"
    while True:
        lock_fd = lock_file.open("a+", encoding="utf-8")
        has_lock = False
        logged_queued = False
        logged_paused = False
        try:
            while True:
                if _should_cancel():
                    if job_file.is_file():
                        job["status"] = "cancelled"
                        job["pause_reason"] = None
                        job["speed_bps"] = 0.0
                        job["updated_at"] = _utc_now_iso()
                        _write_job(job_file, job)
                    return 0

                if _should_pause():
                    pause_requested = False
                    if job.get("status") != "paused":
                        job["status"] = "paused"
                        job["pause_reason"] = STREAM_PAUSE_REASON
                        job["speed_bps"] = 0.0
                        job["updated_at"] = _utc_now_iso()
                        if job_file.is_file():
                            _write_job(job_file, job)
                    if not logged_paused:
                        worker_logger.info(
                            "Download paused for active stream: token=%s file=%s (at %s)",
                            job["token"],
                            job["slug_filename"],
                            format_bytes(
                                int(job.get("resumed_from") or 0)
                                + int(job.get("bytes_written") or 0)
                            ),
                        )
                        logged_paused = True
                    time.sleep(0.1)
                    continue

                try:
                    fcntl.flock(lock_fd.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    has_lock = True
                except BlockingIOError:
                    if not logged_queued:
                        worker_logger.info(
                            "Download queued: token=%s file=%s (waiting for active download)",
                            job["token"],
                            job["slug_filename"],
                        )
                        logged_queued = True
                    time.sleep(0.05)
                    continue

                if _should_cancel():
                    if job_file.is_file():
                        job["status"] = "cancelled"
                        job["pause_reason"] = None
                        job["speed_bps"] = 0.0
                        job["updated_at"] = _utc_now_iso()
                        _write_job(job_file, job)
                    return 0

                if _should_pause():
                    fcntl.flock(lock_fd.fileno(), fcntl.LOCK_UN)
                    has_lock = False
                    continue

                break

            dest_path = Path(job["path"])
            was_paused = job.get("status") == "paused"
            existing_size = dest_path.stat().st_size if dest_path.is_file() else 0
            job["status"] = "downloading"
            job["pause_reason"] = None
            job["pid"] = os.getpid()
            job["bytes_written"] = 0
            job["resumed_from"] = existing_size
            job["resumed"] = existing_size > 0
            job["speed_bps"] = 0.0
            job["updated_at"] = _utc_now_iso()
            _write_job(job_file, job)

            started_mono = time.monotonic()
            next_milestone = 25
            if was_paused:
                worker_logger.info(
                    "Download resumed after stream ended: token=%s file=%s (from %s)",
                    job["token"],
                    job["slug_filename"],
                    format_bytes(existing_size),
                )
            else:
                worker_logger.info(
                    "Download started: token=%s file=%s",
                    job["token"],
                    job["slug_filename"],
                )

            def _on_progress(
                written: int,
                resumed_from: int,
                expected_total: int | None,
                resumed: bool,
            ) -> None:
                nonlocal next_milestone
                elapsed = max(time.monotonic() - started_mono, 1e-6)
                speed_bps = written / elapsed
                job["bytes_written"] = written
                job["resumed_from"] = resumed_from
                job["total_size"] = expected_total
                job["speed_bps"] = speed_bps
                job["resumed"] = resumed
                job["updated_at"] = _utc_now_iso()
                _write_job(job_file, job)

                if expected_total and expected_total > 0:
                    pct = int(((resumed_from + written) / expected_total) * 100)
                    while next_milestone <= 75 and pct >= next_milestone:
                        worker_logger.info(
                            "Download %d%%: token=%s file=%s (%s / %s @ %s)",
                            next_milestone,
                            job["token"],
                            job["slug_filename"],
                            format_bytes(resumed_from + written),
                            format_bytes(expected_total),
                            format_speed(speed_bps),
                        )
                        next_milestone += 25

            try:
                result = download_file(
                    url=job["url"],
                    dest_path=dest_path,
                    user_agent=job.get("user_agent"),
                    timeout=int(job.get("timeout") or 30),
                    on_progress=_on_progress,
                    should_cancel=_should_cancel,
                    should_pause=_should_pause,
                    set_read_interruptible=_set_read_interruptible,
                )
                elapsed = max(time.monotonic() - started_mono, 1e-6)
                avg_speed = result.bytes_written / elapsed
                job["status"] = "completed"
                job["pause_reason"] = None
                job["bytes_written"] = result.bytes_written
                job["resumed_from"] = result.resumed_from
                job["total_size"] = result.total_size
                job["speed_bps"] = avg_speed
                job["resumed"] = result.resumed
                job["updated_at"] = _utc_now_iso()

                media_dir = state_dir.parent / "media"
                media_dir.mkdir(parents=True, exist_ok=True)
                media_stem = Path(str(job.get("slug_filename") or job["token"])).stem
                media_file = media_dir / f"{media_stem}.json"
                job["media_cache_path"] = str(media_file)
                # Probe codecs once at download completion (never blocks playback).
                codec_info = probe_media_codecs(dest_path)
                if codec_info:
                    job.update(codec_info)
                _write_job(media_file, job)
                try:
                    job_file.unlink(missing_ok=True)
                except OSError:
                    pass

                worker_logger.info(
                    "Download finished: token=%s file=%s total=%s avg_speed=%s",
                    job["token"],
                    job["slug_filename"],
                    format_bytes(result.total_size),
                    format_speed(avg_speed),
                )

                # Release the download lock before any post-download remux so queued
                # downloads and live streams are never blocked by local disk I/O.
                if should_remux_hevc_to_hvc1(dest_path, codec_info):
                    allow_pause_interrupt = False
                    if has_lock:
                        try:
                            fcntl.flock(lock_fd.fileno(), fcntl.LOCK_UN)
                        except OSError:
                            pass
                        has_lock = False
                    worker_logger.info(
                        "Starting background HEVC hev1->hvc1 remux: token=%s file=%s",
                        job["token"],
                        job["slug_filename"],
                    )
                    if remux_hevc_mp4_to_hvc1(dest_path):
                        if media_file.is_file():
                            job["video_tag"] = "hvc1"
                            try:
                                job["total_size"] = dest_path.stat().st_size
                            except OSError:
                                pass
                            job["updated_at"] = _utc_now_iso()
                            _write_job(media_file, job)
                        worker_logger.info(
                            "Finished HEVC hev1->hvc1 remux: token=%s file=%s",
                            job["token"],
                            job["slug_filename"],
                        )
                    else:
                        worker_logger.warning(
                            "HEVC hev1->hvc1 remux skipped or failed: token=%s file=%s",
                            job["token"],
                            job["slug_filename"],
                        )
                return 0
            except _StreamPausedError:
                pause_requested = False
                existing_size = dest_path.stat().st_size if dest_path.is_file() else 0
                job["status"] = "paused"
                job["pause_reason"] = STREAM_PAUSE_REASON
                job["bytes_written"] = 0
                job["resumed_from"] = existing_size
                job["resumed"] = existing_size > 0
                job["speed_bps"] = 0.0
                job["updated_at"] = _utc_now_iso()
                if job_file.is_file():
                    _write_job(job_file, job)
                worker_logger.info(
                    "Download paused for active stream: token=%s file=%s (at %s)",
                    job["token"],
                    job["slug_filename"],
                    format_bytes(existing_size),
                )
                continue
            except InterruptedError:
                if job_file.is_file():
                    job["status"] = "cancelled"
                    job["pause_reason"] = None
                    job["speed_bps"] = 0.0
                    job["updated_at"] = _utc_now_iso()
                    _write_job(job_file, job)
                worker_logger.info(
                    "Download cancelled: token=%s file=%s",
                    job["token"],
                    job["slug_filename"],
                )
                return 0
            except Exception as exc:  # noqa: BLE001
                job["status"] = "failed"
                job["pause_reason"] = None
                job["speed_bps"] = 0.0
                job["error"] = str(exc)
                job["updated_at"] = _utc_now_iso()
                _write_job(job_file, job)
                worker_logger.error(
                    "Download failed: token=%s file=%s error=%s",
                    job["token"],
                    job["slug_filename"],
                    exc,
                )
                return 1
        finally:
            allow_pause_interrupt = False
            if has_lock:
                try:
                    fcntl.flock(lock_fd.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
            lock_fd.close()


def _main() -> int:
    parser = argparse.ArgumentParser(description="xstream-util background download worker")
    parser.add_argument("--worker", required=True, help="Path to download job JSON file")
    args = parser.parse_args()
    return _run_worker(Path(args.worker))


if __name__ == "__main__":
    sys.exit(_main())
