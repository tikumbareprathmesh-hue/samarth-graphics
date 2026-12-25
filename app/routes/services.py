"""Services catalog and detail routes with bilingual prefix support."""

from __future__ import annotations

from flask import Blueprint, abort, render_template, request

from app.services.i18n import get_active_language, set_active_language
from app.services.public_catalog import (
    get_active_service_categories,
    get_active_service_detail,
    get_paginated_services,
)

services_bp = Blueprint("services", __name__)


@services_bp.get("/services/")
@services_bp.get("/<any(en, mr):lang_code>/services/")
def index(lang_code: str | None = None):
    """Render searchable, category-filtered, paginated Services catalog."""
    if lang_code:
        set_active_language(lang_code, persist=True)
    lang = get_active_language()

    active_category = (request.args.get("category") or "").strip().lower() or None
    active_domain = (request.args.get("domain") or "").strip().lower() or None
    if active_domain not in ("general", "banner", "bailgada_video"):
        active_domain = None
    search_query = (request.args.get("q") or "").strip()
    page = request.args.get("page", default=1, type=int)

    categories = get_active_service_categories(lang, service_domain=active_domain)
    services, pagination = get_paginated_services(
        lang,
        category_slug=active_category,
        service_domain=active_domain,
        search=search_query,
        page=page,
        per_page=9,
    )
    return (
        render_template(
            "public/services.html",
            services=services,
            categories=categories,
            active_category=active_category,
            active_domain=active_domain,
            search_query=search_query,
            pagination=pagination,
        ),
        200,
    )


@services_bp.get("/services/<slug>")
@services_bp.get("/<any(en, mr):lang_code>/services/<slug>")
def detail(slug: str, lang_code: str | None = None):
    """Render active service detail view or 404 when inactive/missing."""
    if lang_code:
        set_active_language(lang_code, persist=True)
    lang = get_active_language()

    service, related_services = get_active_service_detail(slug, lang)
    if service is None:
        abort(404)

    return (
        render_template(
            "public/service_detail.html",
            service=service,
            related_services=related_services,
        ),
        200,
    )
