"""Human-readable normalized JSON cache writer."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .models import ContentType

DEFAULT_CACHE_DIR = Path(".cache")


def _safe_slug(value: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]+", "_", value).strip("_") or "item"


def cache_filename_categories(content_type: ContentType) -> str:
    """Return cache filename for category listings."""
    return f"categories_{content_type.value}.json"


def cache_filename_list(
    content_type: ContentType,
    category_id: str | None = None,
    search: str | None = None,
) -> str:
    """Return cache filename for show/channel listings."""
    parts = ["list", content_type.value]
    if category_id:
        parts.extend(["cat", _safe_slug(category_id)])
    if search:
        parts.extend(["search", _safe_slug(search)])
    return "_".join(parts) + ".json"


def cache_filename_metadata(content_type: ContentType, item_id: str) -> str:
    """Return cache filename for single-item metadata."""
    return f"metadata_{content_type.value}_{_safe_slug(item_id)}.json"


def write_cache_json(
    cache_dir: str | Path | None,
    filename: str,
    payload: Any,
) -> Path:
    """Atomically write normalized JSON payload to cache_dir/filename."""
    import os
    import threading

    target_dir = Path(cache_dir) if cache_dir is not None else DEFAULT_CACHE_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    target_path = target_dir / filename
    tmp_path = target_dir / f".{filename}.{os.getpid()}.{threading.get_ident()}.tmp"
    tmp_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    tmp_path.replace(target_path)
    return target_path
