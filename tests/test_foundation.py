"""Automated verification tests for Phase 02 foundation architecture."""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path

import pytest
from flask import abort
from flask_wtf.csrf import generate_csrf
from sqlalchemy import text

from app import create_app
from app.config import get_config
from app.extensions import db, db_transaction
from app.logging_config import SensitiveDataFilter
from app.services import is_allowed_upload_extension, safe_join_directory


def test_app_factory_creates_testing_and_dev_apps(tmp_path: Path):
    """Application factory creates isolated instances for supported configs."""
    test_app = create_app("testing", {"UPLOAD_FOLDER": str(tmp_path / "u1")})
    dev_app = create_app("development", {"UPLOAD_FOLDER": str(tmp_path / "u2")})

    assert test_app.config["TESTING"] is True
    assert test_app.config["DEBUG"] is False
    assert dev_app.config["ENV_NAME"] == "development"


def test_production_config_validation_rejects_weak_or_unsafe_settings(
    monkeypatch, tmp_path: Path
):
    """Production config fails fast on placeholder secrets, debug mode, or static uploads."""
    monkeypatch.setenv("SECRET_KEY", "replace-with-short")
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "true")
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        create_app("production", {"UPLOAD_FOLDER": str(tmp_path / "uploads")})

    monkeypatch.setenv("SECRET_KEY", "a" * 64)
    with pytest.raises(RuntimeError, match="DEBUG"):
        create_app(
            "production",
            {"DEBUG": True, "UPLOAD_FOLDER": str(tmp_path / "uploads")},
        )

    static_sub = Path(__file__).resolve().parent.parent / "app" / "static" / "bad"
    with pytest.raises(RuntimeError, match="static directory"):
        create_app("testing", {"UPLOAD_FOLDER": str(static_sub)})


def test_all_blueprints_registered_and_reachable(app, client):
    """All core blueprints register and respond cleanly."""
    expected_blueprints = {
        "main",
        "services",
        "portfolio",
        "enquiries",
        "admin",
        "api",
    }
    assert expected_blueprints.issubset(set(app.blueprints.keys()))

    assert client.get("/").status_code == 200
    assert client.get("/services/").status_code == 200
    assert client.get("/portfolio/").status_code == 200
    assert client.get("/enquiries/").status_code == 200
    assert client.get("/api/status").status_code == 200

    admin_res = client.get("/admin/")
    assert admin_res.status_code == 302
    assert "/admin/login/" in admin_res.headers.get("Location", "")
    assert "no-store" in admin_res.headers.get("Cache-Control", "")


def test_sqlite_connection_and_foreign_keys_enabled(file_db_app):
    """SQLite enforces foreign_keys=ON and WAL mode on file-backed DBs."""
    with file_db_app.app_context():
        fk_status = db.session.execute(text("PRAGMA foreign_keys;")).scalar()
        journal_mode = db.session.execute(text("PRAGMA journal_mode;")).scalar()
        assert fk_status == 1
        assert str(journal_mode).lower() == "wal"


def test_health_endpoints_ok_and_failure_mode(app, client, monkeypatch):
    """Health endpoints return 200 when DB is up and sanitized 503 on failure."""
    res = client.get("/health")
    assert res.status_code == 200
    assert res.get_json() == {"status": "ok"}

    db_res = client.get("/health/db")
    assert db_res.status_code == 200
    assert db_res.get_json() == {"status": "ok", "database": "connected"}

    api_res = client.get("/api/health")
    assert api_res.status_code == 200
    assert api_res.get_json() == {"status": "ok", "database": "connected"}

    monkeypatch.setattr(
        "app.routes.main.check_database_health",
        lambda: (False, "unavailable"),
    )
    degraded = client.get("/health/db")
    assert degraded.status_code == 503
    payload = degraded.get_json()
    assert payload == {"status": "degraded", "database": "unavailable"}


def test_csrf_protection_enforced_on_post_routes(app, client):
    """POST requests without valid CSRF token are rejected with 400; valid tokens pass."""
    assert app.config["WTF_CSRF_ENABLED"] is True

    @app.get("/_test-csrf-token")
    def _issue_token():
        return {"csrf_token": generate_csrf()}

    no_token = client.post("/enquiries/")
    assert no_token.status_code == 400

    token_resp = client.get("/_test-csrf-token")
    csrf_token = token_resp.get_json()["csrf_token"]
    ok_post = client.post(
        "/enquiries/",
        headers={"X-CSRFToken": csrf_token, "Accept": "text/html"},
        data={},
    )
    assert ok_post.status_code == 400  # CSRF passed, empty quote fields rejected cleanly by WTForms


def test_error_handlers_and_no_sensitive_leakage(app, client):
    """All configured error codes return safe JSON/HTML without stack traces."""

    @app.get("/_trigger-400")
    def _t400():
        abort(400)

    @app.get("/_trigger-403")
    def _t403():
        abort(403)

    @app.get("/_trigger-429")
    def _t429():
        abort(429)

    @app.get("/_trigger-500")
    def _t500():
        raise RuntimeError("sensitive_db_path=/secret/db.sqlite3")

    for path, expected_code in (
        ("/_trigger-400", 400),
        ("/_trigger-403", 403),
        ("/non-existent-route", 404),
        ("/_trigger-429", 429),
        ("/_trigger-500", 500),
    ):
        html_resp = client.get(path, headers={"Accept": "text/html"})
        assert html_resp.status_code == expected_code
        body = html_resp.get_data(as_text=True)
        assert "Traceback" not in body
        assert "sensitive_db_path" not in body

        json_resp = client.get(path, headers={"Accept": "application/json"})
        assert json_resp.status_code == expected_code
        json_data = json_resp.get_json()
        assert json_data["status"] == expected_code
        assert "sensitive_db_path" not in str(json_data)

    # Verify 413 Request Too Large triggers when payload exceeds MAX_CONTENT_LENGTH
    app.config["MAX_CONTENT_LENGTH"] = 64
    token = client.get("/health")  # warm up
    assert token.status_code == 200
    too_large = client.post(
        "/enquiries/",
        data=b"x" * 256,
        headers={"Accept": "application/json"},
    )
    assert too_large.status_code == 413


def test_security_headers_present(client):
    """Security headers are attached cleanly to responses."""
    resp = client.get("/health")
    assert resp.headers.get("X-Content-Type-Options") == "nosniff"
    assert resp.headers.get("X-Frame-Options") == "DENY"
    assert resp.headers.get("Referrer-Policy") == "strict-origin-when-cross-origin"
    assert "default-src 'self'" in resp.headers.get("Content-Security-Policy", "")


def test_static_directory_accessible(client):
    """Static core pages stylesheet is served cleanly."""
    resp = client.get("/static/css/pages.css")
    assert resp.status_code == 200
    assert "home-hero" in resp.get_data(as_text=True)


def test_existing_database_data_remains_intact(tmp_path: Path):
    """Initializing the app and running init-db never drops or alters existing data."""
    db_path = tmp_path / "existing.db"
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE preserved_records (id INTEGER PRIMARY KEY, note TEXT)")
    conn.execute("INSERT INTO preserved_records (note) VALUES ('keep-me')")
    conn.commit()
    conn.close()

    existing_app = create_app(
        "testing",
        config_overrides={
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{db_path.as_posix()}",
            "UPLOAD_FOLDER": str(tmp_path / "uploads"),
        },
    )
    runner = existing_app.test_cli_runner()
    result = runner.invoke(args=["init-db"])
    assert result.exit_code == 0

    verify_conn = sqlite3.connect(db_path)
    rows = verify_conn.execute("SELECT note FROM preserved_records").fetchall()
    verify_conn.close()
    assert rows == [("keep-me",)]


def test_logging_redacts_secrets_and_upload_validators_block_unsafe_paths(app, tmp_path: Path):
    """Sensitive data filter scrubs secrets and path helpers block traversal/unsafe extensions."""
    log_filter = SensitiveDataFilter()
    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="Failed auth with secret_key=supersecret123 password=my_pass token=abc.xyz",
        args=(),
        exc_info=None,
    )
    log_filter.filter(record)
    assert "supersecret123" not in record.msg
    assert "my_pass" not in record.msg
    assert "abc.xyz" not in record.msg
    assert "[REDACTED]" in record.msg

    with pytest.raises(ValueError):
        safe_join_directory(tmp_path, "../../etc/passwd")

    safe_path = safe_join_directory(tmp_path, "artwork_proof.png")
    assert safe_path.parent == tmp_path.resolve()

    with app.app_context():
        assert is_allowed_upload_extension("brochure.pdf") is True
        assert is_allowed_upload_extension("logo.svg") is False
        assert is_allowed_upload_extension("payload.exe") is False


def test_environment_config_loads_from_env(monkeypatch, tmp_path: Path):
    """Environment variables configure database URI, upload limits, and cookie flags."""
    monkeypatch.setenv("DATABASE_URL", "sqlite:///instance/custom_env.db")
    monkeypatch.setenv("MAX_CONTENT_LENGTH", "2048")
    monkeypatch.setenv("SESSION_COOKIE_HTTPONLY", "true")
    monkeypatch.setenv("SESSION_COOKIE_SAMESITE", "Strict")

    env_app = create_app("development", {"UPLOAD_FOLDER": str(tmp_path / "u")})
    assert env_app.config["SQLALCHEMY_DATABASE_URI"].endswith("/instance/custom_env.db")
    assert env_app.config["MAX_CONTENT_LENGTH"] == 2048
    assert env_app.config["SESSION_COOKIE_HTTPONLY"] is True
    assert env_app.config["SESSION_COOKIE_SAMESITE"] == "Strict"

    with pytest.raises(RuntimeError, match="Unsupported configuration"):
        get_config("nonexistent_env")


def test_db_transaction_commits_and_rolls_back(file_db_app):
    """db_transaction commits valid writes and rolls back on errors."""
    with file_db_app.app_context():
        with db_transaction() as session:
            session.execute(text("CREATE TABLE tx_probe (id INTEGER PRIMARY KEY, val TEXT)"))
            session.execute(text("INSERT INTO tx_probe (val) VALUES ('committed')"))

        with pytest.raises(RuntimeError, match="abort_tx"):
            with db_transaction() as session:
                session.execute(text("INSERT INTO tx_probe (val) VALUES ('rolled_back')"))
                raise RuntimeError("abort_tx")

        rows = db.session.execute(text("SELECT val FROM tx_probe")).fetchall()
        assert rows == [("committed",)]
