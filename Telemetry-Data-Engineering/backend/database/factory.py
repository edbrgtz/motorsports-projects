"""Repository factory (Stage 4).

One entry point for the rest of the codebase to pick the backend
based on a connection string.

    sqlite:///path/to/file.db        → SqliteStore
    sqlite:///:memory:               → in-memory SqliteStore (tests)
    postgresql://user:pw@host/db     → PostgresStore (TimescaleDB if installed)
    postgres://...                   → same as postgresql://

A bare filesystem path is treated as SQLite for convenience.
"""

from __future__ import annotations
import logging
from pathlib import Path
from typing import Union
from urllib.parse import urlparse

from .repository import TelemetryRepository
from .sqlite_store import SqliteStore

log = logging.getLogger(__name__)


def get_store(url_or_path: Union[str, Path]) -> TelemetryRepository:
    """Return a repository implementation for `url_or_path`."""
    s = str(url_or_path)
    parsed = urlparse(s)
    scheme = parsed.scheme.lower()

    if scheme in ("postgres", "postgresql"):
        from .postgres_store import PostgresStore       # lazy
        log.info("Using PostgresStore (dsn=%s)", _redact(s))
        return PostgresStore(s)

    if scheme == "sqlite":
        # sqlite:///abs/path or sqlite:///:memory:
        # urlparse splits as scheme=sqlite path='/abs/path' or '/:memory:'
        path = parsed.path
        if path.startswith("/:memory:"):
            return SqliteStore(":memory:")
        # Strip the leading slash that urlparse always emits.
        local = path[1:] if path.startswith("/") else path
        return SqliteStore(local)

    if scheme == "":
        # Bare path → SQLite.
        return SqliteStore(s)

    raise ValueError(f"unsupported repository URL: {url_or_path!r}")


def _redact(dsn: str) -> str:
    """Hide the password from a postgresql:// dsn for logging."""
    try:
        p = urlparse(dsn)
        if p.password:
            netloc = p.netloc.replace(":" + p.password + "@", ":***@")
            return p._replace(netloc=netloc).geturl()
    except Exception:                       # noqa: BLE001
        pass
    return dsn
