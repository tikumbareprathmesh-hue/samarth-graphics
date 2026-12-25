from __future__ import annotations

import re
from html import unescape
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from flask_migrate import upgrade as alembic_upgrade

from app import create_app
from app.extensions import db
from app.models import PortfolioCategory, PortfolioProject, PortfolioTranslation


def _create_videos_app(tmp_path: Path):
    app = create_app(
        "testing",
        config_overrides={
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{(tmp_path / 'videos.db').as_posix()}",
            "UPLOAD_FOLDER": str(tmp_path / "uploads"),
        },
    )
    with app.app_context():
        alembic_upgrade()
        category = PortfolioCategory(slug="video-work", name_en="Video work")
        db.session.add(category)
        db.session.flush()
        for index in range(1, 21):
            project = PortfolioProject(
                category=category,
                slug=f"video-{index:02}",
                is_published=True,
                display_order=index,
                external_embed_url=f"https://www.youtube.com/embed/video{index:02}",
            )
            project.translations.append(
                PortfolioTranslation(
                    language_code="en",
                    title=f"Video {index:02}",
                    description="A paginated video.",
                )
            )
            db.session.add(project)
        db.session.commit()
    return app


def _video_titles(html: str) -> list[str]:
    return [
        re.sub(r"<[^>]+>", "", title).strip()
        for title in re.findall(
            r'<h2 class="video-card__title">\s*<a[^>]*>(.*?)</a>',
            html,
            flags=re.DOTALL,
        )
    ]


def test_videos_pagination_shows_numbered_pages_without_duplicates(tmp_path: Path):
    app = _create_videos_app(tmp_path)
    client = app.test_client()
    collected_titles: list[str] = []

    for page in range(1, 4):
        response = client.get(f"/en/videos/?page={page}")
        assert response.status_code == 200
        html = response.get_data(as_text=True)
        titles = _video_titles(html)
        assert len(titles) == (2 if page == 3 else 9)
        assert f'aria-current="page">{page}</span>' in html
        collected_titles.extend(titles)

    assert collected_titles == [f"Video {index:02}" for index in range(1, 21)]
    assert len(set(collected_titles)) == 20

    first_page = client.get("/en/videos/").get_data(as_text=True)
    next_link = re.search(
        r'<a class="pagination__control" href="([^"]+)">\s*<span class="pagination__control-label">Next</span><span aria-hidden="true">&rarr;',
        first_page,
    )
    assert next_link is not None
    next_query = parse_qs(urlparse(unescape(next_link.group(1))).query)
    assert next_query == {"page": ["2"]}

    with app.app_context():
        db.session.remove()
        db.engine.dispose()


def test_video_cards_use_work_card_labels_and_actions(tmp_path: Path):
    app = _create_videos_app(tmp_path)
    response = app.test_client().get("/en/videos/")

    assert response.status_code == 200
    html = response.get_data(as_text=True)
    cards = re.findall(
        r'<article class="video-card">(.*?)</article>',
        html,
        flags=re.DOTALL,
    )

    assert len(cards) == 9
    assert "Discuss on WhatsApp" not in html
    for card in cards:
        assert '<span class="tag-badge">Video work</span>' in card
        assert '<span class="tag-badge tag-badge--gold">Video</span>' in card
        view_details = re.search(r">\s*View Details\s*</a>", card)
        assert view_details is not None
        assert view_details.start() < card.index("data-post-like")

    with app.app_context():
        db.session.remove()
        db.engine.dispose()
