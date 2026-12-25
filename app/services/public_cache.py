"""Lightweight process cache for published public CMS, settings, and SEO payloads."""

from __future__ import annotations

import threading
import time
from typing import Callable, TypeVar

from flask import current_app

T = TypeVar("T")

_LOCK = threading.Lock()
_CACHE: dict[tuple[str, str], tuple[float, object]] = {}
_DEFAULT_TTL_SECONDS = 300.0


def _cache_scope() -> str:
    return str(current_app.config.get("SQLALCHEMY_DATABASE_URI", "default"))


def get_cached(key: str, loader: Callable[[], T], *, ttl: float = _DEFAULT_TTL_SECONDS) -> T:
    """Return a cached public payload keyed by database scope, refreshing cleanly on miss."""
    if not current_app.config.get("ENABLE_PUBLIC_CACHE", True):
        return loader()

    scope = _cache_scope()
    now = time.monotonic()
    with _LOCK:
        entry = _CACHE.get((scope, key))
        if entry is not None:
            expires_at, payload = entry
            if expires_at > now:
                return payload  # type: ignore[return-value]

    fresh = loader()
    with _LOCK:
        _CACHE[(scope, key)] = (now + ttl, fresh)
    return fresh


def invalidate_public_cache() -> None:
    """Clear all cached public payloads for the current database scope."""
    scope = _cache_scope()
    with _LOCK:
        stale_keys = [pair for pair in _CACHE if pair[0] == scope]
        for pair in stale_keys:
            _CACHE.pop(pair, None)
