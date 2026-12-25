"""Application configuration classes and environment validation."""

from __future__ import annotations

import os
import secrets
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from dotenv import load_dotenv

if TYPE_CHECKING:
    from flask import Flask

BASE_DIR: Path = Path(__file__).resolve().parent.parent

_PLACEHOLDER_SECRET_MARKERS = (
    "replace-with",
    "changeme",
    "placeholder",
    "your-secret",
    "dev-secret",
    "example",
)


def _env_bool(name: str, default: bool) -> bool:
    """Parse a boolean environment variable safely."""
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    """Parse an integer environment variable with clear error reporting."""
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw.strip())
    except ValueError as exc:
        raise RuntimeError(f"Environment variable {name} must be an integer.") from exc


def _resolve_path(raw_path: str | Path) -> str:
    """Resolve a path relative to the project root directory."""
    path = Path(raw_path)
    if not path.is_absolute():
        path = BASE_DIR / path
    return str(path.resolve())


def _normalize_database_uri(uri: str) -> str:
    """Normalize PostgreSQL URLs for SQLAlchemy 2.0 (postgres:// -> postgresql://)."""
    cleaned = uri.strip()
    if cleaned.startswith("postgres://"):
        cleaned = "postgresql://" + cleaned[len("postgres://") :]
    return cleaned


def _resolve_database_uri(raw_uri: str | None, *, allow_sqlite_fallback: bool = True) -> str:
    """Normalize database URIs, anchoring relative SQLite paths at BASE_DIR.

    When `allow_sqlite_fallback` is False (production), a missing or empty
    `DATABASE_URL` raises an error instead of silently falling back to SQLite.
    """
    if not raw_uri or not raw_uri.strip():
        if not allow_sqlite_fallback:
            return ""
        default_db = (BASE_DIR / "instance" / "samarth.db").resolve()
        return f"sqlite:///{default_db.as_posix()}"

    uri = _normalize_database_uri(raw_uri)
    if uri == "sqlite:///:memory:":
        return uri

    if uri.startswith("sqlite:///") and not uri.startswith("sqlite:////"):
        path_part = uri[len("sqlite:///") :]
        candidate = Path(path_part)
        if not candidate.is_absolute():
            candidate = BASE_DIR / candidate
        return f"sqlite:///{candidate.resolve().as_posix()}"

    return uri


def _build_engine_options(database_uri: str) -> dict[str, object]:
    """Build SQLAlchemy engine options tailored to PostgreSQL (Neon) or SQLite."""
    options: dict[str, object] = {
        "pool_pre_ping": True,
    }
    if database_uri.startswith(("postgresql://", "postgresql+")):
        # Neon Serverless Postgres closes idle connections during scale-to-zero;
        # pool_recycle prevents stale sockets and connect_timeout avoids hangs.
        options.update(
            {
                "pool_recycle": _env_int("DB_POOL_RECYCLE_SECONDS", 280),
                "pool_size": _env_int("DB_POOL_SIZE", 5),
                "max_overflow": _env_int("DB_MAX_OVERFLOW", 5),
                "pool_timeout": _env_int("DB_POOL_TIMEOUT_SECONDS", 30),
                "connect_args": {
                    "connect_timeout": _env_int("DB_CONNECT_TIMEOUT_SECONDS", 10),
                },
            }
        )
    return options


def load_project_dotenv() -> None:
    """Load `.env.local` and `.env` from project root without overriding OS env.

    Precedence (highest to lowest):
      1. Operating system environment variables
      2. `.env.local`
      3. `.env`
    """
    for filename in (".env.local", ".env"):
        dotenv_path = BASE_DIR / filename
        if dotenv_path.is_file():
            load_dotenv(dotenv_path=dotenv_path, override=False)


class BaseConfig:
    """Shared baseline configuration across all environments."""

    ENV_NAME: str = "base"
    DEBUG: bool = False
    TESTING: bool = False
    PROPAGATE_EXCEPTIONS: bool | None = None

    SQLALCHEMY_TRACK_MODIFICATIONS: bool = False
    SQLALCHEMY_ENGINE_OPTIONS: dict[str, object] = {
        "pool_pre_ping": True,
    }
    ALLOWED_UPLOAD_EXTENSIONS: frozenset[str] = frozenset(
        {"jpg", "jpeg", "png", "webp", "pdf"}
    )
    CATALOG_ALLOWED_IMAGE_EXTENSIONS: frozenset[str] = frozenset(
        {"jpg", "jpeg", "png", "webp"}
    )

    WTF_CSRF_ENABLED: bool = True
    SESSION_REFRESH_EACH_REQUEST: bool = True
    PERMANENT_SESSION_LIFETIME: timedelta = timedelta(hours=4)
    LOG_TO_FILE: bool = True

    def __init__(self) -> None:
        self.SECRET_KEY: str = os.environ.get("SECRET_KEY", "")
        self.SQLALCHEMY_DATABASE_URI: str = _resolve_database_uri(
            os.environ.get("DATABASE_URL"),
            allow_sqlite_fallback=(self.ENV_NAME != "production"),
        )
        self.SQLALCHEMY_ENGINE_OPTIONS: dict[str, object] = _build_engine_options(
            self.SQLALCHEMY_DATABASE_URI
        )
        # Cloudinary media persistence configuration (optional in dev, recommended/enforced in prod)
        self.CLOUDINARY_CLOUD_NAME: str = os.environ.get("CLOUDINARY_CLOUD_NAME", "").strip()
        self.CLOUDINARY_API_KEY: str = os.environ.get("CLOUDINARY_API_KEY", "").strip()
        self.CLOUDINARY_API_SECRET: str = os.environ.get("CLOUDINARY_API_SECRET", "").strip()
        self.CLOUDINARY_URL: str = os.environ.get("CLOUDINARY_URL", "").strip()
        self.CLOUDINARY_FOLDER: str = (
            os.environ.get("CLOUDINARY_FOLDER", "samarth-graphics").strip().strip("/")
            or "samarth-graphics"
        )
        self.REQUIRE_CLOUDINARY_IN_PRODUCTION: bool = _env_bool(
            "REQUIRE_CLOUDINARY_IN_PRODUCTION", True
        )
        self.ALLOW_SQLITE_IN_PRODUCTION: bool = _env_bool(
            "ALLOW_SQLITE_IN_PRODUCTION", False
        )
        self.AUTO_CREATE_TABLES: bool = False
        self.UPLOAD_FOLDER: str = _resolve_path(
            os.environ.get("UPLOAD_FOLDER", "uploads")
        )
        self.MAX_CONTENT_LENGTH: int = _env_int(
            "MAX_CONTENT_LENGTH", 160 * 1024 * 1024
        )
        self.UPLOAD_MAX_FILE_BYTES: int = _env_int(
            "UPLOAD_MAX_FILE_BYTES", 5 * 1024 * 1024
        )
        self.UPLOAD_MAX_FILES: int = _env_int("UPLOAD_MAX_FILES", 5)
        self.CATALOG_IMAGE_MAX_BYTES: int = _env_int(
            "CATALOG_IMAGE_MAX_BYTES", 5 * 1024 * 1024
        )
        self.CATALOG_IMAGE_MAX_WIDTH: int = _env_int("CATALOG_IMAGE_MAX_WIDTH", 4096)
        self.CATALOG_IMAGE_MAX_HEIGHT: int = _env_int("CATALOG_IMAGE_MAX_HEIGHT", 4096)
        self.CATALOG_IMAGE_MAX_PIXELS: int = _env_int(
            "CATALOG_IMAGE_MAX_PIXELS", 16 * 1024 * 1024
        )
        self.CATALOG_IMAGE_MAX_BATCH: int = _env_int("CATALOG_IMAGE_MAX_BATCH", 10)
        self.ENQUIRY_RATE_LIMIT_MAX: int = _env_int("ENQUIRY_RATE_LIMIT_MAX", 8)
        self.ENQUIRY_RATE_LIMIT_WINDOW_SECONDS: int = _env_int(
            "ENQUIRY_RATE_LIMIT_WINDOW_SECONDS", 600
        )
        self.ENQUIRY_DUPLICATE_WINDOW_SECONDS: int = _env_int(
            "ENQUIRY_DUPLICATE_WINDOW_SECONDS", 120
        )
        self.MIN_FORM_FILL_SECONDS: int = _env_int("MIN_FORM_FILL_SECONDS", 2)
        self.ADMIN_LOGIN_RATE_LIMIT_MAX: int = _env_int(
            "ADMIN_LOGIN_RATE_LIMIT_MAX", 10
        )
        self.ADMIN_LOGIN_RATE_LIMIT_WINDOW_SECONDS: int = _env_int(
            "ADMIN_LOGIN_RATE_LIMIT_WINDOW_SECONDS", 300
        )
        self.ADMIN_LOCKOUT_MAX_ATTEMPTS: int = _env_int(
            "ADMIN_LOCKOUT_MAX_ATTEMPTS", 5
        )
        self.ADMIN_LOCKOUT_MINUTES: int = _env_int("ADMIN_LOCKOUT_MINUTES", 15)
        self.ADMIN_INACTIVITY_TIMEOUT_SECONDS: int = _env_int(
            "ADMIN_INACTIVITY_TIMEOUT_SECONDS", 1800
        )
        self.WTF_CSRF_TIME_LIMIT: int = _env_int("WTF_CSRF_TIME_LIMIT", 3600)
        self.SESSION_COOKIE_HTTPONLY: bool = _env_bool(
            "SESSION_COOKIE_HTTPONLY", True
        )
        self.SESSION_COOKIE_SAMESITE: str = os.environ.get(
            "SESSION_COOKIE_SAMESITE", "Lax"
        ).strip()
        self.SESSION_COOKIE_SECURE: bool = _env_bool("SESSION_COOKIE_SECURE", False)
        self.LOG_LEVEL: str = os.environ.get("LOG_LEVEL", "INFO").strip().upper()
        self.LOG_DIR: str = _resolve_path(
            os.environ.get("LOG_DIR", "instance/logs")
        )
        # Showcase Video Upload Limits (MP4 / WebM / MOV)
        self.SHOWCASE_VIDEO_MAX_BYTES: int = _env_int(
            "SHOWCASE_VIDEO_MAX_BYTES", 150 * 1024 * 1024
        )
        self.AUTO_EXTRACT_VIDEO_THUMBNAILS: bool = _env_bool(
            "AUTO_EXTRACT_VIDEO_THUMBNAILS", True
        )
        self.PORTFOLIO_LIKE_RATE_LIMIT_MAX: int = _env_int(
            "PORTFOLIO_LIKE_RATE_LIMIT_MAX", 40
        )
        self.PORTFOLIO_LIKE_RATE_LIMIT_WINDOW_SECONDS: int = _env_int(
            "PORTFOLIO_LIKE_RATE_LIMIT_WINDOW_SECONDS", 60
        )


class DevelopmentConfig(BaseConfig):
    """Local development configuration."""

    ENV_NAME: str = "development"

    def __init__(self) -> None:
        super().__init__()
        self.DEBUG = _env_bool("FLASK_DEBUG", True)
        self.SECRET_KEY = self.SECRET_KEY or secrets.token_hex(32)


class TestingConfig(BaseConfig):
    """Isolated configuration for automated pytest execution."""

    ENV_NAME: str = "testing"
    TESTING: bool = True
    DEBUG: bool = False
    PROPAGATE_EXCEPTIONS: bool = False
    WTF_CSRF_ENABLED: bool = True
    LOG_TO_FILE: bool = False

    def __init__(self) -> None:
        super().__init__()
        self.SECRET_KEY = os.environ.get("TEST_SECRET_KEY") or secrets.token_hex(32)
        self.SQLALCHEMY_DATABASE_URI = os.environ.get(
            "TEST_DATABASE_URL", "sqlite:///:memory:"
        )
        self.SQLALCHEMY_ENGINE_OPTIONS = _build_engine_options(
            self.SQLALCHEMY_DATABASE_URI
        )
        self.SESSION_COOKIE_SECURE = False
        self.MIN_FORM_FILL_SECONDS = 0
        self.ENQUIRY_RATE_LIMIT_MAX = 100
        self.ADMIN_LOGIN_RATE_LIMIT_MAX = 100
        self.AUTO_EXTRACT_VIDEO_THUMBNAILS = False


class ProductionConfig(BaseConfig):
    """Hardened production configuration."""

    ENV_NAME: str = "production"
    DEBUG: bool = False
    TESTING: bool = False
    PROPAGATE_EXCEPTIONS: bool = False

    def __init__(self) -> None:
        super().__init__()
        self.SESSION_COOKIE_SECURE = _env_bool("SESSION_COOKIE_SECURE", True)
        self.SESSION_COOKIE_HTTPONLY = _env_bool("SESSION_COOKIE_HTTPONLY", True)
        self.LOG_TO_FILE = _env_bool("LOG_TO_FILE", False)


CONFIG_MAP: dict[str, type[BaseConfig]] = {
    "development": DevelopmentConfig,
    "testing": TestingConfig,
    "production": ProductionConfig,
}


def get_config(config_name: str | None = None) -> BaseConfig:
    """Return an instantiated configuration object for the requested environment."""
    env = (config_name or os.environ.get("FLASK_ENV") or "development").strip().lower()
    if env not in CONFIG_MAP:
        valid = ", ".join(sorted(CONFIG_MAP))
        raise RuntimeError(f"Unsupported configuration environment '{env}'. Expected one of: {valid}.")
    if env != "testing":
        load_project_dotenv()
    return CONFIG_MAP[env]()


def validate_runtime_config(app: Flask) -> None:
    """Validate mandatory security and filesystem invariants at application startup."""
    upload_path = Path(app.config["UPLOAD_FOLDER"]).resolve()
    static_path = Path(app.static_folder).resolve() if app.static_folder else None

    if upload_path == BASE_DIR.resolve():
        raise RuntimeError("UPLOAD_FOLDER cannot point to the project root directory.")

    if static_path is not None and (
        upload_path == static_path or static_path in upload_path.parents
    ):
        raise RuntimeError("UPLOAD_FOLDER must not be placed inside the static directory.")

    max_len = app.config.get("MAX_CONTENT_LENGTH")
    if not isinstance(max_len, int) or max_len <= 0:
        raise RuntimeError("MAX_CONTENT_LENGTH must be a positive integer.")

    samesite = app.config.get("SESSION_COOKIE_SAMESITE")
    if samesite not in {"Lax", "Strict", "None"}:
        raise RuntimeError("SESSION_COOKIE_SAMESITE must be 'Lax', 'Strict', or 'None'.")

    if app.config.get("ENV_NAME") == "production":
        if app.debug or app.testing:
            raise RuntimeError("DEBUG and TESTING must be disabled in production.")

        secret_key = app.config.get("SECRET_KEY", "")
        if (
            not isinstance(secret_key, str)
            or len(secret_key) < 32
            or any(marker in secret_key.lower() for marker in _PLACEHOLDER_SECRET_MARKERS)
        ):
            raise RuntimeError(
                "Production SECRET_KEY must be a non-placeholder string of at least 32 characters."
            )

        if not app.config.get("SESSION_COOKIE_HTTPONLY", False):
            raise RuntimeError("SESSION_COOKIE_HTTPONLY must be enabled in production.")

        if not app.config.get("SESSION_COOKIE_SECURE", False):
            raise RuntimeError("SESSION_COOKIE_SECURE must be enabled in production.")

        db_uri = str(app.config.get("SQLALCHEMY_DATABASE_URI") or "").strip()
        if not db_uri:
            raise RuntimeError(
                "Production DATABASE_URL must be configured (PostgreSQL / Neon). "
                "Silent fallback to SQLite is disabled in production."
            )

        if db_uri.startswith("sqlite:") and not app.config.get(
            "ALLOW_SQLITE_IN_PRODUCTION", False
        ):
            raise RuntimeError(
                "SQLite is NOT allowed in production because Render Free has an ephemeral filesystem. "
                "Set DATABASE_URL to your Neon PostgreSQL connection string (postgresql://...)."
            )

        if app.config.get("REQUIRE_CLOUDINARY_IN_PRODUCTION", True):
            has_cloudinary_url = bool(app.config.get("CLOUDINARY_URL"))
            has_cloudinary_keys = bool(
                app.config.get("CLOUDINARY_CLOUD_NAME")
                and app.config.get("CLOUDINARY_API_KEY")
                and app.config.get("CLOUDINARY_API_SECRET")
            )
            if not (has_cloudinary_url or has_cloudinary_keys):
                raise RuntimeError(
                    "Cloudinary credentials must be configured in production for persistent media storage. "
                    "Set CLOUDINARY_CLOUD_NAME, CLOUDINARY_API_KEY, and CLOUDINARY_API_SECRET "
                    "(or CLOUDINARY_URL), or set REQUIRE_CLOUDINARY_IN_PRODUCTION=false only if using "
                    "another persistent storage backend."
                )
