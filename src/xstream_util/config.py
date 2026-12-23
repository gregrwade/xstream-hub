"""Configuration loading with CLI > Environment > TOML file precedence."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_TIMEOUT = 30
DEFAULT_PROVIDER = "auto"
DEFAULT_MAX_AGE = 86400.0
DEFAULT_DOWNLOADS_DIR = "./downloads"
DEFAULT_SKIP_LANGUAGES: tuple[str, ...] = ()
DEFAULT_ENABLE_CATEGORY_EXCLUSION = True
DEFAULT_EXCLUDE_CATEGORIES: tuple[str, ...] = ("ADULT", "XXX", "18+", "PORN")
DEFAULT_EXCLUDE_ADULT_FLAG = True
DEFAULT_UNLOCK_PIN = "1234"
DEFAULT_UNLOCK_TTL_SECONDS = 3600


class ConfigError(Exception):
    """Raised when configuration cannot be loaded or is invalid."""


@dataclass(frozen=True)
class ConnectionConfig:
    """Resolved connection configuration for a stream provider."""

    provider: str = DEFAULT_PROVIDER
    profile: str | None = None
    url: str | None = None
    username: str | None = None
    password: str | None = None
    user_agent: str | None = None
    timeout: int = DEFAULT_TIMEOUT
    max_age: float = DEFAULT_MAX_AGE
    downloads_dir: str = DEFAULT_DOWNLOADS_DIR
    skip_languages: tuple[str, ...] = DEFAULT_SKIP_LANGUAGES
    enable_category_exclusion: bool = DEFAULT_ENABLE_CATEGORY_EXCLUSION
    exclude_categories: tuple[str, ...] = DEFAULT_EXCLUDE_CATEGORIES
    exclude_adult_flag: bool = DEFAULT_EXCLUDE_ADULT_FLAG
    unlock_pin: str = DEFAULT_UNLOCK_PIN
    unlock_ttl_seconds: int = DEFAULT_UNLOCK_TTL_SECONDS
    title: str | None = None
    config_path: str | None = None
    data_dir: str | None = None


def resolve_data_dir(data_dir: str | Path | None = None) -> Path | None:
    """Resolve the persistent data directory from explicit arg or XTREAM_DATA_DIR."""
    if data_dir is not None and str(data_dir).strip() != "":
        return Path(str(data_dir).strip())
    env_val = os.environ.get("XTREAM_DATA_DIR", "").strip()
    if env_val:
        return Path(env_val)
    return None


def resolve_cache_dir(
    cache_dir: str | Path | None = None,
    data_dir: str | Path | None = None,
    default_cache_dir: str | Path = ".cache",
) -> Path:
    """Resolve cache directory: explicit arg > XTREAM_CACHE_DIR > <data_dir>/cache > default."""
    if cache_dir is not None and str(cache_dir).strip() != "":
        return Path(str(cache_dir).strip())
    env_val = os.environ.get("XTREAM_CACHE_DIR", "").strip()
    if env_val:
        return Path(env_val)
    resolved_data = resolve_data_dir(data_dir)
    if resolved_data is not None:
        return resolved_data / "cache"
    return Path(default_cache_dir)


def find_default_config_path(data_dir: str | Path | None = None) -> Path | None:
    """Return the first existing default config.toml path, if any."""
    candidates: list[Path] = []
    resolved_data = resolve_data_dir(data_dir)
    if resolved_data is not None:
        candidates.append(resolved_data / "config.toml")
    candidates.extend(
        [
            Path.cwd() / "config.toml",
            Path.home() / ".config" / "xstream-util" / "config.toml",
        ]
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _read_toml_config(path: Path) -> dict[str, Any]:
    try:
        raw = path.read_text(encoding="utf-8")
        data = tomllib.loads(raw)
    except OSError as exc:
        raise ConfigError(f"Unable to read config file {path}: {exc}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"Invalid TOML in config file {path}: {exc}") from exc

    return data


def _pick_str(
    cli_val: Any,
    env_key: str,
    file_data: dict[str, Any],
    file_key: str,
    default: str | None = None,
) -> str | None:
    if cli_val is not None and cli_val != "":
        return str(cli_val)
    env_val = os.environ.get(env_key)
    if env_val is not None and env_val != "":
        return env_val
    file_val = file_data.get(file_key)
    if file_val is not None and file_val != "":
        return str(file_val)
    return default


def _pick_int(
    cli_val: Any,
    env_key: str,
    file_data: dict[str, Any],
    file_key: str,
    default: int,
) -> int:
    raw: Any = None
    if cli_val is not None:
        raw = cli_val
    elif os.environ.get(env_key) not in (None, ""):
        raw = os.environ[env_key]
    elif file_data.get(file_key) is not None:
        raw = file_data[file_key]

    if raw is None:
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"Invalid integer value for {file_key}: {raw!r}") from exc
    if value <= 0:
        raise ConfigError(f"{file_key} must be positive, got {value}")
    return value


def _pick_float(
    cli_val: Any,
    env_key: str,
    file_data: dict[str, Any],
    file_key: str,
    default: float,
) -> float:
    raw: Any = None
    if cli_val is not None:
        raw = cli_val
    elif os.environ.get(env_key) not in (None, ""):
        raw = os.environ[env_key]
    elif file_data.get(file_key) is not None:
        raw = file_data[file_key]

    if raw is None:
        return default
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"Invalid numeric value for {file_key}: {raw!r}") from exc
    if value < 0:
        raise ConfigError(f"{file_key} must be non-negative, got {value}")
    return value


def _pick_bool(
    cli_val: Any,
    env_key: str,
    file_data: dict[str, Any],
    file_key: str,
    default: bool,
) -> bool:
    raw: Any = None
    if cli_val is not None:
        raw = cli_val
    elif env_key in os.environ and os.environ[env_key].strip() != "":
        raw = os.environ[env_key]
    elif file_key in file_data and file_data[file_key] is not None:
        raw = file_data[file_key]

    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    norm = str(raw).strip().lower()
    if norm in ("1", "true", "yes", "on"):
        return True
    if norm in ("0", "false", "no", "off"):
        return False
    raise ConfigError(f"Invalid boolean value for {file_key}: {raw!r}")


def _pick_str_list(
    cli_val: Any,
    all_languages: bool,
    env_key: str,
    file_data: dict[str, Any],
    file_key: str,
    default: tuple[str, ...],
) -> tuple[str, ...]:
    if all_languages:
        return ()
    if cli_val is not None:
        if isinstance(cli_val, str):
            return tuple(p.strip().upper() for p in cli_val.split(",") if p.strip())
        if isinstance(cli_val, (list, tuple)):
            return tuple(str(p).strip().upper() for p in cli_val if str(p).strip())
        raise ConfigError(f"Invalid value for {file_key}: {cli_val!r}")

    if env_key in os.environ:
        env_raw = os.environ[env_key]
        return tuple(p.strip().upper() for p in env_raw.split(",") if p.strip())

    if file_key in file_data:
        file_raw = file_data[file_key]
        if not isinstance(file_raw, list):
            raise ConfigError(f"{file_key} in config file must be a JSON array")
        return tuple(str(p).strip().upper() for p in file_raw if str(p).strip())

    return default


def load_config(
    config_path: str | Path | None = None,
    cli_overrides: dict[str, Any] | None = None,
    data_dir: str | Path | None = None,
) -> ConnectionConfig:
    """Resolve configuration from CLI overrides, environment variables, and JSON file."""
    overrides = cli_overrides or {}
    file_data: dict[str, Any] = {}
    resolved_data_dir = resolve_data_dir(data_dir)
    loaded_config_path: Path | None = None

    if config_path is not None:
        resolved_path = Path(config_path)
        if not resolved_path.is_file():
            raise ConfigError(f"Config file not found: {resolved_path}")
        file_data = _read_toml_config(resolved_path)
        loaded_config_path = resolved_path
    else:
        default_path = find_default_config_path(data_dir=data_dir)
        if default_path is not None:
            file_data = _read_toml_config(default_path)
            loaded_config_path = default_path

    provider = (
        _pick_str(
            overrides.get("provider"),
            "XTREAM_PROVIDER",
            file_data,
            "default_provider",
            default=DEFAULT_PROVIDER,
        )
        or DEFAULT_PROVIDER
    )

    explicit_profile = overrides.get("profile") or os.environ.get("XTREAM_PROFILE")
    ad_hoc_url = bool(overrides.get("url") and not explicit_profile)
    if ad_hoc_url:
        profile_name = None
    else:
        profile_name = _pick_str(
            overrides.get("profile"),
            "XTREAM_PROFILE",
            file_data,
            "default_profile",
        )
    profile_data: dict[str, Any] = {}
    if "profiles" in file_data and not ad_hoc_url:
        profiles = file_data["profiles"]
        if not isinstance(profiles, dict):
            raise ConfigError("'profiles' in config file must be a JSON object")
        if profile_name is not None:
            if profile_name not in profiles:
                available = ", ".join(sorted(profiles)) or "(none)"
                raise ConfigError(
                    f"Unknown profile {profile_name!r}. Available profiles: {available}"
                )
            selected = profiles[profile_name]
            if not isinstance(selected, dict):
                raise ConfigError(f"Profile {profile_name!r} must be a JSON object")
            profile_data = selected
        elif len(profiles) == 1:
            profile_name, selected = next(iter(profiles.items()))
            if not isinstance(selected, dict):
                raise ConfigError(f"Profile {profile_name!r} must be a JSON object")
            profile_data = selected
    else:
        profile_data = file_data

    return ConnectionConfig(
        provider=provider,
        profile=profile_name,
        url=_pick_str(overrides.get("url"), "XTREAM_URL", profile_data, "url"),
        username=_pick_str(overrides.get("username"), "XTREAM_USER", profile_data, "username"),
        password=_pick_str(overrides.get("password"), "XTREAM_PASS", profile_data, "password"),
        user_agent=_pick_str(
            overrides.get("user_agent"),
            "XTREAM_USER_AGENT",
            profile_data,
            "user_agent",
        ),
        timeout=_pick_int(
            overrides.get("timeout"),
            "XTREAM_TIMEOUT",
            file_data,
            "timeout",
            default=DEFAULT_TIMEOUT,
        ),
        max_age=_pick_float(
            overrides.get("max_age"),
            "XTREAM_MAX_AGE",
            file_data,
            "max_age",
            default=DEFAULT_MAX_AGE,
        ),
        downloads_dir=(
            _pick_str(
                overrides.get("downloads_dir"),
                "XTREAM_DOWNLOADS_DIR",
                file_data,
                "downloads_dir",
                default=DEFAULT_DOWNLOADS_DIR,
            )
            or DEFAULT_DOWNLOADS_DIR
        ),
        skip_languages=_pick_str_list(
            overrides.get("skip_languages"),
            bool(overrides.get("all_languages", False)),
            "XTREAM_SKIP_LANGUAGES",
            file_data,
            "skip_languages",
            default=DEFAULT_SKIP_LANGUAGES,
        ),
        enable_category_exclusion=_pick_bool(
            overrides.get("enable_category_exclusion"),
            "XTREAM_ENABLE_CATEGORY_EXCLUSION",
            file_data,
            "enable_category_exclusion",
            default=DEFAULT_ENABLE_CATEGORY_EXCLUSION,
        ),
        exclude_categories=_pick_str_list(
            overrides.get("exclude_categories"),
            False,
            "XTREAM_EXCLUDE_CATEGORIES",
            file_data,
            "exclude_categories",
            default=DEFAULT_EXCLUDE_CATEGORIES,
        ),
        exclude_adult_flag=_pick_bool(
            overrides.get("exclude_adult_flag"),
            "XTREAM_EXCLUDE_ADULT_FLAG",
            file_data,
            "exclude_adult_flag",
            default=DEFAULT_EXCLUDE_ADULT_FLAG,
        ),
        unlock_pin=(
            _pick_str(
                overrides.get("unlock_pin"),
                "XTREAM_UNLOCK_PIN",
                file_data,
                "unlock_pin",
                default=DEFAULT_UNLOCK_PIN,
            )
            or DEFAULT_UNLOCK_PIN
        ),
        unlock_ttl_seconds=_pick_int(
            overrides.get("unlock_ttl_seconds"),
            "XTREAM_UNLOCK_TTL_SECONDS",
            file_data,
            "unlock_ttl_seconds",
            default=DEFAULT_UNLOCK_TTL_SECONDS,
        ),
        title=profile_name or file_data.get("title"),
        config_path=str(loaded_config_path.resolve()) if loaded_config_path else None,
        data_dir=str(resolved_data_dir.resolve()) if resolved_data_dir else None,
    )
