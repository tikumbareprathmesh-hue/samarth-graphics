"""Bilingual SEO metadata resolution, dynamic sitemap.xml, robots.txt & verified JSON-LD."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from typing import Any
from urllib.parse import urlsplit

from flask import request, url_for
from sqlalchemy.orm import joinedload, selectinload

from app.extensions import db, db_transaction
from app.models import (
    ActivityLog,
    Admin,
    MediaAsset,
    PageSeoSetting,
    PortfolioCategory,
    PortfolioProject,
    Service,
    ServiceCategory,
)
from app.models.content import SEO_PAGE_KEYS
from app.services.public_cache import get_cached, invalidate_public_cache
from app.services.public_catalog import resolve_public_media_url
from app.services.site_config_service import get_public_business_profile

ALLOWED_ROBOTS_DIRECTIVES: tuple[str, ...] = (
    "index, follow",
    "noindex, follow",
    "index, nofollow",
    "noindex, nofollow",
)

_PAGE_ENDPOINT_MAP: dict[str, tuple[str, str]] = {
    "home": ("main.index", "Homepage"),
    "services": ("services.index", "Services Directory"),
    "portfolio": ("portfolio.index", "Portfolio Showcase"),
    "about": ("main.about", "About Us"),
    "contact": ("main.contact", "Contact Us"),
    "quote": ("enquiries.quote", "Project Enquiry"),
    "privacy": ("main.privacy", "Privacy Policy"),
    "terms": ("main.terms", "Terms & Conditions"),
}


class SeoValidationError(ValueError):
    """Raised when per-page SEO inputs violate length, URL, or robots rules."""

    def __init__(self, field: str | None, message: str) -> None:
        self.field = field
        super().__init__(message)


def _validate_canonical_url(raw: str | None) -> str | None:
    if raw is None or not str(raw).strip():
        return None
    cleaned = str(raw).strip()
    if len(cleaned) > 500 or any(ord(ch) < 32 for ch in cleaned) or "\\" in cleaned:
        raise SeoValidationError("canonical_url", "Canonical URL contains invalid characters.")
    if cleaned.startswith("/"):
        if cleaned.startswith("//") or "@" in cleaned:
            raise SeoValidationError("canonical_url", "Invalid relative canonical path.")
        return cleaned
    parsed = urlsplit(cleaned)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        raise SeoValidationError(
            "canonical_url",
            "Canonical URL must start with '/', 'https://', or 'http://'.",
        )
    return cleaned


def _audit(
    *,
    admin: Admin,
    action: str,
    entity_id: int | str | None,
    description: str,
    details: dict[str, Any] | None = None,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> None:
    db.session.add(
        ActivityLog.record(
            action=action,
            entity_type="seo_setting",
            entity_id=entity_id,
            admin_id=admin.id,
            description=description,
            details=details,
            ip_address=client_ip,
            user_agent=user_agent,
        )
    )


def list_seo_settings_admin() -> list[dict[str, Any]]:
    """Return every indexable public page paired with configured EN & MR SEO rows."""
    rows = (
        db.session.query(PageSeoSetting)
        .options(joinedload(PageSeoSetting.og_image_asset))
        .all()
    )
    by_pair = {(row.page_key, row.language_code): row for row in rows}
    items: list[dict[str, Any]] = []
    for page_key in SEO_PAGE_KEYS:
        _ep, label = _PAGE_ENDPOINT_MAP[page_key]
        items.append(
            {
                "page_key": page_key,
                "label": label,
                "en": by_pair.get((page_key, "en")),
                "mr": by_pair.get((page_key, "mr")),
            }
        )
    return items


def get_seo_pair_for_admin(page_key: str) -> dict[str, Any]:
    """Return current EN & MR PageSeoSetting rows for a known public page."""
    clean_key = (page_key or "").strip().lower()
    if clean_key not in SEO_PAGE_KEYS:
        raise SeoValidationError("page_key", "Unknown SEO page key.")
    rows = (
        db.session.query(PageSeoSetting)
        .options(joinedload(PageSeoSetting.og_image_asset))
        .filter(PageSeoSetting.page_key == clean_key)
        .all()
    )
    by_lang = {row.language_code: row for row in rows}
    return {
        "page_key": clean_key,
        "label": _PAGE_ENDPOINT_MAP[clean_key][1],
        "en": by_lang.get("en"),
        "mr": by_lang.get("mr"),
    }


def upsert_page_seo_pair(
    page_key: str,
    *,
    en_data: dict[str, Any],
    mr_data: dict[str, Any],
    admin: Admin,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> dict[str, Any]:
    """Validate and update English & Marathi SEO settings for `page_key` cleanly."""
    clean_key = (page_key or "").strip().lower()
    if clean_key not in SEO_PAGE_KEYS:
        raise SeoValidationError("page_key", "Unknown SEO page key.")

    validated_by_lang: dict[str, dict[str, Any]] = {}
    for lang, payload in (("en", en_data), ("mr", mr_data)):
        seo_title = (payload.get("seo_title") or "").strip() or None
        meta_desc = (payload.get("meta_description") or "").strip() or None
        og_title = (payload.get("og_title") or "").strip() or None
        og_desc = (payload.get("og_description") or "").strip() or None
        if seo_title and len(seo_title) > 160:
            raise SeoValidationError(f"{lang}_seo_title", "SEO title max 160 characters.")
        if meta_desc and len(meta_desc) > 320:
            raise SeoValidationError(f"{lang}_meta_description", "Meta description max 320 characters.")
        if og_title and len(og_title) > 160:
            raise SeoValidationError(f"{lang}_og_title", "Open Graph title max 160 characters.")
        if og_desc and len(og_desc) > 320:
            raise SeoValidationError(f"{lang}_og_description", "Open Graph description max 320 characters.")

        canonical = _validate_canonical_url(payload.get("canonical_url"))
        robots = (payload.get("robots_directive") or "index, follow").strip().lower()
        if robots not in ALLOWED_ROBOTS_DIRECTIVES:
            raise SeoValidationError(f"{lang}_robots_directive", "Unsupported robots directive.")

        og_asset_id: int | None = None
        raw_asset_id = payload.get("og_image_asset_id")
        if raw_asset_id and int(raw_asset_id) > 0:
            asset = (
                db.session.query(MediaAsset.id)
                .filter(MediaAsset.id == int(raw_asset_id), MediaAsset.deleted_at.is_(None))
                .first()
            )
            if asset is None:
                raise SeoValidationError(
                    f"{lang}_og_image_asset_id", "Selected Open Graph image was not found."
                )
            og_asset_id = int(raw_asset_id)

        validated_by_lang[lang] = {
            "seo_title": seo_title,
            "meta_description": meta_desc,
            "canonical_url": canonical,
            "og_title": og_title,
            "og_description": og_desc,
            "og_image_asset_id": og_asset_id,
            "robots_directive": robots,
        }

    with db_transaction() as session:
        for lang, v in validated_by_lang.items():
            row = (
                session.query(PageSeoSetting)
                .filter_by(page_key=clean_key, language_code=lang)
                .first()
            )
            if row is None:
                row = PageSeoSetting(
                    page_key=clean_key,
                    language_code=lang,
                    updated_by_admin_id=admin.id,
                    **v,
                )
                session.add(row)
            else:
                for attr, val in v.items():
                    setattr(row, attr, val)
                row.updated_by_admin_id = admin.id

        _audit(
            admin=admin,
            action="update",
            entity_id=clean_key,
            description=f"Updated bilingual SEO metadata for '{clean_key}'.",
            details={
                "page_key": clean_key,
                "en_robots": validated_by_lang["en"]["robots_directive"],
                "mr_robots": validated_by_lang["mr"]["robots_directive"],
            },
            client_ip=client_ip,
            user_agent=user_agent,
        )

    invalidate_public_cache()
    return get_seo_pair_for_admin(clean_key)


def _endpoint_to_seo_page_key(endpoint: str | None) -> str | None:
    mapping = {
        "main.index": "home",
        "main.about": "about",
        "main.contact": "contact",
        "main.privacy": "privacy",
        "main.terms": "terms",
        "services.index": "services",
        "portfolio.index": "portfolio",
        "enquiries.quote": "quote",
    }
    return mapping.get(endpoint or "")


def resolve_public_seo_context(lang: str) -> dict[str, Any]:
    """Load cached PageSeoSetting overrides mapped by page_key for the active locale."""
    active_lang = "mr" if lang == "mr" else "en"

    def _compute() -> dict[str, dict[str, Any]]:
        rows = (
            db.session.query(PageSeoSetting)
            .options(joinedload(PageSeoSetting.og_image_asset))
            .filter(PageSeoSetting.language_code == active_lang)
            .all()
        )
        out: dict[str, dict[str, Any]] = {}
        for row in rows:
            og_url = None
            if row.og_image_asset and row.og_image_asset.deleted_at is None:
                rel = resolve_public_media_url(
                    row.og_image_asset.asset_key,
                    cloudinary_url=row.og_image_asset.cloudinary_url,
                )
                if rel:
                    og_url = rel
            out[row.page_key] = {
                "seo_title": row.seo_title,
                "meta_description": row.meta_description,
                "canonical_url": row.canonical_url,
                "og_title": row.og_title,
                "og_description": row.og_description,
                "og_image_rel_url": og_url,
                "robots_directive": row.robots_directive or "index, follow",
            }
        return out

    try:
        all_pages = get_cached(f"seo_pages_{active_lang}", _compute)
    except Exception as exc:
        from flask import current_app
        from sqlalchemy.exc import SQLAlchemyError

        if isinstance(exc, SQLAlchemyError):
            try:
                db.session.rollback()
            except SQLAlchemyError:
                pass
        try:
            current_app.logger.error(
                "SEO settings query failed for lang=%s: %s",
                active_lang,
                exc.__class__.__name__,
            )
        except RuntimeError:
            pass
        all_pages = {}

    current_page_key = _endpoint_to_seo_page_key(request.endpoint)
    page_cfg = all_pages.get(current_page_key or "", {})

    canonical_override = page_cfg.get("canonical_url")
    if canonical_override and canonical_override.startswith("/"):
        canonical_override = request.url_root.rstrip("/") + canonical_override

    biz = get_public_business_profile(active_lang)
    og_rel = page_cfg.get("og_image_rel_url")
    og_abs = None
    if og_rel:
        og_abs = (
            og_rel
            if og_rel.startswith(("http://", "https://"))
            else request.url_root.rstrip("/") + og_rel
        )
    elif biz.get("default_og_image_url"):
        default_rel = biz["default_og_image_url"]
        og_abs = (
            default_rel
            if default_rel.startswith(("http://", "https://"))
            else request.url_root.rstrip("/") + default_rel
        )

    robots_default = (
        "noindex, follow"
        if request.endpoint in {"main.contact_confirmation", "enquiries.quote_confirmation"}
        else "index, follow"
    )
    return {
        "page_key": current_page_key,
        "seo_title": page_cfg.get("seo_title"),
        "meta_description": page_cfg.get("meta_description"),
        "og_title": page_cfg.get("og_title") or page_cfg.get("seo_title"),
        "og_description": page_cfg.get("og_description") or page_cfg.get("meta_description"),
        "canonical_url": canonical_override,
        "og_image_url": og_abs,
        "robots_directive": page_cfg.get("robots_directive") or robots_default,
        "json_ld_items": build_page_json_ld(current_page_key, active_lang, biz),
    }


def build_page_json_ld(
    page_key: str | None,
    lang: str,
    biz: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Build strictly verified JSON-LD structured data without fabricated facts."""
    if page_key not in {"home", "about", "contact"}:
        return []

    profile = biz if biz is not None else get_public_business_profile(lang)
    brand_name = profile.get("business_name") or (
        "समर्थ ग्राफिक्स" if lang == "mr" else "Samarth Graphics"
    )
    base_root = request.url_root.rstrip("/")
    has_address = any(
        profile.get(k)
        for k in ("raw_street_address", "city", "state", "pin_code", "country")
    )
    has_contact = bool(profile.get("contact_phone") or profile.get("contact_email"))

    # Use LocalBusiness when physical address or contact details are configured, else Organization
    schema_type = "LocalBusiness" if (has_address or profile.get("business_hours")) else "Organization"
    org: dict[str, Any] = {
        "@context": "https://schema.org",
        "@type": schema_type,
        "name": brand_name,
        "url": base_root + url_for("main.index", lang_code=lang),
    }

    if profile.get("registered_business_name"):
        org["legalName"] = profile["registered_business_name"]
    if profile.get("owner_name"):
        org["founder"] = {"@type": "Person", "name": profile["owner_name"]}
    if profile.get("short_description"):
        org["description"] = profile["short_description"]
    if profile.get("logo_url"):
        logo_url = profile["logo_url"]
        org["logo"] = (
            logo_url
            if logo_url.startswith(("http://", "https://"))
            else base_root + logo_url
        )
    if profile.get("owner_photo_url"):
        owner_url = profile["owner_photo_url"]
        org["image"] = (
            owner_url
            if owner_url.startswith(("http://", "https://"))
            else base_root + owner_url
        )
    if profile.get("contact_phone"):
        org["telephone"] = profile["contact_phone"]
    if profile.get("contact_email"):
        org["email"] = profile["contact_email"]
    if has_contact or has_address:
        pass  # included explicitly above cleanly

    if has_address:
        addr_obj: dict[str, Any] = {"@type": "PostalAddress"}
        if profile.get("raw_street_address"):
            addr_obj["streetAddress"] = profile["raw_street_address"]
        if profile.get("city"):
            addr_obj["addressLocality"] = profile["city"]
        if profile.get("state"):
            addr_obj["addressRegion"] = profile["state"]
        if profile.get("pin_code"):
            addr_obj["postalCode"] = profile["pin_code"]
        if profile.get("country"):
            addr_obj["addressCountry"] = profile["country"]
        org["address"] = addr_obj

    if profile.get("business_hours") and profile.get("working_days"):
        hours_str = profile["working_days"]
        if profile.get("opening_time") and profile.get("closing_time"):
            hours_str = f"{hours_str} {profile['opening_time']}-{profile['closing_time']}"
        org["openingHours"] = hours_str

    if profile.get("socials"):
        org["sameAs"] = [item["url"] for item in profile["socials"] if item.get("url")]

    return [org]


def generate_sitemap_xml() -> str:
    """Dynamically assemble localized XML sitemap excluding drafts, admin, CRM & noindex routes."""
    base_root = request.url_root.rstrip("/")
    seo_rows = db.session.query(PageSeoSetting).all()
    noindex_pairs = {
        (row.page_key, row.language_code)
        for row in seo_rows
        if row.robots_directive and "noindex" in row.robots_directive.lower()
    }

    ns_sm = "http://www.sitemaps.org/schemas/sitemap/0.9"
    ns_xhtml = "http://www.w3.org/1999/xhtml"
    ET.register_namespace("", ns_sm)
    ET.register_namespace("xhtml", ns_xhtml)

    urlset = ET.Element(f"{{{ns_sm}}}urlset")

    def _add_url(
        loc_en: str,
        loc_mr: str,
        *,
        include_en: bool = True,
        include_mr: bool = True,
        lastmod: str | None = None,
    ) -> None:
        targets: list[str] = []
        if include_en:
            targets.append(loc_en)
        if include_mr:
            targets.append(loc_mr)
        for loc in targets:
            url_el = ET.SubElement(urlset, f"{{{ns_sm}}}url")
            ET.SubElement(url_el, f"{{{ns_sm}}}loc").text = loc
            if lastmod:
                ET.SubElement(url_el, f"{{{ns_sm}}}lastmod").text = lastmod
            if include_en:
                alt_en = ET.SubElement(url_el, f"{{{ns_xhtml}}}link")
                alt_en.set("rel", "alternate")
                alt_en.set("hreflang", "en")
                alt_en.set("href", loc_en)
            if include_mr:
                alt_mr = ET.SubElement(url_el, f"{{{ns_xhtml}}}link")
                alt_mr.set("rel", "alternate")
                alt_mr.set("hreflang", "mr")
                alt_mr.set("href", loc_mr)
            if include_en:
                alt_def = ET.SubElement(url_el, f"{{{ns_xhtml}}}link")
                alt_def.set("rel", "alternate")
                alt_def.set("hreflang", "x-default")
                alt_def.set("href", loc_en)

    # 1. Indexable core public pages
    for page_key in SEO_PAGE_KEYS:
        endpoint, _lbl = _PAGE_ENDPOINT_MAP[page_key]
        inc_en = (page_key, "en") not in noindex_pairs
        inc_mr = (page_key, "mr") not in noindex_pairs
        if not inc_en and not inc_mr:
            continue
        loc_en = base_root + url_for(endpoint, lang_code="en")
        loc_mr = base_root + url_for(endpoint, lang_code="mr")
        _add_url(loc_en, loc_mr, include_en=inc_en, include_mr=inc_mr)

    # Dedicated Video Gallery page
    _add_url(
        base_root + url_for("portfolio.videos", lang_code="en"),
        base_root + url_for("portfolio.videos", lang_code="mr"),
    )

    # 2. Active Services
    services = (
        db.session.query(Service)
        .join(ServiceCategory)
        .options(selectinload(Service.translations))
        .filter(
            Service.is_active.is_(True),
            Service.deleted_at.is_(None),
            ServiceCategory.is_active.is_(True),
            ServiceCategory.deleted_at.is_(None),
        )
        .order_by(Service.id.asc())
        .all()
    )
    for svc in services:
        loc_en = base_root + url_for("services.detail", lang_code="en", slug=svc.slug)
        loc_mr = base_root + url_for("services.detail", lang_code="mr", slug=svc.slug)
        mod = svc.updated_at.strftime("%Y-%m-%d") if svc.updated_at else None
        _add_url(loc_en, loc_mr, lastmod=mod)

    # 3. Published Portfolio Projects
    projects = (
        db.session.query(PortfolioProject)
        .join(PortfolioCategory)
        .options(selectinload(PortfolioProject.translations))
        .filter(
            PortfolioProject.is_published.is_(True),
            PortfolioProject.deleted_at.is_(None),
            PortfolioCategory.is_active.is_(True),
            PortfolioCategory.deleted_at.is_(None),
        )
        .order_by(PortfolioProject.id.asc())
        .all()
    )
    for proj in projects:
        loc_en = base_root + url_for("portfolio.detail", lang_code="en", slug=proj.slug)
        loc_mr = base_root + url_for("portfolio.detail", lang_code="mr", slug=proj.slug)
        mod = proj.updated_at.strftime("%Y-%m-%d") if proj.updated_at else None
        _add_url(loc_en, loc_mr, lastmod=mod)

    xml_body = ET.tostring(urlset, encoding="unicode")
    return f'<?xml version="1.0" encoding="UTF-8"?>\n{xml_body}\n'


def generate_robots_txt() -> str:
    """Return standards-compliant robots.txt protecting admin/private areas."""
    sitemap_url = request.url_root.rstrip("/") + url_for("seo.sitemap_xml")
    lines = [
        "User-agent: *",
        "Allow: /",
        "Disallow: /admin/",
        "Disallow: /uploads/",
        "Disallow: /api/",
        f"Sitemap: {sitemap_url}",
    ]
    return "\n".join(lines) + "\n"
