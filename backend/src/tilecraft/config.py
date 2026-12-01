"""Server settings, read from environment variables.

Every setting has a safe default: the server binds to the loopback interface,
accepts cross-origin requests only from the development viewer, and serves the
generated sample when no data file is configured.

Environment variables:
    TILECRAFT_HOST: interface to bind, default ``127.0.0.1``.
    TILECRAFT_PORT: TCP port, default ``8766``.
    TILECRAFT_DATA: path to a GeoJSON ``FeatureCollection``; unset serves the sample.
    TILECRAFT_CACHE_MB: tile cache budget in mebibytes, default ``64``.
    TILECRAFT_CORS: comma-separated origins allowed to read tiles, default
        ``http://127.0.0.1:5173``.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8766
DEFAULT_CACHE_MB = 64
DEFAULT_CORS = ("http://127.0.0.1:5173",)

_MAX_CACHE_MB = 64 * 1024
"""Upper bound on the configured cache budget, in mebibytes."""


@dataclass(frozen=True, slots=True)
class Settings:
    """Runtime configuration of the tile server.

    Attributes:
        host: Interface the server binds to.
        port: TCP port the server listens on, between 1 and 65535.
        data: GeoJSON file to serve, or ``None`` for the generated sample.
        cache_bytes: Budget of the tile cache, in bytes.
        cors_origins: Origins allowed to make cross-origin requests.
        render_concurrency: Maximum number of tiles rendered at the same time.
    """

    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    data: Path | None = None
    cache_bytes: int = DEFAULT_CACHE_MB * 1024 * 1024
    cors_origins: tuple[str, ...] = DEFAULT_CORS
    render_concurrency: int = 4

    @classmethod
    def from_env(cls) -> Settings:
        """Build the settings from the ``TILECRAFT_*`` environment variables.

        Unset or blank variables fall back to their defaults.

        Raises:
            ValueError: If ``TILECRAFT_PORT`` or ``TILECRAFT_CACHE_MB`` is not an
                integer within its range.
        """
        host = os.environ.get("TILECRAFT_HOST", "").strip() or DEFAULT_HOST
        port = _int_env("TILECRAFT_PORT", DEFAULT_PORT, 1, 65535)
        cache_mb = _int_env("TILECRAFT_CACHE_MB", DEFAULT_CACHE_MB, 0, _MAX_CACHE_MB)
        data = os.environ.get("TILECRAFT_DATA", "").strip()
        origins = _origins(os.environ.get("TILECRAFT_CORS", ""))
        return cls(
            host=host,
            port=port,
            data=Path(data) if data else None,
            cache_bytes=cache_mb * 1024 * 1024,
            cors_origins=origins or DEFAULT_CORS,
        )


def _int_env(name: str, default: int, low: int, high: int) -> int:
    """Read an integer variable constrained to ``[low, high]``."""
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from None
    if not low <= value <= high:
        raise ValueError(f"{name} must be within [{low}, {high}], got {value}")
    return value


def _origins(raw: str) -> tuple[str, ...]:
    """Split a comma-separated origin list, dropping blank entries."""
    return tuple(item.strip() for item in raw.split(",") if item.strip())
