"""Centralized Flask extensions and SQLite connection helpers."""

from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import TYPE_CHECKING, Iterator

from flask_migrate import Migrate
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect
from sqlalchemy import MetaData, event
from sqlalchemy.exc import SQLAlchemyError

if TYPE_CHECKING:
    from flask import Flask
    from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)


class DatabaseUnavailableError(RuntimeError):
    """Raised when a required database query fails due to connectivity or SQL errors."""

# Explicit constraint naming conventions ensure Alembic batch migrations
# work reliably on SQLite without anonymous constraint failures.
NAMING_CONVENTION: dict[str, str] = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

db = SQLAlchemy(metadata=MetaData(naming_convention=NAMING_CONVENTION))
migrate = Migrate()
csrf = CSRFProtect()


def _on_sqlite_connect(dbapi_connection, _connection_record) -> None:
    """Enforce foreign keys, lock timeout, and WAL mode on SQLite connections."""
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON;")
        cursor.execute("PRAGMA busy_timeout=5000;")
        cursor.execute("PRAGMA database_list;")
        databases = cursor.fetchall()
        is_memory_only = all(row[2] == "" for row in databases)
        if not is_memory_only:
            cursor.execute("PRAGMA journal_mode=WAL;")
            cursor.execute("PRAGMA synchronous=NORMAL;")
    finally:
        cursor.close()


def register_sqlite_pragmas(app: Flask) -> None:
    """Attach SQLite pragma listener to the application's SQLAlchemy engine."""
    uri = app.config.get("SQLALCHEMY_DATABASE_URI", "")
    if not uri.startswith("sqlite:"):
        return

    with app.app_context():
        if not event.contains(db.engine, "connect", _on_sqlite_connect):
            event.listen(db.engine, "connect", _on_sqlite_connect)


@contextmanager
def db_transaction() -> Iterator[Session]:
    """Execute a database unit of work atomically with automatic rollback."""
    try:
        yield db.session
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("Database transaction failed and was rolled back.")
        raise
    except Exception:
        db.session.rollback()
        raise
