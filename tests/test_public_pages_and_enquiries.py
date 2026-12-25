"""Comprehensive tests for Phase 05 public website, workflows, and upload security."""

from __future__ import annotations

import io
import re
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from flask_migrate import upgrade as alembic_upgrade

from app import create_app
from app.extensions import db
from app.models import (
    ContentTranslation,
    Customer,
    Enquiry,
    EnquiryFile,
    EnquiryStatusHistory,
    PortfolioCategory,
    PortfolioMedia,
    PortfolioProject,
    PortfolioTranslation,
    Service,
    ServiceCategory,
    ServiceTranslation,
    SiteSetting,
    WebsiteContent,
)
from app.services.enquiry_service import reset_enquiry_rate_limiter

# Valid minimal magic-byte payloads for upload testing
VALID_PNG_BYTES = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
VALID_JPG_BYTES = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
VALID_WEBP_BYTES = b"RIFF\x18\x00\x00\x00WEBPVP8 \x0c\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00"
VALID_PDF_BYTES = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"


def _extract_csrf_and_ts(html: str) -> tuple[str, str]:
    csrf_match = re.search(
        r'name="csrf_token"[^>]*value="([^"]+)"', html
    ) or re.search(r'value="([^"]+)"[^>]*name="csrf_token"', html)
    ts_match = re.search(
        r'name="form_ts"[^>]*value="([^"]+)"', html
    ) or re.search(r'value="([^"]+)"[^>]*name="form_ts"', html)
    assert csrf_match is not None, "CSRF token input missing in HTML form"
    assert ts_match is not None, "Signed form_ts input missing in HTML form"
    return csrf_match.group(1), ts_match.group(1)


@pytest.fixture()
def public_app(tmp_path: Path):
    """Create an isolated migrated Flask app for Phase 05 public integration tests."""
    reset_enquiry_rate_limiter()
    db_file = tmp_path / "phase05_public.db"
    upload_dir = tmp_path / "uploads"
    test_app = create_app(
        "testing",
        config_overrides={
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{db_file.as_posix()}",
            "UPLOAD_FOLDER": str(upload_dir),
            "UPLOAD_MAX_FILE_BYTES": 2048,
            "UPLOAD_MAX_FILES": 3,
        },
    )
    with test_app.app_context():
        alembic_upgrade()
        yield test_app
        db.session.remove()
        db.engine.dispose()
    reset_enquiry_rate_limiter()


@pytest.fixture()
def public_client(public_app):
    return public_app.test_client()


def test_footer_shows_default_instagram_profile_without_configured_socials(public_client):
    footer_html = public_client.get("/en/").get_data(as_text=True)
    assert 'href="https://www.instagram.com/samarth_graphics.4/"' in footer_html


def test_all_ten_public_pages_render_in_en_and_mr_on_empty_database(public_client):
    """All 10 public pages load cleanly (200 OK) on an empty DB without fabricated details."""
    routes = (
        "/",
        "/about/",
        "/contact/",
        "/services/",
        "/portfolio/",
        "/quote/",
        "/enquiries/",
        "/privacy-policy/",
        "/terms/",
    )
    for lang in ("en", "mr"):
        for suffix in routes:
            path = f"/{lang}{suffix}" if suffix != "/" else f"/{lang}/"
            resp = public_client.get(path)
            assert resp.status_code == 200, f"Failed on {path}"
            html = resp.get_data(as_text=True)
            assert f'<html lang="{lang}" dir="ltr">' in html
            assert '<link rel="alternate" hreflang="en"' in html
            assert '<link rel="alternate" hreflang="mr"' in html

    # The footer uses the explicitly provided studio contact details independently of CMS settings.
    contact_html = public_client.get("/en/contact/").get_data(as_text=True)
    assert "Business Settings" in contact_html
    assert 'href="tel:+918329298812">+91 8329298812</a>' in contact_html
    assert 'href="https://wa.me/918329298812"' in contact_html
    assert 'href="https://instagram.com/smarthgraphics"' in contact_html

    marathi_html = public_client.get("/mr/").get_data(as_text=True)
    footer_match = re.search(r"<footer\b.*?</footer>", marathi_html, re.DOTALL)
    assert footer_match
    footer_html = footer_match.group()
    assert "डिझाइन, ब्रँडिंग आणि छपाई कला" in footer_html
    assert "व्हॉट्सॲप" in footer_html
    assert "इन्स्टाग्राम" in footer_html
    assert "© २०२६ समर्थ ग्राफिक्स. सर्व हक्क सुरक्षित." in footer_html
    assert "आमची कला, तुमची ओळख!" in footer_html
    assert "Our Art, Your Identity!" not in footer_html


def test_privacy_policy_uses_bilingual_editorial_sections(public_client):
    """Privacy policy content is reorganized consistently in English and Marathi."""
    privacy_en = public_client.get("/en/privacy-policy/").get_data(as_text=True)
    for label in (
        "Data Collection &amp; Usage",
        "Information Storage",
        "Cookies &amp; Preferences",
        "Visitor Interactions",
        "Customer Accounts &amp; Payments",
        "Have questions about your privacy?",
    ):
        assert label in privacy_en
    assert "No customer accounts or payment credentials are stored." in privacy_en
    assert 'class="legal-page"' in privacy_en
    assert 'aria-label="On this page"' in privacy_en
    assert 'href="#legal-section-01"' in privacy_en
    assert 'id="legal-section-05"' in privacy_en
    assert 'id="legal-summary-title"' in privacy_en
    assert 'href="/en/contact/"' in privacy_en

    privacy_mr = public_client.get("/mr/privacy-policy/").get_data(as_text=True)
    for label in (
        "गोपनीयता धोरण",
        "माहिती संकलन आणि वापर",
        "माहिती साठवण",
        "कुकीज आणि भाषा निवड",
        "अभ्यागतांच्या कृती",
        "ग्राहक खाती आणि पेमेंट",
        "आपल्या गोपनीयतेबाबत काही प्रश्न आहेत का?",
    ):
        assert label in privacy_mr
    assert 'aria-label="या पृष्ठावर"' in privacy_mr


def test_services_catalog_filtering_pagination_and_details(public_app, public_client):
    """Services catalog handles active/inactive filtering, search, pagination, and 404 rules."""
    with public_app.app_context():
        cat_print = ServiceCategory(slug="print", name_en="Print", name_mr="छपाई", display_order=1)
        cat_brand = ServiceCategory(slug="branding", name_en="Branding", name_mr="ब्रँडिंग", display_order=2)
        db.session.add_all([cat_print, cat_brand])
        db.session.flush()

        # Create 10 active print services to test pagination (per_page=9) + 1 branding + 1 inactive + 1 deleted
        for idx in range(1, 11):
            svc = Service(
                category=cat_print,
                slug=f"print-item-{idx:02d}",
                starting_price=Decimal("500.00") if idx == 1 else None,
                is_featured=(idx == 1),
                is_active=True,
                display_order=idx,
            )
            svc.translations.append(
                ServiceTranslation(
                    language_code="en",
                    title=f"Print Offering {idx:02d}",
                    description="High precision print layout.",
                )
            )
            if idx == 1:
                svc.translations.append(
                    ServiceTranslation(
                        language_code="mr",
                        title="प्रिंट सेवा ०१",
                        description="मराठी सेवा वर्णन.",
                    )
                )
            db.session.add(svc)

        brand_svc = Service(category=cat_brand, slug="logo-system", is_active=True, is_featured=True)
        brand_svc.translations.append(
            ServiceTranslation(language_code="en", title="Logo System", description="Identity design.")
        )
        inactive_svc = Service(category=cat_brand, slug="hidden-service", is_active=False)
        inactive_svc.translations.append(
            ServiceTranslation(language_code="en", title="Hidden Service", description="Inactive.")
        )
        deleted_svc = Service(category=cat_brand, slug="deleted-service", is_active=True)
        deleted_svc.soft_delete()
        deleted_svc.translations.append(
            ServiceTranslation(language_code="en", title="Deleted Service", description="Soft deleted.")
        )
        db.session.add_all([brand_svc, inactive_svc, deleted_svc])
        db.session.commit()

    # Home displays featured services
    home_html = public_client.get("/en/").get_data(as_text=True)
    assert "Print Offering 01" in home_html
    assert "Logo System" in home_html
    assert "Hidden Service" not in home_html

    # Services pagination page 1 & page 2
    p1 = public_client.get("/en/services/?category=print").get_data(as_text=True)
    assert "Print Offering 01" in p1
    assert "Logo System" not in p1
    p2 = public_client.get("/en/services/?category=print&page=2").get_data(as_text=True)
    assert "Print Offering 10" in p2

    # Search filter
    search_res = public_client.get("/en/services/?q=Logo").get_data(as_text=True)
    assert "Logo System" in search_res
    assert "Print Offering 01" not in search_res

    # Service detail in EN and MR (including fallback when MR translation absent)
    detail_en = public_client.get("/en/services/print-item-01")
    assert detail_en.status_code == 200
    assert "Starting from ₹500.00" in detail_en.get_data(as_text=True)

    detail_mr = public_client.get("/mr/services/print-item-01")
    assert detail_mr.status_code == 200
    assert "प्रिंट सेवा ०१" in detail_mr.get_data(as_text=True)

    # Missing MR translation on logo-system falls back cleanly to EN without error
    fallback_mr = public_client.get("/mr/services/logo-system")
    assert fallback_mr.status_code == 200
    assert "Logo System" in fallback_mr.get_data(as_text=True)

    # Language switch preserves dynamic service slug
    switch_res = public_client.get(
        "/switch-language/mr?next=/en/services/print-item-01",
        follow_redirects=False,
    )
    assert switch_res.status_code == 302
    assert switch_res.headers["Location"].endswith("/mr/services/print-item-01")

    # Inactive, soft-deleted, and missing services return 404
    assert public_client.get("/en/services/hidden-service").status_code == 404
    assert public_client.get("/en/services/deleted-service").status_code == 404
    assert public_client.get("/en/services/does-not-exist").status_code == 404


def test_portfolio_visibility_broken_image_hiding_and_detail_routes(
    public_app, public_client
):
    """Portfolio enforces published rules, hides missing images, and serves detail galleries."""
    # Create a real temporary test image inside static/images to test valid vs missing media
    static_img_dir = Path(public_app.static_folder) / "images"
    probe_img = static_img_dir / "_test_probe_pixel.png"
    probe_img.write_bytes(VALID_PNG_BYTES)

    try:
        with public_app.app_context():
            cat = PortfolioCategory(slug="packaging", name_en="Packaging", name_mr="पॅकेजिंग")
            db.session.add(cat)
            db.session.flush()

            pub_proj = PortfolioProject(
                category=cat,
                slug="kraft-box-edition",
                completion_date=date(2026, 4, 10),
                is_featured=True,
                is_published=True,
            )
            pub_proj.translations.extend(
                [
                    PortfolioTranslation(
                        language_code="en",
                        title="Kraft Box Edition",
                        description="Custom packaging work.",
                    ),
                    PortfolioTranslation(
                        language_code="mr",
                        title="क्राफ्ट बॉक्स मालिका",
                        description="पॅकेजिंग डिझाइन काम.",
                    ),
                ]
            )
            pub_proj.media_items.extend(
                [
                    PortfolioMedia(
                        image_path="images/_test_probe_pixel.png",
                        alt_text_en="Valid box photo",
                        alt_text_mr="बॉक्स छायाचित्र",
                        width=400,
                        height=300,
                        display_order=1,
                        is_cover=True,
                    ),
                    PortfolioMedia(
                        image_path="images/missing_nonexistent_file.png",
                        alt_text_en="Broken image that must be hidden",
                        display_order=2,
                        is_cover=False,
                    ),
                ]
            )

            draft_proj = PortfolioProject(
                category=cat, slug="internal-draft", is_published=False, is_featured=True
            )
            draft_proj.translations.append(
                PortfolioTranslation(
                    language_code="en", title="Secret Draft", description="Unpublished."
                )
            )
            db.session.add_all([pub_proj, draft_proj])
            db.session.commit()

        listing = public_client.get("/en/portfolio/").get_data(as_text=True)
        assert "Kraft Box Edition" in listing
        assert "Secret Draft" not in listing
        assert "_test_probe_pixel.png" in listing
        assert "missing_nonexistent_file.png" not in listing
        assert "Packaging" in listing
        filter_match = re.search(
            r'<div class="filter-pills"[^>]*>(.*?)</div>',
            listing,
            re.DOTALL,
        )
        assert filter_match is not None
        assert "domain=" not in filter_match.group(1)

        detail_mr = public_client.get("/mr/portfolio/kraft-box-edition")
        assert detail_mr.status_code == 200
        mr_html = detail_mr.get_data(as_text=True)
        assert "क्राफ्ट बॉक्स मालिका" in mr_html
        assert "2026-04-10" in mr_html
        assert "Broken image that must be hidden" not in mr_html
        assert 'data-lightbox-trigger' in mr_html

        assert public_client.get("/en/portfolio/internal-draft").status_code == 404
    finally:
        if probe_img.exists():
            probe_img.unlink()


def test_cms_pages_and_configurable_settings(public_app, public_client):
    """About, Privacy, Terms, and Contact render configurable CMS & SiteSettings."""
    with public_app.app_context():
        for page_key, sec_key, title_en, body_en, title_mr, body_mr in (
            ("about", "intro", "Studio Story", "Editable studio copy.", "स्टुडिओ ओळख", "संपादकीय मजकूर."),
            ("privacy", "section_1", "Data Collection", "Custom privacy policy.", "माहिती संकलन", "गोपनीयता नियम."),
            ("terms", "section_1", "Scope Terms", "Custom terms copy.", "अटी", "नियम मजकूर."),
        ):
            wc = WebsiteContent(page_key=page_key, section_key=sec_key, content_type="text")
            wc.translations.extend(
                [
                    ContentTranslation(language_code="en", title=title_en, body=body_en),
                    ContentTranslation(language_code="mr", title=title_mr, body=body_mr),
                ]
            )
            db.session.add(wc)

        db.session.add_all(
            [
                SiteSetting(setting_key="contact_email", setting_group="contact", value_type="string", value_en="studio@example.test"),
                SiteSetting(setting_key="whatsapp_number", setting_group="contact", value_type="string", value_en="+919900000000"),
                SiteSetting(setting_key="business_address", setting_group="contact", value_type="text", value_en="Pune Studio", value_mr="पुणे स्टुडिओ"),
            ]
        )
        db.session.commit()

    assert "Editable studio copy." in public_client.get("/en/about/").get_data(as_text=True)
    assert "संपादकीय मजकूर." in public_client.get("/mr/about/").get_data(as_text=True)
    assert "Custom privacy policy." in public_client.get("/en/privacy-policy/").get_data(as_text=True)
    privacy_html = public_client.get("/en/privacy-policy/").get_data(as_text=True)
    assert "https://wa.me/919900000000" in privacy_html
    assert "Custom privacy policy." in privacy_html
    assert 'href="#legal-section-06"' in privacy_html
    assert "नियम मजकूर." in public_client.get("/mr/terms/").get_data(as_text=True)

    contact_mr = public_client.get("/mr/contact/").get_data(as_text=True)
    assert "studio@example.test" in contact_mr
    assert "पुणे स्टुडिओ" in contact_mr
    assert "https://wa.me/919900000000" in contact_mr


def test_terms_page_uses_bilingual_legal_layout(public_client):
    """Terms page presents existing online-service terms in the shared editorial layout."""
    terms_en = public_client.get("/en/terms/").get_data(as_text=True)
    for label in (
        "Terms &amp; Conditions",
        "On this page",
        "Services Provided",
        "Digital Delivery",
        "Project Scope &amp; Pricing",
    ):
        assert label in terms_en
    assert "No physical printing or physical shipment is provided." in terms_en
    assert 'href="#legal-section-03"' in terms_en

    terms_mr = public_client.get("/mr/terms/").get_data(as_text=True)
    for label in (
        "अटी व शर्ती",
        "या पृष्ठावर",
        "दिल्या जाणाऱ्या सेवा",
        "डिजिटल डिलिव्हरी",
        "कामाचा आवाका आणि किंमत",
    ):
        assert label in terms_mr


def test_contact_form_submission_validation_and_duplicate_phone_support(public_app, public_client):
    """Contact form validates CSRF & inputs, creates Customer+Enquiry+History, and redirects PRG."""
    get_resp = public_client.get("/en/contact/")
    assert get_resp.status_code == 200
    csrf_token, form_ts = _extract_csrf_and_ts(get_resp.get_data(as_text=True))

    # Missing CSRF rejected
    no_csrf = public_client.post(
        "/en/contact/",
        data={"full_name": "Test User", "phone": "9876543210", "email": "u@example.com", "subject": "Hi", "message": "Hello world"},
    )
    assert no_csrf.status_code == 400

    # Invalid input rejected cleanly
    bad_resp = public_client.post(
        "/en/contact/",
        data={
            "csrf_token": csrf_token,
            "form_ts": form_ts,
            "full_name": "Test User",
            "phone": "123",
            "email": "not-an-email",
            "subject": "Hi",
            "message": "Short",
            "contact_preference": "WhatsApp",
        },
    )
    assert bad_resp.status_code == 400

    # Valid submission succeeds with PRG confirmation
    ok_resp = public_client.post(
        "/en/contact/",
        data={
            "csrf_token": csrf_token,
            "form_ts": form_ts,
            "full_name": "Aarav Kulkarni",
            "phone": "+91 98765-43210",
            "email": "aarav@example.test",
            "subject": "Studio Consultation",
            "message": "Looking to discuss corporate stationery printing.",
            "contact_preference": "WhatsApp",
        },
        follow_redirects=False,
    )
    assert ok_resp.status_code == 302
    assert "/en/contact/thank-you/" in ok_resp.headers["Location"]

    confirm_html = public_client.get(ok_resp.headers["Location"]).get_data(as_text=True)
    assert "SG-ENQ-" in confirm_html

    # Duplicate submission with exact same customer/subject/description blocked within window
    dup_resp = public_client.post(
        "/en/contact/",
        data={
            "csrf_token": csrf_token,
            "form_ts": form_ts,
            "full_name": "Aarav Kulkarni",
            "phone": "+91 98765-43210",
            "email": "aarav@example.test",
            "subject": "Studio Consultation",
            "message": "Looking to discuss corporate stationery printing.",
            "contact_preference": "WhatsApp",
        },
    )
    assert dup_resp.status_code == 409

    # Different contact sharing the same phone creates a second Customer cleanly
    second_resp = public_client.post(
        "/en/contact/",
        data={
            "csrf_token": csrf_token,
            "form_ts": form_ts,
            "full_name": "Neha Kulkarni",
            "phone": "+919876543210",
            "email": "neha@example.test",
            "subject": "Separate Inquiry",
            "message": "Requesting packaging consultation.",
            "contact_preference": "Phone",
        },
        follow_redirects=False,
    )
    assert second_resp.status_code == 302

    with public_app.app_context():
        assert db.session.query(Customer).count() == 2
        assert db.session.query(Enquiry).count() == 2
        assert db.session.query(EnquiryStatusHistory).count() == 2


def test_quote_request_workflow_valid_uploads_and_preselection(public_app, public_client):
    """Quote request creates Enquiry + EnquiryFile outside static cleanly."""
    with public_app.app_context():
        cat = ServiceCategory(slug="print", name_en="Print")
        db.session.add(cat)
        db.session.flush()
        svc = Service(category=cat, slug="catalog-design", is_active=True)
        svc.translations.append(
            ServiceTranslation(language_code="en", title="Catalog Design", description="Print catalog.")
        )
        db.session.add(svc)
        db.session.commit()

    page = public_client.get("/mr/quote/?service=catalog-design")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert 'value="catalog-design" selected' in html
    csrf_token, form_ts = _extract_csrf_and_ts(html)

    future_day = (date.today() + timedelta(days=10)).isoformat()
    resp = public_client.post(
        "/mr/quote/",
        data={
            "csrf_token": csrf_token,
            "form_ts": form_ts,
            "full_name": "Rohan Joshi",
            "phone": "9822113344",
            "email": "rohan@example.test",
            "service_slug": "catalog-design",
            "subject": "Product Catalog Print",
            "description": "Need 500 A4 catalogs on 170gsm art paper.",
            "quantity": "500",
            "dimensions": "A4",
            "deadline": future_day,
            "contact_preference": "WhatsApp",
            "privacy_consent": "y",
            "reference_files": [
                (io.BytesIO(VALID_PNG_BYTES), "layout_ref.png"),
                (io.BytesIO(VALID_PDF_BYTES), "brief_spec.pdf"),
            ],
        },
        content_type="multipart/form-data",
        follow_redirects=False,
    )
    assert resp.status_code == 302
    assert "/mr/quote/thank-you/" in resp.headers["Location"]

    with public_app.app_context():
        enquiry = db.session.query(Enquiry).one()
        assert enquiry.service.slug == "catalog-design"
        assert enquiry.quantity == 500
        assert enquiry.language_code == "mr"
        assert len(enquiry.files) == 2

        upload_root = Path(public_app.config["UPLOAD_FOLDER"]).resolve()
        static_root = Path(public_app.static_folder).resolve()
        for ef in enquiry.files:
            assert ef.stored_filename not in ("layout_ref.png", "brief_spec.pdf")
            stored_abs = (upload_root / ef.file_path).resolve()
            assert stored_abs.is_file()
            assert not stored_abs.is_relative_to(static_root)


def test_quote_upload_security_rejects_malicious_files_and_cleans_orphans(
    public_app, public_client
):
    """Upload handler rejects invalid extensions, fake signatures, oversized files, traversal, and cleans up."""
    page_html = public_client.get("/en/quote/").get_data(as_text=True)
    csrf_token, form_ts = _extract_csrf_and_ts(page_html)

    def _post_with_files(file_tuples, *, consent="y"):
        return public_client.post(
            "/en/quote/",
            data={
                "csrf_token": csrf_token,
                "form_ts": form_ts,
                "full_name": "Security Probe",
                "phone": "9800001111",
                "email": "probe@example.test",
                "subject": "Upload Security Test",
                "description": "Testing upload rejection and orphan cleanup.",
                "contact_preference": "Email",
                "privacy_consent": consent,
                "reference_files": file_tuples,
            },
            content_type="multipart/form-data",
        )

    # 1. Invalid extensions (.svg, .exe, double extension .php.jpg)
    for bad_name, content in (
        ("xss.svg", b"<svg onload=alert(1)>"),
        ("malware.exe", b"MZ\x90\x00"),
        ("shell.php.jpg", VALID_JPG_BYTES),
    ):
        resp = _post_with_files([(io.BytesIO(content), bad_name)])
        assert resp.status_code == 400

    # 2. Extension allowed, but spoofed actual file signature (HTML/script disguised as .png/.pdf)
    for spoof_name, fake_content in (
        ("fake.png", b"<script>alert(1)</script>"),
        ("fake.jpg", b"MZ\x00\x00NOTAJPEG"),
        ("fake.pdf", b"<html><body>not pdf</body></html>"),
    ):
        resp = _post_with_files([(io.BytesIO(fake_content), spoof_name)])
        assert resp.status_code == 400

    # 3. Path traversal / malicious filename
    resp_trav = _post_with_files([(io.BytesIO(VALID_PNG_BYTES), "../../evil.png")])
    assert resp_trav.status_code == 400

    # 4. Oversized file (> 2048 configured for test)
    oversized_png = VALID_PNG_BYTES + (b"\x00" * 3000)
    resp_big = _post_with_files([(io.BytesIO(oversized_png), "huge.png")])
    assert resp_big.status_code == 400

    # 5. Excessive file count (> 3 configured for test)
    resp_many = _post_with_files(
        [
            (io.BytesIO(VALID_PNG_BYTES), "a.png"),
            (io.BytesIO(VALID_JPG_BYTES), "b.jpg"),
            (io.BytesIO(VALID_WEBP_BYTES), "c.webp"),
            (io.BytesIO(VALID_PDF_BYTES), "d.pdf"),
        ]
    )
    assert resp_many.status_code == 400

    # 6. Partial batch failure cleanup: 1st file valid, 2nd file invalid -> 1st file MUST be deleted!
    resp_partial = _post_with_files(
        [
            (io.BytesIO(VALID_PNG_BYTES), "valid_first.png"),
            (io.BytesIO(b"not-a-pdf"), "bad_second.pdf"),
        ]
    )
    assert resp_partial.status_code == 400

    # 7. Missing consent rejects even with valid file AND cleans up
    resp_noconsent = _post_with_files(
        [(io.BytesIO(VALID_PNG_BYTES), "valid_but_no_consent.png")],
        consent="",
    )
    assert resp_noconsent.status_code == 400

    upload_dir = Path(public_app.config["UPLOAD_FOLDER"])
    leftover_files = [p for p in upload_dir.rglob("*") if p.is_file()]
    assert leftover_files == []

    with public_app.app_context():
        assert db.session.query(Enquiry).count() == 0
        assert db.session.query(EnquiryFile).count() == 0


def test_antispam_honeypot_min_fill_time_and_rate_limit(public_app, public_client):
    """Anti-spam blocks honeypot fills, instant bot posts, and rate-limit bursts."""
    html = public_client.get("/en/contact/").get_data(as_text=True)
    csrf_token, form_ts = _extract_csrf_and_ts(html)

    # Honeypot filled
    hp_resp = public_client.post(
        "/en/contact/",
        data={
            "csrf_token": csrf_token,
            "form_ts": form_ts,
            "website_hp": "http://spam.example",
            "full_name": "Spam Bot",
            "phone": "9999988888",
            "email": "bot@example.test",
            "subject": "Buy links",
            "message": "Automated spam message.",
            "contact_preference": "Email",
        },
    )
    assert hp_resp.status_code == 400

    # Minimum form fill time check
    public_app.config["MIN_FORM_FILL_SECONDS"] = 60
    fast_resp = public_client.post(
        "/en/contact/",
        data={
            "csrf_token": csrf_token,
            "form_ts": form_ts,
            "full_name": "Instant Bot",
            "phone": "9999988887",
            "email": "fast@example.test",
            "subject": "Fast submit",
            "message": "Submitted in zero seconds.",
            "contact_preference": "Email",
        },
    )
    assert fast_resp.status_code == 400

    # Rate limiter check
    public_app.config["MIN_FORM_FILL_SECONDS"] = 0
    public_app.config["ENQUIRY_RATE_LIMIT_MAX"] = 1
    first = public_client.post(
        "/en/contact/",
        data={
            "csrf_token": csrf_token,
            "form_ts": form_ts,
            "full_name": "Allowed User",
            "phone": "9999988886",
            "email": "ok@example.test",
            "subject": "First msg",
            "message": "First legitimate message.",
            "contact_preference": "Email",
        },
    )
    assert first.status_code == 302

    throttled = public_client.post(
        "/en/contact/",
        data={
            "csrf_token": csrf_token,
            "form_ts": form_ts,
            "full_name": "Allowed User",
            "phone": "9999988886",
            "email": "ok@example.test",
            "subject": "Second msg",
            "message": "Second message hits rate limit.",
            "contact_preference": "Email",
        },
    )
    assert throttled.status_code == 429
