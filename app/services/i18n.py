"""Bilingual routing, language preference storage, and translation resolution service."""

from __future__ import annotations

from datetime import datetime
import logging
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qsl, urlencode, urlsplit

from flask import current_app, g, request, session, url_for
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.exceptions import HTTPException

from app.extensions import db
from app.translations import UI_STRINGS

if TYPE_CHECKING:
    from flask import Flask, Response

logger = logging.getLogger(__name__)

SUPPORTED_LANGUAGES: tuple[str, ...] = ("en", "mr")
DEFAULT_LANGUAGE: str = "en"
LANG_COOKIE_NAME: str = "sg_lang"
LANG_COOKIE_MAX_AGE: int = 365 * 24 * 60 * 60
_DEVANAGARI_DIGITS = str.maketrans("0123456789", "०१२३४५६७८९")


def to_devanagari_digits(value: int | str) -> str:
    """Convert ASCII numerals to Devanagari digits for Marathi display."""
    return str(value).translate(_DEVANAGARI_DIGITS)

SAFE_SWITCH_QUERY_KEYS: frozenset[str] = frozenset(
    {"category", "domain", "page", "q", "sort", "service"}
)
LOCALIZED_ENDPOINTS: frozenset[str] = frozenset(
    {
        "main.index",
        "main.about",
        "main.contact",
        "main.contact_confirmation",
        "main.privacy",
        "main.terms",
        "services.index",
        "services.detail",
        "portfolio.index",
        "portfolio.videos",
        "portfolio.detail",
        "enquiries.index",
        "enquiries.quote",
        "enquiries.quote_confirmation",
    }
)


def normalize_language(raw_lang: str | None) -> str | None:
    """Validate and normalize an explicit language code ('en' or 'mr')."""
    if not isinstance(raw_lang, str):
        return None
    cleaned = raw_lang.strip().lower()
    if cleaned in SUPPORTED_LANGUAGES:
        return cleaned
    return None


def get_active_language() -> str:
    """Resolve active request language from URL, session, cookie, or default."""
    if hasattr(g, "current_lang") and g.current_lang in SUPPORTED_LANGUAGES:
        return g.current_lang

    view_args = request.view_args or {}
    from_url = normalize_language(view_args.get("lang_code"))
    if from_url:
        return from_url

    from_session = normalize_language(session.get("lang"))
    if from_session:
        return from_session

    from_cookie = normalize_language(request.cookies.get(LANG_COOKIE_NAME))
    if from_cookie:
        return from_cookie

    return DEFAULT_LANGUAGE


def set_active_language(lang_code: str, *, persist: bool = True) -> str:
    """Store resolved language in request context and mark for cookie/session persistence."""
    normalized = normalize_language(lang_code) or DEFAULT_LANGUAGE
    g.current_lang = normalized
    if persist:
        g.persist_lang = normalized
    return normalized


def translate(key: str, lang: str | None = None, **kwargs: Any) -> str:
    """Resolve static UI copy by key with safe English and key fallback."""
    active_lang = normalize_language(lang) or get_active_language()

    lang_catalog = UI_STRINGS.get(active_lang, {})
    raw_text = lang_catalog.get(key)

    if not raw_text:
        fallback_catalog = UI_STRINGS.get(DEFAULT_LANGUAGE, {})
        raw_text = fallback_catalog.get(key)
        if raw_text and active_lang != DEFAULT_LANGUAGE:
            logger.debug(
                "Missing '%s' UI translation for key '%s'; using '%s' fallback.",
                active_lang,
                key,
                DEFAULT_LANGUAGE,
            )

    if not raw_text:
        logger.warning("Missing UI translation key '%s' across catalogs.", key)
        return key.split(".")[-1].replace("_", " ").title()

    if kwargs:
        try:
            return raw_text.format(**kwargs)
        except (KeyError, ValueError):
            logger.warning("Failed formatting translation key '%s'.", key)
            return raw_text
    return raw_text


def resolve_model_translation(
    model_obj: Any, lang: str | None = None
) -> Any | None:
    """Resolve bilingual translation object from a Phase 03 model safely."""
    if model_obj is None:
        return None
    active_lang = normalize_language(lang) or get_active_language()
    getter = getattr(model_obj, "get_translation", None)
    if callable(getter):
        return getter(active_lang, fallback=DEFAULT_LANGUAGE)
    return None


def get_cms_content(
    page_key: str, section_key: str, lang: str | None = None
) -> dict[str, str | None] | None:
    """Fetch a bilingual CMS block from WebsiteContent with graceful fallback."""
    from app.models.content import WebsiteContent

    active_lang = normalize_language(lang) or get_active_language()
    try:
        block = (
            db.session.query(WebsiteContent)
            .filter_by(
                page_key=page_key,
                section_key=section_key,
                is_active=True,
                publish_status="published",
            )
            .first()
        )
        if not block:
            return None
        translation = block.get_translation(active_lang, fallback=DEFAULT_LANGUAGE)
        if not translation:
            return None
        return {
            "title": translation.title,
            "body": translation.body,
            "language": translation.language_code,
        }
    except SQLAlchemyError:
        # Gracefully degrade when CMS tables have not yet been initialized (e.g. minimal test DB).
        return None


def get_site_setting(
    setting_key: str, lang: str | None = None, default: str | None = None
) -> str | None:
    """Fetch a public SiteSetting value in the active locale with graceful fallback."""
    from app.models.content import SiteSetting

    active_lang = normalize_language(lang) or get_active_language()
    try:
        setting = (
            db.session.query(SiteSetting)
            .filter_by(setting_key=setting_key, is_public=True)
            .first()
        )
        if not setting:
            return default
        value = setting.get_value(active_lang)
        return value if value is not None else default
    except SQLAlchemyError:
        return default


def _extract_safe_query(raw_query: str) -> str:
    """Filter query parameters to an explicit safe allowlist."""
    if not raw_query:
        return ""
    safe_pairs: list[tuple[str, str]] = []
    for key, val in parse_qsl(raw_query, keep_blank_values=False):
        if key in SAFE_SWITCH_QUERY_KEYS and len(val) <= 100:
            safe_pairs.append((key, val))
    return urlencode(safe_pairs)


def resolve_language_switch_target(
    next_path: str | None, target_lang: str
) -> str:
    """Resolve an equivalent safe internal route for `target_lang`.

    Rejects open redirects, unsafe paths, and non-matching routes by falling back
    to the target language homepage.
    """
    lang = normalize_language(target_lang) or DEFAULT_LANGUAGE
    fallback_url = url_for("main.index", lang_code=lang)

    if not next_path or not isinstance(next_path, str):
        return fallback_url

    candidate = next_path.strip()
    if (
        not candidate
        or "\\" in candidate
        or "@" in candidate
        or candidate.startswith("//")
        or any(ord(ch) < 32 for ch in candidate)
    ):
        return fallback_url

    parsed = urlsplit(candidate)
    if parsed.scheme or parsed.netloc or not parsed.path.startswith("/"):
        return fallback_url

    path = parsed.path
    # Strip existing language prefix or map known unprefixed public path
    segments = [seg for seg in path.split("/") if seg]
    if segments and segments[0] in SUPPORTED_LANGUAGES:
        remainder = "/".join(segments[1:])
        candidate_path = f"/{lang}/{remainder}" if remainder else f"/{lang}/"
        if path.endswith("/") and not candidate_path.endswith("/"):
            candidate_path += "/"
    elif not segments:
        candidate_path = f"/{lang}/"
    else:
        candidate_path = f"/{lang}" + (path if path.endswith("/") else f"{path}/")

    adapter = current_app.url_map.bind("")
    try:
        endpoint, _values = adapter.match(candidate_path, method="GET")
    except HTTPException:
        # Try exact non-trailing-slash match before falling back to homepage
        trimmed = candidate_path.rstrip("/")
        try:
            endpoint, _values = adapter.match(trimmed, method="GET")
            candidate_path = trimmed
        except HTTPException:
            return fallback_url

    if endpoint not in LOCALIZED_ENDPOINTS:
        return fallback_url

    safe_query = _extract_safe_query(parsed.query)
    return f"{candidate_path}?{safe_query}" if safe_query else candidate_path


def build_language_switch_links() -> dict[str, str]:
    """Build safe switcher URLs preserving current route and safe query string."""
    safe_query = _extract_safe_query(request.query_string.decode("utf-8", "ignore"))
    current_path = request.path
    current_full = f"{current_path}?{safe_query}" if safe_query else current_path

    return {
        lang: url_for("main.switch_language", lang_code=lang, next=current_full)
        for lang in SUPPORTED_LANGUAGES
    }


def build_hreflang_urls() -> dict[str, str]:
    """Generate canonical hreflang targets for current public route if localizable."""
    endpoint = request.endpoint
    if endpoint not in LOCALIZED_ENDPOINTS:
        return {
            lang: url_for("main.index", lang_code=lang, _external=False)
            for lang in SUPPORTED_LANGUAGES
        }

    view_args = dict(request.view_args or {})
    view_args.pop("lang_code", None)
    return {
        lang: url_for(endpoint, lang_code=lang, **view_args)
        for lang in SUPPORTED_LANGUAGES
    }


def register_i18n_hooks(app: Flask) -> None:
    """Attach language resolution, URL defaults, cookie persistence, and template helpers."""

    @app.before_request
    def _resolve_request_language() -> None:
        view_args = request.view_args or {}
        url_lang = normalize_language(view_args.get("lang_code"))
        if url_lang:
            set_active_language(url_lang, persist=True)
            return

        # For 404 or unmatched routes under /mr/... or /en/..., honor path prefix.
        first_segment = next((seg for seg in request.path.split("/") if seg), None)
        path_lang = normalize_language(first_segment)
        if path_lang:
            set_active_language(path_lang, persist=False)
        else:
            g.current_lang = get_active_language()

    @app.after_request
    def _persist_language_preference(response: Response) -> Response:
        persist_lang = normalize_language(getattr(g, "persist_lang", None))
        if persist_lang:
            if session.get("lang") != persist_lang:
                session["lang"] = persist_lang
            if request.cookies.get(LANG_COOKIE_NAME) != persist_lang:
                response.set_cookie(
                    LANG_COOKIE_NAME,
                    persist_lang,
                    max_age=LANG_COOKIE_MAX_AGE,
                    httponly=True,
                    samesite=app.config.get("SESSION_COOKIE_SAMESITE", "Lax"),
                    secure=bool(app.config.get("SESSION_COOKIE_SECURE", False)),
                )
        return response

    @app.url_defaults
    def _inject_language_url_default(endpoint: str, values: dict[str, Any]) -> None:
        if endpoint in LOCALIZED_ENDPOINTS and "lang_code" not in values:
            values["lang_code"] = get_active_language()

    @app.context_processor
    def _inject_i18n_template_context() -> dict[str, Any]:
        from app.services.public_catalog import (
            build_service_whatsapp_url,
            get_public_business_settings,
        )
        from app.services.seo_service import resolve_public_seo_context

        active_lang = get_active_language()
        business_settings = get_public_business_settings(active_lang)
        brand_name = business_settings.get("business_name") or translate(
            "brand.name", active_lang
        )
        seo_meta = (
            resolve_public_seo_context(active_lang)
            if not request.path.startswith("/admin")
            else {}
        )
        current_year = datetime.now().year
        current_year_localized = (
            to_devanagari_digits(current_year)
            if active_lang == "mr"
            else str(current_year)
        )
        return {
            "current_lang": active_lang,
            "supported_languages": SUPPORTED_LANGUAGES,
            "current_year": current_year,
            "current_year_localized": current_year_localized,
            "t": translate,
            "lang_switch_urls": build_language_switch_links(),
            "hreflang_urls": build_hreflang_urls(),
            "site_brand_name": brand_name,
            "business_settings": business_settings,
            "seo_meta": seo_meta,
            "service_whatsapp_url": lambda title=None: build_service_whatsapp_url(
                title, business_settings, active_lang
            ),
        }
