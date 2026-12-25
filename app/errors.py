"""Centralized HTTP and exception error handlers."""

from __future__ import annotations

from typing import TYPE_CHECKING

from flask import current_app, jsonify, render_template, request
from flask_wtf.csrf import CSRFError
from werkzeug.exceptions import HTTPException

from app.extensions import DatabaseUnavailableError
from app.services.i18n import translate

if TYPE_CHECKING:
    from flask import Flask, Response


def _wants_json_response() -> bool:
    """Determine whether the client prefers a JSON error payload."""
    if request.path.startswith("/api/"):
        return True
    best = request.accept_mimetypes.best_match(["application/json", "text/html"])
    return (
        best == "application/json"
        and request.accept_mimetypes[best] > request.accept_mimetypes["text/html"]
    )


def _error_response(
    status_code: int, title: str, message: str
) -> tuple[Response | str, int]:
    """Return a sanitized JSON or HTML error response without leaking internals."""
    if _wants_json_response():
        return (
            jsonify(
                {
                    "error": title,
                    "status": status_code,
                    "message": message,
                }
            ),
            status_code,
        )
    return (
        render_template(
            "errors/error.html",
            status_code=status_code,
            title=title,
            message=message,
        ),
        status_code,
    )


def register_error_handlers(app: Flask) -> None:
    """Register centralized handlers for expected HTTP and unexpected errors."""

    @app.errorhandler(CSRFError)
    def handle_csrf_error(_error: CSRFError):
        current_app.logger.warning(
            "CSRF validation failed on %s %s", request.method, request.path
        )
        return _error_response(
            400,
            translate("errors.400_title"),
            translate("errors.400_message"),
        )

    @app.errorhandler(400)
    def handle_bad_request(_error: HTTPException):
        return _error_response(
            400,
            translate("errors.400_title"),
            translate("errors.400_message"),
        )

    @app.errorhandler(403)
    def handle_forbidden(_error: HTTPException):
        current_app.logger.warning(
            "Forbidden access attempted on %s %s", request.method, request.path
        )
        return _error_response(
            403,
            translate("errors.403_title"),
            translate("errors.403_message"),
        )

    @app.errorhandler(404)
    def handle_not_found(_error: HTTPException):
        return _error_response(
            404,
            translate("errors.404_title"),
            translate("errors.404_message"),
        )

    @app.errorhandler(413)
    def handle_request_too_large(_error: HTTPException):
        current_app.logger.warning(
            "Request payload exceeded size limit on %s %s",
            request.method,
            request.path,
        )
        return _error_response(
            413,
            translate("errors.413_title"),
            translate("errors.413_message"),
        )

    @app.errorhandler(429)
    def handle_too_many_requests(_error: HTTPException):
        current_app.logger.warning(
            "Rate limit exceeded on %s %s", request.method, request.path
        )
        return _error_response(
            429,
            translate("errors.429_title"),
            translate("errors.429_message"),
        )

    @app.errorhandler(DatabaseUnavailableError)
    def handle_database_unavailable(error: DatabaseUnavailableError):
        current_app.logger.error(
            "Database unavailable while handling %s %s: %s",
            request.method,
            request.path,
            error,
        )
        body, code = _error_response(
            503,
            "Service Temporarily Unavailable",
            "Our database is temporarily unavailable. Please wait a few seconds and refresh the page. Your published posts have not been deleted.",
        )
        from flask import make_response

        resp = make_response(body, code)
        resp.headers["Retry-After"] = "5"
        return resp

    @app.errorhandler(500)
    def handle_internal_error(error: Exception):
        current_app.logger.exception("Internal server error: %s", type(error).__name__)
        return _error_response(
            500,
            translate("errors.500_title"),
            translate("errors.500_message"),
        )

    @app.errorhandler(Exception)
    def handle_unexpected_exception(error: Exception):
        if isinstance(error, HTTPException):
            return error
        current_app.logger.exception(
            "Unhandled application exception: %s", type(error).__name__
        )
        return _error_response(
            500,
            translate("errors.500_title"),
            translate("errors.500_message"),
        )
