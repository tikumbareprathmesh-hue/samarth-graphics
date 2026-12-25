"""SQLite online backup, integrity verification, and safe restore utilities."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from flask import current_app


def resolve_sqlite_path(database_uri: str) -> Path:
    """Extract and validate a file-backed SQLite filesystem path from URI."""
    if not database_uri or not database_uri.startswith("sqlite:"):
        raise ValueError("Online SQLite backup requires a SQLite database URI.")

    if database_uri == "sqlite:///:memory:":
        raise ValueError("Cannot back up an in-memory SQLite database.")

    if database_uri.startswith("sqlite:////"):
        raw_path = "/" + database_uri[len("sqlite:////") :]
    elif database_uri.startswith("sqlite:///"):
        raw_path = database_uri[len("sqlite:///") :]
    else:
        raise ValueError("Unsupported SQLite URI format.")

    db_path = Path(raw_path).resolve()
    if not db_path.is_file():
        raise FileNotFoundError(f"SQLite database file not found: {db_path}")
    return db_path


def verify_sqlite_backup(backup_path: Path | str) -> dict[str, Any]:
    """Verify integrity and foreign-key consistency of a SQLite database file."""
    target = Path(backup_path).resolve()
    if not target.is_file():
        raise FileNotFoundError(f"Backup file does not exist: {target}")

    conn = sqlite3.connect(str(target))
    try:
        integrity_rows = conn.execute("PRAGMA integrity_check;").fetchall()
        integrity_result = [row[0] for row in integrity_rows]
        if integrity_result != ["ok"]:
            raise RuntimeError(
                f"SQLite integrity check failed: {'; '.join(integrity_result)}"
            )

        conn.execute("PRAGMA foreign_keys = ON;")
        fk_violations = conn.execute("PRAGMA foreign_key_check;").fetchall()
        if fk_violations:
            raise RuntimeError(
                f"SQLite foreign key check detected {len(fk_violations)} violation(s)."
            )

        return {
            "valid": True,
            "path": str(target),
            "integrity": "ok",
            "fk_violations": 0,
            "size_bytes": target.stat().st_size,
        }
    finally:
        conn.close()


def _unique_backup_path(backup_dir: Path, timestamp_str: str) -> Path:
    """Return a non-existing timestamped backup path (never overwrites existing)."""
    candidate = backup_dir / f"samarth_backup_{timestamp_str}.db"
    if not candidate.exists():
        return candidate

    counter = 1
    while True:
        numbered = backup_dir / f"samarth_backup_{timestamp_str}_{counter:03d}.db"
        if not numbered.exists():
            return numbered
        counter += 1


def create_sqlite_backup(
    *,
    database_uri: str | None = None,
    backup_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Create a verified hot SQLite backup using SQLite's online backup API."""
    uri = database_uri or current_app.config["SQLALCHEMY_DATABASE_URI"]
    source_path = resolve_sqlite_path(uri)

    target_dir = (
        Path(backup_dir).resolve()
        if backup_dir is not None
        else (Path(current_app.instance_path) / "backups").resolve()
    )
    target_dir.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    final_path = _unique_backup_path(target_dir, timestamp)
    temp_path = target_dir / f".{final_path.name}.tmp"

    src_conn = sqlite3.connect(str(source_path), timeout=10.0)
    dst_conn = sqlite3.connect(str(temp_path))
    try:
        src_conn.backup(dst_conn)
        dst_conn.commit()
    finally:
        dst_conn.close()
        src_conn.close()

    try:
        verification = verify_sqlite_backup(temp_path)
    except Exception:
        if temp_path.exists():
            temp_path.unlink()
        raise

    if final_path.exists():
        # Double-check against concurrent race before atomic rename
        final_path = _unique_backup_path(target_dir, timestamp)

    temp_path.rename(final_path)
    verification["path"] = str(final_path)
    return verification


def restore_sqlite_backup(
    backup_path: Path | str,
    target_database_uri: str | None = None,
) -> dict[str, Any]:
    """Verify a backup and restore it safely into the target SQLite database via backup API."""
    verified = verify_sqlite_backup(backup_path)
    uri = target_database_uri or current_app.config["SQLALCHEMY_DATABASE_URI"]

    if uri.startswith("sqlite:////"):
        raw_target = "/" + uri[len("sqlite:////") :]
    elif uri.startswith("sqlite:///"):
        raw_target = uri[len("sqlite:///") :]
    else:
        raise ValueError("Restore requires a file-backed SQLite URI.")

    target_path = Path(raw_target).resolve()
    target_path.parent.mkdir(parents=True, exist_ok=True)

    src_conn = sqlite3.connect(verified["path"])
    dst_conn = sqlite3.connect(str(target_path), timeout=10.0)
    try:
        src_conn.backup(dst_conn)
        dst_conn.commit()
    finally:
        dst_conn.close()
        src_conn.close()

    return verify_sqlite_backup(target_path)
