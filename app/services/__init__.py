"""Foundational validation, path safety, and health-check helpers."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable

from flask import current_app
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.utils import secure_filename

from app.extensions import db

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def check_database_health() -> tuple[bool, str]:
    """Verify database connectivity with a minimal read-only query.

    Safely rolls back the session on transient failures so PostgreSQL
    connections are never left in an aborted transaction state.
    """
    try:
        db.session.execute(text("SELECT 1"))
        return True, "connected"
    except SQLAlchemyError as exc:
        try:
            db.session.rollback()
        except SQLAlchemyError:
            pass
        current_app.logger.error("Database health check failed: %s", exc.__class__.__name__)
        return False, "unavailable"


def safe_join_directory(base_dir: Path | str, filename: str) -> Path:
    """Resolve an untrusted filename safely within `base_dir`.

    Rejects empty names, path separators, path traversal attempts, and nested escapes.
    """
    if not filename or "\x00" in filename:
        raise ValueError("Invalid or empty filename.")

    if "/" in filename or "\\" in filename or ".." in filename:
        raise ValueError("Path separators and traversal sequences are not permitted.")

    cleaned = secure_filename(filename)
    if not cleaned:
        raise ValueError("Invalid or empty filename.")

    base_path = Path(base_dir).resolve()
    target_path = (base_path / cleaned).resolve()
    if not target_path.is_relative_to(base_path) or target_path == base_path:
        raise ValueError("Resolved path escapes target directory.")
    return target_path


def is_allowed_upload_extension(
    filename: str,
    allowed_extensions: Iterable[str] | None = None,
) -> bool:
    """Validate whether a filename has an allowed upload extension."""
    if not filename or "." not in filename:
        return False

    ext = filename.rsplit(".", 1)[1].strip().lower()
    allowed = (
        set(allowed_extensions)
        if allowed_extensions is not None
        else set(current_app.config.get("ALLOWED_UPLOAD_EXTENSIONS", ()))
    )
    return bool(ext) and ext in allowed


def sanitize_text_input(value: str | None, max_length: int = 255) -> str:
    """Strip unsafe control characters and enforce maximum string length."""
    if value is None:
        return ""
    cleaned = _CONTROL_CHARS_RE.sub("", value).strip()
    if len(cleaned) > max_length:
        raise ValueError(f"Input exceeds maximum allowed length of {max_length}.")
    return cleaned
