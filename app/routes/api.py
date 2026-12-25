"""API blueprint foundation."""

from __future__ import annotations

from flask import Blueprint, jsonify

from app.services import check_database_health

api_bp = Blueprint("api", __name__, url_prefix="/api")


@api_bp.get("/status")
def status():
    """Return minimal API readiness metadata."""
    return jsonify({"module": "api", "status": "foundation_ready"}), 200


@api_bp.get("/health")
def health():
    """JSON health endpoint sharing database connectivity verification."""
    db_ok, db_state = check_database_health()
    status_code = 200 if db_ok else 503
    return (
        jsonify(
            {
                "status": "ok" if db_ok else "degraded",
                "database": db_state,
            }
        ),
        status_code,
    )
