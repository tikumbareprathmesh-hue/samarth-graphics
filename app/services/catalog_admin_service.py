"""Backend CRUD, slug validation, soft-delete guards, and audit logging for Services & Portfolio."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import func, or_
from sqlalchemy.orm import joinedload, selectinload
from werkzeug.datastructures import FileStorage

from app.extensions import db, db_transaction
from app.models.activity import ActivityLog
from app.models.admin import Admin
from app.models.enquiry import Enquiry
from app.models.portfolio import (
    PORTFOLIO_DOMAINS,
    PortfolioCategory,
    PortfolioMedia,
    PortfolioProject,
    PortfolioTranslation,
)
from app.models.service import (
    PRICING_MODES,
    SERVICE_DOMAINS,
    Service,
    ServiceCategory,
    ServiceTranslation,
)
from app.models import utc_now
from app.models.validators import validate_decimal_money, validate_slug
from app.services.media_service import (
    SavedCatalogImage,
    SavedShowcaseVideo,
    cleanup_catalog_images,
    delete_catalog_image_if_unreferenced,
    delete_showcase_video_if_unreferenced,
    save_validated_catalog_image,
    save_validated_showcase_video,
)
from app.services.public_catalog import PaginationInfo
from app.services.upload_service import UploadValidationError


class CatalogValidationError(ValueError):
    """Raised when business/domain validation rejects catalog input."""

    def __init__(self, field: str | None, message: str) -> None:
        self.field = field
        super().__init__(message)


class CatalogConflictError(ValueError):
    """Raised when a relational rule prevents destructive deletion."""


class CatalogNotFoundError(LookupError):
    """Raised when a requested catalog record is missing or archived."""


def _audit(
    *,
    admin: Admin | None,
    action: str,
    entity_type: str,
    entity_id: int | str | None,
    description: str,
    details: dict[str, Any] | None = None,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> None:
    """Attach a structured ActivityLog entry to the active transaction."""
    db.session.add(
        ActivityLog.record(
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            admin_id=admin.id if admin else None,
            description=description,
            details=details,
            ip_address=client_ip,
            user_agent=user_agent,
        )
    )


def slugify_text(raw: str | None) -> str:
    """Generate a URL-safe lowercase ASCII slug from text."""
    text = (raw or "").strip().lower()
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    text = re.sub(r"-{2,}", "-", text)
    return text[:140]


def ensure_unique_slug(
    model_cls: type[Any],
    raw_slug: str | None,
    fallback_title: str,
    *,
    exclude_id: int | None = None,
    label: str = "Slug",
) -> str:
    """Validate manual slug or generate one cleanly, checking DB uniqueness."""
    candidate_raw = (raw_slug or "").strip()
    if not candidate_raw:
        candidate_raw = slugify_text(fallback_title)
        if not candidate_raw:
            raise CatalogValidationError(
                "slug",
                f"{label} is required when the English title has no ASCII letters or digits.",
            )
    try:
        normalized = validate_slug(candidate_raw, label)
    except ValueError as exc:
        raise CatalogValidationError("slug", str(exc)) from exc

    query = db.session.query(model_cls.id).filter(model_cls.slug == normalized)
    if exclude_id is not None:
        query = query.filter(model_cls.id != exclude_id)
    if query.first() is not None:
        raise CatalogValidationError(
            "slug",
            f"URL slug '{normalized}' is already assigned to an existing or archived record.",
        )
    return normalized


def _clean_optional_text(value: str | None, *, max_length: int | None = None) -> str | None:
    cleaned = (value or "").strip()
    if not cleaned:
        return None
    if max_length is not None and len(cleaned) > max_length:
        raise CatalogValidationError(
            None, f"Text exceeds maximum allowed length of {max_length} characters."
        )
    return cleaned


def _clean_portfolio_tags(value: str | None) -> str | None:
    tags = list(dict.fromkeys(part.strip() for part in (value or "").split(",") if part.strip()))
    if len(tags) > 10:
        raise CatalogValidationError("tags", "Add no more than 10 tags.")
    if any(len(tag) > 40 for tag in tags):
        raise CatalogValidationError("tags", "Each tag must be 40 characters or fewer.")
    return ", ".join(tags) or None


def _paginate_query(query, page: int = 1, per_page: int = 15) -> tuple[list[Any], PaginationInfo]:
    """Server-side pagination for admin catalog tables."""
    safe_per_page = max(1, min(50, int(per_page or 15)))
    safe_page = max(1, int(page or 1))
    total = query.count()
    pages = max(1, math.ceil(total / safe_per_page)) if total else 1
    if safe_page > pages:
        safe_page = pages

    rows = (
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
    return rows, info


def _validate_translation_pair(
    *,
    title_en: str,
    short_en: str | None,
    desc_en: str,
    seo_title_en: str | None,
    seo_desc_en: str | None,
    title_mr: str | None,
    short_mr: str | None,
    desc_mr: str | None,
    seo_title_mr: str | None,
    seo_desc_mr: str | None,
    description_optional: bool = False,
) -> tuple[dict[str, str | None], dict[str, str | None] | None]:
    """Validate required English translation and optional-complete Marathi translation."""
    clean_title_en = (title_en or "").strip()
    clean_desc_en = (desc_en or "").strip()
    if not clean_title_en:
        raise CatalogValidationError("title_en", "English title is required.")
    if not clean_desc_en and not description_optional:
        raise CatalogValidationError("description_en", "English description is required.")

    en_payload: dict[str, str | None] = {
        "title": clean_title_en[:180],
        "short_description": _clean_optional_text(short_en, max_length=320),
        "description": clean_desc_en,
        "seo_title": _clean_optional_text(seo_title_en, max_length=180),
        "seo_description": _clean_optional_text(seo_desc_en, max_length=320),
    }

    clean_title_mr = (title_mr or "").strip()
    clean_desc_mr = (desc_mr or "").strip()
    has_any_mr = any(
        bool((val or "").strip())
        for val in (clean_title_mr, short_mr, clean_desc_mr, seo_title_mr, seo_desc_mr)
    )
    mr_payload: dict[str, str | None] | None = None
    if has_any_mr:
        if not clean_title_mr:
            raise CatalogValidationError(
                "title_mr",
                "Marathi title is required when Marathi content is provided.",
            )
        if not clean_desc_mr and not description_optional:
            raise CatalogValidationError(
                "description_mr",
                "Marathi full description is required when Marathi content is provided.",
            )
        mr_payload = {
            "title": clean_title_mr[:180],
            "short_description": _clean_optional_text(short_mr, max_length=320),
            "description": clean_desc_mr,
            "seo_title": _clean_optional_text(seo_title_mr, max_length=180),
            "seo_description": _clean_optional_text(seo_desc_mr, max_length=320),
        }

    return en_payload, mr_payload


def _sync_translations(
    entity: Service | PortfolioProject,
    translation_cls: type[ServiceTranslation] | type[PortfolioTranslation],
    en_payload: dict[str, str | None],
    mr_payload: dict[str, str | None] | None,
) -> None:
    """Create, update, or remove EN/MR translations consistently."""
    by_lang = {tr.language_code: tr for tr in entity.translations}

    for lang_code, payload in (("en", en_payload), ("mr", mr_payload)):
        existing = by_lang.get(lang_code)
        if payload is None:
            if existing is not None:
                db.session.delete(existing)
            continue

        if existing is None:
            fk_kwargs = (
                {"service_id": entity.id}
                if translation_cls is ServiceTranslation
                else {"project_id": entity.id}
            )
            existing = translation_cls(language_code=lang_code, **fk_kwargs, **payload)
            db.session.add(existing)
        else:
            existing.title = payload["title"] or ""
            existing.short_description = payload["short_description"]
            existing.description = payload["description"] or ""
            existing.seo_title = payload["seo_title"]
            existing.seo_description = payload["seo_description"]


# =====================================================================
# Service Categories CRUD
# =====================================================================


def list_service_categories_admin(
    *, search: str | None = None, status_filter: str = "all", domain_filter: str = "all"
) -> list[dict[str, Any]]:
    """Return non-deleted service categories with active and total linked service counts."""
    query = db.session.query(ServiceCategory).filter(ServiceCategory.deleted_at.is_(None))
    if status_filter == "active":
        query = query.filter(ServiceCategory.is_active.is_(True))
    elif status_filter == "inactive":
        query = query.filter(ServiceCategory.is_active.is_(False))
    if domain_filter in SERVICE_DOMAINS:
        query = query.filter(ServiceCategory.service_domain == domain_filter)

    if search and search.strip():
        term = f"%{search.strip()}%"
        query = query.filter(
            or_(
                ServiceCategory.name_en.ilike(term),
                ServiceCategory.name_mr.ilike(term),
                ServiceCategory.slug.ilike(term),
            )
        )

    cats = query.order_by(
        ServiceCategory.display_order.asc(), ServiceCategory.id.asc()
    ).all()

    count_rows = (
        db.session.query(Service.category_id, func.count(Service.id))
        .filter(Service.deleted_at.is_(None))
        .group_by(Service.category_id)
        .all()
    )
    counts_by_cat = {cat_id: int(cnt) for cat_id, cnt in count_rows}

    return [
        {
            "category": cat,
            "service_count": counts_by_cat.get(cat.id, 0),
            "has_mr": bool(cat.name_mr and cat.name_mr.strip()),
        }
        for cat in cats
    ]


def get_service_category_or_404(category_id: int) -> ServiceCategory:
    cat = (
        db.session.query(ServiceCategory)
        .filter(ServiceCategory.id == category_id, ServiceCategory.deleted_at.is_(None))
        .first()
    )
    if cat is None:
        raise CatalogNotFoundError("Service category not found.")
    return cat


def create_service_category(
    *,
    name_en: str,
    name_mr: str | None,
    description_en: str | None,
    description_mr: str | None,
    slug: str | None,
    display_order: int = 0,
    is_active: bool = True,
    service_domain: str = "general",
    parent_category_id: int | None = None,
    admin: Admin | None = None,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> ServiceCategory:
    clean_name_en = (name_en or "").strip()
    if not clean_name_en:
        raise CatalogValidationError("name_en", "English category name is required.")
    if int(display_order or 0) < 0:
        raise CatalogValidationError("display_order", "Display order cannot be negative.")
    clean_domain = (service_domain or "general").strip().lower()
    if clean_domain not in SERVICE_DOMAINS:
        raise CatalogValidationError(
            "service_domain",
            f"Service domain must be one of: {', '.join(SERVICE_DOMAINS)}.",
        )
    resolved_parent_id: int | None = int(parent_category_id) if parent_category_id else None
    if resolved_parent_id is not None:
        get_service_category_or_404(resolved_parent_id)

    resolved_slug = ensure_unique_slug(
        ServiceCategory, slug, clean_name_en, label="Service category slug"
    )
    with db_transaction():
        cat = ServiceCategory(
            slug=resolved_slug,
            service_domain=clean_domain,
            parent_category_id=resolved_parent_id,
            name_en=clean_name_en[:120],
            name_mr=_clean_optional_text(name_mr, max_length=120),
            description_en=_clean_optional_text(description_en),
            description_mr=_clean_optional_text(description_mr),
            display_order=int(display_order or 0),
            is_active=bool(is_active),
        )
        db.session.add(cat)
        db.session.flush()
        _audit(
            admin=admin,
            action="create",
            entity_type="service_category",
            entity_id=cat.id,
            description=f"Created service category '{cat.name_en}' ({cat.slug}).",
            details={
                "slug": cat.slug,
                "is_active": cat.is_active,
                "service_domain": cat.service_domain,
            },
            client_ip=client_ip,
            user_agent=user_agent,
        )
    return cat


def update_service_category(
    category: ServiceCategory,
    *,
    name_en: str,
    name_mr: str | None,
    description_en: str | None,
    description_mr: str | None,
    slug: str | None,
    display_order: int = 0,
    is_active: bool = True,
    service_domain: str = "general",
    parent_category_id: int | None = None,
    admin: Admin | None = None,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> ServiceCategory:
    clean_name_en = (name_en or "").strip()
    if not clean_name_en:
        raise CatalogValidationError("name_en", "English category name is required.")
    if int(display_order or 0) < 0:
        raise CatalogValidationError("display_order", "Display order cannot be negative.")
    clean_domain = (service_domain or "general").strip().lower()
    if clean_domain not in SERVICE_DOMAINS:
        raise CatalogValidationError(
            "service_domain",
            f"Service domain must be one of: {', '.join(SERVICE_DOMAINS)}.",
        )
    resolved_parent_id: int | None = int(parent_category_id) if parent_category_id else None
    if resolved_parent_id is not None:
        if resolved_parent_id == category.id:
            raise CatalogValidationError(
                "parent_category_id", "A category cannot be its own parent."
            )
        get_service_category_or_404(resolved_parent_id)

    resolved_slug = ensure_unique_slug(
        ServiceCategory,
        slug,
        clean_name_en,
        exclude_id=category.id,
        label="Service category slug",
    )
    with db_transaction():
        category.slug = resolved_slug
        category.service_domain = clean_domain
        category.parent_category_id = resolved_parent_id
        category.name_en = clean_name_en[:120]
        category.name_mr = _clean_optional_text(name_mr, max_length=120)
        category.description_en = _clean_optional_text(description_en)
        category.description_mr = _clean_optional_text(description_mr)
        category.display_order = int(display_order or 0)
        category.is_active = bool(is_active)
        _audit(
            admin=admin,
            action="update",
            entity_type="service_category",
            entity_id=category.id,
            description=f"Updated service category '{category.name_en}' ({category.slug}).",
            details={
                "slug": category.slug,
                "is_active": category.is_active,
                "service_domain": category.service_domain,
            },
            client_ip=client_ip,
            user_agent=user_agent,
        )
    return category


def toggle_service_category_status(
    category: ServiceCategory,
    *,
    admin: Admin | None = None,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> ServiceCategory:
    with db_transaction():
        category.is_active = not bool(category.is_active)
        state = "activated" if category.is_active else "deactivated"
        _audit(
            admin=admin,
            action="activate" if category.is_active else "deactivate",
            entity_type="service_category",
            entity_id=category.id,
            description=f"{state.title()} service category '{category.name_en}'.",
            details={"is_active": category.is_active},
            client_ip=client_ip,
            user_agent=user_agent,
        )
    return category


def delete_service_category(
    category: ServiceCategory,
    *,
    admin: Admin | None = None,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> None:
    active_service_count = (
        db.session.query(Service.id)
        .filter(Service.category_id == category.id, Service.deleted_at.is_(None))
        .count()
    )
    if active_service_count > 0:
        raise CatalogConflictError(
            f"Cannot archive category '{category.name_en}' while {active_service_count} service(s) belong to it. "
            "Reassign those services or deactivate the category instead."
        )

    with db_transaction():
        category.is_active = False
        category.soft_delete()
        _audit(
            admin=admin,
            action="archive",
            entity_type="service_category",
            entity_id=category.id,
            description=f"Archived empty service category '{category.name_en}' ({category.slug}).",
            details={"slug": category.slug},
            client_ip=client_ip,
            user_agent=user_agent,
        )


# =====================================================================
# Services CRUD
# =====================================================================


def list_services_admin(
    *,
    search: str | None = None,
    category_id: int | None = None,
    status_filter: str = "all",
    featured_filter: str = "all",
    domain_filter: str = "all",
    sort_by: str = "order",
    page: int = 1,
    per_page: int = 15,
) -> tuple[list[Service], PaginationInfo]:
    query = (
        db.session.query(Service)
        .join(ServiceCategory)
        .options(joinedload(Service.category), selectinload(Service.translations))
        .filter(Service.deleted_at.is_(None))
    )

    if category_id:
        query = query.filter(Service.category_id == category_id)
    if domain_filter in SERVICE_DOMAINS:
        query = query.filter(Service.service_domain == domain_filter)
    if status_filter == "active":
        query = query.filter(Service.is_active.is_(True))
    elif status_filter == "inactive":
        query = query.filter(Service.is_active.is_(False))
    if featured_filter == "featured":
        query = query.filter(Service.is_featured.is_(True))
    elif featured_filter == "standard":
        query = query.filter(Service.is_featured.is_(False))

    if search and search.strip():
        term = f"%{search.strip()}%"
        matching_ids = db.session.query(ServiceTranslation.service_id).filter(
            or_(
                ServiceTranslation.title.ilike(term),
                ServiceTranslation.short_description.ilike(term),
                ServiceTranslation.description.ilike(term),
            )
        )
        query = query.filter(
            or_(Service.slug.ilike(term), Service.id.in_(matching_ids))
        )

    sort_map = {
        "updated": (Service.updated_at.desc(), Service.id.desc()),
        "price": (Service.starting_price.asc(), Service.display_order.asc()),
        "order": (Service.display_order.asc(), Service.id.asc()),
    }
    query = query.order_by(*sort_map.get(sort_by, sort_map["order"]))
    return _paginate_query(query, page=page, per_page=per_page)


def get_service_or_404(service_id: int) -> Service:
    svc = (
        db.session.query(Service)
        .options(joinedload(Service.category), selectinload(Service.translations))
        .filter(Service.id == service_id, Service.deleted_at.is_(None))
        .first()
    )
    if svc is None:
        raise CatalogNotFoundError("Service not found.")
    return svc


def get_service_impact_counts(service_id: int) -> dict[str, int]:
    """Count enquiries and portfolio projects referencing this service."""
    return {
        "enquiries_count": int(
            db.session.query(func.count(Enquiry.id))
            .filter(Enquiry.service_id == service_id, Enquiry.deleted_at.is_(None))
            .scalar()
            or 0
        ),
        "projects_count": int(
            db.session.query(func.count(PortfolioProject.id))
            .filter(
                PortfolioProject.service_id == service_id,
                PortfolioProject.deleted_at.is_(None),
            )
            .scalar()
            or 0
        ),
    }


def _validate_money_optional(raw_price: Any) -> Decimal | None:
    try:
        return validate_decimal_money(raw_price, "Starting price", allow_null=True)
    except ValueError as exc:
        raise CatalogValidationError("starting_price", str(exc)) from exc


def create_service(
    *,
    category_id: int,
    slug: str | None,
    service_domain: str = "general",
    pricing_mode: str = "starting_from",
    estimated_turnaround: str | None = None,
    starting_price: Any,
    display_order: int = 0,
    is_featured: bool = False,
    is_active: bool = True,
    image_file: FileStorage | None = None,
    image_alt_en: str | None = None,
    image_alt_mr: str | None = None,
    title_en: str,
    short_description_en: str | None,
    description_en: str,
    seo_title_en: str | None,
    seo_description_en: str | None,
    title_mr: str | None = None,
    short_description_mr: str | None = None,
    description_mr: str | None = None,
    seo_title_mr: str | None = None,
    seo_description_mr: str | None = None,
    admin: Admin | None = None,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> Service:
    cat = get_service_category_or_404(category_id)
    clean_domain = (service_domain or cat.service_domain or "general").strip().lower()
    if clean_domain not in SERVICE_DOMAINS:
        raise CatalogValidationError(
            "service_domain",
            f"Service domain must be one of: {', '.join(SERVICE_DOMAINS)}.",
        )
    clean_pricing = (pricing_mode or "starting_from").strip().lower()
    if clean_pricing not in PRICING_MODES:
        raise CatalogValidationError(
            "pricing_mode",
            f"Pricing mode must be one of: {', '.join(PRICING_MODES)}.",
        )
    en_payload, mr_payload = _validate_translation_pair(
        title_en=title_en,
        short_en=short_description_en,
        desc_en=description_en,
        seo_title_en=seo_title_en,
        seo_desc_en=seo_description_en,
        title_mr=title_mr,
        short_mr=short_description_mr,
        desc_mr=description_mr,
        seo_title_mr=seo_title_mr,
        seo_desc_mr=seo_description_mr,
    )
    resolved_slug = ensure_unique_slug(
        Service, slug, en_payload["title"] or "", label="Service slug"
    )
    parsed_price = _validate_money_optional(starting_price)
    if int(display_order or 0) < 0:
        raise CatalogValidationError("display_order", "Display order cannot be negative.")

    saved_image: SavedCatalogImage | None = None
    if image_file is not None and (image_file.filename or "").strip():
        saved_image = save_validated_catalog_image(image_file, bucket="services")

    try:
        with db_transaction():
            svc = Service(
                category_id=cat.id,
                slug=resolved_slug,
                service_domain=clean_domain,
                pricing_mode=clean_pricing,
                estimated_turnaround=_clean_optional_text(estimated_turnaround, max_length=120),
                image_path=saved_image.image_path if saved_image else None,
                cloudinary_url=saved_image.cloudinary_url if saved_image else None,
                cloudinary_public_id=(
                    saved_image.cloudinary_public_id if saved_image else None
                ),
                image_alt_en=_clean_optional_text(image_alt_en, max_length=255),
                image_alt_mr=_clean_optional_text(image_alt_mr, max_length=255),
                starting_price=parsed_price,
                display_order=int(display_order or 0),
                is_featured=bool(is_featured),
                is_active=bool(is_active),
            )
            db.session.add(svc)
            db.session.flush()
            _sync_translations(svc, ServiceTranslation, en_payload, mr_payload)
            _audit(
                admin=admin,
                action="create",
                entity_type="service",
                entity_id=svc.id,
                description=f"Created service '{en_payload['title']}' ({svc.slug}).",
                details={
                    "slug": svc.slug,
                    "category_id": cat.id,
                    "service_domain": svc.service_domain,
                    "pricing_mode": svc.pricing_mode,
                    "is_active": svc.is_active,
                    "is_featured": svc.is_featured,
                },
                client_ip=client_ip,
                user_agent=user_agent,
            )
        return svc
    except Exception:
        if saved_image is not None:
            cleanup_catalog_images([saved_image])
        raise


def update_service(
    service: Service,
    *,
    category_id: int,
    slug: str | None,
    service_domain: str = "general",
    pricing_mode: str = "starting_from",
    estimated_turnaround: str | None = None,
    starting_price: Any,
    display_order: int = 0,
    is_featured: bool = False,
    is_active: bool = True,
    image_file: FileStorage | None = None,
    remove_image: bool = False,
    image_alt_en: str | None = None,
    image_alt_mr: str | None = None,
    title_en: str,
    short_description_en: str | None,
    description_en: str,
    seo_title_en: str | None,
    seo_description_en: str | None,
    title_mr: str | None = None,
    short_description_mr: str | None = None,
    description_mr: str | None = None,
    seo_title_mr: str | None = None,
    seo_description_mr: str | None = None,
    admin: Admin | None = None,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> Service:
    cat = get_service_category_or_404(category_id)
    clean_domain = (service_domain or service.service_domain or "general").strip().lower()
    if clean_domain not in SERVICE_DOMAINS:
        raise CatalogValidationError(
            "service_domain",
            f"Service domain must be one of: {', '.join(SERVICE_DOMAINS)}.",
        )
    clean_pricing = (pricing_mode or service.pricing_mode or "starting_from").strip().lower()
    if clean_pricing not in PRICING_MODES:
        raise CatalogValidationError(
            "pricing_mode",
            f"Pricing mode must be one of: {', '.join(PRICING_MODES)}.",
        )
    en_payload, mr_payload = _validate_translation_pair(
        title_en=title_en,
        short_en=short_description_en,
        desc_en=description_en,
        seo_title_en=seo_title_en,
        seo_desc_en=seo_description_en,
        title_mr=title_mr,
        short_mr=short_description_mr,
        desc_mr=description_mr,
        seo_title_mr=seo_title_mr,
        seo_desc_mr=seo_description_mr,
    )
    resolved_slug = ensure_unique_slug(
        Service, slug, en_payload["title"] or "", exclude_id=service.id, label="Service slug"
    )
    parsed_price = _validate_money_optional(starting_price)
    if int(display_order or 0) < 0:
        raise CatalogValidationError("display_order", "Display order cannot be negative.")

    new_image: SavedCatalogImage | None = None
    if image_file is not None and (image_file.filename or "").strip():
        new_image = save_validated_catalog_image(image_file, bucket="services")

    old_image_path = service.image_path
    old_cloudinary_public_id = service.cloudinary_public_id
    old_category_id = service.category_id
    was_active = bool(service.is_active)

    try:
        with db_transaction():
            service.category_id = cat.id
            service.slug = resolved_slug
            service.service_domain = clean_domain
            service.pricing_mode = clean_pricing
            service.estimated_turnaround = _clean_optional_text(
                estimated_turnaround, max_length=120
            )
            service.starting_price = parsed_price
            service.display_order = int(display_order or 0)
            service.is_featured = bool(is_featured)
            service.is_active = bool(is_active)
            service.image_alt_en = _clean_optional_text(image_alt_en, max_length=255)
            service.image_alt_mr = _clean_optional_text(image_alt_mr, max_length=255)

            if new_image is not None:
                service.image_path = new_image.image_path
                service.cloudinary_url = new_image.cloudinary_url
                service.cloudinary_public_id = new_image.cloudinary_public_id
            elif remove_image:
                service.image_path = None
                service.cloudinary_url = None
                service.cloudinary_public_id = None

            _sync_translations(service, ServiceTranslation, en_payload, mr_payload)

            details: dict[str, Any] = {
                "slug": service.slug,
                "category_id": cat.id,
                "is_active": service.is_active,
                "is_featured": service.is_featured,
            }
            if old_category_id != cat.id:
                details["previous_category_id"] = old_category_id
            if new_image is not None:
                details["image_action"] = "replaced"
            elif remove_image and old_image_path:
                details["image_action"] = "removed"

            _audit(
                admin=admin,
                action="update",
                entity_type="service",
                entity_id=service.id,
                description=f"Updated service '{en_payload['title']}' ({service.slug}).",
                details=details,
                client_ip=client_ip,
                user_agent=user_agent,
            )
            if was_active != service.is_active:
                _audit(
                    admin=admin,
                    action="activate" if service.is_active else "deactivate",
                    entity_type="service",
                    entity_id=service.id,
                    description=(
                        f"{'Activated' if service.is_active else 'Deactivated'} "
                        f"service '{en_payload['title']}'."
                    ),
                    details={"is_active": service.is_active},
                    client_ip=client_ip,
                    user_agent=user_agent,
                )
    except Exception:
        if new_image is not None:
            cleanup_catalog_images([new_image])
        raise

    # Only unlink superseded file AFTER DB commit has succeeded cleanly
    if (
        (old_image_path or old_cloudinary_public_id)
        and (new_image is not None or remove_image)
        and old_image_path != service.image_path
    ):
        delete_catalog_image_if_unreferenced(
            old_image_path, cloudinary_public_id=old_cloudinary_public_id
        )

    return service


def toggle_service_status(
    service: Service,
    *,
    admin: Admin | None = None,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> Service:
    tr = service.get_translation("en", fallback="mr")
    title = tr.title if tr else service.slug
    with db_transaction():
        service.is_active = not bool(service.is_active)
        _audit(
            admin=admin,
            action="activate" if service.is_active else "deactivate",
            entity_type="service",
            entity_id=service.id,
            description=(
                f"{'Activated' if service.is_active else 'Deactivated'} service '{title}'."
            ),
            details={"is_active": service.is_active},
            client_ip=client_ip,
            user_agent=user_agent,
        )
    return service


def archive_service(
    service: Service,
    *,
    admin: Admin | None = None,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> dict[str, int]:
    """Soft-archive a service while preserving all customer, enquiry, and quotation history."""
    impact = get_service_impact_counts(service.id)
    tr = service.get_translation("en", fallback="mr")
    title = tr.title if tr else service.slug
    with db_transaction():
        service.is_active = False
        service.is_featured = False
        service.soft_delete()
        _audit(
            admin=admin,
            action="archive",
            entity_type="service",
            entity_id=service.id,
            description=f"Archived service '{title}' ({service.slug}).",
            details={"slug": service.slug, **impact},
            client_ip=client_ip,
            user_agent=user_agent,
        )
    return impact


# =====================================================================
# Portfolio Categories CRUD
# =====================================================================


def list_portfolio_categories_admin(
    *, search: str | None = None, status_filter: str = "all"
) -> list[dict[str, Any]]:
    query = db.session.query(PortfolioCategory).filter(PortfolioCategory.deleted_at.is_(None))
    if status_filter == "active":
        query = query.filter(PortfolioCategory.is_active.is_(True))
    elif status_filter == "inactive":
        query = query.filter(PortfolioCategory.is_active.is_(False))

    if search and search.strip():
        term = f"%{search.strip()}%"
        query = query.filter(
            or_(
                PortfolioCategory.name_en.ilike(term),
                PortfolioCategory.name_mr.ilike(term),
                PortfolioCategory.slug.ilike(term),
            )
        )

    cats = query.order_by(
        PortfolioCategory.display_order.asc(), PortfolioCategory.id.asc()
    ).all()

    count_rows = (
        db.session.query(PortfolioProject.category_id, func.count(PortfolioProject.id))
        .filter(PortfolioProject.deleted_at.is_(None))
        .group_by(PortfolioProject.category_id)
        .all()
    )
    counts_by_cat = {cat_id: int(cnt) for cat_id, cnt in count_rows}

    return [
        {
            "category": cat,
            "project_count": counts_by_cat.get(cat.id, 0),
            "has_mr": bool(cat.name_mr and cat.name_mr.strip()),
        }
        for cat in cats
    ]


def get_portfolio_category_or_404(category_id: int) -> PortfolioCategory:
    cat = (
        db.session.query(PortfolioCategory)
        .filter(
            PortfolioCategory.id == category_id,
            PortfolioCategory.deleted_at.is_(None),
        )
        .first()
    )
    if cat is None:
        raise CatalogNotFoundError("Portfolio category not found.")
    return cat


def create_portfolio_category(
    *,
    name_en: str,
    name_mr: str | None,
    description_en: str | None,
    description_mr: str | None,
    slug: str | None,
    display_order: int = 0,
    is_active: bool = True,
    admin: Admin | None = None,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> PortfolioCategory:
    clean_name_en = (name_en or "").strip()
    if not clean_name_en:
        raise CatalogValidationError("name_en", "English category name is required.")
    if int(display_order or 0) < 0:
        raise CatalogValidationError("display_order", "Display order cannot be negative.")

    resolved_slug = ensure_unique_slug(
        PortfolioCategory, slug, clean_name_en, label="Portfolio category slug"
    )
    with db_transaction():
        cat = PortfolioCategory(
            slug=resolved_slug,
            name_en=clean_name_en[:120],
            name_mr=_clean_optional_text(name_mr, max_length=120),
            description_en=_clean_optional_text(description_en),
            description_mr=_clean_optional_text(description_mr),
            display_order=int(display_order or 0),
            is_active=bool(is_active),
        )
        db.session.add(cat)
        db.session.flush()
        _audit(
            admin=admin,
            action="create",
            entity_type="portfolio_category",
            entity_id=cat.id,
            description=f"Created portfolio category '{cat.name_en}' ({cat.slug}).",
            details={"slug": cat.slug, "is_active": cat.is_active},
            client_ip=client_ip,
            user_agent=user_agent,
        )
    return cat


def update_portfolio_category(
    category: PortfolioCategory,
    *,
    name_en: str,
    name_mr: str | None,
    description_en: str | None,
    description_mr: str | None,
    slug: str | None,
    display_order: int = 0,
    is_active: bool = True,
    admin: Admin | None = None,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> PortfolioCategory:
    clean_name_en = (name_en or "").strip()
    if not clean_name_en:
        raise CatalogValidationError("name_en", "English category name is required.")
    if int(display_order or 0) < 0:
        raise CatalogValidationError("display_order", "Display order cannot be negative.")

    resolved_slug = ensure_unique_slug(
        PortfolioCategory,
        slug,
        clean_name_en,
        exclude_id=category.id,
        label="Portfolio category slug",
    )
    with db_transaction():
        category.slug = resolved_slug
        category.name_en = clean_name_en[:120]
        category.name_mr = _clean_optional_text(name_mr, max_length=120)
        category.description_en = _clean_optional_text(description_en)
        category.description_mr = _clean_optional_text(description_mr)
        category.display_order = int(display_order or 0)
        category.is_active = bool(is_active)
        _audit(
            admin=admin,
            action="update",
            entity_type="portfolio_category",
            entity_id=category.id,
            description=f"Updated portfolio category '{category.name_en}' ({category.slug}).",
            details={"slug": category.slug, "is_active": category.is_active},
            client_ip=client_ip,
            user_agent=user_agent,
        )
    return category


def toggle_portfolio_category_status(
    category: PortfolioCategory,
    *,
    admin: Admin | None = None,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> PortfolioCategory:
    with db_transaction():
        category.is_active = not bool(category.is_active)
        _audit(
            admin=admin,
            action="activate" if category.is_active else "deactivate",
            entity_type="portfolio_category",
            entity_id=category.id,
            description=(
                f"{'Activated' if category.is_active else 'Deactivated'} "
                f"portfolio category '{category.name_en}'."
            ),
            details={"is_active": category.is_active},
            client_ip=client_ip,
            user_agent=user_agent,
        )
    return category


def delete_portfolio_category(
    category: PortfolioCategory,
    *,
    admin: Admin | None = None,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> None:
    project_count = (
        db.session.query(PortfolioProject.id)
        .filter(
            PortfolioProject.category_id == category.id,
            PortfolioProject.deleted_at.is_(None),
        )
        .count()
    )
    if project_count > 0:
        raise CatalogConflictError(
            f"Cannot archive category '{category.name_en}' while {project_count} project(s) belong to it. "
            "Reassign projects or deactivate the category instead."
        )

    with db_transaction():
        category.is_active = False
        category.soft_delete()
        _audit(
            admin=admin,
            action="archive",
            entity_type="portfolio_category",
            entity_id=category.id,
            description=f"Archived empty portfolio category '{category.name_en}' ({category.slug}).",
            details={"slug": category.slug},
            client_ip=client_ip,
            user_agent=user_agent,
        )


# =====================================================================
# Portfolio Projects CRUD & Gallery Media Management
# =====================================================================


def list_portfolio_projects_admin(
    *,
    search: str | None = None,
    category_id: int | None = None,
    status_filter: str = "all",
    media_filter: str = "all",
    featured_filter: str = "all",
    domain_filter: str = "all",
    date_from: date | None = None,
    date_to: date | None = None,
    sort_by: str = "order",
    page: int = 1,
    per_page: int = 15,
) -> tuple[list[PortfolioProject], PaginationInfo]:
    query = (
        db.session.query(PortfolioProject)
        .join(PortfolioCategory)
        .options(
            joinedload(PortfolioProject.category),
            selectinload(PortfolioProject.translations),
            selectinload(PortfolioProject.media_items),
        )
        .filter(PortfolioProject.deleted_at.is_(None))
    )

    if category_id:
        query = query.filter(PortfolioProject.category_id == category_id)
    if domain_filter in PORTFOLIO_DOMAINS:
        query = query.filter(PortfolioProject.portfolio_domain == domain_filter)
    if status_filter == "published":
        query = query.filter(PortfolioProject.is_published.is_(True))
    elif status_filter == "draft":
        query = query.filter(PortfolioProject.is_published.is_(False))
    if media_filter == "video":
        query = query.filter(
            or_(
                PortfolioProject.video_media_path.isnot(None),
                PortfolioProject.video_cloudinary_url.isnot(None),
                PortfolioProject.external_embed_url.isnot(None),
            )
        )
    elif media_filter == "photo":
        query = query.filter(
            PortfolioProject.video_media_path.is_(None),
            PortfolioProject.video_cloudinary_url.is_(None),
            PortfolioProject.external_embed_url.is_(None),
            PortfolioProject.media_items.any(),
        )
    if featured_filter == "featured":
        query = query.filter(PortfolioProject.is_featured.is_(True))
    elif featured_filter == "standard":
        query = query.filter(PortfolioProject.is_featured.is_(False))
    if date_from is not None:
        query = query.filter(PortfolioProject.completion_date >= date_from)
    if date_to is not None:
        query = query.filter(PortfolioProject.completion_date <= date_to)

    if search and search.strip():
        term = f"%{search.strip()}%"
        matching_ids = db.session.query(PortfolioTranslation.project_id).filter(
            or_(
                PortfolioTranslation.title.ilike(term),
                PortfolioTranslation.short_description.ilike(term),
                PortfolioTranslation.description.ilike(term),
            )
        )
        query = query.filter(
            or_(PortfolioProject.slug.ilike(term), PortfolioProject.id.in_(matching_ids))
        )

    sort_map = {
        "updated": (PortfolioProject.updated_at.desc(), PortfolioProject.id.desc()),
        "completion": (PortfolioProject.completion_date.desc(), PortfolioProject.id.desc()),
        "order": (PortfolioProject.display_order.asc(), PortfolioProject.id.desc()),
    }
    query = query.order_by(*sort_map.get(sort_by, sort_map["order"]))
    return _paginate_query(query, page=page, per_page=per_page)


def get_portfolio_project_or_404(project_id: int) -> PortfolioProject:
    project = (
        db.session.query(PortfolioProject)
        .options(
            joinedload(PortfolioProject.category),
            joinedload(PortfolioProject.service),
            selectinload(PortfolioProject.translations),
            selectinload(PortfolioProject.media_items),
        )
        .filter(PortfolioProject.id == project_id, PortfolioProject.deleted_at.is_(None))
        .first()
    )
    if project is None:
        raise CatalogNotFoundError("Portfolio project not found.")
    return project


def create_portfolio_project(
    *,
    category_id: int,
    service_id: int | None = None,
    slug: str | None,
    portfolio_domain: str = "general",
    dimensions_label: str | None = None,
    tags: str | None = None,
    event_name: str | None = None,
    event_location: str | None = None,
    video_file: FileStorage | None = None,
    external_embed_url: str | None = None,
    client_showcase_consent: bool = False,
    client_name: str | None = None,
    completion_date: date | None = None,
    display_order: int = 0,
    is_featured: bool = False,
    is_published: bool = False,
    title_en: str,
    short_description_en: str | None,
    description_en: str,
    seo_title_en: str | None,
    seo_description_en: str | None,
    title_mr: str | None = None,
    short_description_mr: str | None = None,
    description_mr: str | None = None,
    seo_title_mr: str | None = None,
    seo_description_mr: str | None = None,
    initial_images: list[FileStorage] | None = None,
    initial_cover_index: int = 0,
    admin: Admin | None = None,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> PortfolioProject:
    cat = get_portfolio_category_or_404(category_id)
    if service_id:
        get_service_or_404(service_id)
    clean_domain = (portfolio_domain or "general").strip().lower()
    if clean_domain not in PORTFOLIO_DOMAINS:
        raise CatalogValidationError(
            "portfolio_domain",
            f"Portfolio domain must be one of: {', '.join(PORTFOLIO_DOMAINS)}.",
        )

    en_payload, mr_payload = _validate_translation_pair(
        title_en=title_en,
        short_en=short_description_en,
        desc_en=description_en,
        seo_title_en=seo_title_en,
        seo_desc_en=seo_description_en,
        title_mr=title_mr,
        short_mr=short_description_mr,
        desc_mr=description_mr,
        seo_title_mr=seo_title_mr,
        seo_desc_mr=seo_description_mr,
        description_optional=True,
    )
    resolved_slug = ensure_unique_slug(
        PortfolioProject, slug, en_payload["title"] or "", label="Portfolio project slug"
    )
    if int(display_order or 0) < 0:
        raise CatalogValidationError("display_order", "Display order cannot be negative.")
    clean_tags = _clean_portfolio_tags(tags)

    non_empty_files = [
        f for f in (initial_images or []) if f is not None and (f.filename or "").strip()
    ]
    from flask import current_app

    max_image_batch = int(current_app.config.get("CATALOG_IMAGE_MAX_BATCH", 10))
    if len(non_empty_files) > max_image_batch:
        raise CatalogValidationError(
            "initial_images",
            f"At most {max_image_batch} images can be uploaded with a new post.",
        )
    saved_images: list[SavedCatalogImage] = []
    saved_video: SavedShowcaseVideo | None = None
    try:
        for file_obj in non_empty_files:
            saved_images.append(
                save_validated_catalog_image(file_obj, bucket="portfolio")
            )
        try:
            cover_index = int(initial_cover_index)
        except (TypeError, ValueError) as exc:
            raise CatalogValidationError(
                "initial_images", "Choose a valid cover image."
            ) from exc
        if saved_images and not 0 <= cover_index < len(saved_images):
            raise CatalogValidationError("initial_images", "Choose a valid cover image.")
        if video_file is not None and (video_file.filename or "").strip():
            try:
                saved_video = save_validated_showcase_video(video_file)
            except UploadValidationError as exc:
                raise CatalogValidationError("video_file", str(exc)) from exc
            if (
                not saved_images
                and current_app.config.get("AUTO_EXTRACT_VIDEO_THUMBNAILS", True)
            ):
                from app.services.video_thumbnail_service import (
                    extract_and_save_video_thumbnail,
                )

                auto_thumb = extract_and_save_video_thumbnail(saved_video.absolute_path)
                if auto_thumb is not None:
                    saved_images.append(auto_thumb)
                    cover_index = 0
            # Remove temporary local video copy once Cloudinary upload & thumbnailing finish
            from app.services.media_service import remove_local_video_if_cloud_backed

            remove_local_video_if_cloud_backed(saved_video)

        with db_transaction():
            try:
                project = PortfolioProject(
                    category_id=cat.id,
                    service_id=service_id or None,
                    slug=resolved_slug,
                    portfolio_domain=clean_domain,
                    dimensions_label=_clean_optional_text(dimensions_label, max_length=80),
                    tags=clean_tags,
                    event_name=_clean_optional_text(event_name, max_length=160),
                    event_location=_clean_optional_text(event_location, max_length=160),
                    video_media_path=(saved_video.video_media_path if saved_video else None),
                    video_cloudinary_url=(
                        saved_video.cloudinary_url if saved_video else None
                    ),
                    video_cloudinary_public_id=(
                        saved_video.cloudinary_public_id if saved_video else None
                    ),
                    external_embed_url=_clean_optional_text(external_embed_url, max_length=500),
                    client_showcase_consent=bool(client_showcase_consent),
                    client_name=_clean_optional_text(client_name, max_length=140),
                    completion_date=completion_date,
                    display_order=int(display_order or 0),
                    is_featured=bool(is_featured),
                    is_published=bool(is_published),
                    published_at=utc_now() if is_published else None,
                )
            except ValueError as exc:
                raise CatalogValidationError("external_embed_url", str(exc)) from exc
            db.session.add(project)
            db.session.flush()
            _sync_translations(project, PortfolioTranslation, en_payload, mr_payload)

            for idx, item in enumerate(saved_images):
                db.session.add(
                    PortfolioMedia(
                        project_id=project.id,
                        image_path=item.image_path,
                        cloudinary_url=item.cloudinary_url,
                        cloudinary_public_id=item.cloudinary_public_id,
                        alt_text_en=en_payload["title"][:255] if en_payload["title"] else None,
                        alt_text_mr=(
                            mr_payload["title"][:255]
                            if mr_payload and mr_payload["title"]
                            else None
                        ),
                        width=item.width,
                        height=item.height,
                        display_order=idx,
                        is_cover=(idx == cover_index),
                    )
                )

            _audit(
                admin=admin,
                action="create",
                entity_type="portfolio_project",
                entity_id=project.id,
                description=f"Created portfolio project '{en_payload['title']}' ({project.slug}).",
                details={
                    "slug": project.slug,
                    "portfolio_domain": project.portfolio_domain,
                    "is_published": project.is_published,
                    "media_uploaded": len(saved_images),
                    "has_video": bool(saved_video or project.external_embed_url),
                },
                client_ip=client_ip,
                user_agent=user_agent,
            )
        return project
    except Exception:
        cleanup_catalog_images(saved_images)
        if saved_video is not None:
            if saved_video.cloudinary_public_id:
                from app.services.cloudinary_storage import delete_from_cloudinary

                delete_from_cloudinary(
                    saved_video.cloudinary_public_id, resource_type="video"
                )
            try:
                if saved_video.absolute_path.is_file():
                    saved_video.absolute_path.unlink()
            except OSError:
                pass
        raise


def update_portfolio_project(
    project: PortfolioProject,
    *,
    category_id: int,
    service_id: int | None = None,
    slug: str | None,
    portfolio_domain: str = "general",
    dimensions_label: str | None = None,
    tags: str | None = None,
    event_name: str | None = None,
    event_location: str | None = None,
    video_file: FileStorage | None = None,
    remove_video: bool = False,
    external_embed_url: str | None = None,
    client_showcase_consent: bool = False,
    client_name: str | None = None,
    completion_date: date | None = None,
    display_order: int = 0,
    is_featured: bool = False,
    is_published: bool = False,
    title_en: str,
    short_description_en: str | None,
    description_en: str,
    seo_title_en: str | None,
    seo_description_en: str | None,
    title_mr: str | None = None,
    short_description_mr: str | None = None,
    description_mr: str | None = None,
    seo_title_mr: str | None = None,
    seo_description_mr: str | None = None,
    admin: Admin | None = None,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> PortfolioProject:
    cat = get_portfolio_category_or_404(category_id)
    if service_id:
        get_service_or_404(service_id)
    clean_domain = (portfolio_domain or project.portfolio_domain or "general").strip().lower()
    if clean_domain not in PORTFOLIO_DOMAINS:
        raise CatalogValidationError(
            "portfolio_domain",
            f"Portfolio domain must be one of: {', '.join(PORTFOLIO_DOMAINS)}.",
        )

    en_payload, mr_payload = _validate_translation_pair(
        title_en=title_en,
        short_en=short_description_en,
        desc_en=description_en,
        seo_title_en=seo_title_en,
        seo_desc_en=seo_description_en,
        title_mr=title_mr,
        short_mr=short_description_mr,
        desc_mr=description_mr,
        seo_title_mr=seo_title_mr,
        seo_desc_mr=seo_description_mr,
        description_optional=True,
    )
    resolved_slug = ensure_unique_slug(
        PortfolioProject,
        slug,
        en_payload["title"] or "",
        exclude_id=project.id,
        label="Portfolio project slug",
    )
    if int(display_order or 0) < 0:
        raise CatalogValidationError("display_order", "Display order cannot be negative.")

    new_video: SavedShowcaseVideo | None = None
    auto_thumb: SavedCatalogImage | None = None
    if video_file is not None and (video_file.filename or "").strip():
        try:
            new_video = save_validated_showcase_video(video_file)
        except UploadValidationError as exc:
            raise CatalogValidationError("video_file", str(exc)) from exc
        from flask import current_app

        if (
            not project.media_items
            and current_app.config.get("AUTO_EXTRACT_VIDEO_THUMBNAILS", True)
        ):
            from app.services.video_thumbnail_service import (
                extract_and_save_video_thumbnail,
            )

            auto_thumb = extract_and_save_video_thumbnail(new_video.absolute_path)
        from app.services.media_service import remove_local_video_if_cloud_backed

        remove_local_video_if_cloud_backed(new_video)

    old_video_path = project.video_media_path
    old_video_public_id = project.video_cloudinary_public_id
    was_published = bool(project.is_published)
    try:
        with db_transaction():
            project.category_id = cat.id
            project.service_id = service_id or None
            project.slug = resolved_slug
            project.portfolio_domain = clean_domain
            project.dimensions_label = _clean_optional_text(dimensions_label, max_length=80)
            project.tags = _clean_portfolio_tags(tags)
            project.event_name = _clean_optional_text(event_name, max_length=160)
            project.event_location = _clean_optional_text(event_location, max_length=160)
            project.client_showcase_consent = bool(client_showcase_consent)
            try:
                project.external_embed_url = _clean_optional_text(
                    external_embed_url, max_length=500
                )
            except ValueError as exc:
                raise CatalogValidationError("external_embed_url", str(exc)) from exc
            if new_video is not None:
                project.video_media_path = new_video.video_media_path
                project.video_cloudinary_url = new_video.cloudinary_url
                project.video_cloudinary_public_id = new_video.cloudinary_public_id
            elif remove_video:
                project.video_media_path = None
                project.video_cloudinary_url = None
                project.video_cloudinary_public_id = None
            if auto_thumb is not None and not project.media_items:
                db.session.add(
                    PortfolioMedia(
                        project_id=project.id,
                        image_path=auto_thumb.image_path,
                        cloudinary_url=auto_thumb.cloudinary_url,
                        cloudinary_public_id=auto_thumb.cloudinary_public_id,
                        alt_text_en=en_payload["title"][:255] if en_payload["title"] else None,
                        alt_text_mr=(
                            mr_payload["title"][:255]
                            if mr_payload and mr_payload["title"]
                            else None
                        ),
                        width=auto_thumb.width,
                        height=auto_thumb.height,
                        display_order=0,
                        is_cover=True,
                    )
                )
            project.client_name = _clean_optional_text(client_name, max_length=140)
            project.completion_date = completion_date
            project.display_order = int(display_order or 0)
            project.is_featured = bool(is_featured)
            project.is_published = bool(is_published)
            if project.is_published and not was_published:
                project.published_at = utc_now()
            if mr_payload is None:
                existing_mr = project.get_translation("mr", fallback="__none__")
                if existing_mr is not None:
                    mr_payload = {
                        "title": existing_mr.title,
                        "short_description": existing_mr.short_description,
                        "description": existing_mr.description,
                        "seo_title": existing_mr.seo_title,
                        "seo_description": existing_mr.seo_description,
                    }
            _sync_translations(project, PortfolioTranslation, en_payload, mr_payload)

            _audit(
                admin=admin,
                action="update",
                entity_type="portfolio_project",
                entity_id=project.id,
                description=f"Updated portfolio project '{en_payload['title']}' ({project.slug}).",
                details={
                    "slug": project.slug,
                    "portfolio_domain": project.portfolio_domain,
                    "category_id": cat.id,
                    "is_published": project.is_published,
                    "is_featured": project.is_featured,
                },
                client_ip=client_ip,
                user_agent=user_agent,
            )
            if was_published != project.is_published:
                _audit(
                    admin=admin,
                    action="publish" if project.is_published else "unpublish",
                    entity_type="portfolio_project",
                    entity_id=project.id,
                    description=(
                        f"{'Published' if project.is_published else 'Unpublished'} "
                        f"portfolio project '{en_payload['title']}'."
                    ),
                    details={"is_published": project.is_published},
                    client_ip=client_ip,
                    user_agent=user_agent,
                )
    except Exception:
        if auto_thumb is not None:
            cleanup_catalog_images([auto_thumb])
        if new_video is not None:
            if new_video.cloudinary_public_id:
                from app.services.cloudinary_storage import delete_from_cloudinary

                delete_from_cloudinary(
                    new_video.cloudinary_public_id, resource_type="video"
                )
            try:
                if new_video.absolute_path.is_file():
                    new_video.absolute_path.unlink()
            except OSError:
                pass
        raise

    if (
        (old_video_path or old_video_public_id)
        and (new_video is not None or remove_video)
        and old_video_path != project.video_media_path
    ):
        delete_showcase_video_if_unreferenced(
            old_video_path, cloudinary_public_id=old_video_public_id
        )

    return project


def toggle_portfolio_published(
    project: PortfolioProject,
    *,
    admin: Admin | None = None,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> PortfolioProject:
    tr = project.get_translation("en", fallback="mr")
    title = tr.title if tr else project.slug
    with db_transaction():
        project.is_published = not bool(project.is_published)
        if project.is_published:
            project.published_at = utc_now()
        _audit(
            admin=admin,
            action="publish" if project.is_published else "unpublish",
            entity_type="portfolio_project",
            entity_id=project.id,
            description=(
                f"{'Published' if project.is_published else 'Unpublished'} portfolio project '{title}'."
            ),
            details={"is_published": project.is_published},
            client_ip=client_ip,
            user_agent=user_agent,
        )
    return project


def archive_portfolio_project(
    project: PortfolioProject,
    *,
    admin: Admin | None = None,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> None:
    tr = project.get_translation("en", fallback="mr")
    title = tr.title if tr else project.slug
    with db_transaction():
        project.is_published = False
        project.is_featured = False
        project.soft_delete()
        _audit(
            admin=admin,
            action="archive",
            entity_type="portfolio_project",
            entity_id=project.id,
            description=f"Archived portfolio project '{title}' ({project.slug}).",
            details={"slug": project.slug},
            client_ip=client_ip,
            user_agent=user_agent,
        )


def _get_project_media_or_404(project: PortfolioProject, media_id: int) -> PortfolioMedia:
    media = (
        db.session.query(PortfolioMedia)
        .filter(PortfolioMedia.id == media_id, PortfolioMedia.project_id == project.id)
        .first()
    )
    if media is None:
        raise CatalogNotFoundError("Media item not found on this project.")
    return media


def add_project_media_batch(
    project: PortfolioProject,
    *,
    files: list[FileStorage],
    alt_text_en: str | None = None,
    alt_text_mr: str | None = None,
    make_first_cover: bool = False,
    admin: Admin | None = None,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> list[PortfolioMedia]:
    from flask import current_app

    non_empty = [f for f in files if f is not None and (f.filename or "").strip()]
    if not non_empty:
        raise CatalogValidationError("images", "Select at least one image file to upload.")

    max_batch = int(current_app.config.get("CATALOG_IMAGE_MAX_BATCH", 10))
    if len(non_empty) > max_batch:
        raise CatalogValidationError(
            "images", f"At most {max_batch} images can be uploaded per batch."
        )

    saved_images: list[SavedCatalogImage] = []
    try:
        for file_obj in non_empty:
            saved_images.append(
                save_validated_catalog_image(file_obj, bucket="portfolio")
            )

        clean_alt_en = _clean_optional_text(alt_text_en, max_length=255)
        clean_alt_mr = _clean_optional_text(alt_text_mr, max_length=255)
        created: list[PortfolioMedia] = []

        with db_transaction():
            has_existing_cover = any(item.is_cover for item in project.media_items)
            max_order = max((item.display_order for item in project.media_items), default=-1)
            should_clear_cover = make_first_cover and has_existing_cover

            if should_clear_cover:
                db.session.query(PortfolioMedia).filter(
                    PortfolioMedia.project_id == project.id,
                    PortfolioMedia.is_cover.is_(True),
                ).update({"is_cover": False})
                db.session.flush()
                has_existing_cover = False

            for idx, item in enumerate(saved_images):
                set_cover = (not has_existing_cover and idx == 0)
                if set_cover:
                    has_existing_cover = True
                media = PortfolioMedia(
                    project_id=project.id,
                    image_path=item.image_path,
                    cloudinary_url=item.cloudinary_url,
                    cloudinary_public_id=item.cloudinary_public_id,
                    alt_text_en=clean_alt_en,
                    alt_text_mr=clean_alt_mr,
                    width=item.width,
                    height=item.height,
                    display_order=max_order + idx + 1,
                    is_cover=set_cover,
                )
                db.session.add(media)
                created.append(media)

            db.session.flush()
            _audit(
                admin=admin,
                action="upload_media",
                entity_type="portfolio_project",
                entity_id=project.id,
                description=f"Uploaded {len(created)} gallery image(s) to project '{project.slug}'.",
                details={"count": len(created), "project_slug": project.slug},
                client_ip=client_ip,
                user_agent=user_agent,
            )
        return created
    except Exception:
        cleanup_catalog_images(saved_images)
        raise


def update_project_media_item(
    project: PortfolioProject,
    media_id: int,
    *,
    alt_text_en: str | None = None,
    alt_text_mr: str | None = None,
    display_order: int = 0,
    is_cover: bool = False,
    replacement_file: FileStorage | None = None,
    admin: Admin | None = None,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> PortfolioMedia:
    media = _get_project_media_or_404(project, media_id)
    if int(display_order or 0) < 0:
        raise CatalogValidationError("display_order", "Display order cannot be negative.")

    new_image: SavedCatalogImage | None = None
    if replacement_file is not None and (replacement_file.filename or "").strip():
        new_image = save_validated_catalog_image(replacement_file, bucket="portfolio")

    old_path = media.image_path
    old_public_id = media.cloudinary_public_id
    try:
        with db_transaction():
            if is_cover and not media.is_cover:
                db.session.query(PortfolioMedia).filter(
                    PortfolioMedia.project_id == project.id,
                    PortfolioMedia.id != media.id,
                    PortfolioMedia.is_cover.is_(True),
                ).update({"is_cover": False})
                db.session.flush()
                media.is_cover = True

            media.alt_text_en = _clean_optional_text(alt_text_en, max_length=255)
            media.alt_text_mr = _clean_optional_text(alt_text_mr, max_length=255)
            media.display_order = int(display_order or 0)
            if new_image is not None:
                media.image_path = new_image.image_path
                media.cloudinary_url = new_image.cloudinary_url
                media.cloudinary_public_id = new_image.cloudinary_public_id
                media.width = new_image.width
                media.height = new_image.height

            _audit(
                admin=admin,
                action="update_media",
                entity_type="portfolio_media",
                entity_id=media.id,
                description=f"Updated gallery media #{media.id} on project '{project.slug}'.",
                details={
                    "project_id": project.id,
                    "replaced_file": bool(new_image),
                    "is_cover": media.is_cover,
                },
                client_ip=client_ip,
                user_agent=user_agent,
            )
    except Exception:
        if new_image is not None:
            cleanup_catalog_images([new_image])
        raise

    if new_image is not None and (old_path or old_public_id) and old_path != media.image_path:
        delete_catalog_image_if_unreferenced(old_path, cloudinary_public_id=old_public_id)

    return media


def set_project_cover_media(
    project: PortfolioProject,
    media_id: int,
    *,
    admin: Admin | None = None,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> PortfolioMedia:
    media = _get_project_media_or_404(project, media_id)
    with db_transaction():
        db.session.query(PortfolioMedia).filter(
            PortfolioMedia.project_id == project.id,
            PortfolioMedia.id != media.id,
            PortfolioMedia.is_cover.is_(True),
        ).update({"is_cover": False})
        db.session.flush()
        media.is_cover = True
        _audit(
            admin=admin,
            action="set_cover_media",
            entity_type="portfolio_media",
            entity_id=media.id,
            description=f"Set media #{media.id} as cover image on '{project.slug}'.",
            details={"project_id": project.id},
            client_ip=client_ip,
            user_agent=user_agent,
        )
    return media


def move_project_media(
    project: PortfolioProject,
    media_id: int,
    direction: str,
    *,
    admin: Admin | None = None,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> list[PortfolioMedia]:
    """Accessible single-step move up/down preserving sequential ordering."""
    ordered = (
        db.session.query(PortfolioMedia)
        .filter(PortfolioMedia.project_id == project.id)
        .order_by(PortfolioMedia.display_order.asc(), PortfolioMedia.id.asc())
        .all()
    )
    ids = [item.id for item in ordered]
    if media_id not in ids:
        raise CatalogNotFoundError("Media item not found on this project.")

    idx = ids.index(media_id)
    target_idx = idx - 1 if direction == "up" else idx + 1
    if 0 <= target_idx < len(ordered):
        ordered[idx], ordered[target_idx] = ordered[target_idx], ordered[idx]
        with db_transaction():
            for order_pos, item in enumerate(ordered):
                item.display_order = order_pos
            _audit(
                admin=admin,
                action="reorder_media",
                entity_type="portfolio_project",
                entity_id=project.id,
                description=f"Reordered gallery media on project '{project.slug}'.",
                details={"media_ids": [item.id for item in ordered]},
                client_ip=client_ip,
                user_agent=user_agent,
            )
    return ordered


def reorder_project_media(
    project: PortfolioProject,
    ordered_ids: list[int],
    *,
    admin: Admin | None = None,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> None:
    """Apply explicit full gallery order after validating strict ownership."""
    existing = (
        db.session.query(PortfolioMedia)
        .filter(PortfolioMedia.project_id == project.id)
        .all()
    )
    by_id = {item.id: item for item in existing}
    if len(ordered_ids) != len(by_id) or set(ordered_ids) != set(by_id.keys()):
        raise CatalogValidationError(
            "order",
            "Submitted media order does not match this project's gallery items.",
        )

    with db_transaction():
        for pos, mid in enumerate(ordered_ids):
            by_id[mid].display_order = pos
        _audit(
            admin=admin,
            action="reorder_media",
            entity_type="portfolio_project",
            entity_id=project.id,
            description=f"Reordered gallery media on project '{project.slug}'.",
            details={"media_ids": ordered_ids},
            client_ip=client_ip,
            user_agent=user_agent,
        )


def delete_project_media_item(
    project: PortfolioProject,
    media_id: int,
    *,
    admin: Admin | None = None,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> None:
    media = _get_project_media_or_404(project, media_id)
    old_path = media.image_path
    old_public_id = media.cloudinary_public_id
    was_cover = bool(media.is_cover)

    with db_transaction():
        db.session.delete(media)
        db.session.flush()

        if was_cover:
            next_item = (
                db.session.query(PortfolioMedia)
                .filter(PortfolioMedia.project_id == project.id)
                .order_by(PortfolioMedia.display_order.asc(), PortfolioMedia.id.asc())
                .first()
            )
            if next_item is not None:
                next_item.is_cover = True

        _audit(
            admin=admin,
            action="delete_media",
            entity_type="portfolio_media",
            entity_id=media_id,
            description=f"Deleted gallery image #{media_id} from project '{project.slug}'.",
            details={"project_id": project.id},
            client_ip=client_ip,
            user_agent=user_agent,
        )

    if old_path or old_public_id:
        delete_catalog_image_if_unreferenced(old_path, cloudinary_public_id=old_public_id)
