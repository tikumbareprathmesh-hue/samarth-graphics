"""Read-only public catalog, portfolio, media verification, and CMS query helpers."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote

from flask import current_app, url_for
from sqlalchemy import func, or_
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import selectinload

from app.extensions import DatabaseUnavailableError, db
from app.models.content import ContentTranslation, SiteSetting, WebsiteContent
from app.models.portfolio import (
    PortfolioCategory,
    PortfolioLike,
    PortfolioMedia,
    PortfolioProject,
    PortfolioTranslation,
)
from app.models.service import SERVICE_DOMAINS, Service, ServiceCategory, ServiceTranslation
from app.services.i18n import DEFAULT_LANGUAGE, normalize_language
from app.services.media_service import (
    resolve_catalog_storage_paths,
    resolve_showcase_video_path,
    safe_read_mime_for_showcase_video,
)


@dataclass(frozen=True)
class PaginationInfo:
    """Simple pagination metadata for catalog listings."""

    page: int
    per_page: int
    total: int
    pages: int
    has_prev: bool
    has_next: bool
    prev_page: int | None
    next_page: int | None


def _handle_catalog_db_error(operation: str, exc: SQLAlchemyError) -> None:
    """Rollback aborted PostgreSQL transactions, log clearly, and fail loudly with 503."""
    try:
        db.session.rollback()
    except SQLAlchemyError:
        pass
    try:
        current_app.logger.error(
            "Public catalog query failed during %s: %s",
            operation,
            exc.__class__.__name__,
            exc_info=True,
        )
    except RuntimeError:
        pass
    raise DatabaseUnavailableError(
        f"Database query failed during {operation} ({exc.__class__.__name__})."
    ) from exc


def resolve_public_media_url(
    image_path: str | None, *, cloudinary_url: str | None = None
) -> str | None:
    """Return a Cloudinary URL, controlled media URL, or static URL."""
    from app.services.cloudinary_storage import is_valid_cloudinary_url

    if is_valid_cloudinary_url(cloudinary_url):
        return str(cloudinary_url).strip()

    if not image_path or not isinstance(image_path, str):
        return None

    cleaned = image_path.strip().replace("\\", "/")
    if is_valid_cloudinary_url(cleaned):
        return cleaned
    if not cleaned or ".." in cleaned or cleaned.startswith(("http://", "https://", "//")):
        return None

    if cleaned.startswith("catalog/"):
        resolved = resolve_catalog_storage_paths(cleaned)
        if resolved is None:
            return None
        display_path, _thumb_path, _orig_path = resolved
        from app.services.object_storage import object_storage_enabled

        if not display_path.is_file() and not object_storage_enabled():
            return None
        _, bucket, filename = cleaned.split("/", 2)
        return url_for("media.catalog_image", bucket=bucket, filename=filename)

    if cleaned.startswith("/static/"):
        rel = cleaned[len("/static/") :]
    elif cleaned.startswith("static/"):
        rel = cleaned[len("static/") :]
    else:
        rel = cleaned.lstrip("/")

    if not rel or not current_app.static_folder:
        return None

    static_root = Path(current_app.static_folder).resolve()
    candidate = (static_root / rel).resolve()
    if not candidate.is_relative_to(static_root) or not candidate.is_file():
        return None

    return url_for("static", filename=rel)


def resolve_public_thumbnail_url(
    image_path: str | None, *, cloudinary_url: str | None = None
) -> str | None:
    """Return verified thumbnail URL for Cloudinary or local catalog images."""
    from app.services.cloudinary_storage import (
        build_cloudinary_thumbnail_url,
        is_valid_cloudinary_url,
    )

    if is_valid_cloudinary_url(cloudinary_url):
        return build_cloudinary_thumbnail_url(cloudinary_url) or str(cloudinary_url).strip()

    if not image_path or not isinstance(image_path, str):
        return None
    cleaned = image_path.strip().replace("\\", "/")
    if is_valid_cloudinary_url(cleaned):
        return build_cloudinary_thumbnail_url(cleaned) or cleaned
    if cleaned.startswith("catalog/"):
        resolved = resolve_catalog_storage_paths(cleaned)
        if resolved is None:
            return None
        _display_path, thumb_path, _orig_path = resolved
        from app.services.object_storage import object_storage_enabled

        if not thumb_path.is_file() and not object_storage_enabled():
            return resolve_public_media_url(image_path)
        _, bucket, _filename = cleaned.split("/", 2)
        return url_for("media.catalog_image", bucket=bucket, filename=thumb_path.name)
    return resolve_public_media_url(image_path)


def resolve_public_video_url(
    video_media_path: str | None, *, cloudinary_url: str | None = None
) -> str | None:
    """Return a Cloudinary video URL or controlled media URL for showcase videos."""
    from app.services.cloudinary_storage import is_valid_cloudinary_url

    if is_valid_cloudinary_url(cloudinary_url):
        return str(cloudinary_url).strip()
    if is_valid_cloudinary_url(video_media_path):
        return str(video_media_path).strip()

    resolved = resolve_showcase_video_path(video_media_path)
    from app.services.object_storage import object_storage_enabled

    if resolved is None or (not resolved.is_file() and not object_storage_enabled()):
        return None
    filename = resolved.name
    return url_for("media.catalog_showcase_video", filename=filename)


def resolve_public_video_mime_type(
    video_media_path: str | None, *, cloudinary_url: str | None = None
) -> str | None:
    """Return browser-compatible HTML5 <source> MIME type for MP4/WebM showcase videos."""
    from app.services.cloudinary_storage import is_valid_cloudinary_url

    if is_valid_cloudinary_url(cloudinary_url):
        lower = str(cloudinary_url).lower().split("?", 1)[0]
        if lower.endswith(".webm"):
            return "video/webm"
        return "video/mp4"

    resolved = resolve_showcase_video_path(video_media_path)
    from app.services.object_storage import object_storage_enabled

    if resolved is None or (not resolved.is_file() and not object_storage_enabled()):
        return None
    mime = safe_read_mime_for_showcase_video(resolved.name)
    # Omit video/quicktime on <source> so Chromium/mobile browsers sniff H.264 MOV streams cleanly.
    if mime in {"video/mp4", "video/webm"}:
        return mime
    return None


def _paginate_query(query, page: int, per_page: int) -> tuple[list[Any], PaginationInfo]:
    """Paginate an ordered SQLAlchemy query safely."""
    safe_page = max(1, int(page or 1))
    safe_per_page = max(1, min(50, int(per_page or 9)))
    total = query.count()
    pages = max(1, math.ceil(total / safe_per_page)) if total else 1
    if safe_page > pages:
        safe_page = pages

    items = (
        query.offset((safe_page - 1) * safe_per_page)
        .limit(safe_per_page)
        .all()
    )
    info = PaginationInfo(
        page=safe_page,
        per_page=safe_per_page,
        total=total,
        pages=pages,
        has_prev=safe_page > 1,
        has_next=safe_page < pages,
        prev_page=safe_page - 1 if safe_page > 1 else None,
        next_page=safe_page + 1 if safe_page < pages else None,
    )
    return items, info


def _present_service(service: Service, lang: str) -> dict[str, Any]:
    """Serialize a Service into a safe view dictionary with verified image URL."""
    tr = service.get_translation(lang, fallback=DEFAULT_LANGUAGE)
    title = tr.title if tr else service.slug.replace("-", " ").title()
    description = tr.description if tr else ""
    short_description = (
        tr.short_description if tr and tr.short_description else description
    )
    return {
        "id": service.id,
        "slug": service.slug,
        "title": title,
        "short_description": short_description,
        "description": description,
        "seo_title": (tr.seo_title if tr and tr.seo_title else title),
        "seo_description": (
            tr.seo_description if tr and tr.seo_description else short_description[:160]
        ),
        "category_id": service.category_id,
        "category_slug": service.category.slug if service.category else None,
        "category_name": (
            service.category.get_localized_name(lang) if service.category else ""
        ),
        "service_domain": service.service_domain or "general",
        "pricing_mode": service.pricing_mode or "starting_from",
        "estimated_turnaround": service.estimated_turnaround,
        "image_url": resolve_public_media_url(
            service.image_path, cloudinary_url=service.cloudinary_url
        ),
        "thumb_url": resolve_public_thumbnail_url(
            service.image_path, cloudinary_url=service.cloudinary_url
        ),
        "image_alt": service.get_localized_image_alt(lang),
        "starting_price": service.starting_price,
        "is_featured": service.is_featured,
    }


def _present_media(media: PortfolioMedia, lang: str) -> dict[str, Any] | None:
    """Serialize a PortfolioMedia row when its Cloudinary or local image resolves."""
    url = resolve_public_media_url(
        media.image_path, cloudinary_url=media.cloudinary_url
    )
    if not url:
        return None
    return {
        "id": media.id,
        "url": url,
        "thumb_url": resolve_public_thumbnail_url(
            media.image_path, cloudinary_url=media.cloudinary_url
        )
        or url,
        "alt": media.get_alt_text(lang),
        "width": media.width,
        "height": media.height,
        "is_cover": media.is_cover,
    }


def _present_project(
    project: PortfolioProject, lang: str, *, likes_count: int = 0
) -> dict[str, Any]:
    """Serialize a PortfolioProject into a safe view dictionary with valid images."""
    tr = project.get_translation(lang, fallback=DEFAULT_LANGUAGE)
    title = tr.title if tr else project.slug.replace("-", " ").title()
    description = tr.description if tr else ""
    short_description = (
        tr.short_description if tr and tr.short_description else description
    )
    valid_media = [
        item
        for item in (_present_media(m, lang) for m in project.media_items)
        if item is not None
    ]
    cover = next((m for m in valid_media if m["is_cover"]), None) or (
        valid_media[0] if valid_media else None
    )
    video_url = resolve_public_video_url(
        project.video_media_path, cloudinary_url=project.video_cloudinary_url
    )
    video_mime_type = resolve_public_video_mime_type(
        project.video_media_path, cloudinary_url=project.video_cloudinary_url
    )
    is_video_post = bool(
        project.video_media_path
        or project.video_cloudinary_url
        or project.external_embed_url
        or project.portfolio_domain == "bailgada_video"
    )
    video_unavailable = bool(
        is_video_post and not video_url and not project.external_embed_url
    )
    fallback_poster_url = (
        resolve_public_media_url("static/images/bailgada.jpg")
        if is_video_post and cover is None
        else None
    )
    return {
        "id": project.id,
        "slug": project.slug,
        "title": title,
        "short_description": short_description,
        "description": description,
        "seo_title": (tr.seo_title if tr and tr.seo_title else title),
        "seo_description": (
            tr.seo_description if tr and tr.seo_description else short_description[:160]
        ),
        "category_slug": project.category.slug if project.category else None,
        "category_name": (
            project.category.get_localized_name(lang) if project.category else ""
        ),
        "portfolio_domain": project.portfolio_domain or "general",
        "tags": [tag.strip() for tag in (project.tags or "").split(",") if tag.strip()],
        "likes_count": likes_count,
        "dimensions_label": project.dimensions_label,
        "event_name": project.event_name,
        "event_location": project.event_location,
        "video_url": video_url,
        "video_mime_type": video_mime_type,
        "external_embed_url": project.external_embed_url,
        "is_video_post": is_video_post,
        "video_unavailable": video_unavailable,
        "video_poster_url": (
            cover["url"] if (is_video_post and cover) else fallback_poster_url
        ),
        "video_thumb_url": (
            cover["thumb_url"] if (is_video_post and cover) else fallback_poster_url
        ),
        "client_showcase_consent": bool(project.client_showcase_consent),
        "completion_date": project.completion_date,
        "is_featured": project.is_featured,
        "cover_media": cover,
        "media_items": valid_media,
    }


def _present_projects(
    projects: list[PortfolioProject], lang: str
) -> list[dict[str, Any]]:
    """Present projects with one grouped like-count query instead of per-card queries."""
    if not projects:
        return []
    counts = dict(
        db.session.query(PortfolioLike.project_id, func.count(PortfolioLike.id))
        .filter(PortfolioLike.project_id.in_([project.id for project in projects]))
        .group_by(PortfolioLike.project_id)
        .all()
    )
    return [
        _present_project(project, lang, likes_count=int(counts.get(project.id, 0)))
        for project in projects
    ]


def get_active_service_categories(
    lang: str, *, service_domain: str | None = None
) -> list[dict[str, Any]]:
    """Return active non-deleted service categories ordered for filtering."""
    active_lang = normalize_language(lang) or DEFAULT_LANGUAGE
    try:
        query = db.session.query(ServiceCategory).filter(
            ServiceCategory.is_active.is_(True),
            ServiceCategory.deleted_at.is_(None),
        )
        if service_domain and service_domain in SERVICE_DOMAINS:
            query = query.filter(ServiceCategory.service_domain == service_domain)
        cats = query.order_by(
            ServiceCategory.display_order.asc(), ServiceCategory.id.asc()
        ).all()
        return [
            {
                "id": cat.id,
                "slug": cat.slug,
                "name": cat.get_localized_name(active_lang),
                "service_domain": cat.service_domain,
                "parent_category_id": cat.parent_category_id,
            }
            for cat in cats
        ]
    except SQLAlchemyError as exc:
        _handle_catalog_db_error("catalog_query", exc)
        return []


def get_all_active_services(lang: str, limit: int = 24) -> list[dict[str, Any]]:
    """Return all active non-deleted services ordered cleanly for Homepage and showcase grids."""
    active_lang = normalize_language(lang) or DEFAULT_LANGUAGE
    try:
        rows = (
            db.session.query(Service)
            .join(ServiceCategory)
            .options(
                selectinload(Service.category),
                selectinload(Service.translations),
            )
            .filter(
                Service.is_active.is_(True),
                Service.deleted_at.is_(None),
                ServiceCategory.is_active.is_(True),
                ServiceCategory.deleted_at.is_(None),
            )
            .order_by(Service.display_order.asc(), Service.id.asc())
            .limit(limit)
            .all()
        )
        return [_present_service(svc, active_lang) for svc in rows]
    except SQLAlchemyError as exc:
        _handle_catalog_db_error("catalog_query", exc)
        return []


def build_service_whatsapp_url(
    service_title: str | None,
    business_settings: dict[str, Any] | None,
    lang: str = "en",
) -> str | None:
    """Construct a prefilled click-to-chat WhatsApp enquiry URL when WhatsApp is configured."""
    if not business_settings:
        return None
    digits = business_settings.get("whatsapp_digits")
    if not digits:
        return None
    subject = (service_title or "").strip()
    if lang == "mr":
        msg = (
            f"नमस्कार समर्थ ग्राफिक्स, मला '{subject}' या सेवेबद्दल माहिती हवी आहे."
            if subject
            else "नमस्कार समर्थ ग्राफिक्स, मला आपल्या सेवांबद्दल माहिती हवी आहे."
        )
    else:
        msg = (
            f"Hello Samarth Graphics, I would like to enquire about {subject}."
            if subject
            else "Hello Samarth Graphics, I would like to enquire about your services."
        )
    return f"https://wa.me/{digits}?text={quote(msg)}"


def get_featured_services(lang: str, limit: int = 6) -> list[dict[str, Any]]:
    """Return active featured services for Homepage preview."""
    active_lang = normalize_language(lang) or DEFAULT_LANGUAGE
    try:
        rows = (
            db.session.query(Service)
            .join(ServiceCategory)
            .options(
                selectinload(Service.category),
                selectinload(Service.translations),
            )
            .filter(
                Service.is_active.is_(True),
                Service.is_featured.is_(True),
                Service.deleted_at.is_(None),
                ServiceCategory.is_active.is_(True),
                ServiceCategory.deleted_at.is_(None),
            )
            .order_by(Service.display_order.asc(), Service.id.asc())
            .limit(limit)
            .all()
        )
        return [_present_service(svc, active_lang) for svc in rows]
    except SQLAlchemyError as exc:
        _handle_catalog_db_error("catalog_query", exc)
        return []


def get_all_active_service_choices(lang: str) -> list[dict[str, str]]:
    """Return all active services formatted for Request-a-Quote dropdowns."""
    active_lang = normalize_language(lang) or DEFAULT_LANGUAGE
    try:
        rows = (
            db.session.query(Service)
            .join(ServiceCategory)
            .options(selectinload(Service.translations))
            .filter(
                Service.is_active.is_(True),
                Service.deleted_at.is_(None),
                ServiceCategory.is_active.is_(True),
                ServiceCategory.deleted_at.is_(None),
            )
            .order_by(Service.display_order.asc(), Service.id.asc())
            .all()
        )
        return [
            {
                "slug": svc.slug,
                "title": (
                    svc.get_translation(active_lang, fallback=DEFAULT_LANGUAGE).title
                    if svc.get_translation(active_lang, fallback=DEFAULT_LANGUAGE)
                    else svc.slug.replace("-", " ").title()
                ),
            }
            for svc in rows
        ]
    except SQLAlchemyError as exc:
        _handle_catalog_db_error("catalog_query", exc)
        return []


def get_paginated_services(
    lang: str,
    *,
    category_slug: str | None = None,
    service_domain: str | None = None,
    search: str | None = None,
    page: int = 1,
    per_page: int = 9,
) -> tuple[list[dict[str, Any]], PaginationInfo]:
    """Filter and paginate active services cleanly."""
    active_lang = normalize_language(lang) or DEFAULT_LANGUAGE
    try:
        query = (
            db.session.query(Service)
            .join(ServiceCategory)
            .options(
                selectinload(Service.category),
                selectinload(Service.translations),
            )
            .filter(
                Service.is_active.is_(True),
                Service.deleted_at.is_(None),
                ServiceCategory.is_active.is_(True),
                ServiceCategory.deleted_at.is_(None),
            )
        )
        if category_slug:
            query = query.filter(ServiceCategory.slug == category_slug.strip().lower())
        if service_domain and service_domain in SERVICE_DOMAINS:
            query = query.filter(Service.service_domain == service_domain)

        if search and search.strip():
            term = f"%{search.strip()}%"
            matching_ids = (
                db.session.query(ServiceTranslation.service_id)
                .filter(
                    or_(
                        ServiceTranslation.title.ilike(term),
                        ServiceTranslation.short_description.ilike(term),
                        ServiceTranslation.description.ilike(term),
                    )
                )
            )
            query = query.filter(Service.id.in_(matching_ids))

        query = query.order_by(
            Service.is_featured.desc(),
            Service.display_order.asc(),
            Service.id.asc(),
        )
        items, pagination = _paginate_query(query, page, per_page)
        return [_present_service(svc, active_lang) for svc in items], pagination
    except SQLAlchemyError as exc:
        _handle_catalog_db_error("catalog_paginated_query", exc)
        empty_page = PaginationInfo(1, per_page, 0, 1, False, False, None, None)
        return [], empty_page


def get_active_service_detail(slug: str, lang: str) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """Fetch a single active service by slug and up to 3 related active services."""
    active_lang = normalize_language(lang) or DEFAULT_LANGUAGE
    try:
        svc = (
            db.session.query(Service)
            .join(ServiceCategory)
            .options(
                selectinload(Service.category),
                selectinload(Service.translations),
            )
            .filter(
                Service.slug == slug,
                Service.is_active.is_(True),
                Service.deleted_at.is_(None),
                ServiceCategory.is_active.is_(True),
                ServiceCategory.deleted_at.is_(None),
            )
            .first()
        )
        if svc is None:
            return None, []

        related_rows = (
            db.session.query(Service)
            .join(ServiceCategory)
            .options(
                selectinload(Service.category),
                selectinload(Service.translations),
            )
            .filter(
                Service.category_id == svc.category_id,
                Service.id != svc.id,
                Service.is_active.is_(True),
                Service.deleted_at.is_(None),
                ServiceCategory.is_active.is_(True),
                ServiceCategory.deleted_at.is_(None),
            )
            .order_by(Service.display_order.asc(), Service.id.asc())
            .limit(3)
            .all()
        )
        return _present_service(svc, active_lang), [
            _present_service(item, active_lang) for item in related_rows
        ]
    except SQLAlchemyError as exc:
        _handle_catalog_db_error("catalog_detail_query", exc)
        return None, []


def get_active_portfolio_categories(lang: str) -> list[dict[str, str]]:
    """Return active portfolio categories ordered for filtering."""
    active_lang = normalize_language(lang) or DEFAULT_LANGUAGE
    try:
        cats = (
            db.session.query(PortfolioCategory)
            .filter(
                PortfolioCategory.is_active.is_(True),
                PortfolioCategory.deleted_at.is_(None),
            )
            .order_by(
                PortfolioCategory.display_order.asc(), PortfolioCategory.id.asc()
            )
            .all()
        )
        return [
            {"slug": cat.slug, "name": cat.get_localized_name(active_lang)}
            for cat in cats
        ]
    except SQLAlchemyError as exc:
        _handle_catalog_db_error("catalog_query", exc)
        return []


def get_featured_projects(lang: str, limit: int = 4) -> list[dict[str, Any]]:
    """Return published & featured portfolio projects for Homepage preview."""
    active_lang = normalize_language(lang) or DEFAULT_LANGUAGE
    try:
        rows = (
            db.session.query(PortfolioProject)
            .join(PortfolioCategory)
            .options(
                selectinload(PortfolioProject.category),
                selectinload(PortfolioProject.translations),
                selectinload(PortfolioProject.media_items),
            )
            .filter(
                PortfolioProject.is_published.is_(True),
                PortfolioProject.is_featured.is_(True),
                PortfolioProject.deleted_at.is_(None),
                PortfolioCategory.is_active.is_(True),
                PortfolioCategory.deleted_at.is_(None),
            )
            .order_by(
                PortfolioProject.display_order.asc(), PortfolioProject.id.asc()
            )
            .limit(limit)
            .all()
        )
        return _present_projects(rows, active_lang)
    except SQLAlchemyError as exc:
        _handle_catalog_db_error("catalog_query", exc)
        return []


def get_home_portfolio_projects(lang: str, limit: int = 18) -> list[dict[str, Any]]:
    """Return published portfolio projects ordered featured-first for the homepage gallery."""
    active_lang = normalize_language(lang) or DEFAULT_LANGUAGE
    try:
        rows = (
            db.session.query(PortfolioProject)
            .join(PortfolioCategory)
            .options(
                selectinload(PortfolioProject.category),
                selectinload(PortfolioProject.translations),
                selectinload(PortfolioProject.media_items),
            )
            .filter(
                PortfolioProject.is_published.is_(True),
                PortfolioProject.deleted_at.is_(None),
                PortfolioCategory.is_active.is_(True),
                PortfolioCategory.deleted_at.is_(None),
            )
            .order_by(
                PortfolioProject.is_featured.desc(),
                PortfolioProject.display_order.asc(),
                PortfolioProject.id.desc(),
            )
            .limit(limit)
            .all()
        )
        return _present_projects(rows, active_lang)
    except SQLAlchemyError as exc:
        _handle_catalog_db_error("catalog_query", exc)
        return []


def get_published_videos(
    lang: str,
    limit: int | None = None,
    *,
    include_unavailable: bool = False,
) -> list[dict[str, Any]]:
    """Return published portfolio entries that contain an uploaded or embedded video."""
    active_lang = normalize_language(lang) or DEFAULT_LANGUAGE
    try:
        query = (
            db.session.query(PortfolioProject)
            .join(PortfolioCategory)
            .options(
                selectinload(PortfolioProject.category),
                selectinload(PortfolioProject.translations),
                selectinload(PortfolioProject.media_items),
            )
            .filter(
                PortfolioProject.is_published.is_(True),
                PortfolioProject.deleted_at.is_(None),
                PortfolioCategory.is_active.is_(True),
                PortfolioCategory.deleted_at.is_(None),
                or_(
                    PortfolioProject.video_media_path.isnot(None),
                    PortfolioProject.video_cloudinary_url.isnot(None),
                    PortfolioProject.external_embed_url.isnot(None),
                ),
            )
            .order_by(
                PortfolioProject.is_featured.desc(),
                PortfolioProject.display_order.asc(),
                PortfolioProject.id.desc(),
            )
        )
        if limit is not None:
            query = query.limit(limit)
        items = _present_projects(query.all(), active_lang)
        if include_unavailable:
            return items
        return [item for item in items if item["video_url"] or item["external_embed_url"]]
    except SQLAlchemyError as exc:
        _handle_catalog_db_error("catalog_query", exc)
        return []


def get_paginated_videos(
    lang: str,
    *,
    page: int = 1,
    per_page: int = 9,
    include_unavailable: bool = False,
) -> tuple[list[dict[str, Any]], PaginationInfo]:
    """Return a page of published videos and its pagination metadata."""
    videos = get_published_videos(lang, include_unavailable=include_unavailable)
    safe_per_page = max(1, min(50, int(per_page or 9)))
    total = len(videos)
    pages = max(1, math.ceil(total / safe_per_page)) if total else 1
    safe_page = min(max(1, int(page or 1)), pages)
    start = (safe_page - 1) * safe_per_page
    pagination = PaginationInfo(
        page=safe_page,
        per_page=safe_per_page,
        total=total,
        pages=pages,
        has_prev=safe_page > 1,
        has_next=safe_page < pages,
        prev_page=safe_page - 1 if safe_page > 1 else None,
        next_page=safe_page + 1 if safe_page < pages else None,
    )
    return videos[start : start + safe_per_page], pagination


def get_paginated_portfolio(
    lang: str,
    *,
    category_slug: str | None = None,
    portfolio_domain: str | None = None,
    search: str | None = None,
    page: int = 1,
    per_page: int = 9,
) -> tuple[list[dict[str, Any]], PaginationInfo]:
    """Filter and paginate published portfolio projects cleanly."""
    active_lang = normalize_language(lang) or DEFAULT_LANGUAGE
    try:
        query = (
            db.session.query(PortfolioProject)
            .join(PortfolioCategory)
            .options(
                selectinload(PortfolioProject.category),
                selectinload(PortfolioProject.translations),
                selectinload(PortfolioProject.media_items),
            )
            .filter(
                PortfolioProject.is_published.is_(True),
                PortfolioProject.deleted_at.is_(None),
                PortfolioCategory.is_active.is_(True),
                PortfolioCategory.deleted_at.is_(None),
            )
        )
        if category_slug:
            query = query.filter(
                PortfolioCategory.slug == category_slug.strip().lower()
            )
        if portfolio_domain and portfolio_domain in SERVICE_DOMAINS:
            query = query.filter(
                PortfolioProject.portfolio_domain == portfolio_domain
            )

        if search and search.strip():
            term = f"%{search.strip()}%"
            matching_ids = (
                db.session.query(PortfolioTranslation.project_id)
                .filter(
                    or_(
                        PortfolioTranslation.title.ilike(term),
                        PortfolioTranslation.short_description.ilike(term),
                        PortfolioTranslation.description.ilike(term),
                    )
                )
            )
            query = query.filter(PortfolioProject.id.in_(matching_ids))

        query = query.order_by(
            PortfolioProject.is_featured.desc(),
            PortfolioProject.display_order.asc(),
            PortfolioProject.id.desc(),
        )
        items, pagination = _paginate_query(query, page, per_page)
        return _present_projects(items, active_lang), pagination
    except SQLAlchemyError as exc:
        _handle_catalog_db_error("catalog_paginated_query", exc)
        empty_page = PaginationInfo(1, per_page, 0, 1, False, False, None, None)
        return [], empty_page


def get_published_project_detail(
    slug: str, lang: str
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """Fetch a single published project by slug and up to 3 related projects."""
    active_lang = normalize_language(lang) or DEFAULT_LANGUAGE
    try:
        project = (
            db.session.query(PortfolioProject)
            .join(PortfolioCategory)
            .options(
                selectinload(PortfolioProject.category),
                selectinload(PortfolioProject.translations),
                selectinload(PortfolioProject.media_items),
            )
            .filter(
                PortfolioProject.slug == slug,
                PortfolioProject.is_published.is_(True),
                PortfolioProject.deleted_at.is_(None),
                PortfolioCategory.is_active.is_(True),
                PortfolioCategory.deleted_at.is_(None),
            )
            .first()
        )
        if project is None:
            return None, []

        related_rows = (
            db.session.query(PortfolioProject)
            .join(PortfolioCategory)
            .options(
                selectinload(PortfolioProject.category),
                selectinload(PortfolioProject.translations),
                selectinload(PortfolioProject.media_items),
            )
            .filter(
                PortfolioProject.category_id == project.category_id,
                PortfolioProject.id != project.id,
                PortfolioProject.is_published.is_(True),
                PortfolioProject.deleted_at.is_(None),
                PortfolioCategory.is_active.is_(True),
                PortfolioCategory.deleted_at.is_(None),
            )
            .order_by(
                PortfolioProject.display_order.asc(), PortfolioProject.id.desc()
            )
            .limit(3)
            .all()
        )
        presented = _present_projects([project, *related_rows], active_lang)
        return presented[0], presented[1:]
    except SQLAlchemyError as exc:
        _handle_catalog_db_error("catalog_detail_query", exc)
        return None, []


def get_page_sections(page_key: str, lang: str) -> dict[str, dict[str, Any]]:
    """Fetch all active and published CMS blocks for a page indexed by section_key."""
    from app.services.cms_service import get_published_page_sections

    return get_published_page_sections(page_key, normalize_language(lang) or DEFAULT_LANGUAGE)


def get_public_business_settings(lang: str) -> dict[str, Any]:
    """Load configurable public SiteSetting records without inventing fallback details."""
    from app.services.site_config_service import get_public_business_profile

    return get_public_business_profile(normalize_language(lang) or DEFAULT_LANGUAGE)
