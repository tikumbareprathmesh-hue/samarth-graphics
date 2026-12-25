"""Centralized Business Settings, Brand Identity, Operating Hours, Footer & Tax Integration."""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import quote, urlsplit

from flask import current_app

from app.extensions import db, db_transaction
from app.models import ActivityLog, Admin, MediaAsset, SiteSetting
from app.models.validators import normalize_phone, validate_email
from app.services.public_cache import get_cached, invalidate_public_cache

_PIN_CODE_RE = re.compile(r"^[0-9A-Za-z\s-]{4,12}$")

_BUSINESS_SETTING_SPECS: dict[str, tuple[str, str, bool]] = {
    # group, value_type, is_public
    "business_name": ("business", "string", True),
    "registered_business_name": ("business", "string", True),
    "owner_name": ("business", "string", True),
    "experience_years": ("business", "string", True),
    "business_tagline": ("business", "string", True),
    "short_description": ("business", "text", True),
    # Brand & Owner Photo
    "logo_path": ("brand", "image", True),
    "logo_dark_path": ("brand", "image", True),
    "favicon_path": ("brand", "image", True),
    "default_og_image_path": ("brand", "image", True),
    "owner_photo_path": ("brand", "image", True),
    # Contact & Address
    "contact_phone": ("contact", "string", True),
    "secondary_phone": ("contact", "string", True),
    "whatsapp_number": ("contact", "string", True),
    "contact_email": ("contact", "string", True),
    "secondary_email": ("contact", "string", True),
    "business_address": ("contact", "text", True),
    "city": ("contact", "string", True),
    "state": ("contact", "string", True),
    "pin_code": ("contact", "string", True),
    "country": ("contact", "string", True),
    "map_link": ("contact", "url", True),
    # Operating Hours
    "working_days": ("hours", "string", True),
    "opening_time": ("hours", "string", True),
    "closing_time": ("hours", "string", True),
    "holiday_info": ("hours", "string", True),
    "business_hours_display": ("hours", "string", True),
    "business_hours": ("hours", "string", True),
    # Social URLs
    "social_instagram": ("social", "url", True),
    "social_facebook": ("social", "url", True),
    "social_linkedin": ("social", "url", True),
    "social_youtube": ("social", "url", True),
    "social_other_label": ("social", "string", True),
    "social_other_url": ("social", "url", True),
    # Footer Preferences
    "footer_description": ("footer", "text", True),
    "footer_show_contact": ("footer", "bool", True),
    "footer_show_address": ("footer", "bool", True),
    "footer_show_socials": ("footer", "bool", True),
    "footer_quick_links_json": ("footer", "json", True),
    "footer_copyright": ("footer", "string", True),
    "footer_cta_label": ("footer", "string", True),
    "footer_cta_url": ("footer", "string", True),
}


class SettingsValidationError(ValueError):
    """Raised when business, brand, footer, or social settings fail backend validation."""

    def __init__(self, field: str | None, message: str) -> None:
        self.field = field
        super().__init__(message)


def validate_external_http_url(
    raw_url: str | None, *, field: str, label: str
) -> str | None:
    """Validate an optional external http/https URL strictly against safe schemes."""
    if raw_url is None or not str(raw_url).strip():
        return None
    cleaned = str(raw_url).strip()
    if len(cleaned) > 500 or any(ord(ch) < 32 for ch in cleaned):
        raise SettingsValidationError(field, f"{label} contains invalid characters.")
    parsed = urlsplit(cleaned)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        raise SettingsValidationError(
            field, f"{label} must be a complete URL starting with https:// or http://."
        )
    if "@" in parsed.netloc or "\\" in cleaned:
        raise SettingsValidationError(field, f"{label} format is not allowed.")
    return cleaned


def validate_safe_internal_path(
    raw_path: str | None, *, field: str, label: str
) -> str | None:
    """Validate optional internal relative path starting with single '/' cleanly."""
    if raw_path is None or not str(raw_path).strip():
        return None
    cleaned = str(raw_path).strip()
    if (
        len(cleaned) > 200
        or not cleaned.startswith("/")
        or cleaned.startswith("//")
        or "\\" in cleaned
        or "@" in cleaned
        or any(ord(ch) < 32 for ch in cleaned)
    ):
        raise SettingsValidationError(
            field, f"{label} must be a valid relative path beginning with '/'."
        )
    return cleaned


def _audit(
    *,
    admin: Admin,
    action: str,
    entity_type: str,
    description: str,
    details: dict[str, Any] | None = None,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> None:
    db.session.add(
        ActivityLog.record(
            action=action,
            entity_type=entity_type,
            entity_id=None,
            admin_id=admin.id,
            description=description,
            details=details,
            ip_address=client_ip,
            user_agent=user_agent,
        )
    )


def _upsert_bilingual_setting(
    key: str,
    *,
    value_en: str | None,
    value_mr: str | None = None,
    admin: Admin,
) -> None:
    group, vtype, is_pub = _BUSINESS_SETTING_SPECS[key]
    row = db.session.query(SiteSetting).filter_by(setting_key=key).first()
    clean_en = value_en.strip() if isinstance(value_en, str) and value_en.strip() else None
    clean_mr = (
        value_mr.strip()
        if isinstance(value_mr, str) and value_mr.strip()
        else (clean_en if value_mr is None else None)
    )
    if row is None:
        row = SiteSetting(
            setting_key=key,
            setting_group=group,
            value_type=vtype,
            value_en=clean_en,
            value_mr=clean_mr,
            is_public=is_pub,
            updated_by_admin_id=admin.id,
        )
        db.session.add(row)
    else:
        row.setting_group = group
        row.value_type = vtype
        row.value_en = clean_en
        row.value_mr = clean_mr
        row.is_public = is_pub
        row.updated_by_admin_id = admin.id


def _load_raw_settings_map() -> dict[str, SiteSetting]:
    keys = tuple(_BUSINESS_SETTING_SPECS.keys())
    rows = db.session.query(SiteSetting).filter(SiteSetting.setting_key.in_(keys)).all()
    return {row.setting_key: row for row in rows}


def get_business_settings_bundle() -> dict[str, Any]:
    """Return full editable English/Marathi settings for admin UI."""
    by_key = _load_raw_settings_map()

    def _pair(k: str) -> dict[str, str]:
        row = by_key.get(k)
        return {
            "en": (row.value_en or "") if row else "",
            "mr": (row.value_mr or "") if row else "",
        }

    def _single(k: str, default: str = "") -> str:
        row = by_key.get(k)
        if row and isinstance(row.value_en, str):
            return row.value_en
        return default

    quick_links_list: list[dict[str, str]] = []
    raw_links = _single("footer_quick_links_json")
    if raw_links:
        try:
            loaded = json.loads(raw_links)
            if isinstance(loaded, list):
                for entry in loaded:
                    if isinstance(entry, dict) and entry.get("url"):
                        quick_links_list.append(
                            {
                                "label_en": str(entry.get("label_en") or ""),
                                "label_mr": str(entry.get("label_mr") or ""),
                                "url": str(entry.get("url") or ""),
                            }
                        )
        except ValueError:
            quick_links_list = []

    def _bool(k: str, default: bool = True) -> bool:
        val = _single(k)
        if not val:
            return default
        return val.strip().lower() in {"1", "true", "yes", "on"}

    return {
        "business_name": _pair("business_name"),
        "registered_business_name": _pair("registered_business_name"),
        "owner_name": _pair("owner_name"),
        "experience_years": _pair("experience_years"),
        "business_tagline": _pair("business_tagline"),
        "short_description": _pair("short_description"),
        "logo_path": _single("logo_path"),
        "logo_dark_path": _single("logo_dark_path"),
        "favicon_path": _single("favicon_path"),
        "default_og_image_path": _single("default_og_image_path"),
        "owner_photo_path": _single("owner_photo_path"),
        "contact_phone": _single("contact_phone"),
        "secondary_phone": _single("secondary_phone"),
        "whatsapp_number": _single("whatsapp_number"),
        "contact_email": _single("contact_email"),
        "secondary_email": _single("secondary_email"),
        "business_address": _pair("business_address"),
        "city": _pair("city"),
        "state": _pair("state"),
        "pin_code": _single("pin_code"),
        "country": _pair("country"),
        "map_link": _single("map_link"),
        "working_days": _pair("working_days"),
        "opening_time": _single("opening_time"),
        "closing_time": _single("closing_time"),
        "holiday_info": _pair("holiday_info"),
        "business_hours_display": _single("business_hours_display", "show"),
        "business_hours": _pair("business_hours"),
        "social_instagram": _single("social_instagram"),
        "social_facebook": _single("social_facebook"),
        "social_linkedin": _single("social_linkedin"),
        "social_youtube": _single("social_youtube"),
        "social_other_label": _pair("social_other_label"),
        "social_other_url": _single("social_other_url"),
        "footer_description": _pair("footer_description"),
        "footer_show_contact": _bool("footer_show_contact", True),
        "footer_show_address": _bool("footer_show_address", True),
        "footer_show_socials": _bool("footer_show_socials", True),
        "footer_quick_links": quick_links_list,
        "footer_copyright": _pair("footer_copyright"),
        "footer_cta_label": _pair("footer_cta_label"),
        "footer_cta_url": _single("footer_cta_url"),
    }


def _parse_quick_links_text(raw_lines: str | None) -> str | None:
    """Parse newline lines 'Label EN | Label MR | /relative-url' strictly."""
    if not raw_lines or not raw_lines.strip():
        return None
    links: list[dict[str, str]] = []
    for idx, line in enumerate(raw_lines.splitlines(), start=1):
        cleaned = line.strip()
        if not cleaned:
            continue
        parts = [p.strip() for p in cleaned.split("|")]
        if len(parts) < 2 or len(parts) > 3:
            raise SettingsValidationError(
                "footer_quick_links",
                f"Footer link #{idx}: format as 'English Label | Marathi Label | /path/'.",
            )
        if len(parts) == 2:
            label_en, url_raw = parts
            label_mr = label_en
        else:
            label_en, label_mr, url_raw = parts

        if not label_en or len(label_en) > 80 or len(label_mr) > 80:
            raise SettingsValidationError(
                "footer_quick_links",
                f"Footer link #{idx}: labels must be 1–80 characters.",
            )
        safe_url = validate_safe_internal_path(
            url_raw, field="footer_quick_links", label=f"Footer link #{idx} URL"
        )
        assert safe_url is not None
        links.append(
            {
                "label_en": label_en,
                "label_mr": label_mr or label_en,
                "url": safe_url,
            }
        )
    if not links:
        return None
    if len(links) > 12:
        raise SettingsValidationError(
            "footer_quick_links", "Cannot configure more than 12 custom footer links."
        )
    return json.dumps(links, ensure_ascii=False)


def update_general_business_settings(
    payload: dict[str, Any],
    *,
    admin: Admin,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> dict[str, Any]:
    """Validate and save identity, contact, address, hours, social, footer, and tax preferences."""
    # Validate contact phones & emails
    try:
        phone_1 = normalize_phone(payload.get("contact_phone"), required=False)
    except ValueError as exc:
        raise SettingsValidationError("contact_phone", str(exc)) from exc
    try:
        phone_2 = normalize_phone(payload.get("secondary_phone"), required=False)
    except ValueError as exc:
        raise SettingsValidationError("secondary_phone", str(exc)) from exc
    try:
        wa_num = normalize_phone(payload.get("whatsapp_number"), required=False)
    except ValueError as exc:
        raise SettingsValidationError("whatsapp_number", str(exc)) from exc
    try:
        email_1 = validate_email(payload.get("contact_email"), required=False)
    except ValueError as exc:
        raise SettingsValidationError("contact_email", str(exc)) from exc
    try:
        email_2 = validate_email(payload.get("secondary_email"), required=False)
    except ValueError as exc:
        raise SettingsValidationError("secondary_email", str(exc)) from exc

    pin_raw = (payload.get("pin_code") or "").strip()
    if pin_raw and not _PIN_CODE_RE.match(pin_raw):
        raise SettingsValidationError(
            "pin_code", "PIN code must be 4–12 letters or digits."
        )

    map_link = validate_external_http_url(
        payload.get("map_link"), field="map_link", label="Map link"
    )
    ig_url = validate_external_http_url(
        payload.get("social_instagram"), field="social_instagram", label="Instagram URL"
    )
    fb_url = validate_external_http_url(
        payload.get("social_facebook"), field="social_facebook", label="Facebook URL"
    )
    li_url = validate_external_http_url(
        payload.get("social_linkedin"), field="social_linkedin", label="LinkedIn URL"
    )
    yt_url = validate_external_http_url(
        payload.get("social_youtube"), field="social_youtube", label="YouTube URL"
    )
    other_social_url = validate_external_http_url(
        payload.get("social_other_url"), field="social_other_url", label="Other social URL"
    )

    hours_disp = (payload.get("business_hours_display") or "show").strip().lower()
    if hours_disp not in {"show", "hide"}:
        raise SettingsValidationError(
            "business_hours_display", "Display preference must be 'show' or 'hide'."
        )

    footer_cta_url = validate_safe_internal_path(
        payload.get("footer_cta_url"),
        field="footer_cta_url",
        label="Footer CTA destination",
    )
    quick_links_json = _parse_quick_links_text(payload.get("footer_quick_links"))

    with db_transaction():
        _upsert_bilingual_setting(
            "business_name",
            value_en=payload.get("business_name_en"),
            value_mr=payload.get("business_name_mr") or payload.get("business_name_en"),
            admin=admin,
        )
        _upsert_bilingual_setting(
            "registered_business_name",
            value_en=payload.get("registered_business_name_en"),
            value_mr=payload.get("registered_business_name_mr")
            or payload.get("registered_business_name_en"),
            admin=admin,
        )
        _upsert_bilingual_setting(
            "owner_name",
            value_en=payload.get("owner_name_en"),
            value_mr=payload.get("owner_name_mr") or payload.get("owner_name_en"),
            admin=admin,
        )
        _upsert_bilingual_setting(
            "experience_years",
            value_en=payload.get("experience_years_en"),
            value_mr=payload.get("experience_years_mr") or payload.get("experience_years_en"),
            admin=admin,
        )
        _upsert_bilingual_setting(
            "business_tagline",
            value_en=payload.get("business_tagline_en"),
            value_mr=payload.get("business_tagline_mr") or payload.get("business_tagline_en"),
            admin=admin,
        )
        _upsert_bilingual_setting(
            "short_description",
            value_en=payload.get("short_description_en"),
            value_mr=payload.get("short_description_mr") or payload.get("short_description_en"),
            admin=admin,
        )
        _upsert_bilingual_setting("contact_phone", value_en=phone_1, admin=admin)
        _upsert_bilingual_setting("secondary_phone", value_en=phone_2, admin=admin)
        _upsert_bilingual_setting("whatsapp_number", value_en=wa_num, admin=admin)
        _upsert_bilingual_setting("contact_email", value_en=email_1, admin=admin)
        _upsert_bilingual_setting("secondary_email", value_en=email_2, admin=admin)
        _upsert_bilingual_setting(
            "business_address",
            value_en=payload.get("business_address_en"),
            value_mr=payload.get("business_address_mr") or payload.get("business_address_en"),
            admin=admin,
        )
        _upsert_bilingual_setting(
            "city",
            value_en=payload.get("city_en"),
            value_mr=payload.get("city_mr") or payload.get("city_en"),
            admin=admin,
        )
        _upsert_bilingual_setting(
            "state",
            value_en=payload.get("state_en"),
            value_mr=payload.get("state_mr") or payload.get("state_en"),
            admin=admin,
        )
        _upsert_bilingual_setting("pin_code", value_en=pin_raw or None, admin=admin)
        _upsert_bilingual_setting(
            "country",
            value_en=payload.get("country_en"),
            value_mr=payload.get("country_mr") or payload.get("country_en"),
            admin=admin,
        )
        _upsert_bilingual_setting("map_link", value_en=map_link, admin=admin)
        _upsert_bilingual_setting(
            "working_days",
            value_en=payload.get("working_days_en"),
            value_mr=payload.get("working_days_mr") or payload.get("working_days_en"),
            admin=admin,
        )
        _upsert_bilingual_setting(
            "opening_time", value_en=payload.get("opening_time"), admin=admin
        )
        _upsert_bilingual_setting(
            "closing_time", value_en=payload.get("closing_time"), admin=admin
        )
        _upsert_bilingual_setting(
            "holiday_info",
            value_en=payload.get("holiday_info_en"),
            value_mr=payload.get("holiday_info_mr") or payload.get("holiday_info_en"),
            admin=admin,
        )
        _upsert_bilingual_setting(
            "business_hours_display", value_en=hours_disp, admin=admin
        )
        _upsert_bilingual_setting(
            "business_hours",
            value_en=payload.get("business_hours_en"),
            value_mr=payload.get("business_hours_mr") or payload.get("business_hours_en"),
            admin=admin,
        )
        _upsert_bilingual_setting("social_instagram", value_en=ig_url, admin=admin)
        _upsert_bilingual_setting("social_facebook", value_en=fb_url, admin=admin)
        _upsert_bilingual_setting("social_linkedin", value_en=li_url, admin=admin)
        _upsert_bilingual_setting("social_youtube", value_en=yt_url, admin=admin)
        _upsert_bilingual_setting(
            "social_other_label",
            value_en=payload.get("social_other_label_en"),
            value_mr=payload.get("social_other_label_mr")
            or payload.get("social_other_label_en"),
            admin=admin,
        )
        _upsert_bilingual_setting(
            "social_other_url", value_en=other_social_url, admin=admin
        )
        _upsert_bilingual_setting(
            "footer_description",
            value_en=payload.get("footer_description_en"),
            value_mr=payload.get("footer_description_mr")
            or payload.get("footer_description_en"),
            admin=admin,
        )
        _upsert_bilingual_setting(
            "footer_show_contact",
            value_en="true" if payload.get("footer_show_contact", True) else "false",
            admin=admin,
        )
        _upsert_bilingual_setting(
            "footer_show_address",
            value_en="true" if payload.get("footer_show_address", True) else "false",
            admin=admin,
        )
        _upsert_bilingual_setting(
            "footer_show_socials",
            value_en="true" if payload.get("footer_show_socials", True) else "false",
            admin=admin,
        )
        _upsert_bilingual_setting(
            "footer_quick_links_json", value_en=quick_links_json, admin=admin
        )
        _upsert_bilingual_setting(
            "footer_copyright",
            value_en=payload.get("footer_copyright_en"),
            value_mr=payload.get("footer_copyright_mr")
            or payload.get("footer_copyright_en"),
            admin=admin,
        )
        _upsert_bilingual_setting(
            "footer_cta_label",
            value_en=payload.get("footer_cta_label_en"),
            value_mr=payload.get("footer_cta_label_mr")
            or payload.get("footer_cta_label_en"),
            admin=admin,
        )
        _upsert_bilingual_setting(
            "footer_cta_url", value_en=footer_cta_url, admin=admin
        )

        _audit(
            admin=admin,
            action="update",
            entity_type="business_settings",
            description="Updated centralized business, contact, social & footer settings.",
            details={
                "has_whatsapp": bool(wa_num),
                "has_address": bool(payload.get("business_address_en")),
                "hours_display": hours_disp,
            },
            client_ip=client_ip,
            user_agent=user_agent,
        )

    invalidate_public_cache()
    return get_business_settings_bundle()


def update_brand_asset_assignments(
    *,
    logo_asset_key: str | None,
    logo_dark_asset_key: str | None,
    favicon_asset_key: str | None,
    og_image_asset_key: str | None,
    owner_photo_asset_key: str | None = None,
    admin: Admin,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> dict[str, str | None]:
    """Validate selected MediaAsset keys and bind brand logo/favicon/OG/owner photo settings cleanly."""
    slot_map = {
        "logo_path": logo_asset_key,
        "logo_dark_path": logo_dark_asset_key,
        "favicon_path": favicon_asset_key,
        "default_og_image_path": og_image_asset_key,
        "owner_photo_path": owner_photo_asset_key,
    }
    resolved_values: dict[str, str | None] = {}
    for slot_key, raw_key in slot_map.items():
        cleaned = (raw_key or "").strip() or None
        if cleaned is not None:
            exists = (
                db.session.query(MediaAsset.id)
                .filter(
                    MediaAsset.asset_key == cleaned,
                    MediaAsset.deleted_at.is_(None),
                )
                .first()
            )
            if exists is None:
                raise SettingsValidationError(
                    slot_key, "Selected brand asset was not found in Media Library."
                )
        resolved_values[slot_key] = cleaned

    with db_transaction():
        for slot_key, val in resolved_values.items():
            _upsert_bilingual_setting(slot_key, value_en=val, value_mr=val, admin=admin)
        _audit(
            admin=admin,
            action="update",
            entity_type="brand_assets",
            description="Updated brand logos, favicon & default social share asset assignments.",
            details={k: bool(v) for k, v in resolved_values.items()},
            client_ip=client_ip,
            user_agent=user_agent,
        )

    invalidate_public_cache()
    return resolved_values


def get_public_business_profile(lang: str) -> dict[str, Any]:
    """Return cached resolved public business, brand, address, hours & footer details."""
    from app.services.public_catalog import resolve_public_media_url

    active_lang = "mr" if lang == "mr" else "en"

    def _compute() -> dict[str, Any]:
        rows = (
            db.session.query(SiteSetting)
            .filter(
                SiteSetting.setting_key.in_(tuple(_BUSINESS_SETTING_SPECS.keys())),
                SiteSetting.is_public.is_(True),
            )
            .all()
        )
        raw: dict[str, str] = {}
        for row in rows:
            val = row.get_value(active_lang)
            if isinstance(val, str) and val.strip():
                raw[row.setting_key] = val.strip()

        whatsapp_url = None
        whatsapp_digits = None
        if "whatsapp_number" in raw:
            digits = "".join(ch for ch in raw["whatsapp_number"] if ch.isdigit())
            if len(digits) >= 7:
                whatsapp_digits = digits
                msg = (
                    "नमस्कार समर्थ ग्राफिक्स, मला प्रकल्पाबद्दल माहिती हवी आहे."
                    if active_lang == "mr"
                    else "Hello Samarth Graphics, I would like to discuss a project."
                )
                whatsapp_url = f"https://wa.me/{digits}?text={quote(msg)}"

        socials: list[dict[str, str]] = []
        for key, label in (
            ("social_instagram", "Instagram"),
            ("social_facebook", "Facebook"),
            ("social_linkedin", "LinkedIn"),
            ("social_youtube", "YouTube"),
        ):
            url = raw.get(key)
            if url and url.startswith(("https://", "http://")):
                socials.append({"label": label, "url": url})
        other_u = raw.get("social_other_url")
        if other_u and other_u.startswith(("https://", "http://")):
            socials.append(
                {
                    "label": raw.get("social_other_label") or "Social",
                    "url": other_u,
                }
            )

        # Structured address assembly (only from verified non-empty configured parts)
        addr_parts: list[str] = []
        for key in ("business_address", "city", "state", "pin_code", "country"):
            if raw.get(key):
                addr_parts.append(raw[key])
        formatted_address = ", ".join(addr_parts) if addr_parts else None

        # Structured operating hours assembly (respects display preference)
        hours_display_enabled = raw.get("business_hours_display", "show") != "hide"
        formatted_hours: str | None = None
        if hours_display_enabled:
            if raw.get("business_hours"):
                formatted_hours = raw["business_hours"]
            else:
                segments: list[str] = []
                if raw.get("working_days"):
                    segments.append(raw["working_days"])
                if raw.get("opening_time") and raw.get("closing_time"):
                    segments.append(f"{raw['opening_time']} - {raw['closing_time']}")
                elif raw.get("opening_time"):
                    segments.append(raw["opening_time"])
                if raw.get("holiday_info"):
                    segments.append(f"({raw['holiday_info']})")
                formatted_hours = " · ".join(segments) if segments else None

        map_link = raw.get("map_link")
        if map_link and not map_link.startswith(("https://", "http://")):
            map_link = None
        has_location = bool(raw.get("business_address") or raw.get("city"))

        # Quick links JSON parsing
        quick_links: list[dict[str, str]] = []
        raw_ql = raw.get("footer_quick_links_json")
        if raw_ql:
            try:
                parsed_ql = json.loads(raw_ql)
                if isinstance(parsed_ql, list):
                    for item in parsed_ql:
                        if isinstance(item, dict) and str(item.get("url", "")).startswith("/"):
                            lbl = (
                                item.get("label_mr")
                                if active_lang == "mr" and item.get("label_mr")
                                else item.get("label_en")
                            )
                            if lbl:
                                quick_links.append({"label": str(lbl), "url": str(item["url"])})
            except ValueError:
                quick_links = []

        brand_keys = [
            raw[k]
            for k in (
                "logo_path",
                "logo_dark_path",
                "favicon_path",
                "default_og_image_path",
                "owner_photo_path",
            )
            if raw.get(k)
        ]
        cld_by_key: dict[str, str | None] = {}
        if brand_keys:
            asset_rows = (
                db.session.query(MediaAsset.asset_key, MediaAsset.cloudinary_url)
                .filter(
                    MediaAsset.asset_key.in_(brand_keys),
                    MediaAsset.deleted_at.is_(None),
                )
                .all()
            )
            cld_by_key = {key: url for key, url in asset_rows}

        def _brand_url(slot: str, default: str | None = None) -> str | None:
            key = raw.get(slot)
            return resolve_public_media_url(key, cloudinary_url=cld_by_key.get(key) if key else None) or default

        logo_url = _brand_url("logo_path", "/static/images/samarth.jpg")
        logo_dark_url = _brand_url("logo_dark_path", logo_url)
        favicon_url = _brand_url("favicon_path", logo_url)
        og_image_url = _brand_url("default_og_image_path", "/static/images/samarth.jpg")
        owner_photo_url = _brand_url("owner_photo_path")

        return {
            "business_name": raw.get("business_name"),
            "registered_business_name": raw.get("registered_business_name"),
            "owner_name": raw.get("owner_name"),
            "experience_years": raw.get("experience_years"),
            "owner_photo_url": owner_photo_url,
            "business_tagline": raw.get("business_tagline"),
            "short_description": raw.get("short_description"),
            "logo_url": logo_url,
            "logo_dark_url": logo_dark_url,
            "favicon_url": favicon_url,
            "default_og_image_url": og_image_url,
            "contact_phone": raw.get("contact_phone"),
            "secondary_phone": raw.get("secondary_phone"),
            "contact_email": raw.get("contact_email"),
            "secondary_email": raw.get("secondary_email"),
            "whatsapp_number": raw.get("whatsapp_number"),
            "whatsapp_digits": whatsapp_digits,
            "whatsapp_url": whatsapp_url,
            "business_address": formatted_address,
            "raw_street_address": raw.get("business_address"),
            "city": raw.get("city"),
            "state": raw.get("state"),
            "pin_code": raw.get("pin_code"),
            "country": raw.get("country"),
            "business_hours": formatted_hours,
            "working_days": raw.get("working_days"),
            "opening_time": raw.get("opening_time"),
            "closing_time": raw.get("closing_time"),
            "holiday_info": raw.get("holiday_info"),
            "map_link": map_link if has_location else None,
            "socials": socials,
            "footer_description": raw.get("footer_description"),
            "footer_show_contact": raw.get("footer_show_contact", "true") != "false",
            "footer_show_address": raw.get("footer_show_address", "true") != "false",
            "footer_show_socials": raw.get("footer_show_socials", "true") != "false",
            "footer_quick_links": quick_links,
            "footer_copyright": raw.get("footer_copyright"),
            "footer_cta_label": raw.get("footer_cta_label"),
            "footer_cta_url": raw.get("footer_cta_url"),
        }

    try:
        return get_cached(f"public_business_{active_lang}", _compute)
    except Exception as exc:
        from sqlalchemy.exc import SQLAlchemyError

        if isinstance(exc, SQLAlchemyError):
            try:
                db.session.rollback()
            except SQLAlchemyError:
                pass
        try:
            current_app.logger.error(
                "Business profile query failed for lang=%s: %s",
                active_lang,
                exc.__class__.__name__,
            )
        except RuntimeError:
            pass
        return {
            "business_name": None,
            "registered_business_name": None,
            "owner_name": None,
            "experience_years": None,
            "owner_photo_url": None,
            "business_tagline": None,
            "short_description": None,
            "logo_url": "/static/images/samarth.jpg",
            "logo_dark_url": "/static/images/samarth.jpg",
            "favicon_url": "/static/images/samarth.jpg",
            "default_og_image_url": "/static/images/samarth.jpg",
            "contact_phone": None,
            "secondary_phone": None,
            "contact_email": None,
            "secondary_email": None,
            "whatsapp_number": None,
            "whatsapp_digits": None,
            "whatsapp_url": None,
            "business_address": None,
            "raw_street_address": None,
            "city": None,
            "state": None,
            "pin_code": None,
            "country": None,
            "business_hours": None,
            "working_days": None,
            "opening_time": None,
            "closing_time": None,
            "holiday_info": None,
            "map_link": None,
            "socials": [],
            "footer_description": None,
            "footer_show_contact": True,
            "footer_show_address": True,
            "footer_show_socials": True,
            "footer_quick_links": [],
            "footer_copyright": None,
            "footer_cta_label": None,
            "footer_cta_url": None,
        }
