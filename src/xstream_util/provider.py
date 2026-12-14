"""Pluggable stream provider interface and registry."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any

from .models import Category, ContentType, ShowItem, ShowMetadata, StreamLink


class ProviderError(Exception):
    """Base error raised by stream providers."""


class AuthenticationError(ProviderError):
    """Raised when provider authentication fails."""


class NotFoundError(ProviderError):
    """Raised when a requested item or endpoint is not found."""


class CacheExpiredError(ProviderError):
    """Raised when a cached file is older than the allowed maximum age."""


class StreamProvider(ABC):
    """Abstract interface for IPTV / stream parsing and fetching backends."""

    @abstractmethod
    def authenticate(self) -> dict[str, Any]:
        """Verify credentials and return account/server info."""

    @abstractmethod
    def get_categories(self, content_type: ContentType) -> list[Category]:
        """Return categories for the given content type."""

    @abstractmethod
    def list_shows(
        self,
        content_type: ContentType,
        category: str | None = None,
        search: str | None = None,
    ) -> list[ShowItem]:
        """Return shows/channels, optionally filtered by category name or search query."""

    @abstractmethod
    def get_metadata(self, content_type: ContentType, item_id: str) -> ShowMetadata:
        """Return detailed metadata for a VOD item or series."""

    @abstractmethod
    def get_stream_links(
        self,
        content_type: ContentType,
        item_id: str,
        season: int | None = None,
        episode: int | None = None,
        ext: str | None = None,
    ) -> list[StreamLink]:
        """Return direct playback or download links for the requested item."""


ProviderFactory = Callable[..., StreamProvider]
_PROVIDERS: dict[str, ProviderFactory] = {}


def register_provider(name: str, factory: ProviderFactory) -> None:
    """Register a stream provider factory under a normalized lowercase name."""
    key = name.strip().lower()
    if not key:
        raise ValueError("Provider name must not be empty")
    _PROVIDERS[key] = factory


def get_provider(name: str, **kwargs: Any) -> StreamProvider:
    """Instantiate a registered stream provider by name."""
    key = name.strip().lower()
    factory = _PROVIDERS.get(key)
    if factory is None:
        available = ", ".join(sorted(_PROVIDERS)) or "(none)"
        raise ValueError(f"Unknown provider {name!r}. Available providers: {available}")
    return factory(**kwargs)


def list_providers() -> list[str]:
    """Return sorted names of all registered stream providers."""
    return sorted(_PROVIDERS)
