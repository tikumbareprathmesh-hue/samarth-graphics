"""Comprehensive automated tests for the redesigned Samarth Graphics About page."""

from __future__ import annotations

import io
import re
from pathlib import Path

from flask_migrate import upgrade as alembic_upgrade
from PIL import Image
from werkzeug.datastructures import FileStorage

from app import create_app
from app.extensions import db
from app.models import (
    PortfolioCategory,
    PortfolioMedia,
    PortfolioProject,
    PortfolioTranslation,
    SiteSetting,
)
from app.services.media_library_service import upload_media_asset
from app.services.public_cache import invalidate_public_cache
from app.services.seed_service import seed_portfolio_catalog, seed_rbac


def _make_png_bytes(width: int = 800, height: int = 600) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color=(221, 163, 66)).save(buf, format="PNG")
    return buf.getvalue()


def _create_isolated_app(tmp_path: Path, *, seed_catalog: bool = True):
    db_file = tmp_path / "about_redesign.db"
    upload_dir = tmp_path / "uploads"
    test_app = create_app(
        "testing",
        config_overrides={
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{db_file.as_posix()}",
            "UPLOAD_FOLDER": str(upload_dir),
        },
    )
    with test_app.app_context():
        invalidate_public_cache()
        alembic_upgrade()
        seed_rbac()
        if seed_catalog:
            seed_portfolio_catalog()
    return test_app


def test_about_page_bilingual_structure_and_placeholders(tmp_path: Path):
    """Marathi and English About pages render all 7 sections cleanly with zero fabricated owner identity."""
    app = _create_isolated_app(tmp_path, seed_catalog=True)
    try:
        client = app.test_client()

        # Marathi About page
        mr_resp = client.get("/mr/about/")
        assert mr_resp.status_code == 200
        mr_html = mr_resp.get_data(as_text=True)

        assert '<html lang="mr" dir="ltr">' in mr_html
        assert "/static/css/about.css" in mr_html

        # Header & Footer remain intact
        header_html = mr_html.split("<header", 1)[1].split("</header>", 1)[0]
        footer_html = mr_html.split("<footer", 1)[1].split("</footer>", 1)[0]
        assert "images/namesmrth.png" in header_html
        assert "images/namesmrthw.png" in footer_html

        # Section 01 — Devotional Opening
        assert "श्री खंडोबा" in mr_html
        assert "श्री स्वामी समर्थ" in mr_html
        assert "श्री आई तुळजाभवानी" in mr_html
        assert "/static/images/khandoba.jpg" in mr_html
        assert "/static/images/swami_samarth.png" in mr_html
        assert "/static/images/tuljabhavani.jpg" in mr_html
        assert 'src="/static/images/about-devotional-header.jpg"' not in mr_html

        # Section 02 — About Introduction
        assert "स्टुडिओ परिचय" in mr_html
        assert "आमच्याविषयी" in mr_html
        assert "SAMARTH GRAPHICS" in mr_html
        assert "कला आमची, ओळख तुमची!" in mr_html
        assert "समर्थ ग्राफिक्सची सुरुवात २०२५ मध्ये झाली." in mr_html
        assert "२०२५ मध्ये सुरुवात" in mr_html
        assert "about-intro-collage__plaque" in mr_html

        # Section 03 — Owner Profile (neutral branded placeholder, no invented person name)
        owner_sec = mr_html.split('class="about-owner-section"', 1)[1].split("</section>", 1)[0]
        assert "आमच्यामागील चेहरा" in owner_sec
        assert "कल्पनेतून साकारते प्रत्येक डिझाइन." in owner_sec
        assert "संस्थापक / संचालक" in owner_sec
        assert "about-owner__placeholder" in owner_sec
        assert "about-owner__name" not in owner_sec

        # Section 04 — Our Specialties (3 editorial columns, not 6 bordered cards)
        spec_sec = mr_html.split('class="about-specialties-section"', 1)[1].split("</section>", 1)[0]
        assert "आमची खासियत" in spec_sec
        assert "प्रत्येक कामात आमची वेगळी ओळख." in spec_sec
        assert "01." in spec_sec and "सर्जनशील डिझाइन" in spec_sec
        assert "02." in spec_sec and "दर्जेदार काम" in spec_sec
        assert "03." in spec_sec and "थेट ग्राहक संपर्क" in spec_sec
        assert "about-service__icon" not in spec_sec

        # Section 05 — Our Commitment
        commit_sec = mr_html.split('class="about-commitment-section"', 1)[1].split("</section>", 1)[0]
        assert "आमची कार्यपद्धती" in commit_sec
        assert "आमची बांधिलकी" in commit_sec

        # Section 06 — Selected Work empty state when no portfolio items exist
        work_sec = mr_html.split('class="about-portfolio-section"', 1)[1].split("</section>", 1)[0]
        assert "आमची निवडक कामे" in work_sec
        assert "आमच्या कामातून ओळख निर्माण होते." in work_sec
        assert "आमची सर्व कामे पहा" in work_sec
        assert "editorial-strip-empty" in work_sec

        # Section 07 — Black & Gold Contact CTA
        cta_sec = mr_html.split('class="about-cta-section"', 1)[1].split("</section>", 1)[0]
        assert "तुमच्या कल्पनांना देऊया आकर्षक डिजिटल रूप!" in cta_sec
        assert "WhatsApp वर संपर्क करा" in cta_sec
        assert "फोन करा" in cta_sec
        assert "https://wa.me/918329298812" in cta_sec
        assert 'href="tel:+918329298812"' in cta_sec

        # English About page — fully translated, no Marathi leakage
        en_resp = client.get("/en/about/")
        assert en_resp.status_code == 200
        en_html = en_resp.get_data(as_text=True)
        assert '<html lang="en" dir="ltr">' in en_html
        assert "Shri Khandoba" in en_html
        assert "Shri Swami Samarth" in en_html
        assert "Shri Aai Tuljabhavani" in en_html
        assert "About Us" in en_html
        assert "Your Vision, Our Creativity!" in en_html
        assert "Started in 2025" in en_html
        assert "The Face Behind Us" in en_html
        assert "Founder / Director" in en_html
        assert "Creative Design" in en_html
        assert "Quality Work" in en_html
        assert "Direct Client Contact" in en_html
        assert "Our Commitment" in en_html
        assert "Selected Work" in en_html
        assert "View All Our Work" in en_html
        assert "Chat on WhatsApp" in en_html
        assert "Call Now" in en_html
        assert "आमच्याविषयी" not in en_html
        assert "श्री खंडोबा" not in en_html
        assert "संस्थापक / संचालक" not in en_html

        # Verify about.css serves 200 with required Phase 3 palette hex tokens
        about_css = client.get("/static/css/about.css").get_data(as_text=True)
        for hex_code in ("#F8F1E7", "#FDF9F3", "#FFFFFF", "#171717", "#77716B", "#DDA342", "#E8B75D", "#E8DFD2"):
            assert hex_code in about_css
    finally:
        with app.app_context():
            invalidate_public_cache()
            db.session.remove()
            db.engine.dispose()


def test_about_page_portfolio_preview_and_configured_owner_assets(tmp_path: Path):
    """About page renders real portfolio artwork, configured owner details/photo, and drops devotional image when present."""
    app = _create_isolated_app(tmp_path, seed_catalog=True)
    try:
        from app.services.media_service import save_validated_catalog_image
        from app.services.seed_service import create_superadmin

        with app.app_context():
            admin = create_superadmin(
                username="about_admin",
                email="about_admin@example.test",
                full_name="About Admin",
                password="StrongPassword!123",
            )
            with app.test_request_context():
                saved_banner = save_validated_catalog_image(
                    FileStorage(
                        io.BytesIO(_make_png_bytes(600, 800)),
                        filename="festival-sample.png",
                        content_type="image/png",
                    ),
                    bucket="portfolio",
                )
                owner_asset = upload_media_asset(
                    FileStorage(
                        io.BytesIO(_make_png_bytes(900, 600)),
                        filename="founder-portrait.png",
                        content_type="image/png",
                    ),
                    category="brand",
                    alt_text_en="Founder Portrait",
                    alt_text_mr="संस्थापक छायाचित्र",
                    admin=admin,
                )

            cat = db.session.query(PortfolioCategory).filter_by(slug="banner-designs").one()
            pub = PortfolioProject(
                category_id=cat.id,
                slug="shivjayanti-digital-banner",
                portfolio_domain="banner",
                is_published=True,
                is_featured=True,
                display_order=1,
            )
            pub.translations.extend([
                PortfolioTranslation(language_code="en", title="Shivjayanti Banner", description="Design."),
                PortfolioTranslation(language_code="mr", title="शिवजयंती बॅनर", description="डिझाइन."),
            ])
            pub.media_items.append(
                PortfolioMedia(
                    image_path=saved_banner.image_path,
                    alt_text_en="Shivjayanti Artwork",
                    alt_text_mr="शिवजयंती कलाकृती",
                    width=saved_banner.width,
                    height=saved_banner.height,
                    is_cover=True,
                )
            )

            draft = PortfolioProject(
                category_id=cat.id,
                slug="unpublished-secret",
                portfolio_domain="banner",
                is_published=False,
            )
            draft.translations.append(
                PortfolioTranslation(language_code="en", title="Hidden Draft Project", description="Draft.")
            )

            db.session.add_all([
                pub,
                draft,
                SiteSetting(
                    setting_key="owner_name",
                    setting_group="business",
                    value_type="string",
                    value_en="Prathamesh Studio Lead",
                    value_mr="प्रथमेश स्टुडिओ प्रमुख",
                    is_public=True,
                ),
                SiteSetting(
                    setting_key="owner_photo_path",
                    setting_group="brand",
                    value_type="image",
                    value_en=owner_asset.asset_key,
                    value_mr=owner_asset.asset_key,
                    is_public=True,
                ),
            ])
            db.session.commit()
            invalidate_public_cache()

        client = app.test_client()
        mr_html = client.get("/mr/about/").get_data(as_text=True)
        en_html = client.get("/en/about/").get_data(as_text=True)

        assert "प्रथमेश स्टुडिओ प्रमुख" in mr_html
        assert "Prathamesh Studio Lead" in en_html
        assert 'class="about-owner__photo"' in mr_html
        assert "/media/catalog/brand/" in mr_html
        assert "about-owner__placeholder" not in mr_html

        work_mr = mr_html.split('class="about-portfolio-section"', 1)[1].split("</section>", 1)[0]
        assert "शिवजयंती बॅनर" in work_mr
        assert "about-work-gallery" in work_mr
        assert "/media/catalog/portfolio/" in work_mr
        assert "data-lightbox-trigger" in work_mr
        assert "Hidden Draft Project" not in en_html

        # Verify section ordering matches specification strictly
        positions = [
            mr_html.index("about-devotion-hero"),
            mr_html.index("about-intro-section"),
            mr_html.index("about-owner-section"),
            mr_html.index("about-specialties-section"),
            mr_html.index("about-commitment-section"),
            mr_html.index("about-portfolio-section"),
            mr_html.index("about-cta-section"),
            mr_html.index("<footer"),
        ]
        assert positions == sorted(positions)
        assert "<script>" not in mr_html
        assert not re.search(r"<style\b", mr_html)
    finally:
        with app.app_context():
            invalidate_public_cache()
            db.session.remove()
            db.engine.dispose()
