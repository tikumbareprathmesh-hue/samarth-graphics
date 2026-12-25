"""Verification tests for the Reference Image 1 editorial Samarth Graphics homepage."""

from __future__ import annotations

import io
import re
from datetime import datetime
from pathlib import Path

from flask_migrate import upgrade as alembic_upgrade

from app import create_app
from app.extensions import db
from app.models import (
    PortfolioCategory,
    PortfolioMedia,
    PortfolioProject,
    PortfolioTranslation,
)
from app.services.seed_service import seed_portfolio_catalog


def _make_png_bytes(width: int, height: int) -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (width, height), color=(229, 167, 67)).save(buf, format="PNG")
    return buf.getvalue()


def _create_isolated_app(tmp_path: Path):
    db_file = tmp_path / "homepage_redesign.db"
    upload_dir = tmp_path / "uploads"
    test_app = create_app(
        "testing",
        config_overrides={
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{db_file.as_posix()}",
            "UPLOAD_FOLDER": str(upload_dir),
        },
    )
    with test_app.app_context():
        alembic_upgrade()
        seed_portfolio_catalog()
    return test_app


def test_marathi_homepage_editorial_sections_and_navigation(tmp_path: Path):
    """Marathi homepage renders all Reference Image 1 editorial sections, layered collage, banners, and footer."""
    app = _create_isolated_app(tmp_path)
    try:
        client = app.test_client()
        resp = client.get("/mr/")
        assert resp.status_code == 200
        html = resp.get_data(as_text=True)
        assert 'class="site-home"' in html
        assert "https://fonts.googleapis.com/css2?family=Anek+Devanagari" in html
        assert "https://fonts.googleapis.com" in resp.headers["Content-Security-Policy"]
        assert "https://fonts.gstatic.com" in resp.headers["Content-Security-Policy"]
        other_page = client.get("/mr/about/")
        assert "https://fonts.googleapis.com" not in other_page.headers["Content-Security-Policy"]

        # Header: 5 editorial links, gold WhatsApp CTA, language switcher, wordmark logo
        header_html = html.split("<header", 1)[1].split("</header>", 1)[0]
        assert "images/namesmrth.png" in header_html
        for nav_label in ("मुख्यपृष्ठ", "आमची कामे", "व्हिडिओ", "आमच्याविषयी", "संपर्क"):
            assert nav_label in header_html
        assert "https://wa.me/918329298812" in header_html

        # Hero: Bailgada photograph <img>, two-line Marathi headline, updated subtitle, CTAs
        hero_html = html.split('<section id="hero"', 1)[1].split("</section>", 1)[0]
        assert "images/bail-hero.jpg" in hero_html
        assert "समर्थ ग्राफिक्स" in hero_html
        assert "कला आमची," in hero_html
        assert "ओळख तुमची!" in hero_html
        assert "प्रभावी व्हिडिओंच्या" in hero_html
        assert "आमची कामे पहा" in hero_html
        assert "WhatsApp वर संपर्क करा" in hero_html

        pages_css = client.get("/static/css/pages.css").get_data(as_text=True)
        english_hero_styles = pages_css.split("html:lang(en) .home-hero__display {", 1)[1].split("}", 1)[0]
        assert "color: #ffffff;" in english_hero_styles
        assert "0 1px 2px rgba(0, 0, 0, 0.95)" in english_hero_styles
        assert "0 0 18px rgba(0, 0, 0, 0.45)" in english_hero_styles

        # About: layered dark brand panel + overlapping collage previews, no old white logo plate
        about_html = html.split('<section id="about"', 1)[1].split("</section>", 1)[0]
        assert "तुमच्या कल्पनांना देतो आकर्षक डिजिटल रूप." in about_html
        assert "२०२५" in about_html
        assert "आमच्याबद्दल अधिक जाणून घ्या" in about_html
        assert "about-collage__brand-panel" in about_html
        assert "images/namesmrthw.png" in about_html
        assert "about-studio-plate" not in about_html

        # Services: strictly two photographic service banners, no card grid or bullet list
        services_html = html.split('<section id="services"', 1)[1].split("</section>", 1)[0]
        assert 'class="service-grid"' not in services_html
        assert "service-banners" in services_html
        assert "तुमच्या गरजेनुसार, आमची सर्जनशील सेवा." in services_html
        assert "डिजिटल बॅनर डिझाइन" in services_html
        assert "व्हिडिओ निर्मिती आणि एडिटिंग" in services_html
        assert ">01<" in services_html
        assert ">02<" in services_html
        assert "अधिक जाणून घ्या" in services_html
        assert "images/bailgada.jpg" in services_html

        # Portfolio & Videos: unboxed editorial empty strip when no items uploaded yet
        portfolio_html = html.split('<section id="portfolio"', 1)[1].split("</section>", 1)[0]
        assert "कल्पनेतून साकारलेली काही खास डिझाइन्स." in portfolio_html
        assert "filter-pills" not in portfolio_html
        assert 'class="editorial-empty"' not in portfolio_html
        assert "editorial-strip-empty" in portfolio_html
        assert "सर्व कामे पहा" in portfolio_html

        videos_html = html.split('<section id="videos"', 1)[1].split("</section>", 1)[0]
        assert "प्रत्येक क्षणाला द्या खास व्हिडिओ रूप." in videos_html
        assert 'class="editorial-empty"' not in videos_html
        assert "सर्व व्हिडिओ पहा" in videos_html

        # Why Choose Us: dark charcoal section with 3 horizontal feature groups
        why_html = html.split('<section id="why-choose-us"', 1)[1].split("</section>", 1)[0]
        assert "समर्थ ग्राफिक्स का निवडावे?" in why_html
        assert "सर्जनशील डिझाइन" in why_html
        assert "दर्जेदार काम" in why_html
        assert "थेट संपर्क" in why_html

        # Contact CTA: dark cinematic section with WhatsApp & Call buttons
        cta_html = html.split('<section id="contact"', 1)[1].split("</section>", 1)[0]
        assert "तुमची कल्पना" in cta_html
        assert "आमची क्रिएटिव्हिटी!" in cta_html
        assert "WhatsApp वर संपर्क करा" in cta_html
        assert "फोन करा" in cta_html
        assert 'href="tel:+918329298812"' in cta_html

        # Footer: white wordmark logo, horizontal nav, and dynamic copyright
        footer_html = html.split("<footer", 1)[1].split("</footer>", 1)[0]
        assert "images/namesmrthw.png" in footer_html
        expected_year = datetime.now().year
        assert f"© {expected_year} Samarth Graphics. सर्व हक्क राखीव." in footer_html
    finally:
        with app.app_context():
            db.session.remove()
            db.engine.dispose()


def test_homepage_dynamic_editorial_portfolio_and_lazy_video_showcase(tmp_path: Path):
    """Published portfolio artwork renders in asymmetric horizontal strip and videos lazy-load without auto-download."""
    app = _create_isolated_app(tmp_path)
    try:
        from app.services.media_service import (
            save_validated_catalog_image,
            save_validated_showcase_video,
        )
        from werkzeug.datastructures import FileStorage

        with app.app_context():
            cat_banner = db.session.query(PortfolioCategory).filter_by(slug="banner-designs").one()
            cat_video = db.session.query(PortfolioCategory).filter_by(slug="bailgada-videos").one()

            with app.test_request_context():
                saved_portrait = save_validated_catalog_image(
                    FileStorage(
                        io.BytesIO(_make_png_bytes(600, 900)),
                        filename="festival.png",
                        content_type="image/png",
                    ),
                    bucket="portfolio",
                )
                saved_landscape = save_validated_catalog_image(
                    FileStorage(
                        io.BytesIO(_make_png_bytes(960, 540)),
                        filename="event.png",
                        content_type="image/png",
                    ),
                    bucket="portfolio",
                )
                saved_thumb = save_validated_catalog_image(
                    FileStorage(
                        io.BytesIO(_make_png_bytes(1280, 720)),
                        filename="video-thumb.png",
                        content_type="image/png",
                    ),
                    bucket="portfolio",
                )
                saved_mp4 = save_validated_showcase_video(
                    FileStorage(
                        io.BytesIO(b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2avc1mp41" + b"\x00" * 64),
                        filename="bailgada-highlight.mp4",
                        content_type="video/mp4",
                    )
                )

            p1 = PortfolioProject(
                category_id=cat_banner.id,
                slug="diwali-festival-banner",
                portfolio_domain="banner",
                is_published=True,
                is_featured=True,
                display_order=1,
            )
            p1.translations.extend([
                PortfolioTranslation(language_code="en", title="Diwali Festival Banner", description="Festival work."),
                PortfolioTranslation(language_code="mr", title="दिवाळी सण बॅनर", description="सणाचे बॅनर."),
            ])
            p1.media_items.append(
                PortfolioMedia(
                    image_path=saved_portrait.image_path,
                    alt_text_en="Diwali Banner Artwork",
                    alt_text_mr="दिवाळी बॅनर कलाकृती",
                    width=saved_portrait.width,
                    height=saved_portrait.height,
                    is_cover=True,
                )
            )

            p2 = PortfolioProject(
                category_id=cat_banner.id,
                slug="business-opening-banner",
                portfolio_domain="banner",
                is_published=True,
                is_featured=False,
                display_order=2,
            )
            p2.translations.append(
                PortfolioTranslation(language_code="en", title="Business Opening Banner", description="Promo banner.")
            )
            p2.media_items.append(
                PortfolioMedia(
                    image_path=saved_landscape.image_path,
                    alt_text_en="Business Banner",
                    width=saved_landscape.width,
                    height=saved_landscape.height,
                    is_cover=True,
                )
            )

            draft_proj = PortfolioProject(
                category_id=cat_banner.id,
                slug="hidden-draft-banner",
                portfolio_domain="banner",
                is_published=False,
                is_featured=True,
            )
            draft_proj.translations.append(
                PortfolioTranslation(language_code="en", title="Secret Draft Banner", description="Must stay hidden.")
            )

            v1 = PortfolioProject(
                category_id=cat_video.id,
                slug="karad-bailgada-final",
                portfolio_domain="bailgada_video",
                dimensions_label="1080p",
                event_name="Karad Sharyat",
                video_media_path=saved_mp4.video_media_path,
                is_published=True,
                is_featured=True,
                display_order=1,
            )
            v1.translations.extend([
                PortfolioTranslation(language_code="en", title="Karad Bailgada Highlight", description="Race edit."),
                PortfolioTranslation(language_code="mr", title="कराड बैलगाडा शर्यत हायलाइट", description="शर्यत व्हिडिओ."),
            ])
            v1.media_items.append(
                PortfolioMedia(
                    image_path=saved_thumb.image_path,
                    alt_text_en="Bailgada Thumbnail",
                    width=saved_thumb.width,
                    height=saved_thumb.height,
                    is_cover=True,
                )
            )

            v2 = PortfolioProject(
                category_id=cat_video.id,
                slug="brand-reel-youtube",
                portfolio_domain="bailgada_video",
                external_embed_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                is_published=True,
                display_order=2,
            )
            v2.translations.append(
                PortfolioTranslation(language_code="en", title="Studio Brand Reel", description="Promo reel.")
            )

            db.session.add_all([p1, p2, draft_proj, v1, v2])
            db.session.commit()

        client = app.test_client()
        mr_html = client.get("/mr/").get_data(as_text=True)
        en_html = client.get("/en/").get_data(as_text=True)

        # Portfolio editorial strip displays published titles & real natural dimensions; omits draft
        assert "दिवाळी सण बॅनर" in mr_html
        assert "Diwali Festival Banner" in en_html
        assert "Business Opening Banner" in en_html
        assert "Secret Draft Banner" not in en_html
        assert "portfolio-editorial-strip" in mr_html
        assert 'width="600"' in mr_html and 'height="900"' in mr_html
        assert "data-lightbox-trigger" in mr_html

        # Video section displays featured + supporting videos with lazy click-to-load (no <video> or <iframe> initially)
        videos_section = en_html.split('<section id="videos"', 1)[1].split("</section>", 1)[0]
        assert "Karad Bailgada Highlight" in videos_section
        assert "Studio Brand Reel" in videos_section
        assert "data-video-file-load" in videos_section
        assert "data-video-load" in videos_section
        assert "<video" not in videos_section
        assert "<iframe" not in videos_section

        # Services Category 01 picks up real banner artwork
        services_section = en_html.split('<section id="services"', 1)[1].split("</section>", 1)[0]
        assert "/media/catalog/portfolio/" in services_section
        assert re.search(r'class="service-banner__img[^"]*"[^>]*src="/media/catalog/portfolio/', services_section)
    finally:
        with app.app_context():
            db.session.remove()
            db.engine.dispose()


def test_header_brand_logo_and_golden_divider_markup_and_css(tmp_path: Path):
    """Header wraps the brand logo with the golden vertical divider and preserves header height."""
    app = _create_isolated_app(tmp_path)
    try:
        client = app.test_client()
        for path in ("/en/", "/mr/"):
            resp = client.get(path)
            assert resp.status_code == 200
            html = resp.get_data(as_text=True)
            header_html = html.split("<header", 1)[1].split("</header>", 1)[0]
            assert 'class="site-header__brand"' in header_html
            assert 'class="site-header__divider" aria-hidden="true"' in header_html
            assert 'class="brand-logo-img"' in header_html

        layout_css = client.get("/static/css/layout.css").get_data(as_text=True)
        pages_css = client.get("/static/css/pages.css").get_data(as_text=True)
        responsive_css = client.get("/static/css/responsive.css").get_data(as_text=True)
        tokens_css = client.get("/static/css/tokens.css").get_data(as_text=True)

        assert "--header-height: 4.75rem;" in tokens_css
        assert ".site-header__brand" in layout_css
        assert ".site-header::after" in layout_css
        assert "height: 3px;" in layout_css
        assert "linear-gradient(180deg, #F3C46D 0, #D9A441 1px, #D9A441 100%)" in layout_css
        assert ".site-header__divider" in layout_css
        assert "#D9A441" in layout_css
        assert "object-fit: contain;" in pages_css
        assert "height: 2.7rem;" in responsive_css
        assert "height: 3.35rem;" in responsive_css
        assert "height: 3.5rem;" in responsive_css
    finally:
        with app.app_context():
            db.session.remove()
            db.engine.dispose()
