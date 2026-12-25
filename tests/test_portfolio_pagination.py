from __future__ import annotations

import re
from html import unescape
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from flask_migrate import upgrade as alembic_upgrade

from app import create_app
from app.extensions import db
from app.models import PortfolioCategory, PortfolioProject, PortfolioTranslation


def _create_pagination_app(tmp_path: Path):
    app = create_app(
        "testing",
        config_overrides={
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{(tmp_path / 'pagination.db').as_posix()}",
            "UPLOAD_FOLDER": str(tmp_path / "uploads"),
        },
    )
    with app.app_context():
        alembic_upgrade()
        main_category = PortfolioCategory(slug="main-work", name_en="Main work")
        extra_category = PortfolioCategory(slug="extra-work", name_en="Extra work")
        db.session.add_all([main_category, extra_category])
        db.session.flush()
        for index in range(1, 51):
            project = PortfolioProject(
                category=main_category,
                slug=f"work-{index:02}",
                is_published=True,
                portfolio_domain="banner",
                display_order=index,
            )
            project.translations.append(
                PortfolioTranslation(
                    language_code="en",
                    title=f"Work {index:02}",
                    description="A paginated portfolio item.",
                )
            )
            db.session.add(project)
        for index in range(1, 13):
            project = PortfolioProject(
                category=extra_category,
                slug=f"extra-{index:02}",
                is_published=True,
                display_order=index,
            )
            project.translations.append(
                PortfolioTranslation(
                    language_code="en",
                    title=f"Extra {index:02}",
                    description="An additional portfolio item.",
                )
            )
            db.session.add(project)
        db.session.commit()
    return app


def _project_titles(html: str) -> list[str]:
    return [
        re.sub(r"<[^>]+>", "", title).strip()
        for title in re.findall(
            r'<h2 class="project-card__title">\s*<a[^>]*>(.*?)</a>',
            html,
            flags=re.DOTALL,
        )
    ]


def test_portfolio_pagination_traverses_records_without_duplicates(tmp_path: Path):
    app = _create_pagination_app(tmp_path)
    client = app.test_client()
    collected_titles: list[str] = []

    for page in range(1, 7):
        response = client.get(
            "/en/portfolio/",
            query_string={
                "category": "main-work",
                "domain": "banner",
                "q": "Work",
                "page": page,
            },
        )
        assert response.status_code == 200
        html = response.get_data(as_text=True)
        titles = _project_titles(html)
        assert len(titles) == (5 if page == 6 else 9)
        collected_titles.extend(titles)
        assert f'aria-current="page">{page}</span>' in html
        assert "category=main-work" in html
        assert "domain=banner" in html
        assert "q=Work" in html

        if page == 1:
            assert 'pagination__control pagination__control--disabled' in html
            assert "Next" in html
        if page == 6:
            assert 'pagination__control pagination__control--disabled' in html
            assert "Work 46" in html and "Work 50" in html

    assert collected_titles == [f"Work {index:02}" for index in range(1, 51)]
    assert len(set(collected_titles)) == 50

    next_link = re.search(
        r'<a class="pagination__control" href="([^"]+)">\s*<span class="pagination__control-label">Next',
        client.get(
            "/en/portfolio/",
            query_string={"category": "main-work", "domain": "banner", "q": "Work"},
        ).get_data(as_text=True),
    )
    assert next_link is not None
    next_query = parse_qs(urlparse(unescape(next_link.group(1))).query)
    assert next_query == {
        "category": ["main-work"],
        "domain": ["banner"],
        "q": ["Work"],
        "page": ["2"],
    }

    with app.app_context():
        db.session.remove()
        db.engine.dispose()


def test_portfolio_category_language_and_invalid_pages(tmp_path: Path):
    app = _create_pagination_app(tmp_path)
    client = app.test_client()

    filtered = client.get("/mr/portfolio/?category=extra-work&page=2")
    assert filtered.status_code == 200
    filtered_html = filtered.get_data(as_text=True)
    assert '<html lang="mr" dir="ltr">' in filtered_html
    assert _project_titles(filtered_html) == ["Extra 10", "Extra 11", "Extra 12"]
    assert "category=extra-work" in filtered_html
    assert 'aria-current="page">2</span>' in filtered_html

    beyond_last = client.get("/en/portfolio/?category=extra-work&page=500")
    assert _project_titles(beyond_last.get_data(as_text=True)) == [
        "Extra 10",
        "Extra 11",
        "Extra 12",
    ]

    invalid = client.get("/en/portfolio/?category=extra-work&page=invalid")
    assert _project_titles(invalid.get_data(as_text=True)) == [
        f"Extra {index:02}" for index in range(1, 10)
    ]

    empty = client.get("/en/portfolio/?category=does-not-exist")
    assert empty.status_code == 200
    assert "portfolio-grid" not in empty.get_data(as_text=True)

    with app.app_context():
        db.session.remove()
        db.engine.dispose()
