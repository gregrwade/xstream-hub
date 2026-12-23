"""Normalized domain models for stream providers."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class ContentType(str, Enum):
    """Supported IPTV content types."""

    LIVE = "live"
    VOD = "vod"
    SERIES = "series"


@dataclass(frozen=True)
class Category:
    """Represents a content category."""

    id: str
    name: str
    content_type: ContentType
    parent_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["content_type"] = self.content_type.value
        return data


@dataclass(frozen=True)
class ShowItem:
    """Represents a live channel, VOD movie, or series in a listing."""

    id: str
    name: str
    content_type: ContentType
    category: str | None = None
    slug: str = ""
    stream_icon: str | None = None
    container_extension: str | None = None
    rating: str | None = None
    added: str | None = None
    plot: str | None = None
    cast: str | None = None
    director: str | None = None
    genre: str | None = None
    release_date: str | None = None
    tmdb_id: str | None = None
    is_adult: bool = False

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["content_type"] = self.content_type.value
        return data


@dataclass(frozen=True)
class Episode:
    """Represents a single episode of a series."""

    id: str
    episode_num: int
    season_num: int
    title: str
    container_extension: str | None = None
    duration: str | None = None
    plot: str | None = None
    rating: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ShowMetadata:
    """Detailed metadata for a VOD movie or series."""

    id: str
    name: str
    content_type: ContentType
    plot: str | None = None
    cast: str | None = None
    director: str | None = None
    genre: str | None = None
    release_date: str | None = None
    rating: str | None = None
    duration: str | None = None
    cover_url: str | None = None
    container_extension: str | None = None
    episodes: list[Episode] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["content_type"] = self.content_type.value
        return data


@dataclass(frozen=True)
class StreamLink:
    """Direct playback or download link for a stream or episode."""

    id: str
    title: str
    url: str
    content_type: ContentType
    container_extension: str | None = None
    show_name: str | None = None
    season_num: int | None = None
    episode_num: int | None = None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["content_type"] = self.content_type.value
        return data
