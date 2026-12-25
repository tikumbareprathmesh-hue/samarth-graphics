"""Centralized application logging with sensitive-data redaction."""

from __future__ import annotations

import logging
import re
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import TYPE_CHECKING

from flask.logging import default_handler

if TYPE_CHECKING:
    from flask import Flask

_HANDLER_TAG = "_samarth_managed"

_SENSITIVE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"(?i)(secret_key|password|passwd|pwd|mail_password|smtp_password|smtp_pass|csrf_token|token|authorization|api_secret|cloudinary_api_secret|cloudinary_url|database_url)\s*[:=]\s*([^\s,;'\"]+)"
        ),
        r"\1=[REDACTED]",
    ),
    (
        re.compile(r"(?i)(bearer)\s+[a-z0-9\-._~+/]+=*"),
        r"\1 [REDACTED]",
    ),
)


class SensitiveDataFilter(logging.Filter):
    """Scrub secrets, passwords, and tokens before log emission."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        scrubbed = message
        for pattern, replacement in _SENSITIVE_PATTERNS:
            scrubbed = pattern.sub(replacement, scrubbed)

        if scrubbed != message:
            record.msg = scrubbed
            record.args = ()
        return True


def configure_logging(app: Flask) -> None:
    """Configure UTC console and rotating file logging without duplicate handlers."""
    level_name = app.config.get("LOG_LEVEL", "INFO")
    level = getattr(logging, level_name, logging.INFO)

    formatter = logging.Formatter(
        fmt="%(asctime)sZ | %(levelname)s | %(name)s | %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S",
    )
    formatter.converter = time.gmtime

    redaction_filter = SensitiveDataFilter()

    target_loggers = [app.logger, logging.getLogger("app")]
    for target in target_loggers:
        target.setLevel(level)
        if default_handler in target.handlers:
            target.removeHandler(default_handler)
        # Remove previously attached Samarth-managed handlers on re-initialization
        for existing in list(target.handlers):
            if getattr(existing, _HANDLER_TAG, False):
                existing.close()
                target.removeHandler(existing)

    app.logger.propagate = False

    console_handler = logging.StreamHandler()
    console_handler.setLevel(level)
    console_handler.setFormatter(formatter)
    console_handler.addFilter(redaction_filter)
    setattr(console_handler, _HANDLER_TAG, True)
    app.logger.addHandler(console_handler)

    if app.config.get("LOG_TO_FILE", True):
        log_dir = Path(app.config["LOG_DIR"])
        log_dir.mkdir(parents=True, exist_ok=True)
        log_file = log_dir / "samarth.log"

        file_handler = RotatingFileHandler(
            filename=str(log_file),
            maxBytes=5 * 1024 * 1024,
            backupCount=5,
            encoding="utf-8",
        )
        file_handler.setLevel(level)
        file_handler.setFormatter(formatter)
        file_handler.addFilter(redaction_filter)
        setattr(file_handler, _HANDLER_TAG, True)
        app.logger.addHandler(file_handler)
