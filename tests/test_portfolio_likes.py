from __future__ import annotations

import re
import socket
import threading
from pathlib import Path

import pytest
from flask_migrate import upgrade as alembic_upgrade
from werkzeug.serving import make_server

from app import create_app
from app.extensions import db
from app.models import PortfolioCategory, PortfolioProject, PortfolioTranslation


def test_anonymous_portfolio_likes_are_unique_toggleable_and_public_only(tmp_path: Path):
    app = create_app(
        "testing",
        config_overrides={
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{(tmp_path / 'likes.db').as_posix()}",
            "UPLOAD_FOLDER": str(tmp_path / "uploads"),
            "PORTFOLIO_LIKE_RATE_LIMIT_MAX": 5,
        },
    )
    with app.app_context():
        alembic_upgrade()
        category = PortfolioCategory(slug="creative", name_en="Creative")
        published = PortfolioProject(
            category=category,
            slug="published-work",
            is_published=True,
        )
        published.translations.append(
            PortfolioTranslation(
                language_code="en",
                title="Published work",
                description="A published portfolio project.",
            )
        )
        draft = PortfolioProject(
            category=category,
            slug="private-draft",
            is_published=False,
        )
        draft.translations.append(
            PortfolioTranslation(
                language_code="en",
                title="Private draft",
                description="A private draft project.",
            )
        )
        second_published = PortfolioProject(
            category=category,
            slug="second-published-work",
            is_published=True,
        )
        second_published.translations.append(
            PortfolioTranslation(
                language_code="en",
                title="Second published work",
                description="Another published portfolio project.",
            )
        )
        db.session.add_all([published, draft, second_published])
        db.session.commit()
        published_id = published.id
        draft_id = draft.id
        second_published_id = second_published.id

    client = app.test_client()
    detail = client.get("/en/portfolio/published-work")
    assert detail.status_code == 200
    csrf_match = re.search(r'data-csrf-token="([^"]+)"', detail.get_data(as_text=True))
    assert csrf_match is not None
    csrf_token = csrf_match.group(1)

    like_url = f"/api/posts/{published_id}/like"
    state_url = f"/api/posts/{published_id}/like-state"
    for _ in range(2):
        response = client.post(
            like_url,
            json={"liked": True},
            headers={"X-CSRFToken": csrf_token},
        )
        assert response.status_code == 200
        assert response.json == {"liked": True, "likes": 1}

    state = client.get(state_url)
    assert state.status_code == 200
    assert state.json == {"liked": True, "likes": 1}
    assert client.get("/en/portfolio/published-work").status_code == 200
    assert client.get(state_url).json == {"liked": True, "likes": 1}

    second_like = client.post(
        f"/api/posts/{second_published_id}/like",
        json={"liked": True},
        headers={"X-CSRFToken": csrf_token},
    )
    assert second_like.status_code == 200
    assert second_like.json == {"liked": True, "likes": 1}
    assert client.get(state_url).json == {"liked": True, "likes": 1}

    unlike = client.post(
        like_url,
        json={"liked": False},
        headers={"X-CSRFToken": csrf_token},
    )
    assert unlike.status_code == 200
    assert unlike.json == {"liked": False, "likes": 0}
    assert client.get(state_url).json == {"liked": False, "likes": 0}

    draft_state = client.get(f"/api/posts/{draft_id}/like-state")
    assert draft_state.status_code == 404

    other_visitor = app.test_client()
    other_detail = other_visitor.get("/en/portfolio/published-work")
    other_csrf = re.search(r'data-csrf-token="([^"]+)"', other_detail.get_data(as_text=True))
    assert other_csrf is not None
    other_like = other_visitor.post(
        like_url,
        json={"liked": True},
        headers={"X-CSRFToken": other_csrf.group(1)},
    )
    assert other_like.status_code == 200
    assert other_like.json == {"liked": True, "likes": 1}
    rate_limited = client.post(
        like_url,
        json={"liked": False},
        headers={"X-CSRFToken": csrf_token},
    )
    assert rate_limited.status_code == 429
    assert rate_limited.json == {
        "error": "Too many like changes. Please try again shortly."
    }

    with app.app_context():
        db.session.remove()
        db.engine.dispose()


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def test_zero_like_button_markup_and_css_default_to_empty_heart(tmp_path: Path):
    app = create_app(
        "testing",
        config_overrides={
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{(tmp_path / 'like_markup.db').as_posix()}",
            "UPLOAD_FOLDER": str(tmp_path / "uploads"),
        },
    )
    with app.app_context():
        alembic_upgrade()
        category = PortfolioCategory(slug="bailgada-videos", name_en="Videos", name_mr="व्हिडिओ")
        project = PortfolioProject(
            category=category,
            slug="video-markup-check",
            portfolio_domain="bailgada_video",
            is_published=True,
            external_embed_url="https://www.youtube.com/embed/dQw4w9WgXcQ",
        )
        project.translations.append(
            PortfolioTranslation(
                language_code="mr",
                title="व्हिडिओ तपासणी",
                description="शून्य आवडीसाठी रिकामे हृदय.",
            )
        )
        db.session.add_all([category, project])
        db.session.commit()

    client = app.test_client()
    for path in ("/mr/videos/", "/mr/portfolio/", "/mr/portfolio/video-markup-check"):
        html = client.get(path).get_data(as_text=True)
        btn_match = re.search(
            r'<button[^>]*class="([^"]*post-like-button[^"]*)"[^>]*>.*?</button>',
            html,
            flags=re.DOTALL,
        )
        assert btn_match is not None
        assert "is-liked" not in btn_match.group(1).split()
        assert 'fill="none"' in btn_match.group(0)
        assert ">0</span>" in btn_match.group(0)

    pages_css = client.get("/static/css/pages.css").get_data(as_text=True)
    assert ".video-card .post-like-button svg" not in pages_css
    default_svg_rule = re.search(r"\.post-like-button svg\s*\{([^}]*)\}", pages_css)
    assert default_svg_rule is not None
    assert "fill: none" in default_svg_rule.group(1)
    assert "#E53935" not in default_svg_rule.group(1)

    with app.app_context():
        db.session.remove()
        db.engine.dispose()


def test_zero_like_heart_is_empty_and_toggles_red_on_like(tmp_path: Path):
    sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright
    app = create_app(
        "testing",
        config_overrides={
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{(tmp_path / 'like_ui.db').as_posix()}",
            "UPLOAD_FOLDER": str(tmp_path / "uploads"),
            "WTF_CSRF_ENABLED": True,
        },
    )
    with app.app_context():
        alembic_upgrade()
        category = PortfolioCategory(slug="bailgada-videos", name_en="Videos", name_mr="व्हिडिओ")
        project = PortfolioProject(
            category=category,
            slug="video-like-check",
            portfolio_domain="bailgada_video",
            is_published=True,
            external_embed_url="https://www.youtube.com/embed/dQw4w9WgXcQ",
        )
        project.translations.extend(
            [
                PortfolioTranslation(
                    language_code="en",
                    title="Video Like Check",
                    description="Verify empty heart on zero likes.",
                ),
                PortfolioTranslation(
                    language_code="mr",
                    title="व्हिडिओ चाचणी",
                    description="शून्य आवडीसाठी रिकामे हृदय.",
                ),
            ]
        )
        db.session.add_all([category, project])
        db.session.commit()

    port = _find_free_port()
    server = make_server("127.0.0.1", port, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{port}"

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                page = browser.new_page()
                page.route(
                    "https://fonts.googleapis.com/**",
                    lambda route: route.fulfill(status=200, content_type="text/css", body=""),
                )
                page.route(
                    "https://fonts.gstatic.com/**",
                    lambda route: route.fulfill(status=200, content_type="font/woff2", body=b""),
                )

                def _svg_styles() -> dict[str, str | bool | None]:
                    return page.evaluate(
                        """() => {
                            const btn = document.querySelector('[data-post-like]');
                            const svg = btn && btn.querySelector('svg');
                            const style = svg ? getComputedStyle(svg) : null;
                            return {
                                likedClass: Boolean(btn && btn.classList.contains('is-liked')),
                                pressed: btn ? btn.getAttribute('aria-pressed') : null,
                                count: btn ? btn.querySelector('[data-like-count]')?.textContent?.trim() : null,
                                fill: style ? style.fill : null,
                                color: style ? style.color : null,
                            };
                        }"""
                    )

                for path in ("/mr/videos/", "/mr/portfolio/", "/mr/portfolio/video-like-check"):
                    page.goto(f"{base_url}{path}", wait_until="networkidle")
                    page.wait_for_function(
                        "() => document.querySelector('[data-post-like]')?.getAttribute('aria-label') === 'पोस्ट आवडली'"
                    )
                    initial = _svg_styles()
                    assert initial["likedClass"] is False
                    assert initial["pressed"] == "false"
                    assert initial["count"] == "0"
                    assert initial["fill"] == "none"
                    assert initial["color"] == "rgb(119, 119, 119)"

                page.goto(f"{base_url}/mr/videos/", wait_until="networkidle")
                page.wait_for_function(
                    "() => document.querySelector('[data-post-like]')?.getAttribute('aria-label') === 'पोस्ट आवडली'"
                )
                page.locator("[data-post-like]").click()
                page.wait_for_function(
                    """() => {
                        const btn = document.querySelector('[data-post-like]');
                        const svg = btn && btn.querySelector('svg');
                        if (!btn || !svg || btn.disabled) return false;
                        const style = getComputedStyle(svg);
                        return btn.getAttribute('aria-pressed') === 'true'
                            && style.fill === 'rgb(229, 57, 53)'
                            && style.color === 'rgb(229, 57, 53)';
                    }"""
                )
                after_like = _svg_styles()
                assert after_like["likedClass"] is True
                assert after_like["count"] == "1"
                assert after_like["fill"] == "rgb(229, 57, 53)"
                assert after_like["color"] == "rgb(229, 57, 53)"

                page.locator("[data-post-like]").click()
                page.wait_for_function(
                    """() => {
                        const btn = document.querySelector('[data-post-like]');
                        const svg = btn && btn.querySelector('svg');
                        if (!btn || !svg || btn.disabled) return false;
                        const style = getComputedStyle(svg);
                        return btn.getAttribute('aria-pressed') === 'false'
                            && style.fill === 'none'
                            && style.color === 'rgb(119, 119, 119)';
                    }"""
                )
                after_unlike = _svg_styles()
                assert after_unlike["likedClass"] is False
                assert after_unlike["count"] == "0"
                assert after_unlike["fill"] == "none"
                assert after_unlike["color"] == "rgb(119, 119, 119)"
            finally:
                browser.close()
    finally:
        server.shutdown()
        thread.join(timeout=5)
        with app.app_context():
            db.session.remove()
            db.engine.dispose()
