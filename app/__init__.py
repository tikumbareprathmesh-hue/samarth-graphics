"""Samarth Graphics Flask application factory."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from flask import Flask
from werkzeug.middleware.proxy_fix import ProxyFix

from app.cli import register_cli_commands
from app.config import get_config, validate_runtime_config
from app.errors import register_error_handlers
from app.extensions import csrf, db, migrate, register_sqlite_pragmas
from app.logging_config import configure_logging
from app.routes import register_blueprints
from app.security import register_security_headers
from app.services.i18n import register_i18n_hooks


def create_app(
    config_name: str | None = None,
    config_overrides: dict[str, Any] | None = None,
) -> Flask:
    """Create and configure a Flask application instance."""
    flask_app = Flask(__name__, instance_relative_config=True)

    config_obj = get_config(config_name)
    flask_app.config.from_object(config_obj)
    if config_overrides:
        flask_app.config.update(config_overrides)

    validate_runtime_config(flask_app)

    if flask_app.config.get("ENV_NAME") == "production" or flask_app.config.get(
        "ENABLE_PROXY_FIX", False
    ):
        flask_app.wsgi_app = ProxyFix(
            flask_app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1
        )  # type: ignore[method-assign]

    Path(flask_app.instance_path).mkdir(parents=True, exist_ok=True)
    Path(flask_app.config["UPLOAD_FOLDER"]).mkdir(parents=True, exist_ok=True)

    configure_logging(flask_app)

    # Ensure model metadata is registered prior to initializing SQLAlchemy and Migrate.
    from app import models  # noqa: F401

    db.init_app(flask_app)
    migrate.init_app(flask_app, db, render_as_batch=True)
    csrf.init_app(flask_app)

    register_sqlite_pragmas(flask_app)
    register_i18n_hooks(flask_app)
    register_security_headers(flask_app)
    register_error_handlers(flask_app)
    register_blueprints(flask_app)
    register_cli_commands(flask_app)

    flask_app.logger.info(
        "Application initialized in '%s' mode.",
        flask_app.config.get("ENV_NAME", "unknown"),
    )
    return flask_app
