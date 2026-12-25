"""Shared pytest fixtures for Samarth Graphics foundation tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from app import create_app


@pytest.fixture()
def app(tmp_path: Path):
    """Create an isolated testing Flask application with temporary upload storage."""
    upload_dir = tmp_path / "uploads"
    test_app = create_app(
        "testing",
        config_overrides={
            "UPLOAD_FOLDER": str(upload_dir),
        },
    )
    return test_app


@pytest.fixture()
def client(app):
    """Provide a Flask test client."""
    return app.test_client()


@pytest.fixture()
def file_db_app(tmp_path: Path):
    """Create a testing Flask app backed by a temporary file-based SQLite DB."""
    db_file = tmp_path / "test_samarth.db"
    upload_dir = tmp_path / "uploads"
    return create_app(
        "testing",
        config_overrides={
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{db_file.as_posix()}",
            "UPLOAD_FOLDER": str(upload_dir),
        },
    )
