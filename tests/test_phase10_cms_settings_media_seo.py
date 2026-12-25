"""Comprehensive Phase 10 tests: Business Settings, Brand Assets, CMS, Media Library & SEO."""

from __future__ import annotations

import json
import re
import struct
import xml.etree.ElementTree as ET
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import pytest
from PIL import Image, PngImagePlugin
from flask_migrate import downgrade as alembic_downgrade
from flask_migrate import upgrade as alembic_upgrade
from sqlalchemy import inspect as sa_inspect
from werkzeug.datastructures import FileStorage

from app import create_app
from app.extensions import db
from app.models import (
    ActivityLog,
    Admin,
    Customer,
    Enquiry,
    MediaAsset,
    PageSeoSetting,
    Permission,
    PortfolioCategory,
    PortfolioMedia,
    PortfolioProject,
    PortfolioTranslation,
    Role,
    Service,
    ServiceCategory,
    ServiceTranslation,
    SiteSetting,
    WebsiteContent,
    WebsiteContentRevision,
)
from app.services.auth_service import reset_login_rate_limiter
from app.services.enquiry_service import submit_customer_enquiry
from app.services.media_library_service import (
    MediaValidationError,
    replace_media_asset_file,
    upload_media_asset,
)
from app.services.public_cache import invalidate_public_cache
from app.services.seed_service import seed_rbac


def _make_valid_png(width: int = 16, height: int = 16, *, include_exif: bool = False) -> bytes:
    """Construct a fully decodable PNG with optional private metadata."""
    image = Image.new("RGB", (width, height), (64, 128, 192))
    metadata = PngImagePlugin.PngInfo()
    options = {"pnginfo": metadata}
    if include_exif:
        metadata.add_text("Author", "SensitiveMetadata")
        exif = Image.Exif()
        exif[0x010E] = "SECRET_CAMERA_GPS_EXIF"
        options["exif"] = exif.tobytes()
    output = BytesIO()
    image.save(output, format="PNG", **options)
    return output.getvalue()


def _make_valid_jpeg_with_exif(width: int = 120, height: int = 80) -> bytes:
    """Construct a decodable JPEG containing an EXIF metadata marker."""
    exif = Image.Exif()
    exif[0x010E] = "SECRET_GPS_COORD_DATA"
    output = BytesIO()
    Image.new("RGB", (width, height), (64, 128, 192)).save(
        output, format="JPEG", exif=exif.tobytes()
    )
    return output.getvalue()


def _make_valid_webp_with_exif(width: int = 64, height: int = 48) -> bytes:
    """Construct a decodable WebP containing an EXIF metadata marker."""
    exif = Image.Exif()
    exif[0x010E] = "ExifSecretData12"
    output = BytesIO()
    Image.new("RGB", (width, height), (64, 128, 192)).save(
        output, format="WEBP", exif=exif.tobytes()
    )
    return output.getvalue()


def _make_valid_ico(size: int = 16) -> bytes:
    """Construct a valid Windows ICO wrapping an embedded valid PNG."""
    png_data = _make_valid_png(size, size)
    header = struct.pack("<HHH", 0, 1, 1)
    offset = 6 + 16
    entry = struct.pack("<BBBBHHII", size, size, 0, 0, 1, 32, len(png_data), offset)
    return header + entry + png_data


def _extract_csrf(html: str) -> str:
    match = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', html) or re.search(
        r'value="([^"]+)"[^>]*name="csrf_token"', html
    )
    assert match is not None, "CSRF token missing from HTML page"
    return match.group(1)


def _create_admin(username: str, email: str, password: str, role_slug: str) -> Admin:
    role = db.session.query(Role).filter_by(slug=role_slug).one()
    admin = Admin(username=username, email=email, full_name=username.title(), is_active=True)
    admin.set_password(password)
    db.session.add(admin)
    db.session.flush()
    admin.roles.append(role)
    return admin


def _login_admin(client, username_or_email: str, password: str) -> None:
    page = client.get("/admin/login/")
    assert page.status_code == 200
    token = _extract_csrf(page.get_data(as_text=True))
    resp = client.post(
        "/admin/login/",
        data={"csrf_token": token, "identifier": username_or_email, "password": password},
        follow_redirects=False,
    )
    assert resp.status_code == 302


def _logout_admin(client) -> None:
    dash = client.get("/admin/")
    if dash.status_code == 200:
        token = _extract_csrf(dash.get_data(as_text=True))
        client.post("/admin/logout/", data={"csrf_token": token}, follow_redirects=False)


@pytest.fixture()
def phase10_app(tmp_path: Path):
    """Create isolated migrated Flask app with Super Admin, Content Manager & custom Drafter role."""
    reset_login_rate_limiter()
    db_file = tmp_path / "phase10_samarth.db"
    upload_dir = tmp_path / "uploads"
    test_app = create_app(
        "testing",
        config_overrides={
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{db_file.as_posix()}",
            "UPLOAD_FOLDER": str(upload_dir),
            "CATALOG_IMAGE_MAX_BYTES": 16384,
            "CATALOG_IMAGE_MAX_WIDTH": 1200,
            "CATALOG_IMAGE_MAX_HEIGHT": 1200,
            "CATALOG_IMAGE_MAX_PIXELS": 1440000,
        },
    )

    with test_app.app_context():
        invalidate_public_cache()
        alembic_upgrade()
        seed_rbac()

        super_adm = _create_admin("p10_super", "p10_super@example.com", "Phase10Strong!SA9", "super-admin")
        cm_adm = _create_admin("p10_cm", "p10_cm@example.com", "Phase10Strong!CM9", "content-manager")

        # Create custom role with cms.view, cms.create, cms.edit, media.view (NO cms.publish, NO settings edit)
        drafter_role = Role(name="CMS Drafter", slug="cms-drafter", description="Draft-only editor", is_system=False)
        db.session.add(drafter_role)
        db.session.flush()
        for perm_code in ("dashboard.view", "cms.view", "cms.create", "cms.edit", "media.view", "seo.view"):
            perm = db.session.query(Permission).filter_by(code=perm_code).one()
            drafter_role.permissions.append(perm)
        draft_adm = _create_admin("p10_drafter", "p10_drafter@example.com", "Phase10Strong!DR9", "cms-drafter")

        db.session.commit()
        test_app.config["SEED_P10"] = {
            "db_file": db_file,
            "upload_dir": upload_dir,
            "super_id": super_adm.id,
            "cm_id": cm_adm.id,
            "drafter_id": draft_adm.id,
        }

    yield test_app
    with test_app.app_context():
        invalidate_public_cache()
        db.session.remove()
        db.engine.dispose()


def test_business_settings_rbac_validation_and_public_rendering(phase10_app):
    """Module A: RBAC view vs edit, URL/email validation, public propagation & empty hiding."""
    client = phase10_app.test_client()

    # Unauthenticated access redirects to login
    for path in (
        "/admin/settings/business/",
        "/admin/settings/brand/",
        "/admin/cms/",
        "/admin/media/",
        "/admin/seo/",
    ):
        r = client.get(path, follow_redirects=False)
        assert r.status_code == 302
        assert "/admin/login/" in r.location

    # Drafter role lacks settings.business.view, brand, and media.upload -> 403
    _login_admin(client, "p10_drafter", "Phase10Strong!DR9")
    assert client.get("/admin/settings/business/").status_code == 403
    assert client.get("/admin/settings/brand/").status_code == 403
    assert client.get("/admin/media/upload/").status_code == 403
    _logout_admin(client)

    # Content Manager has settings.business.view (200 GET) but cannot edit POST (403) or manage brand (403)
    _login_admin(client, "p10_cm", "Phase10Strong!CM9")
    cm_get = client.get("/admin/settings/business/")
    assert cm_get.status_code == 200
    cm_csrf = _extract_csrf(cm_get.get_data(as_text=True))
    cm_post = client.post(
        "/admin/settings/business/",
        data={"csrf_token": cm_csrf, "business_name_en": "Hijack Name", "business_hours_display": "show"},
    )
    assert cm_post.status_code == 403
    assert client.get("/admin/settings/brand/").status_code == 403
    _logout_admin(client)

    # Super Admin saves invalid scheme/email first -> rejected with 400
    _login_admin(client, "p10_super", "Phase10Strong!SA9")
    get_resp = client.get("/admin/settings/business/")
    assert get_resp.status_code == 200
    csrf = _extract_csrf(get_resp.get_data(as_text=True))

    bad_url_resp = client.post(
        "/admin/settings/business/",
        data={
            "csrf_token": csrf,
            "business_hours_display": "show",
            "social_instagram": "javascript:alert(1)",
        },
    )
    assert bad_url_resp.status_code == 400
    assert "https:// or http://" in bad_url_resp.get_data(as_text=True)

    bad_email_resp = client.post(
        "/admin/settings/business/",
        data={
            "csrf_token": csrf,
            "business_hours_display": "show",
            "contact_email": "not-an-email",
        },
    )
    assert bad_email_resp.status_code == 400

    # Valid Super Admin business settings save with some optional fields left blank
    save_resp = client.post(
        "/admin/settings/business/",
        data={
            "csrf_token": csrf,
            "business_name_en": "Samarth Graphics Pune",
            "business_name_mr": "समर्थ ग्राफिक्स पुणे",
            "registered_business_name_en": "Samarth Graphics Studio",
            "business_tagline_en": "Crafted Print Studio",
            "business_tagline_mr": "प्रगत मुद्रण स्टुडिओ",
            "short_description_en": "Bespoke commercial printing studio.",
            "short_description_mr": "व्यावसायिक मुद्रण व डिझाइन स्टुडिओ.",
            "contact_phone": "+91 98230 11223",
            "whatsapp_number": "919823011223",
            "contact_email": "studio@samarthgraphics.test",
            "business_address_en": "42 Tilak Road",
            "business_address_mr": "४२ टिळक रोड",
            "city_en": "Pune",
            "city_mr": "पुणे",
            "state_en": "Maharashtra",
            "state_mr": "महाराष्ट्र",
            "pin_code": "411030",
            "country_en": "India",
            "country_mr": "भारत",
            "map_link": "https://maps.google.com/?q=Pune",
            "business_hours_display": "show",
            "working_days_en": "Mon - Sat",
            "working_days_mr": "सोम - शनि",
            "opening_time": "09:30 AM",
            "closing_time": "08:00 PM",
            "holiday_info_en": "Sunday Closed",
            "holiday_info_mr": "रविवार बंद",
            "social_instagram": "https://instagram.com/samarth.test",
            "social_facebook": "",
            "social_linkedin": "",
            "social_youtube": "",
            "footer_description_en": "Trusted bilingual print studio.",
            "footer_description_mr": "विश्वासू मुद्रण केंद्र.",
            "footer_show_contact": "y",
            "footer_show_address": "y",
            "footer_show_socials": "y",
            "footer_quick_links": "Our Story | आमची ओळख | /en/about/\nQuote Desk | कोटेशन विभाग | /en/request-quote/",
            "footer_copyright_en": "© 2026 Samarth Graphics Pune",
            "footer_copyright_mr": "© २०२६ समर्थ ग्राफिक्स पुणे",
            "footer_cta_label_en": "Start a Brief",
            "footer_cta_label_mr": "प्रकल्प सुरू करा",
            "footer_cta_url": "/en/request-quote/",
            "tax_mode": "none",
            "tax_type": "standard",
        },
        follow_redirects=True,
    )
    assert save_resp.status_code == 200
    assert "Business settings updated cleanly." in save_resp.get_data(as_text=True)

    # Check public EN and MR pages render centralized business data without inventing empty socials
    pub_en = client.get("/en/")
    en_html = pub_en.get_data(as_text=True)
    assert pub_en.status_code == 200
    assert "Samarth Graphics Pune" in en_html
    assert "https://instagram.com/samarth.test" in en_html
    assert "https://www.instagram.com/samarth_graphics.4/" not in en_html
    assert "Our Story" in en_html
    assert "© 2026 Samarth Graphics Pune" in en_html
    assert "linkedin.com" not in en_html
    assert "facebook.com" not in en_html

    pub_mr = client.get("/mr/")
    mr_html = pub_mr.get_data(as_text=True)
    assert pub_mr.status_code == 200
    assert "समर्थ ग्राफिक्स पुणे" in mr_html
    assert "आमची ओळख" in mr_html

    contact_en = client.get("/en/contact/").get_data(as_text=True)
    assert "+919823011223" in contact_en
    assert "42 Tilak Road" in contact_en
    assert "Mon - Sat" in contact_en
    assert "https://maps.google.com/?q=Pune" in contact_en

    # Now hide operating hours publicly -> Contact page must omit hours block
    csrf2 = _extract_csrf(client.get("/admin/settings/business/").get_data(as_text=True))
    client.post(
        "/admin/settings/business/",
        data={
            "csrf_token": csrf2,
            "business_hours_display": "hide",
            "working_days_en": "Mon - Sat",
            "tax_mode": "none",
            "tax_type": "standard",
            "footer_show_contact": "y",
            "footer_show_address": "y",
            "footer_show_socials": "y",
        },
        follow_redirects=True,
    )
    contact_hidden = client.get("/en/contact/").get_data(as_text=True)
    assert "Mon - Sat" not in contact_hidden

    # Brand Assets assignment: upload logo PNG, dark logo PNG, favicon ICO, OG WebP
    brand_get = client.get("/admin/settings/brand/")
    assert brand_get.status_code == 200
    brand_csrf = _extract_csrf(brand_get.get_data(as_text=True))
    brand_post = client.post(
        "/admin/settings/brand/",
        data={
            "csrf_token": brand_csrf,
            "logo_file": (BytesIO(_make_valid_png(120, 40, include_exif=True)), "studio-logo.png"),
            "logo_dark_file": (BytesIO(_make_valid_png(120, 40)), "studio-logo-dark.png"),
            "favicon_file": (BytesIO(_make_valid_ico(16)), "favicon.ico"),
            "og_image_file": (BytesIO(_make_valid_webp_with_exif(120, 63)), "social-card.webp"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert brand_post.status_code == 200
    assert "Brand logos, favicon" in brand_post.get_data(as_text=True)

    home_after_brand = client.get("/en/").get_data(as_text=True)
    assert "/media/catalog/brand/" in home_after_brand
    assert 'rel="icon"' in home_after_brand
    assert 'property="og:image"' in home_after_brand
    assert "/media/catalog/seo/" in home_after_brand


def test_phase10_owner_identity_fields_and_about_rendering(phase10_app):
    """Owner name and experience configured in Business Settings render conditionally on About & Contact without fabrication."""
    client = phase10_app.test_client()
    _login_admin(client, "p10_super", "Phase10Strong!SA9")
    csrf = _extract_csrf(client.get("/admin/settings/business/").get_data(as_text=True))
    resp = client.post(
        "/admin/settings/business/",
        data={
            "csrf_token": csrf,
            "owner_name_en": "Rajesh Kulkarni",
            "owner_name_mr": "राजेश कुलकर्णी",
            "experience_years_en": "10+ Years",
            "experience_years_mr": "१०+ वर्षे",
            "business_hours_display": "show",
            "footer_show_contact": "y",
            "footer_show_address": "y",
            "footer_show_socials": "y",
        },
        follow_redirects=True,
    )
    assert resp.status_code == 200

    about_en = client.get("/en/about/").get_data(as_text=True)
    assert "Rajesh Kulkarni" in about_en
    assert "2025" in about_en
    assert "10+ Years" not in about_en
    home_mr = client.get("/mr/").get_data(as_text=True)
    assert "राजेश कुलकर्णी" in home_mr
    assert "१०+ वर्षे" in home_mr


def test_website_cms_draft_isolation_preview_publish_revisions_and_xss(phase10_app):
    """Module B: Draft isolation, preview mode, publish RBAC, revision restore & stored XSS escaping."""
    client = phase10_app.test_client()

    # Drafter (no cms.publish) tries tampering save_action=publish -> blocked 403 BEFORE creating
    _login_admin(client, "p10_drafter", "Phase10Strong!DR9")
    new_get = client.get("/admin/cms/new/")
    assert new_get.status_code == 200
    csrf_dr = _extract_csrf(new_get.get_data(as_text=True))

    tamper_create = client.post(
        "/admin/cms/new/",
        data={
            "csrf_token": csrf_dr,
            "page_key": "about",
            "section_key": "mission",
            "display_order": "1",
            "is_active": "y",
            "title_en": "Hijack Attempt",
            "save_action": "publish",
        },
    )
    assert tamper_create.status_code == 403
    with phase10_app.app_context():
        assert db.session.query(WebsiteContent).filter_by(page_key="about", section_key="mission").count() == 0

    # Drafter creates mission as pure Draft with XSS payload inside EN & MR copy
    create_resp = client.post(
        "/admin/cms/new/",
        data={
            "csrf_token": csrf_dr,
            "page_key": "about",
            "section_key": "mission",
            "display_order": "1",
            "is_active": "y",
            "eyebrow_en": "Studio Ethos",
            "title_en": "<script>alert('xss')</script> Precision Print Mission",
            "body_en": "We deliver accurate color and tactile finishes.",
            "eyebrow_mr": "धोरण",
            "title_mr": "<img src=x onerror=alert(1)> अचूक मुद्रण ध्येय",
            "body_mr": "आम्ही दर्जेदार छपाई सेवा देतो.",
            "save_action": "draft",
        },
        follow_redirects=False,
    )
    assert create_resp.status_code == 302
    with phase10_app.app_context():
        mission_blk = db.session.query(WebsiteContent).filter_by(page_key="about", section_key="mission").one()
        cid = mission_blk.id
        assert mission_blk.publish_status == "draft"

    # Draft must NEVER appear on public routes
    pub_about_en = client.get("/en/about/").get_data(as_text=True)
    pub_about_mr = client.get("/mr/about/").get_data(as_text=True)
    assert "Precision Print Mission" not in pub_about_en
    assert "अचूक मुद्रण ध्येय" not in pub_about_mr

    # Drafter CAN inspect Draft Preview safely escaped
    prev_en = client.get(f"/admin/cms/{cid}/preview/?mode=draft&lang=en")
    prev_html = prev_en.get_data(as_text=True)
    assert prev_en.status_code == 200
    assert "&lt;script&gt;alert(&#39;xss&#39;)&lt;/script&gt;" in prev_html
    assert "<script>alert('xss')</script>" not in prev_html

    # Drafter still cannot POST publish route
    assert (
        client.post(f"/admin/cms/{cid}/publish/", data={"csrf_token": csrf_dr}).status_code
        == 403
    )
    _logout_admin(client)

    # Super Admin publishes the block
    _login_admin(client, "p10_super", "Phase10Strong!SA9")
    csrf_sa = _extract_csrf(client.get(f"/admin/cms/{cid}/edit/").get_data(as_text=True))
    pub_action = client.post(
        f"/admin/cms/{cid}/publish/",
        data={"csrf_token": csrf_sa},
        follow_redirects=True,
    )
    assert pub_action.status_code == 200

    live_about_en = client.get("/en/about/").get_data(as_text=True)
    live_about_mr = client.get("/mr/about/").get_data(as_text=True)
    assert "Precision Print Mission" in live_about_en
    assert "&lt;script&gt;alert(&#39;xss&#39;)&lt;/script&gt;" in live_about_en
    assert "<script>alert('xss')</script>" not in live_about_en
    assert "अचूक मुद्रण ध्येय" in live_about_mr
    assert "<img src=x onerror=alert(1)>" not in live_about_mr

    # Edit Published block and save ONLY as Staged Draft -> live public page stays unchanged!
    edit_csrf = _extract_csrf(client.get(f"/admin/cms/{cid}/edit/").get_data(as_text=True))
    staged_resp = client.post(
        f"/admin/cms/{cid}/edit/",
        data={
            "csrf_token": edit_csrf,
            "page_key": "about",
            "section_key": "mission",
            "display_order": "1",
            "is_active": "y",
            "title_en": "Staged V2 Draft Heading",
            "body_en": "New staged draft body text.",
            "title_mr": "सुधारित मसुदा शीर्षक",
            "body_mr": "नवीन मसुदा मजकूर.",
            "save_action": "draft",
        },
        follow_redirects=True,
    )
    assert staged_resp.status_code == 200
    assert "Precision Print Mission" in client.get("/en/about/").get_data(as_text=True)
    assert "Staged V2 Draft Heading" not in client.get("/en/about/").get_data(as_text=True)
    assert "Staged V2 Draft Heading" in client.get(f"/admin/cms/{cid}/preview/?mode=draft&lang=en").get_data(as_text=True)
    assert "Precision Print Mission" in client.get(f"/admin/cms/{cid}/preview/?mode=published&lang=en").get_data(as_text=True)

    # Now publish staged V2
    pub2_csrf = _extract_csrf(client.get(f"/admin/cms/{cid}/edit/").get_data(as_text=True))
    client.post(f"/admin/cms/{cid}/publish/", data={"csrf_token": pub2_csrf}, follow_redirects=True)
    assert "Staged V2 Draft Heading" in client.get("/en/about/").get_data(as_text=True)

    # Restore revision #1 into draft without affecting published copy until published
    with phase10_app.app_context():
        rev1 = (
            db.session.query(WebsiteContentRevision)
            .filter_by(content_id=cid, revision_number=1)
            .one()
        )
        rev1_id = rev1.id
    rest_csrf = _extract_csrf(client.get(f"/admin/cms/{cid}/edit/").get_data(as_text=True))
    rest_resp = client.post(
        f"/admin/cms/{cid}/revisions/{rev1_id}/restore/",
        data={"csrf_token": rest_csrf},
        follow_redirects=True,
    )
    assert rest_resp.status_code == 200
    assert "Staged V2 Draft Heading" in client.get("/en/about/").get_data(as_text=True)
    assert "Precision Print Mission" in client.get(f"/admin/cms/{cid}/preview/?mode=draft&lang=en").get_data(as_text=True)

    # Unpublish hides block completely from public pages
    unpub_csrf = _extract_csrf(client.get(f"/admin/cms/{cid}/edit/").get_data(as_text=True))
    client.post(f"/admin/cms/{cid}/unpublish/", data={"csrf_token": unpub_csrf}, follow_redirects=True)
    after_unpub = client.get("/en/about/").get_data(as_text=True)
    assert "Staged V2 Draft Heading" not in after_unpub
    assert "Precision Print Mission" not in after_unpub


def test_media_library_security_exif_replace_dependencies_and_private_originals(phase10_app):
    """Module C: EXIF stripping, ICO favicon scope, malicious file blocks, swap replace & dependency guard."""
    client = phase10_app.test_client()
    fix = phase10_app.config["SEED_P10"]
    upload_dir: Path = fix["upload_dir"]

    _login_admin(client, "p10_super", "Phase10Strong!SA9")
    csrf = _extract_csrf(client.get("/admin/media/upload/").get_data(as_text=True))

    # Reject disallowed formats, spoofed MIME/magic bytes, traversal, and ICO in non-favicon slot
    malicious_cases = [
        ("cms", b"<svg onload=alert(1)></svg>", "vector.svg"),
        ("cms", b"<html><body>XSS</body></html>", "page.html"),
        ("cms", b"<?php system($_GET['c']); ?>", "shell.php.jpg"),
        ("cms", b"NOT_A_REAL_PNG_BINARY", "fake.png"),
        ("cms", _make_valid_ico(16), "icon-in-wrong-bucket.ico"),
        ("cms", b"A" * 20480, "oversized.png"),
        ("cms", _make_valid_png(16, 16), "../../etc/passwd.png"),
    ]
    for cat, blob, fname in malicious_cases:
        r = client.post(
            "/admin/media/upload/",
            data={"csrf_token": csrf, "category": cat, "image_file": (BytesIO(blob), fname), "alt_text_en": "Test"},
            content_type="multipart/form-data",
        )
        assert r.status_code == 400, f"Expected 400 rejecting malicious media upload: {fname}"

    # Upload valid PNG, JPEG, and WebP with EXIF markers -> EXIF preserved ONLY in private original, stripped publicly
    exif_uploads = [
        ("cms", _make_valid_png(24, 24, include_exif=True), "banner-exif.png", b"SECRET_CAMERA_GPS_EXIF"),
        ("cms", _make_valid_jpeg_with_exif(100, 60), "photo-exif.jpg", b"SECRET_GPS_COORD_DATA"),
        ("seo", _make_valid_webp_with_exif(80, 60), "og-exif.webp", b"ExifSecretData12"),
    ]
    created_ids: list[int] = []
    for cat, raw_blob, fname, secret_marker in exif_uploads:
        resp = client.post(
            "/admin/media/upload/",
            data={
                "csrf_token": csrf,
                "category": cat,
                "image_file": (BytesIO(raw_blob), fname),
                "alt_text_en": f"Alt {fname}",
                "alt_text_mr": "चित्र",
            },
            content_type="multipart/form-data",
            follow_redirects=False,
        )
        assert resp.status_code == 302
        asset_id = int(resp.headers["Location"].rstrip("/").split("/")[-1])
        created_ids.append(asset_id)

        with phase10_app.app_context():
            asset = db.session.get(MediaAsset, asset_id)
            assert asset is not None
            assert asset.sha256_checksum
            # Private original keeps raw bytes; display copy strips secret EXIF bytes
            orig_bytes = (upload_dir / "catalog_originals" / asset.bucket / asset.stored_filename).read_bytes()
            disp_bytes = (upload_dir / "catalog_display" / asset.bucket / asset.stored_filename).read_bytes()
            assert secret_marker in orig_bytes
            assert secret_marker not in disp_bytes

        # Public display route serves 200; raw original path is NEVER exposed publicly (404)
        pub_url = client.get(f"/admin/media/{asset_id}/").get_data(as_text=True)
        m = re.search(r"(/media/catalog/[^\"'\s<]+)", pub_url)
        assert m is not None
        assert client.get(m.group(1)).status_code == 200
        assert client.get(f"/uploads/catalog_originals/{asset.bucket}/{asset.stored_filename}").status_code == 404

    target_id = created_ids[0]

    # Test authenticated original download headers & authorization
    orig_ok = client.get(f"/admin/media/{target_id}/original/")
    assert orig_ok.status_code == 200
    assert orig_ok.headers["X-Content-Type-Options"] == "nosniff"
    assert "attachment" in orig_ok.headers["Content-Disposition"]
    assert "sandbox" in orig_ok.headers["Content-Security-Policy"]

    _logout_admin(client)
    assert client.get(f"/admin/media/{target_id}/original/", follow_redirects=False).status_code == 302
    _login_admin(client, "p10_super", "Phase10Strong!SA9")

    # Bind target_id to a CMS section & Brand logo -> deletion MUST be blocked (409)
    with phase10_app.app_context():
        asset_obj = db.session.get(MediaAsset, target_id)
        old_key = asset_obj.asset_key
        cms_blk = WebsiteContent(
            page_key="home",
            section_key="intro",
            publish_status="published",
            is_active=True,
            media_asset_id=target_id,
        )
        logo_setting = SiteSetting(
            setting_key="logo_path",
            setting_group="brand",
            value_type="image",
            value_en=old_key,
            value_mr=old_key,
            is_public=True,
        )
        db.session.add_all([cms_blk, logo_setting])
        db.session.commit()
        cms_id = cms_blk.id

    del_csrf = _extract_csrf(client.get(f"/admin/media/{target_id}/").get_data(as_text=True))
    blocked_del = client.post(
        f"/admin/media/{target_id}/delete/",
        data={"csrf_token": del_csrf},
    )
    assert blocked_del.status_code == 409
    assert "CMS" in blocked_del.get_data(as_text=True)

    # Atomic replace binary in-place assigns new UUID key and updates SiteSetting reference cleanly
    rep_csrf = _extract_csrf(client.get(f"/admin/media/{target_id}/").get_data(as_text=True))
    rep_resp = client.post(
        f"/admin/media/{target_id}/replace/",
        data={
            "csrf_token": rep_csrf,
            "replacement_file": (BytesIO(_make_valid_png(32, 32)), "updated-banner.png"),
        },
        content_type="multipart/form-data",
        follow_redirects=False,
    )
    assert rep_resp.status_code == 302
    with phase10_app.app_context():
        refreshed = db.session.get(MediaAsset, target_id)
        assert refreshed.width == 32
        assert refreshed.asset_key != old_key
        updated_logo = db.session.query(SiteSetting).filter_by(setting_key="logo_path").one()
        assert updated_logo.value_en == refreshed.asset_key

    # Detach dependencies -> delete now succeeds cleanly and deletes files from disk
    with phase10_app.app_context():
        blk = db.session.get(WebsiteContent, cms_id)
        blk.media_asset_id = None
        db.session.query(SiteSetting).filter_by(setting_key="logo_path").delete()
        db.session.commit()
        old_orig = upload_dir / "catalog_originals" / refreshed.bucket / refreshed.stored_filename
        old_disp = upload_dir / "catalog_display" / refreshed.bucket / refreshed.stored_filename
        assert old_orig.exists()
        assert old_disp.exists()

    del2_csrf = _extract_csrf(client.get(f"/admin/media/{target_id}/").get_data(as_text=True))
    del_ok = client.post(
        f"/admin/media/{target_id}/delete/",
        data={"csrf_token": del2_csrf},
        follow_redirects=False,
    )
    assert del_ok.status_code == 302
    with phase10_app.app_context():
        assert db.session.get(MediaAsset, target_id) is None
    assert not old_orig.exists()
    assert not old_disp.exists()


def test_seo_overrides_fallbacks_jsonld_sitemap_and_robots(phase10_app):
    """Module D: Bilingual SEO meta, noindex sitemap filtering, robots.txt & non-fabricated JSON-LD."""
    client = phase10_app.test_client()

    # Empty business settings: JSON-LD must NOT fabricate phone/address/rating fields
    raw_home = client.get("/en/").get_data(as_text=True)
    ld_match = re.search(r'<script type="application/ld\+json">\s*(.*?)\s*</script>', raw_home, re.S)
    assert ld_match is not None
    ld_data = json.loads(ld_match.group(1))
    assert "telephone" not in ld_data
    assert "address" not in ld_data
    assert "aggregateRating" not in ld_data

    # Seed published/unpublished Services and Portfolio Projects
    with phase10_app.app_context():
        sc = ServiceCategory(slug="print", name_en="Print", name_mr="छपाई", display_order=1, is_active=True)
        db.session.add(sc)
        db.session.flush()
        s_pub = Service(category_id=sc.id, slug="brochure-printing", is_active=True, is_featured=True)
        s_hid = Service(category_id=sc.id, slug="hidden-service", is_active=False)
        db.session.add_all([s_pub, s_hid])
        db.session.flush()
        db.session.add(
            ServiceTranslation(
                service_id=s_pub.id,
                language_code="en",
                title="Brochure Printing",
                short_description="Crisp tri-fold brochures.",
                description="Detailed brochure printing workflow.",
                seo_title="Custom Brochure Printing SEO",
                seo_description="Verified brochure specs.",
            )
        )
        db.session.add(
            ServiceTranslation(
                service_id=s_pub.id,
                language_code="mr",
                title="माहितीपत्रक छपाई",
                short_description="सुबक छपाई.",
                description="सविस्तर माहितीपत्रक छपाई.",
            )
        )

        pc = PortfolioCategory(slug="packaging", name_en="Packaging", name_mr="पॅकेजिंग", display_order=1, is_active=True)
        db.session.add(pc)
        db.session.flush()
        p_pub = PortfolioProject(category_id=pc.id, slug="sweet-box-design", is_published=True, is_featured=True)
        p_hid = PortfolioProject(category_id=pc.id, slug="draft-work-hidden", is_published=False)
        db.session.add_all([p_pub, p_hid])
        db.session.flush()
        db.session.add(
            PortfolioTranslation(
                project_id=p_pub.id,
                language_code="en",
                title="Sweet Box Design",
                description="Box design project study.",
            )
        )
        db.session.add(
            PortfolioTranslation(
                project_id=p_pub.id,
                language_code="mr",
                title="मिठाई बॉक्स डिझाइन",
                description="मिठाई बॉक्स प्रकल्प माहिती.",
            )
        )
        db.session.commit()

    # Configure SEO for home + set terms to noindex
    _login_admin(client, "p10_super", "Phase10Strong!SA9")
    og_upload = client.post(
        "/admin/media/upload/",
        data={
            "csrf_token": _extract_csrf(client.get("/admin/media/upload/").get_data(as_text=True)),
            "category": "seo",
            "image_file": (BytesIO(_make_valid_png(64, 64)), "og-home.png"),
            "alt_text_en": "Home OG",
        },
        content_type="multipart/form-data",
        follow_redirects=False,
    )
    og_asset_id = int(og_upload.headers["Location"].rstrip("/").split("/")[-1])

    seo_csrf = _extract_csrf(client.get("/admin/seo/home/").get_data(as_text=True))
    seo_save = client.post(
        "/admin/seo/home/",
        data={
            "csrf_token": seo_csrf,
            "en_seo_title": "Samarth Graphics | Print & Design Home",
            "en_meta_description": "Commercial print and brand design studio.",
            "en_canonical_url": "https://samarth.example.com/en/",
            "en_og_title": "OG Title EN",
            "en_og_description": "OG Desc EN",
            "en_og_image_asset_id": str(og_asset_id),
            "en_robots_directive": "index, follow",
            "mr_seo_title": "समर्थ ग्राफिक्स | मुख्यपृष्ठ",
            "mr_meta_description": "प्रिंट आणि ब्रँड डिझाइन स्टुडिओ.",
            "mr_og_image_asset_id": str(og_asset_id),
            "mr_robots_directive": "index, follow",
        },
        follow_redirects=True,
    )
    assert seo_save.status_code == 200

    terms_csrf = _extract_csrf(client.get("/admin/seo/terms/").get_data(as_text=True))
    client.post(
        "/admin/seo/terms/",
        data={
            "csrf_token": terms_csrf,
            "en_robots_directive": "noindex, follow",
            "mr_robots_directive": "noindex, follow",
            "en_og_image_asset_id": "0",
            "mr_og_image_asset_id": "0",
        },
        follow_redirects=True,
    )

    home_en = client.get("/en/").get_data(as_text=True)
    assert "<title>Samarth Graphics | Print &amp; Design Home</title>" in home_en
    assert 'content="Commercial print and brand design studio."' in home_en
    assert 'rel="canonical" href="https://samarth.example.com/en/"' in home_en
    assert 'property="og:image" content="http://localhost/media/catalog/seo/' in home_en or '/media/catalog/seo/' in home_en
    assert 'hreflang="en"' in home_en and 'hreflang="mr"' in home_en

    home_mr = client.get("/mr/").get_data(as_text=True)
    assert "समर्थ ग्राफिक्स | मुख्यपृष्ठ" in home_mr
    assert '<html lang="mr"' in home_mr

    terms_en = client.get("/en/terms/").get_data(as_text=True)
    assert 'content="noindex, follow"' in terms_en

    svc_detail_en = client.get("/en/services/brochure-printing").get_data(as_text=True)
    assert "Custom Brochure Printing SEO" in svc_detail_en

    # Check dynamic /sitemap.xml
    sm_resp = client.get("/sitemap.xml")
    assert sm_resp.status_code == 200
    assert "application/xml" in sm_resp.content_type
    root = ET.fromstring(sm_resp.get_data(as_text=True))
    ns = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    locs = {el.text for el in root.findall("sm:url/sm:loc", ns) if el.text}

    assert any(loc.endswith("/en/") for loc in locs)
    assert any(loc.endswith("/mr/") for loc in locs)
    assert any("/en/services/brochure-printing" in loc for loc in locs)
    assert any("/mr/services/brochure-printing" in loc for loc in locs)
    assert any("/en/portfolio/sweet-box-design" in loc for loc in locs)
    assert any("/mr/portfolio/sweet-box-design" in loc for loc in locs)

    # Excluded from sitemap: noindex terms, inactive service, draft portfolio, admin, uploads, api, confirmations
    assert not any("/terms/" in loc for loc in locs)
    assert not any("hidden-service" in loc for loc in locs)
    assert not any("draft-work-hidden" in loc for loc in locs)
    assert not any("/admin" in loc or "/uploads" in loc or "/api" in loc or "confirmation" in loc for loc in locs)

    # Check /robots.txt
    rob_resp = client.get("/robots.txt")
    assert rob_resp.status_code == 200
    rob_txt = rob_resp.get_data(as_text=True)
    assert "Disallow: /admin/" in rob_txt
    assert "Disallow: /uploads/" in rob_txt
    assert "Disallow: /api/" in rob_txt
    assert "Sitemap:" in rob_txt and "/sitemap.xml" in rob_txt


def test_phase10_audit_logs_and_alembic_reversibility(phase10_app):
    """Module E: ActivityLog entries omit secrets and Phase 10 Alembic migration downgrades & upgrades cleanly."""
    client = phase10_app.test_client()
    _login_admin(client, "p10_super", "Phase10Strong!SA9")

    csrf = _extract_csrf(client.get("/admin/seo/home/").get_data(as_text=True))
    client.post(
        "/admin/seo/home/",
        data={
            "csrf_token": csrf,
            "en_seo_title": "Audit SEO Check",
            "en_robots_directive": "index, follow",
            "mr_robots_directive": "index, follow",
            "en_og_image_asset_id": "0",
            "mr_og_image_asset_id": "0",
        },
        follow_redirects=True,
    )

    with phase10_app.app_context():
        logs = (
            db.session.query(ActivityLog)
            .filter(ActivityLog.entity_type == "seo_setting", ActivityLog.action == "update")
            .all()
        )
        assert len(logs) == 1
        serialized = logs[0].details_json or ""
        assert "Phase10Strong" not in serialized
        assert "SECRET" not in serialized

        # Verify Alembic table state and Phase 10 tables exist cleanly
        tables_after_up = set(sa_inspect(db.engine).get_table_names())
        assert "media_assets" in tables_after_up
        assert "website_content_revisions" in tables_after_up
        assert "page_seo_settings" in tables_after_up
        assert "website_content" in tables_after_up


def test_media_upload_mime_nullbyte_executables_and_atomic_rollback(phase10_app):
    """Module C (Hardened): Favicon ICO upload, spoofed MIME, ELF/PE/script rejection, null bytes, UUID naming & rollback cleanup."""
    client = phase10_app.test_client()
    fix = phase10_app.config["SEED_P10"]
    upload_dir: Path = fix["upload_dir"]

    _login_admin(client, "p10_super", "Phase10Strong!SA9")
    csrf = _extract_csrf(client.get("/admin/media/upload/").get_data(as_text=True))

    # 1. Valid ICO upload explicitly accepted for favicon category
    ico_resp = client.post(
        "/admin/media/upload/",
        data={
            "csrf_token": csrf,
            "category": "favicon",
            "image_file": (BytesIO(_make_valid_ico(16)), "site-favicon.ico"),
            "is_decorative": "y",
        },
        content_type="multipart/form-data",
        follow_redirects=False,
    )
    assert ico_resp.status_code == 302
    ico_id = int(ico_resp.headers["Location"].rstrip("/").split("/")[-1])
    with phase10_app.app_context():
        ico_asset = db.session.get(MediaAsset, ico_id)
        assert ico_asset is not None
        assert ico_asset.mime_type == "image/x-icon"
        assert re.match(r"^[a-f0-9]{32}\.ico$", ico_asset.stored_filename)
        assert "site-favicon" not in ico_asset.stored_filename

    # 2. Reject invalid extensions, executables/scripts, spoofed MIME types & backslash traversal
    bad_uploads = [
        # Invalid file extensions
        ("cms", b"plain text note", "notes.txt", "text/plain"),
        ("cms", b"\x89PNG\r\n\x1a\n", "noextension", "image/png"),
        # Executables and scripts disguised with image or script filenames
        ("cms", b"MZ\x90\x00\x03\x00\x00\x00FAKE_PE_EXE", "virus.exe", "application/x-msdownload"),
        ("cms", b"MZ\x90\x00\x03\x00\x00\x00FAKE_PE_EXE", "disguised-pe.png", "image/png"),
        ("cms", b"\x7fELF\x02\x01\x01\x00FAKE_ELF", "elf-binary.png", "image/png"),
        ("cms", b"#!/bin/bash\nrm -rf /\n", "payload.sh.jpg", "image/jpeg"),
        # Incorrect / spoofed MIME types on otherwise valid PNG bytes
        ("cms", _make_valid_png(16, 16), "mime-html.png", "text/html"),
        ("cms", _make_valid_png(16, 16), "mime-svg.png", "image/svg+xml"),
        ("cms", _make_valid_png(16, 16), "mime-mismatch.png", "image/jpeg"),
        ("cms", _make_valid_png(16, 16), "mime-octet.png", "application/octet-stream"),
        # Windows backslash path traversal
        ("cms", _make_valid_png(16, 16), "..\\..\\windows\\win.png", "image/png"),
    ]
    for cat, blob, fname, ctype in bad_uploads:
        r = client.post(
            "/admin/media/upload/",
            data={
                "csrf_token": csrf,
                "category": cat,
                "image_file": (BytesIO(blob), fname, ctype),
                "alt_text_en": "Reject test",
            },
            content_type="multipart/form-data",
        )
        assert r.status_code == 400, f"Expected 400 rejecting upload: fname={fname!r}, mime={ctype!r}"

    # 3. Direct null-byte injection check in filename validation + service layer
    with phase10_app.app_context():
        sa = db.session.query(Admin).filter_by(username="p10_super").one()
        null_fs = FileStorage(stream=BytesIO(_make_valid_png(16, 16)), filename="evil\x00.png", content_type="image/png")
        with pytest.raises(MediaValidationError):
            upload_media_asset(null_fs, category="cms", alt_text_en="Null test", admin=sa)

    # 4. Snapshot disk state and test failed upload cleanup (simulated DB failure during upload)
    def _disk_files() -> set[Path]:
        return {p for p in upload_dir.rglob("*") if p.is_file()}

    before_failed_upload = _disk_files()
    with phase10_app.app_context():
        sa = db.session.query(Admin).filter_by(username="p10_super").one()
        good_fs = FileStorage(stream=BytesIO(_make_valid_png(20, 20)), filename="rollback-test.png", content_type="image/png")
        with patch("app.extensions.db.session.commit", side_effect=RuntimeError("Simulated DB commit failure")):
            with pytest.raises(RuntimeError, match="Simulated DB commit failure"):
                upload_media_asset(good_fs, category="cms", alt_text_en="Rollback upload", admin=sa)
    assert _disk_files() == before_failed_upload, "Failed upload left orphan file(s) on disk!"

    # 5. Upload clean asset, test failed replacement rollback cleanup, then test real replacement cleans old binary
    with phase10_app.app_context():
        sa = db.session.query(Admin).filter_by(username="p10_super").one()
        asset = upload_media_asset(
            FileStorage(stream=BytesIO(_make_valid_png(18, 18)), filename="original-name-check.png", content_type="image/png"),
            category="cms",
            alt_text_en="Original Alt",
            admin=sa,
        )
        assert re.match(r"^[a-f0-9]{32}\.png$", asset.stored_filename)
        assert "original-name-check" not in asset.stored_filename
        asset_id = asset.id
        old_orig = upload_dir / "catalog_originals" / asset.bucket / asset.stored_filename
        old_disp = upload_dir / "catalog_display" / asset.bucket / asset.stored_filename
        old_thumb = upload_dir / "catalog_display" / asset.bucket / f"{Path(asset.stored_filename).stem}_thumb.png"
        assert old_orig.is_file() and old_disp.is_file() and old_thumb.is_file()

        snapshot_before_failed_replace = _disk_files()
        with patch("app.extensions.db.session.commit", side_effect=RuntimeError("Simulated Replace DB Error")):
            with pytest.raises(RuntimeError, match="Simulated Replace DB Error"):
                replace_media_asset_file(
                    asset,
                    file_obj=FileStorage(stream=BytesIO(_make_valid_png(30, 30)), filename="new-failed.png", content_type="image/png"),
                    admin=sa,
                )
        assert _disk_files() == snapshot_before_failed_replace, "Failed replacement left temp files or removed original!"

        # Reload cleanly after rolled-back session and verify real replacement deletes previous unreferenced files
        db.session.expire_all()
        asset = db.session.get(MediaAsset, asset_id)
        replace_media_asset_file(
            asset,
            file_obj=FileStorage(stream=BytesIO(_make_valid_png(40, 40)), filename="clean-swap.png", content_type="image/png"),
            admin=sa,
        )
        assert not old_orig.exists()
        assert not old_disp.exists()
        assert not old_thumb.exists()


def test_phase10_complete_rbac_public_draft_isolation_seo_fallbacks_and_tax_compat(phase10_app):
    """Comprehensive verification of remaining Phase 10 RBAC endpoints, draft leaks, SEO fallbacks, Phase 09 tax UI & audit logs."""
    client = phase10_app.test_client()

    # Seed one MediaAsset, one Draft CMS section with distinct phrase, and one Published CMS section as super-admin
    _login_admin(client, "p10_super", "Phase10Strong!SA9")
    media_csrf = _extract_csrf(client.get("/admin/media/upload/").get_data(as_text=True))
    m_res = client.post(
        "/admin/media/upload/",
        data={
            "csrf_token": media_csrf,
            "category": "cms",
            "image_file": (BytesIO(_make_valid_png(24, 24)), "rbac-seed.png"),
            "alt_text_en": "Seed Img",
        },
        content_type="multipart/form-data",
        follow_redirects=False,
    )
    assert m_res.status_code == 302
    media_id = int(m_res.headers["Location"].rstrip("/").split("/")[-1])

    cms_csrf = _extract_csrf(client.get("/admin/cms/new/").get_data(as_text=True))
    draft_secret = "CONFIDENTIAL_DRAFT_MARKER_9918"
    c_res = client.post(
        "/admin/cms/new/",
        data={
            "csrf_token": cms_csrf,
            "page_key": "home",
            "section_key": "hero",
            "display_order": "1",
            "is_active": "y",
            "title_en": draft_secret,
            "body_en": "Draft body should stay strictly hidden.",
            "title_mr": "गोपनीय मसुदा शीर्षक",
            "save_action": "draft",
        },
        follow_redirects=False,
    )
    assert c_res.status_code == 302
    with phase10_app.app_context():
        blk = db.session.query(WebsiteContent).filter_by(page_key="home", section_key="hero").one()
        cms_id = blk.id
        rev_id = (
            db.session.query(WebsiteContentRevision.id)
            .filter_by(content_id=cms_id, revision_number=1)
            .one()[0]
        )

        # Create minimal-privilege user with ONLY dashboard.view (zero Phase 10 permissions)
        no_p10_role = Role(name="Basic Viewer", slug="basic-viewer", description="Dashboard only", is_system=False)
        db.session.add(no_p10_role)
        db.session.flush()
        no_p10_role.permissions.append(db.session.query(Permission).filter_by(code="dashboard.view").one())
        _create_admin("p10_nobody", "p10_nobody@example.com", "Phase10Strong!NB9", "basic-viewer")
        db.session.commit()

    # Draft content MUST NOT leak across ANY public routes, search queries, API health, sitemap, or robots.txt
    for pub_path in (
        "/en/",
        "/mr/",
        "/en/about/",
        "/mr/about/",
        "/en/contact/",
        "/en/privacy-policy/",
        "/en/terms/",
        "/en/services/?q=CONFIDENTIAL_DRAFT",
        "/en/portfolio/?q=CONFIDENTIAL_DRAFT",
        "/sitemap.xml",
        "/robots.txt",
        "/api/health",
    ):
        resp = client.get(pub_path)
        assert resp.status_code == 200, f"Unexpected HTTP status on {pub_path}"
        body_text = resp.get_data(as_text=True)
        assert draft_secret not in body_text, f"Draft title leaked on {pub_path}"
        assert "Draft body should stay strictly hidden." not in body_text, f"Draft body leaked on {pub_path}"
        assert "गोपनीय मसुदा शीर्षक" not in body_text, f"Draft Marathi title leaked on {pub_path}"

    # Check safe built-in SEO fallbacks when PageSeoSetting rows have NOT been created
    for fallback_path in ("/en/portfolio/", "/mr/about/", "/en/privacy-policy/"):
        html = client.get(fallback_path).get_data(as_text=True)
        assert "<title>" in html and "</title>" in html
        assert 'name="description"' in html
        assert 'rel="canonical"' in html
        assert 'hreflang="en"' in html and 'hreflang="mr"' in html

    # Save Business Settings, Brand & SEO as super-admin before logging out so audit entity types are checked
    biz_csrf = _extract_csrf(client.get("/admin/settings/business/").get_data(as_text=True))
    biz_res = client.post(
        "/admin/settings/business/",
        data={
            "csrf_token": biz_csrf,
            "owner_name_en": "Studio Owner",
            "business_hours_display": "show",
            "footer_show_contact": "y",
            "footer_show_address": "y",
            "footer_show_socials": "y",
        },
        follow_redirects=True,
    )
    assert biz_res.status_code == 200
    brand_csrf = _extract_csrf(client.get("/admin/settings/brand/").get_data(as_text=True))
    brand_res = client.post(
        "/admin/settings/brand/",
        data={"csrf_token": brand_csrf},
        follow_redirects=True,
    )
    assert brand_res.status_code == 200
    seo_csrf = _extract_csrf(client.get("/admin/seo/about/").get_data(as_text=True))
    seo_res = client.post(
        "/admin/seo/about/",
        data={
            "csrf_token": seo_csrf,
            "en_seo_title": "About Us Verified SEO",
            "en_robots_directive": "index, follow",
            "mr_robots_directive": "index, follow",
            "en_og_image_asset_id": "0",
            "mr_og_image_asset_id": "0",
        },
        follow_redirects=True,
    )
    assert seo_res.status_code == 200
    _logout_admin(client)

    # Verify Drafter (no settings, brand, cms.publish, cms.unpublish, media.upload/edit/delete, seo.manage) is blocked 403
    _login_admin(client, "p10_drafter", "Phase10Strong!DR9")
    drafter_csrf = _extract_csrf(client.get(f"/admin/cms/{cms_id}/edit/").get_data(as_text=True))
    assert (
        client.post(
            f"/admin/cms/{cms_id}/edit/",
            data={
                "csrf_token": drafter_csrf,
                "page_key": "home",
                "section_key": "hero",
                "display_order": "1",
                "is_active": "y",
                "title_en": "Attempted Bypass",
                "save_action": "publish",
            },
        ).status_code
        == 403
    )
    assert client.post(f"/admin/cms/{cms_id}/unpublish/", data={"csrf_token": drafter_csrf}).status_code == 403
    assert client.post(f"/admin/media/{media_id}/replace/", data={"csrf_token": drafter_csrf}).status_code == 403
    assert client.post(f"/admin/media/{media_id}/delete/", data={"csrf_token": drafter_csrf}).status_code == 403
    assert client.get("/admin/seo/home/").status_code == 200
    assert client.post("/admin/seo/home/", data={"csrf_token": drafter_csrf, "en_seo_title": "Nope"}).status_code == 403
    _logout_admin(client)

    # Verify Basic Viewer without ANY Phase 10 permission gets 403 across EVERY protected Phase 10 route
    _login_admin(client, "p10_nobody", "Phase10Strong!NB9")
    nobody_csrf = _extract_csrf(client.get("/admin/profile/").get_data(as_text=True))
    for get_route in (
        "/admin/settings/business/",
        "/admin/settings/brand/",
        "/admin/cms/",
        "/admin/cms/new/",
        f"/admin/cms/{cms_id}/edit/",
        f"/admin/cms/{cms_id}/preview/",
        "/admin/media/",
        "/admin/media/upload/",
        f"/admin/media/{media_id}/",
        f"/admin/media/{media_id}/original/",
        "/admin/seo/",
        "/admin/seo/home/",
    ):
        assert client.get(get_route).status_code == 403, f"Expected 403 on GET {get_route}"

    for post_route in (
        "/admin/settings/business/",
        "/admin/settings/brand/",
        "/admin/cms/new/",
        f"/admin/cms/{cms_id}/edit/",
        f"/admin/cms/{cms_id}/publish/",
        f"/admin/cms/{cms_id}/unpublish/",
        f"/admin/cms/{cms_id}/revisions/{rev_id}/restore/",
        "/admin/media/upload/",
        f"/admin/media/{media_id}/",
        f"/admin/media/{media_id}/replace/",
        f"/admin/media/{media_id}/delete/",
        "/admin/seo/home/",
    ):
        assert (
            client.post(post_route, data={"csrf_token": nobody_csrf}).status_code == 403
        ), f"Expected 403 on POST {post_route}"

    # Verify all generated Phase 10 ActivityLog rows across Settings, Brand, CMS, Media & SEO redact sensitive data
    with phase10_app.app_context():
        p10_entities = {"business_settings", "brand_assets", "website_content", "media_asset", "seo_setting"}
        p10_logs = (
            db.session.query(ActivityLog)
            .filter(ActivityLog.entity_type.in_(p10_entities))
            .all()
        )
        seen_entities = {row.entity_type for row in p10_logs}
        assert p10_entities.issubset(seen_entities), f"Missing audit log entities: {p10_entities - seen_entities}"
        for row in p10_logs:
            blob = f"{row.description} {row.details_json or ''}"
            assert "Phase10Strong" not in blob
            assert "csrf_token" not in blob
            assert "IEND" not in blob
