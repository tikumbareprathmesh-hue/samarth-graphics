"""Automated tests for Phase 04 design system, bilingual routing, and translation architecture."""

from __future__ import annotations

from pathlib import Path

import pytest
from flask_migrate import upgrade as alembic_upgrade

from app import create_app
from app.extensions import db
from app.models import (
    ContentTranslation,
    Service,
    ServiceCategory,
    ServiceTranslation,
    SiteSetting,
    WebsiteContent,
)
from app.services.i18n import (
    LANG_COOKIE_NAME,
    get_cms_content,
    get_site_setting,
    resolve_model_translation,
    translate,
)
from app.translations import UI_STRINGS


def test_english_and_marathi_routes_render_with_correct_lang_and_hreflang(client):
    """English and Marathi prefixed routes return 200 with proper HTML lang and hreflang tags."""
    en_pages = ("/en/", "/en/services/", "/en/portfolio/", "/en/enquiries/")
    for path in en_pages:
        resp = client.get(path)
        assert resp.status_code == 200
        html = resp.get_data(as_text=True)
        assert '<html lang="en" dir="ltr">' in html
        assert '<link rel="alternate" hreflang="en"' in html
        assert '<link rel="alternate" hreflang="mr"' in html
        assert 'href="/en/services/"' in html

    mr_pages = ("/mr/", "/mr/services/", "/mr/portfolio/", "/mr/enquiries/")
    for path in mr_pages:
        resp = client.get(path)
        assert resp.status_code == 200
        html = resp.get_data(as_text=True)
        assert '<html lang="mr" dir="ltr">' in html
        assert "मुख्यपृष्ठ" in html
        assert "सेवा" in html
        assert 'href="/mr/services/"' in html


def test_marathi_homepage_renders_updated_hero_branding(client):
    """The Marathi homepage presents the updated hero tagline and supporting description."""
    resp = client.get("/mr/")
    html = resp.get_data(as_text=True)

    assert resp.status_code == 200
    assert "कला आमची," in html
    assert "ओळख तुमची!" in html
    assert (
        "आकर्षक डिझाइन, दर्जेदार प्रिंटिंग आणि प्रभावी व्हिडिओंच्या "
        "माध्यमातून तुमच्या व्यवसायाला देतो एक नवी ओळख."
    ) in html


def test_english_homepage_hero_uses_english_copy(client):
    """The English homepage hero renders localized copy and language metadata."""
    resp = client.get("/en/")
    html = resp.get_data(as_text=True)
    hero_html = html.split('<section id="hero"', 1)[1].split("</section>", 1)[0]

    assert resp.status_code == 200
    assert 'class="home-hero__display" lang="en"' in hero_html
    assert "Creative Designs. Powerful Visual Stories." in hero_html
    assert (
        "We give your business a fresh identity through attractive designs, "
        "quality printing, and impactful videos."
    ) in hero_html
    assert "class=\"home-hero__subtitle-en\" lang=\"en\"" in hero_html
    assert "कला आमची, ओळख तुमची!" not in hero_html
    assert "आमची कामे पहा" not in hero_html
    assert "WhatsApp वर संपर्क करा" not in hero_html
    assert "Chat on WhatsApp" in hero_html


def test_default_language_is_english_and_invalid_language_returns_404(client):
    """Root `/` defaults to English and unsupported locale prefixes return 404."""
    root_resp = client.get("/")
    assert root_resp.status_code == 200
    assert '<html lang="en" dir="ltr">' in root_resp.get_data(as_text=True)

    assert client.get("/fr/").status_code == 404
    assert client.get("/switch-language/de").status_code == 404


def test_language_switch_preserves_route_safe_query_and_persists_preference(client):
    """Switching language preserves equivalent route + safe query params and stores preference."""
    resp = client.get(
        "/switch-language/mr?next=/en/portfolio/%3Fcategory%3Dprint%26evil%3Ddrop",
        follow_redirects=False,
    )
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/mr/portfolio/?category=print")
    assert "evil=" not in resp.headers["Location"]

    # Hardened preference cookie was set
    set_cookie_headers = resp.headers.getlist("Set-Cookie")
    lang_cookie = next(
        (c for c in set_cookie_headers if c.startswith(f"{LANG_COOKIE_NAME}=mr")), None
    )
    assert lang_cookie is not None
    assert "HttpOnly" in lang_cookie
    assert "SameSite=Lax" in lang_cookie

    # Subsequent unprefixed root visit honors saved Marathi preference
    follow_root = client.get("/")
    assert follow_root.status_code == 200
    assert '<html lang="mr" dir="ltr">' in follow_root.get_data(as_text=True)


@pytest.mark.parametrize(
    "unsafe_next",
    [
        "https://evil.example.com/phish",
        "//evil.example.com/phish",
        "///evil.example.com",
        "/\\evil.example.com",
        "javascript:alert(1)",
        "/admin/",
        "/non-existent-route",
        "user@evil.com/en/",
    ],
)
def test_language_switch_prevents_open_redirects_and_missing_route_fallback(
    client, unsafe_next
):
    """Unsafe redirects and unmapped routes fall back safely to target language homepage."""
    resp = client.get(
        "/switch-language/mr",
        query_string={"next": unsafe_next},
        follow_redirects=False,
    )
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/mr/")


def test_static_translation_fallback_and_marathi_404(app, client, monkeypatch):
    """Missing Marathi static keys fall back to English; unmatched /mr/ path localizes 404."""
    with app.test_request_context("/mr/"):
        monkeypatch.setitem(UI_STRINGS["mr"], "_test_only_en_fallback", "")
        monkeypatch.setitem(UI_STRINGS["en"], "_test_only_en_fallback", "English Fallback")
        try:
            assert translate("_test_only_en_fallback", lang="mr") == "English Fallback"
            assert translate("nonexistent.custom_key", lang="mr") == "Custom Key"
        finally:
            UI_STRINGS["mr"].pop("_test_only_en_fallback", None)
            UI_STRINGS["en"].pop("_test_only_en_fallback", None)

    missing_mr = client.get("/mr/unknown-page-xyz", headers={"Accept": "text/html"})
    assert missing_mr.status_code == 404
    html = missing_mr.get_data(as_text=True)
    assert '<html lang="mr" dir="ltr">' in html
    assert "पृष्ठ सापडले नाही" in html


def test_database_translation_integration_and_xss_escaping(tmp_path: Path):
    """DB translation helpers resolve Phase 03 models safely and Jinja2 escapes untrusted HTML."""
    db_file = tmp_path / "phase04_i18n.db"
    mig_app = create_app(
        "testing",
        config_overrides={
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{db_file.as_posix()}",
            "UPLOAD_FOLDER": str(tmp_path / "uploads"),
        },
    )
    with mig_app.app_context():
        alembic_upgrade()

        cat = ServiceCategory(slug="branding", name_en="Branding")
        db.session.add(cat)
        db.session.flush()
        svc = Service(category=cat, slug="logo-identity")
        svc.translations.append(
            ServiceTranslation(
                language_code="en",
                title="Logo & Identity",
                description="Identity systems.",
            )
        )
        content = WebsiteContent(page_key="home", section_key="intro", content_type="text")
        content.translations.append(
            ContentTranslation(language_code="mr", title="परिचय", body="मराठी मजकूर")
        )
        setting = SiteSetting(
            setting_key="business_name",
            setting_group="general",
            value_type="string",
            value_en="<script>alert('xss')</script>Samarth",
            value_mr="समर्थ ग्राफिक्स",
            is_public=True,
        )
        db.session.add_all([svc, content, setting])
        db.session.commit()

        # Missing Marathi service translation falls back to English
        assert resolve_model_translation(svc, "mr").title == "Logo & Identity"
        assert get_cms_content("home", "intro", "mr")["title"] == "परिचय"
        assert get_site_setting("business_name", "mr") == "समर्थ ग्राफिक्स"

        test_client = mig_app.test_client()
        resp = test_client.get("/en/")
        html = resp.get_data(as_text=True)
        assert "<script>alert('xss')</script>" not in html
        assert "&lt;script&gt;alert(&#39;xss&#39;)&lt;/script&gt;Samarth" in html

        db.session.remove()
        db.engine.dispose()


def test_all_required_static_css_js_and_font_assets_serve_200(client):
    """All stylesheets, modular JS, and self-hosted Inter/Noto Devanagari fonts load cleanly."""
    assets = (
        "css/tokens.css",
        "css/base.css",
        "css/layout.css",
        "css/components.css",
        "css/pages.css",
        "css/responsive.css",
        "js/main.js",
        "js/lightbox.js",
        "fonts/inter-latin-400.woff2",
        "fonts/inter-latin-500.woff2",
        "fonts/inter-latin-600.woff2",
        "fonts/inter-latin-700.woff2",
        "fonts/noto-devanagari-400.woff2",
        "fonts/noto-devanagari-500.woff2",
        "fonts/noto-devanagari-600.woff2",
        "fonts/noto-devanagari-700.woff2",
    )
    for asset in assets:
        resp = client.get(f"/static/{asset}")
        assert resp.status_code == 200, f"Failed loading static asset: {asset}"
        assert len(resp.data) > 0

    tokens_css = client.get("/static/css/tokens.css").get_data(as_text=True)
    for hex_token in ("#171717", "#F8F0E4", "#FDF7EF", "#E5A743", "#70665C", "#E7DCCB"):
        assert hex_token in tokens_css


def test_production_mode_renders_bilingual_routes_and_csp_cleanly(monkeypatch, tmp_path: Path):
    """Production configuration serves bilingual templates and static URLs under hardened headers."""
    monkeypatch.setenv("SECRET_KEY", "x" * 64)
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "true")
    prod_app = create_app(
        "production",
        config_overrides={
            "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
            "UPLOAD_FOLDER": str(tmp_path / "uploads"),
            "ALLOW_SQLITE_IN_PRODUCTION": True,
            "REQUIRE_CLOUDINARY_IN_PRODUCTION": False,
        },
    )
    prod_client = prod_app.test_client()
    resp = prod_client.get("/mr/")
    assert resp.status_code == 200
    assert "Strict-Transport-Security" in resp.headers
    csp = resp.headers.get("Content-Security-Policy", "")
    assert "script-src 'self'" in csp
    assert "img-src 'self' data: blob:" in csp
    assert "media-src 'self' blob:" in csp
    html = resp.get_data(as_text=True)
    assert 'src="/static/js/main.js"' in html
    assert "<script>" not in html  # zero inline scripts violating CSP
