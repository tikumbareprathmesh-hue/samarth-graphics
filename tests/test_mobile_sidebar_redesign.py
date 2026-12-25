"""Verification tests for the redesigned Samarth Graphics mobile navigation sidebar."""

from __future__ import annotations

import re
from pathlib import Path

from flask_migrate import upgrade as alembic_upgrade

from app import create_app
from app.extensions import db
from app.services.seed_service import seed_portfolio_catalog


def _create_isolated_app(tmp_path: Path):
    db_file = tmp_path / "mobile_sidebar.db"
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


def _extract_drawer_html(page_html: str) -> str:
    match = re.search(
        r'<aside id="mobile-nav-drawer".*?</aside>',
        page_html,
        re.DOTALL,
    )
    assert match is not None, "Expected #mobile-nav-drawer markup in page HTML"
    return match.group(0)


def test_mobile_sidebar_markup_preserves_routes_icons_whatsapp_and_language_switcher(tmp_path: Path):
    """Sidebar renders all 6 nav items with icons, compact header, WhatsApp icon CTA, and EN/MR toggle."""
    app = _create_isolated_app(tmp_path)
    try:
        client = app.test_client()

        expected_en_routes = [
            ("/en/", "Home"),
            ("/en/portfolio/", "Our Work"),
            ("/en/videos/", "Videos"),
            ("/en/services/", "Services"),
            ("/en/about/", "About Us"),
            ("/en/contact/", "Contact"),
        ]
        for active_path, active_label in expected_en_routes:
            resp = client.get(active_path)
            assert resp.status_code == 200
            html = resp.get_data(as_text=True)
            drawer = _extract_drawer_html(html)

            assert 'class="mobile-drawer__backdrop" data-menu-close' in drawer
            assert 'class="mobile-drawer__close" data-menu-close' in drawer
            assert "images/namesmrth.png" in drawer
            assert 'class="mobile-drawer__wa-btn"' in drawer
            assert 'href="https://wa.me/918329298812' in drawer
            assert "<svg" in drawer.split('class="mobile-drawer__wa-btn"', 1)[1].split("</a>", 1)[0]
            assert 'class="lang-switch"' in drawer
            assert re.search(r">\s*English\s*</a>", drawer)
            assert re.search(r">\s*मराठी\s*</a>", drawer)
            assert 'class="mobile-drawer__lang-label"' not in drawer
            assert drawer.count('class="mobile-drawer__icon"') == 6

            for href, label in expected_en_routes:
                assert f'href="{href}"' in drawer
                assert label in drawer

            active_pattern = (
                rf'<a class="mobile-drawer__link" href="{re.escape(active_path)}"\s+aria-current="page"'
            )
            assert re.search(active_pattern, drawer), (
                f"Expected {active_label} ({active_path}) to have aria-current='page' in mobile drawer"
            )

        mr_html = client.get("/mr/services/").get_data(as_text=True)
        mr_drawer = _extract_drawer_html(mr_html)
        for mr_label in ("मुख्यपृष्ठ", "आमची कामे", "व्हिडिओ", "सेवा", "आमच्याविषयी", "संपर्क"):
            assert mr_label in mr_drawer
        assert re.search(
            r'<a class="mobile-drawer__link" href="/mr/services/"\s+aria-current="page"',
            mr_drawer,
        )
        assert 'class="lang-switch__item lang-switch__item--active" lang="mr"' in mr_drawer

        # Desktop header remains unchanged (5 desktop nav items, header WhatsApp CTA, menu-toggle)
        header_html = mr_html.split("<header", 1)[1].split("</header>", 1)[0]
        assert 'class="site-header__nav"' in header_html
        assert 'class="menu-toggle" data-menu-open' in header_html
    finally:
        with app.app_context():
            db.session.remove()
            db.engine.dispose()


def test_mobile_sidebar_css_and_js_enforce_dimensions_palette_and_interactions(tmp_path: Path):
    """CSS and JS enforce compact dimensions, brand colors, animation, scroll lock, and clean overrides."""
    app = _create_isolated_app(tmp_path)
    try:
        client = app.test_client()
        layout_css = client.get("/static/css/layout.css").get_data(as_text=True)
        pages_css = client.get("/static/css/pages.css").get_data(as_text=True)
        main_js = client.get("/static/js/main.js").get_data(as_text=True)

        for required_rule in (
            "width: min(290px, 82vw);",
            "height: fit-content;",
            "max-height: 75dvh;",
            "right: 0;",
            "top: 50%;",
            "background-color: #F4F1EB;",
            "border-bottom: 1px solid #E6A94D;",
            "border-radius: 14px 0 0 14px;",
            "height: 55px;",
            "width: 110px;",
            "min-height: 38px;",
            "font-size: 0.875rem;",
            "transform: translate3d(100%, -50%, 0);",
            "transform: translate3d(0, -50%, 0);",
            "transition: transform 260ms var(--ease-studio);",
            "html.has-mobile-drawer-open",
            "touch-action: none;",
        ):
            assert required_rule in layout_css

        assert "height: 100dvh;" not in layout_css
        assert "#17191D" in layout_css
        assert "#FFFFFF" in layout_css

        # Conflicting old mobile-drawer rules removed from pages.css
        assert ".mobile-drawer .brand-logo-img" not in pages_css
        assert ".site-home .mobile-drawer__link {\n    font-family: var(--font-home-ui);\n}" in pages_css.replace(
            "\r\n", "\n"
        )

        # JS interactions: smooth open/close, Escape, backdrop click, nav link close, scroll lock, bfcache reset
        for js_hook in (
            "has-mobile-drawer-open",
            "requestAnimationFrame",
            "transitionend",
            "navLinks.forEach",
            "event.key === 'Escape'",
            "!panel.contains(event.target)",
            "'wheel'",
            "'touchmove'",
            "pageshow",
        ):
            assert js_hook in main_js
    finally:
        with app.app_context():
            db.session.remove()
            db.engine.dispose()
