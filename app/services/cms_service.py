"""Bilingual Website CMS with Draft/Published staging, preview, revisions & validation."""

from __future__ import annotations

import json
import re
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import joinedload, selectinload

from app.extensions import db, db_transaction
from app.models import (
    ActivityLog,
    Admin,
    ContentTranslation,
    MediaAsset,
    WebsiteContent,
    WebsiteContentRevision,
    utc_now,
)
from app.services.public_cache import get_cached, invalidate_public_cache
from app.services.public_catalog import (
    resolve_public_media_url,
    resolve_public_thumbnail_url,
)
from app.services.site_config_service import validate_safe_internal_path

CMS_PAGE_OPTIONS: tuple[tuple[str, str], ...] = (
    ("home", "Homepage"),
    ("about", "About Us Page"),
    ("contact", "Contact Page"),
    ("privacy", "Privacy Policy Page"),
    ("terms", "Terms & Conditions Page"),
)

CMS_SECTION_CATALOG: dict[str, tuple[tuple[str, str], ...]] = {
    "home": (
        ("hero", "Hero Section (Headline, Lead & Primary Actions)"),
        ("intro", "Studio Introduction Section"),
        ("services_intro", "Featured Services Section Heading"),
        ("portfolio_intro", "Featured Portfolio Section Heading"),
        ("why_choose_us", "Why Choose Us Section"),
        ("cta", "Homepage Bottom Call to Action"),
    ),
    "about": (
        ("devotional", "Devotional Opening Banner (Optional Image)"),
        ("intro", "About Hero & Introduction"),
        ("owner", "Owner Profile Section"),
        ("commitment", "Our Commitment Section"),
        ("description", "Business Description / Overview"),
        ("mission", "Mission"),
        ("vision", "Vision"),
        ("values", "Studio Values & Approach"),
    ),
    "contact": (("intro", "Contact Page Intro Banner"),),
    "privacy": (
        ("section_1", "Privacy Notice Section 1"),
        ("section_2", "Privacy Notice Section 2"),
    ),
    "terms": (
        ("section_1", "Terms & Conditions Section 1"),
        ("section_2", "Terms & Conditions Section 2"),
    ),
}

_SECTION_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,98}$")
_PAGE_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,58}$")


class CmsValidationError(ValueError):
    """Raised when CMS section inputs or structured links violate validation rules."""

    def __init__(self, field: str | None, message: str) -> None:
        self.field = field
        super().__init__(message)


class CmsNotFoundError(LookupError):
    """Raised when a CMS section or revision does not exist."""


class CmsStateError(ValueError):
    """Raised when a CMS publish/unpublish action is invalid in current state."""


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
            entity_type="website_content",
            entity_id=entity_id,
            admin_id=admin.id,
            description=description,
            details=details,
            ip_address=client_ip,
            user_agent=user_agent,
        )
    )


def _decode_meta(raw_meta: str | None) -> dict[str, str]:
    if not raw_meta:
        return {}
    try:
        loaded = json.loads(raw_meta)
        if isinstance(loaded, dict):
            return {
                str(k): str(v)
                for k, v in loaded.items()
                if isinstance(v, (str, int, float)) and str(v).strip()
            }
    except ValueError:
        pass
    return {}


def _build_structured_meta(
    *,
    eyebrow: str | None,
    primary_cta_label: str | None,
    primary_cta_url: str | None,
    secondary_cta_label: str | None,
    secondary_cta_url: str | None,
    field_prefix: str,
) -> str | None:
    data: dict[str, str] = {}
    eb = (eyebrow or "").strip()
    if eb:
        if len(eb) > 120:
            raise CmsValidationError(f"{field_prefix}_eyebrow", "Eyebrow cannot exceed 120 chars.")
        data["eyebrow"] = eb

    p_lbl = (primary_cta_label or "").strip()
    p_url = validate_safe_internal_path(
        primary_cta_url,
        field=f"{field_prefix}_primary_cta_url",
        label="Primary CTA URL",
    )
    if p_lbl:
        if len(p_lbl) > 80:
            raise CmsValidationError(f"{field_prefix}_primary_cta_label", "CTA label max 80 chars.")
        data["primary_cta_label"] = p_lbl
    if p_url:
        data["primary_cta_url"] = p_url

    s_lbl = (secondary_cta_label or "").strip()
    s_url = validate_safe_internal_path(
        secondary_cta_url,
        field=f"{field_prefix}_secondary_cta_url",
        label="Secondary CTA URL",
    )
    if s_lbl:
        if len(s_lbl) > 80:
            raise CmsValidationError(f"{field_prefix}_secondary_cta_label", "CTA label max 80 chars.")
        data["secondary_cta_label"] = s_lbl
    if s_url:
        data["secondary_cta_url"] = s_url

    return json.dumps(data, ensure_ascii=False) if data else None


def _snapshot_from_content(content: WebsiteContent) -> dict[str, Any]:
    """Serialize live published translations + settings of a WebsiteContent record."""
    tr_en = content.get_translation("en", fallback="en")
    tr_mr = content.get_translation("mr", fallback="mr")
    return {
        "display_order": int(content.display_order or 0),
        "is_active": bool(content.is_active),
        "media_asset_id": content.media_asset_id,
        "en": {
            "title": (tr_en.title or "") if tr_en else "",
            "body": (tr_en.body or "") if tr_en else "",
            "meta": _decode_meta(tr_en.meta_json) if tr_en else {},
        },
        "mr": {
            "title": (tr_mr.title or "") if tr_mr else "",
            "body": (tr_mr.body or "") if tr_mr else "",
            "meta": _decode_meta(tr_mr.meta_json) if tr_mr else {},
        },
    }


def _append_revision(
    content: WebsiteContent,
    *,
    action: str,
    publish_status: str,
    snapshot: dict[str, Any],
    summary: str,
    admin: Admin,
) -> WebsiteContentRevision:
    max_rev = (
        db.session.query(func.max(WebsiteContentRevision.revision_number))
        .filter(WebsiteContentRevision.content_id == content.id)
        .scalar()
        or 0
    )
    rev = WebsiteContentRevision(
        content_id=content.id,
        revision_number=int(max_rev) + 1,
        publish_status=publish_status,
        action=action,
        snapshot_json=json.dumps(snapshot, ensure_ascii=False),
        change_summary=summary[:300],
        created_by_admin_id=admin.id,
    )
    db.session.add(rev)
    return rev


def get_cms_block_or_404(content_id: int) -> WebsiteContent:
    """Load WebsiteContent with translations, media asset & revision history."""
    block = (
        db.session.query(WebsiteContent)
        .options(
            selectinload(WebsiteContent.translations),
            joinedload(WebsiteContent.media_asset),
            joinedload(WebsiteContent.updated_by_admin),
            joinedload(WebsiteContent.published_by_admin),
            selectinload(WebsiteContent.revisions).joinedload(
                WebsiteContentRevision.created_by_admin
            ),
        )
        .filter(WebsiteContent.id == content_id)
        .first()
    )
    if block is None:
        raise CmsNotFoundError("CMS content section not found.")
    return block


def get_cms_editor_state(content: WebsiteContent) -> dict[str, Any]:
    """Return active draft payload if present, otherwise current translations for admin editor."""
    if content.has_draft_changes and content.draft_payload_json:
        try:
            draft = json.loads(content.draft_payload_json)
            if isinstance(draft, dict):
                return draft
        except ValueError:
            pass
    return _snapshot_from_content(content)


def list_cms_blocks_admin(*, page_filter: str = "all", status_filter: str = "all") -> list[WebsiteContent]:
    """List CMS sections ordered cleanly by page and display_order."""
    query = (
        db.session.query(WebsiteContent)
        .options(
            selectinload(WebsiteContent.translations),
            joinedload(WebsiteContent.media_asset),
            joinedload(WebsiteContent.updated_by_admin),
        )
    )
    if page_filter and page_filter != "all":
        query = query.filter(WebsiteContent.page_key == page_filter.strip().lower())
    if status_filter in {"draft", "published"}:
        query = query.filter(WebsiteContent.publish_status == status_filter)
    elif status_filter == "pending_draft":
        query = query.filter(WebsiteContent.has_draft_changes.is_(True))

    return query.order_by(
        WebsiteContent.page_key.asc(),
        WebsiteContent.display_order.asc(),
        WebsiteContent.id.asc(),
    ).all()


def _validate_cms_payload(
    *,
    title_en: str | None,
    body_en: str | None,
    eyebrow_en: str | None,
    primary_cta_label_en: str | None,
    primary_cta_url_en: str | None,
    secondary_cta_label_en: str | None,
    secondary_cta_url_en: str | None,
    title_mr: str | None,
    body_mr: str | None,
    eyebrow_mr: str | None,
    primary_cta_label_mr: str | None,
    primary_cta_url_mr: str | None,
    secondary_cta_label_mr: str | None,
    secondary_cta_url_mr: str | None,
    media_asset_id: int | None,
    display_order: int,
    is_active: bool,
) -> dict[str, Any]:
    t_en = (title_en or "").strip()
    b_en = (body_en or "").strip()
    t_mr = (title_mr or "").strip()
    b_mr = (body_mr or "").strip()

    if len(t_en) > 255 or len(t_mr) > 255:
        raise CmsValidationError("title_en", "Heading cannot exceed 255 characters.")
    if not t_en and not b_en and not t_mr and not b_mr and not media_asset_id:
        raise CmsValidationError(
            "title_en",
            "Provide at least a heading, body text, or attached image for this section.",
        )

    asset_id: int | None = None
    if media_asset_id and int(media_asset_id) > 0:
        found = (
            db.session.query(MediaAsset.id)
            .filter(MediaAsset.id == int(media_asset_id), MediaAsset.deleted_at.is_(None))
            .first()
        )
        if found is None:
            raise CmsValidationError("media_asset_id", "Selected image was not found.")
        asset_id = int(media_asset_id)

    meta_en_str = _build_structured_meta(
        eyebrow=eyebrow_en,
        primary_cta_label=primary_cta_label_en,
        primary_cta_url=primary_cta_url_en,
        secondary_cta_label=secondary_cta_label_en,
        secondary_cta_url=secondary_cta_url_en,
        field_prefix="en",
    )
    meta_mr_str = _build_structured_meta(
        eyebrow=eyebrow_mr,
        primary_cta_label=primary_cta_label_mr,
        primary_cta_url=primary_cta_url_mr,
        secondary_cta_label=secondary_cta_label_mr,
        secondary_cta_url=secondary_cta_url_mr,
        field_prefix="mr",
    )

    return {
        "display_order": max(0, int(display_order or 0)),
        "is_active": bool(is_active),
        "media_asset_id": asset_id,
        "en": {
            "title": t_en,
            "body": b_en,
            "meta": json.loads(meta_en_str) if meta_en_str else {},
        },
        "mr": {
            "title": t_mr,
            "body": b_mr,
            "meta": json.loads(meta_mr_str) if meta_mr_str else {},
        },
    }


def _apply_snapshot_to_live_columns(content: WebsiteContent, snapshot: dict[str, Any]) -> None:
    content.display_order = int(snapshot.get("display_order", 0))
    content.is_active = bool(snapshot.get("is_active", True))
    content.media_asset_id = snapshot.get("media_asset_id")

    by_lang = {tr.language_code: tr for tr in content.translations}
    for lang in ("en", "mr"):
        lang_data = snapshot.get(lang) or {}
        meta_obj = lang_data.get("meta") or {}
        meta_str = json.dumps(meta_obj, ensure_ascii=False) if meta_obj else None
        tr = by_lang.get(lang)
        if tr is None:
            tr = ContentTranslation(content_id=content.id, language_code=lang)
            content.translations.append(tr)
        tr.title = (lang_data.get("title") or "").strip() or None
        tr.body = (lang_data.get("body") or "").strip() or None
        tr.meta_json = meta_str


def create_cms_block(
    *,
    page_key: str,
    section_key: str,
    content_type: str = "text",
    admin: Admin,
    client_ip: str | None = None,
    user_agent: str | None = None,
    **fields: Any,
) -> WebsiteContent:
    """Create a new CMS section safely in 'draft' status (never exposed publicly)."""
    clean_page = (page_key or "").strip().lower()
    clean_sec = (section_key or "").strip().lower()
    if not _PAGE_KEY_RE.match(clean_page):
        raise CmsValidationError(
            "page_key", "Page key must use lowercase letters, numbers, '-' or '_'."
        )
    if not _SECTION_KEY_RE.match(clean_sec):
        raise CmsValidationError(
            "section_key", "Section key must use lowercase letters, numbers, '-' or '_'."
        )

    existing = (
        db.session.query(WebsiteContent.id)
        .filter_by(page_key=clean_page, section_key=clean_sec)
        .first()
    )
    if existing is not None:
        raise CmsValidationError(
            "section_key",
            f"Section '{clean_page}.{clean_sec}' already exists. Edit the existing section instead.",
        )

    snapshot = _validate_cms_payload(
        title_en=fields.get("title_en"),
        body_en=fields.get("body_en"),
        eyebrow_en=fields.get("eyebrow_en"),
        primary_cta_label_en=fields.get("primary_cta_label_en"),
        primary_cta_url_en=fields.get("primary_cta_url_en"),
        secondary_cta_label_en=fields.get("secondary_cta_label_en"),
        secondary_cta_url_en=fields.get("secondary_cta_url_en"),
        title_mr=fields.get("title_mr"),
        body_mr=fields.get("body_mr"),
        eyebrow_mr=fields.get("eyebrow_mr"),
        primary_cta_label_mr=fields.get("primary_cta_label_mr"),
        primary_cta_url_mr=fields.get("primary_cta_url_mr"),
        secondary_cta_label_mr=fields.get("secondary_cta_label_mr"),
        secondary_cta_url_mr=fields.get("secondary_cta_url_mr"),
        media_asset_id=fields.get("media_asset_id"),
        display_order=int(fields.get("display_order") or 0),
        is_active=bool(fields.get("is_active", True)),
    )

    with db_transaction() as session:
        content = WebsiteContent(
            page_key=clean_page,
            section_key=clean_sec,
            content_type=content_type,
            display_order=snapshot["display_order"],
            is_active=snapshot["is_active"],
            publish_status="draft",
            has_draft_changes=False,
            media_asset_id=snapshot["media_asset_id"],
            updated_by_admin_id=admin.id,
        )
        session.add(content)
        session.flush()
        _apply_snapshot_to_live_columns(content, snapshot)
        session.flush()
        _append_revision(
            content,
            action="create_draft",
            publish_status="draft",
            snapshot=snapshot,
            summary=f"Created draft for {clean_page}.{clean_sec}",
            admin=admin,
        )
        _audit(
            admin=admin,
            action="create",
            entity_id=content.id,
            description=f"Created draft CMS block '{clean_page}.{clean_sec}'.",
            details={"page_key": clean_page, "section_key": clean_sec, "status": "draft"},
            client_ip=client_ip,
            user_agent=user_agent,
        )
    return content


def save_cms_block_draft(
    content: WebsiteContent,
    *,
    admin: Admin,
    client_ip: str | None = None,
    user_agent: str | None = None,
    **fields: Any,
) -> WebsiteContent:
    """Save CMS edits as draft without altering currently published public content."""
    snapshot = _validate_cms_payload(
        title_en=fields.get("title_en"),
        body_en=fields.get("body_en"),
        eyebrow_en=fields.get("eyebrow_en"),
        primary_cta_label_en=fields.get("primary_cta_label_en"),
        primary_cta_url_en=fields.get("primary_cta_url_en"),
        secondary_cta_label_en=fields.get("secondary_cta_label_en"),
        secondary_cta_url_en=fields.get("secondary_cta_url_en"),
        title_mr=fields.get("title_mr"),
        body_mr=fields.get("body_mr"),
        eyebrow_mr=fields.get("eyebrow_mr"),
        primary_cta_label_mr=fields.get("primary_cta_label_mr"),
        primary_cta_url_mr=fields.get("primary_cta_url_mr"),
        secondary_cta_label_mr=fields.get("secondary_cta_label_mr"),
        secondary_cta_url_mr=fields.get("secondary_cta_url_mr"),
        media_asset_id=fields.get("media_asset_id"),
        display_order=int(fields.get("display_order") or 0),
        is_active=bool(fields.get("is_active", True)),
    )

    with db_transaction():
        content.updated_by_admin_id = admin.id
        if content.publish_status == "draft":
            _apply_snapshot_to_live_columns(content, snapshot)
            content.has_draft_changes = False
            content.draft_payload_json = None
        else:
            # Keep live published ContentTranslation completely intact while saving staged draft!
            content.draft_payload_json = json.dumps(snapshot, ensure_ascii=False)
            content.has_draft_changes = True

        _append_revision(
            content,
            action="draft_save",
            publish_status="draft",
            snapshot=snapshot,
            summary=f"Saved draft edits for {content.page_key}.{content.section_key}",
            admin=admin,
        )
        _audit(
            admin=admin,
            action="edit",
            entity_id=content.id,
            description=f"Saved draft updates for CMS block '{content.page_key}.{content.section_key}'.",
            details={"publish_status": content.publish_status, "has_pending_draft": content.has_draft_changes},
            client_ip=client_ip,
            user_agent=user_agent,
        )
    return content


def publish_cms_block(
    content: WebsiteContent,
    *,
    admin: Admin,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> WebsiteContent:
    """Promote draft changes (if any) and mark section published on public routes."""
    with db_transaction():
        if content.has_draft_changes and content.draft_payload_json:
            try:
                draft_snap = json.loads(content.draft_payload_json)
            except ValueError as exc:
                raise CmsStateError("Stored draft payload is corrupt.") from exc
            _apply_snapshot_to_live_columns(content, draft_snap)
            content.draft_payload_json = None
            content.has_draft_changes = False

        content.publish_status = "published"
        content.published_at = utc_now()
        content.published_by_admin_id = admin.id
        content.updated_by_admin_id = admin.id

        live_snap = _snapshot_from_content(content)
        _append_revision(
            content,
            action="publish",
            publish_status="published",
            snapshot=live_snap,
            summary=f"Published {content.page_key}.{content.section_key}",
            admin=admin,
        )
        _audit(
            admin=admin,
            action="publish",
            entity_id=content.id,
            description=f"Published CMS block '{content.page_key}.{content.section_key}'.",
            details={"page_key": content.page_key, "section_key": content.section_key},
            client_ip=client_ip,
            user_agent=user_agent,
        )
    invalidate_public_cache()
    return content


def unpublish_cms_block(
    content: WebsiteContent,
    *,
    admin: Admin,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> WebsiteContent:
    """Withdraw a published CMS section back to draft without deleting copy."""
    if content.publish_status != "published":
        raise CmsStateError("CMS section is already in draft state.")

    with db_transaction():
        # Preserve any staged edits or existing copy seamlessly in draft mode
        if content.has_draft_changes and content.draft_payload_json:
            try:
                staged = json.loads(content.draft_payload_json)
                _apply_snapshot_to_live_columns(content, staged)
            except ValueError:
                pass
            content.draft_payload_json = None
            content.has_draft_changes = False

        content.publish_status = "draft"
        content.updated_by_admin_id = admin.id
        snap = _snapshot_from_content(content)
        _append_revision(
            content,
            action="unpublish",
            publish_status="draft",
            snapshot=snap,
            summary=f"Unpublished {content.page_key}.{content.section_key}",
            admin=admin,
        )
        _audit(
            admin=admin,
            action="unpublish",
            entity_id=content.id,
            description=f"Unpublished CMS block '{content.page_key}.{content.section_key}'.",
            details={"page_key": content.page_key, "section_key": content.section_key},
            client_ip=client_ip,
            user_agent=user_agent,
        )
    invalidate_public_cache()
    return content


def restore_cms_revision_as_draft(
    content: WebsiteContent,
    revision_id: int,
    *,
    admin: Admin,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> WebsiteContent:
    """Load an earlier WebsiteContentRevision into editable draft state."""
    rev = (
        db.session.query(WebsiteContentRevision)
        .filter_by(id=revision_id, content_id=content.id)
        .first()
    )
    if rev is None:
        raise CmsNotFoundError("Requested revision not found for this CMS section.")

    try:
        snapshot = json.loads(rev.snapshot_json)
    except ValueError as exc:
        raise CmsStateError("Revision snapshot is malformed.") from exc

    with db_transaction():
        content.updated_by_admin_id = admin.id
        if content.publish_status == "draft":
            _apply_snapshot_to_live_columns(content, snapshot)
            content.has_draft_changes = False
            content.draft_payload_json = None
        else:
            content.draft_payload_json = json.dumps(snapshot, ensure_ascii=False)
            content.has_draft_changes = True

        _append_revision(
            content,
            action="restore_draft",
            publish_status="draft",
            snapshot=snapshot,
            summary=f"Restored revision #{rev.revision_number} to draft",
            admin=admin,
        )
        _audit(
            admin=admin,
            action="restore",
            entity_id=content.id,
            description=f"Restored CMS revision #{rev.revision_number} as draft for '{content.page_key}.{content.section_key}'.",
            details={"restored_revision_id": rev.id, "restored_revision_number": rev.revision_number},
            client_ip=client_ip,
            user_agent=user_agent,
        )
    return content


def format_cms_section_view(
    snapshot_lang: dict[str, Any],
    *,
    section_key: str,
    lang: str,
    media_asset: MediaAsset | None,
) -> dict[str, Any] | None:
    """Format a safe plain-text section view for public pages or admin preview."""
    meta = snapshot_lang.get("meta") or {}
    title = (snapshot_lang.get("title") or "").strip() or None
    body = (snapshot_lang.get("body") or "").strip() or None
    media_url = (
        resolve_public_media_url(
            media_asset.asset_key, cloudinary_url=media_asset.cloudinary_url
        )
        if media_asset
        else None
    )
    thumb_url = (
        resolve_public_thumbnail_url(
            media_asset.asset_key, cloudinary_url=media_asset.cloudinary_url
        )
        if media_asset
        else None
    )
    media_alt = media_asset.get_alt_text(lang) if media_asset else ""
    media_caption = (
        (media_asset.caption_mr if lang == "mr" and media_asset.caption_mr else media_asset.caption_en)
        if media_asset
        else None
    )

    if not title and not body and not media_url:
        return None

    return {
        "section_key": section_key,
        "title": title,
        "body": body,
        "paragraphs": [p.strip() for p in body.split("\n\n") if p.strip()] if body else [],
        "language": lang,
        "eyebrow": meta.get("eyebrow"),
        "primary_cta_label": meta.get("primary_cta_label"),
        "primary_cta_url": meta.get("primary_cta_url"),
        "secondary_cta_label": meta.get("secondary_cta_label"),
        "secondary_cta_url": meta.get("secondary_cta_url"),
        "media_url": media_url,
        "thumb_url": thumb_url or media_url,
        "media_alt": media_alt,
        "media_caption": media_caption,
        "is_decorative": bool(media_asset.is_decorative) if media_asset else False,
    }


def get_published_page_sections(page_key: str, lang: str) -> dict[str, dict[str, Any]]:
    """Fetch strictly active + published CMS sections with safe in-process caching."""
    active_lang = "mr" if lang == "mr" else "en"
    clean_page = page_key.strip().lower()

    def _compute() -> dict[str, dict[str, Any]]:
        blocks = (
            db.session.query(WebsiteContent)
            .options(
                selectinload(WebsiteContent.translations),
                joinedload(WebsiteContent.media_asset),
            )
            .filter(
                WebsiteContent.page_key == clean_page,
                WebsiteContent.is_active.is_(True),
                WebsiteContent.publish_status == "published",
            )
            .order_by(WebsiteContent.display_order.asc(), WebsiteContent.id.asc())
            .all()
        )
        out: dict[str, dict[str, Any]] = {}
        for blk in blocks:
            tr = blk.get_translation(active_lang, fallback="en")
            if tr is None and blk.media_asset is None:
                continue
            snap_lang = {
                "title": tr.title if tr else "",
                "body": tr.body if tr else "",
                "meta": _decode_meta(tr.meta_json) if tr else {},
            }
            media = (
                blk.media_asset
                if blk.media_asset and blk.media_asset.deleted_at is None
                else None
            )
            formatted = format_cms_section_view(
                snap_lang,
                section_key=blk.section_key,
                lang=tr.language_code if tr else active_lang,
                media_asset=media,
            )
            if formatted:
                out[blk.section_key] = formatted
        return out

    try:
        return get_cached(f"cms_{clean_page}_{active_lang}", _compute)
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
                "CMS sections query failed for page=%s lang=%s: %s",
                clean_page,
                active_lang,
                exc.__class__.__name__,
            )
        except RuntimeError:
            pass
        return {}


def get_cms_preview_context(
    content: WebsiteContent, *, lang: str = "en", mode: str = "draft"
) -> dict[str, Any]:
    """Assemble preview context for either staged draft or currently published version."""
    active_lang = "mr" if lang == "mr" else "en"
    if mode == "published" or (not content.has_draft_changes and content.publish_status == "published"):
        snap = _snapshot_from_content(content)
        effective_mode = "published"
    else:
        snap = get_cms_editor_state(content)
        effective_mode = "draft"

    lang_snap = snap.get(active_lang) or {}
    if not lang_snap.get("title") and not lang_snap.get("body"):
        lang_snap = snap.get("en") or {}

    asset_id = snap.get("media_asset_id")
    media_asset = (
        db.session.query(MediaAsset)
        .filter(MediaAsset.id == asset_id, MediaAsset.deleted_at.is_(None))
        .first()
        if asset_id
        else None
    )
    rendered = format_cms_section_view(
        lang_snap,
        section_key=content.section_key,
        lang=active_lang,
        media_asset=media_asset,
    )
    return {
        "content": content,
        "lang": active_lang,
        "preview_mode": effective_mode,
        "rendered_section": rendered,
    }
