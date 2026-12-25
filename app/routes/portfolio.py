"""Portfolio gallery and project detail routes with bilingual prefix support."""

from __future__ import annotations

import hashlib
import re
import secrets
import threading
import time
from collections import deque

from flask import Blueprint, abort, current_app, jsonify, make_response, render_template, request
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.models.portfolio import PortfolioCategory, PortfolioLike, PortfolioProject
from app.services.i18n import get_active_language, set_active_language
from app.services.public_catalog import (
    get_active_portfolio_categories,
    get_paginated_portfolio,
    get_paginated_videos,
    get_published_project_detail,
)

portfolio_bp = Blueprint("portfolio", __name__)
_VISITOR_COOKIE = "sg_visitor"
_VISITOR_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{40,60}$")
_LIKE_RATE_LOCK = threading.Lock()
_LIKE_RATE_BUCKETS: dict[str, deque[float]] = {}
_LIKE_RATE_LAST_CLEANUP = 0.0


def _visitor_identity() -> tuple[str, str | None]:
    """Return a hashed anonymous visitor key and a new cookie token when needed."""
    token = request.cookies.get(_VISITOR_COOKIE, "")
    if not _VISITOR_TOKEN_RE.fullmatch(token):
        token = secrets.token_urlsafe(32)
        new_token = token
    else:
        new_token = None
    return hashlib.sha256(token.encode("ascii")).hexdigest(), new_token


def _set_visitor_cookie(response, token: str | None):
    if token:
        response.set_cookie(
            _VISITOR_COOKIE,
            token,
            max_age=60 * 60 * 24 * 365,
            httponly=True,
            secure=bool(current_app.config.get("SESSION_COOKIE_SECURE")),
            samesite="Lax",
            path="/",
        )
    return response


def _published_project_or_404(project_id: int) -> PortfolioProject:
    project = (
        db.session.query(PortfolioProject)
        .join(PortfolioProject.category)
        .filter(
            PortfolioProject.id == project_id,
            PortfolioProject.deleted_at.is_(None),
            PortfolioProject.is_published.is_(True),
            PortfolioCategory.is_active.is_(True),
            PortfolioCategory.deleted_at.is_(None),
        )
        .first()
    )
    if project is None:
        abort(404)
    return project


def _check_like_rate_limit() -> bool:
    """Bound like changes per client IP in a short in-process sliding window."""
    global _LIKE_RATE_LAST_CLEANUP
    client_key = request.remote_addr or "unknown"
    max_requests = int(current_app.config.get("PORTFOLIO_LIKE_RATE_LIMIT_MAX", 40))
    window_seconds = int(
        current_app.config.get("PORTFOLIO_LIKE_RATE_LIMIT_WINDOW_SECONDS", 60)
    )
    now = time.monotonic()
    cutoff = now - window_seconds
    with _LIKE_RATE_LOCK:
        if now - _LIKE_RATE_LAST_CLEANUP >= window_seconds:
            for key, stale_bucket in list(_LIKE_RATE_BUCKETS.items()):
                while stale_bucket and stale_bucket[0] < cutoff:
                    stale_bucket.popleft()
                if not stale_bucket:
                    del _LIKE_RATE_BUCKETS[key]
            _LIKE_RATE_LAST_CLEANUP = now
        bucket = _LIKE_RATE_BUCKETS.setdefault(client_key, deque())
        while bucket and bucket[0] < cutoff:
            bucket.popleft()
        if len(bucket) >= max_requests:
            return False
        bucket.append(now)
    return True


@portfolio_bp.get("/portfolio/")
@portfolio_bp.get("/<any(en, mr):lang_code>/portfolio/")
def index(lang_code: str | None = None):
    """Render category-filtered, paginated published Portfolio archive."""
    if lang_code:
        set_active_language(lang_code, persist=True)
    lang = get_active_language()

    active_category = (request.args.get("category") or "").strip().lower() or None
    active_domain = (request.args.get("domain") or "").strip().lower() or None
    if active_domain not in ("general", "banner", "bailgada_video"):
        active_domain = None
    search_query = (request.args.get("q") or "").strip()
    page = request.args.get("page", default=1, type=int)

    categories = get_active_portfolio_categories(lang)
    projects, pagination = get_paginated_portfolio(
        lang,
        category_slug=active_category,
        portfolio_domain=active_domain,
        search=search_query,
        page=page,
        per_page=9,
    )
    response = make_response(
        render_template(
            "public/portfolio.html",
            projects=projects,
            categories=categories,
            active_category=active_category,
            active_domain=active_domain,
            search_query=search_query,
            pagination=pagination,
        )
    )
    if projects:
        _visitor_id, new_token = _visitor_identity()
        return _set_visitor_cookie(response, new_token)
    return response


@portfolio_bp.get("/api/posts/<int:project_id>/like-state")
def like_state(project_id: int):
    """Return the public like state without exposing a visitor identifier."""
    _published_project_or_404(project_id)
    visitor_id, new_token = _visitor_identity()
    liked = (
        db.session.query(PortfolioLike.id)
        .filter_by(project_id=project_id, visitor_identifier=visitor_id)
        .first()
        is not None
    )
    count = (
        db.session.query(PortfolioLike.id)
        .filter_by(project_id=project_id)
        .count()
    )
    response = make_response(jsonify({"liked": liked, "likes": count}))
    response.headers["Cache-Control"] = "no-store"
    return _set_visitor_cookie(response, new_token)


@portfolio_bp.post("/api/posts/<int:project_id>/like")
def update_like(project_id: int):
    """Idempotently like or unlike a published project for this anonymous visitor."""
    _published_project_or_404(project_id)
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict) or payload.get("liked") not in (True, False):
        return jsonify({"error": "A boolean liked value is required."}), 400
    if not _check_like_rate_limit():
        return jsonify({"error": "Too many like changes. Please try again shortly."}), 429

    visitor_id, new_token = _visitor_identity()
    existing = (
        db.session.query(PortfolioLike)
        .filter_by(project_id=project_id, visitor_identifier=visitor_id)
        .first()
    )
    try:
        if payload["liked"] and existing is None:
            db.session.add(
                PortfolioLike(
                    project_id=project_id,
                    visitor_identifier=visitor_id,
                )
            )
            db.session.commit()
        elif not payload["liked"] and existing is not None:
            db.session.delete(existing)
            db.session.commit()
    except IntegrityError:
        db.session.rollback()
        if not payload["liked"] or (
            db.session.query(PortfolioLike.id)
            .filter_by(project_id=project_id, visitor_identifier=visitor_id)
            .first()
            is None
        ):
            raise

    count = (
        db.session.query(PortfolioLike.id)
        .filter_by(project_id=project_id)
        .count()
    )
    response = make_response(jsonify({"liked": payload["liked"], "likes": count}))
    response.headers["Cache-Control"] = "no-store"
    return _set_visitor_cookie(response, new_token)


@portfolio_bp.get("/portfolio/<slug>")
@portfolio_bp.get("/<any(en, mr):lang_code>/portfolio/<slug>")
def detail(slug: str, lang_code: str | None = None):
    """Render published project details with gallery & related projects or 404."""
    if lang_code:
        set_active_language(lang_code, persist=True)
    lang = get_active_language()

    project, related_projects = get_published_project_detail(slug, lang)
    if project is None:
        abort(404)

    response = make_response(
        render_template(
            "public/portfolio_detail.html",
            project=project,
            related_projects=related_projects,
        )
    )
    _visitor_id, new_token = _visitor_identity()
    return _set_visitor_cookie(response, new_token)


@portfolio_bp.get("/videos/")
@portfolio_bp.get("/<any(en, mr):lang_code>/videos/")
def videos(lang_code: str | None = None):
    """Render the dedicated Video Gallery page."""
    if lang_code:
        set_active_language(lang_code, persist=True)
    lang = get_active_language()
    page = request.args.get("page", default=1, type=int)
    video_items, pagination = get_paginated_videos(
        lang, page=page, per_page=9, include_unavailable=True
    )
    response = make_response(
        render_template(
            "public/videos.html",
            videos=video_items,
            pagination=pagination,
        )
    )
    if video_items:
        _visitor_id, new_token = _visitor_identity()
        return _set_visitor_cookie(response, new_token)
    return response
