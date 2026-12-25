"""Centralized blueprint registration."""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.routes.admin import admin_bp
from app.routes.api import api_bp
from app.routes.enquiries import enquiries_bp
from app.routes.main import main_bp
from app.routes.media import media_bp
from app.routes.portfolio import portfolio_bp
from app.routes.seo import seo_bp
from app.routes.services import services_bp

if TYPE_CHECKING:
    from flask import Flask


def register_blueprints(app: Flask) -> None:
    """Register all modular application blueprints."""
    for blueprint in (
        main_bp,
        services_bp,
        portfolio_bp,
        enquiries_bp,
        media_bp,
        seo_bp,
        admin_bp,
        api_bp,
    ):
        app.register_blueprint(blueprint)
