"""Tests for production DB hardening, Cloudinary media persistence, and lightweight health checks."""

from __future__ import annotations

import io
from unittest.mock import patch

import pytest

from app import create_app
from app.config import _build_engine_options, _normalize_database_uri, _resolve_database_uri
from app.extensions import db
from app.models.portfolio import PortfolioCategory, PortfolioMedia, PortfolioProject
from app.services.cloudinary_storage import (
    CloudinaryUploadResult,
    build_cloudinary_thumbnail_url,
    is_valid_cloudinary_url,
)
from app.services.public_catalog import (
    resolve_public_media_url,
    resolve_public_thumbnail_url,
    resolve_public_video_url,
)


def _valid_prod_overrides(**extra):
    base = {
        "SECRET_KEY": "a" * 64,
        "SQLALCHEMY_DATABASE_URI": "postgresql://user:pass@ep-demo.neon.tech/neondb?sslmode=require",
        "CLOUDINARY_CLOUD_NAME": "demo-cloud",
        "CLOUDINARY_API_KEY": "1234567890",
        "CLOUDINARY_API_SECRET": "super-secret-value",
        "SESSION_COOKIE_SECURE": True,
        "SESSION_COOKIE_HTTPONLY": True,
        "LOG_TO_FILE": False,
    }
    base.update(extra)
    return base


def test_normalize_postgres_url_scheme():
    assert (
        _normalize_database_uri("postgres://u:p@host/db?sslmode=require")
        == "postgresql://u:p@host/db?sslmode=require"
    )
    assert (
        _normalize_database_uri("postgresql://u:p@host/db")
        == "postgresql://u:p@host/db"
    )


def test_production_disables_sqlite_fallback():
    assert _resolve_database_uri("", allow_sqlite_fallback=False) == ""
    assert _resolve_database_uri(None, allow_sqlite_fallback=False) == ""
    dev_uri = _resolve_database_uri("", allow_sqlite_fallback=True)
    assert dev_uri.startswith("sqlite:///")


def test_postgresql_engine_options_configured():
    opts = _build_engine_options("postgresql://u:p@ep-demo.neon.tech/db?sslmode=require")
    assert opts["pool_pre_ping"] is True
    assert opts["pool_recycle"] == 280
    assert opts["pool_size"] == 5
    assert opts["max_overflow"] == 5
    assert opts["connect_args"] == {"connect_timeout": 10}


def test_production_rejects_missing_database_url():
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        create_app("production", _valid_prod_overrides(SQLALCHEMY_DATABASE_URI=""))


def test_production_rejects_sqlite_database_url():
    with pytest.raises(RuntimeError, match="SQLite is NOT allowed in production"):
        create_app(
            "production",
            _valid_prod_overrides(SQLALCHEMY_DATABASE_URI="sqlite:///instance/samarth.db"),
        )


def test_production_rejects_missing_cloudinary_credentials():
    with pytest.raises(RuntimeError, match="Cloudinary"):
        create_app(
            "production",
            _valid_prod_overrides(
                CLOUDINARY_CLOUD_NAME="",
                CLOUDINARY_API_KEY="",
                CLOUDINARY_API_SECRET="",
                CLOUDINARY_URL="",
            ),
        )


def test_health_endpoints(app, client):
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.get_json() == {"status": "ok"}

    resp_db = client.get("/health/db")
    assert resp_db.status_code == 200
    assert resp_db.get_json() == {"status": "ok", "database": "connected"}

    resp_q = client.get("/health?db=1")
    assert resp_q.status_code == 200
    assert resp_q.get_json() == {"status": "ok", "database": "connected"}


def test_cloudinary_url_validation_and_thumbnail():
    sample = "https://res.cloudinary.com/demo/image/upload/v1700000000/samarth-graphics/images/portfolio/abc.webp"
    assert is_valid_cloudinary_url(sample) is True
    assert is_valid_cloudinary_url("http://res.cloudinary.com/demo/image/upload/a.jpg") is False
    assert is_valid_cloudinary_url("https://evil.example.com/a.jpg") is False

    thumb = build_cloudinary_thumbnail_url(sample, max_width=480)
    assert thumb is not None
    assert "/upload/f_auto,q_auto,w_480,c_limit/" in thumb


def test_public_media_url_prefers_cloudinary(app):
    img_url = "https://res.cloudinary.com/demo/image/upload/v1/samarth-graphics/images/portfolio/x.jpg"
    vid_url = "https://res.cloudinary.com/demo/video/upload/v1/samarth-graphics/videos/portfolio/y.mp4"
    with app.app_context():
        assert resolve_public_media_url("catalog/portfolio/nonexistent.jpg", cloudinary_url=img_url) == img_url
        assert "f_auto,q_auto,w_480,c_limit" in (
            resolve_public_thumbnail_url("catalog/portfolio/nonexistent.jpg", cloudinary_url=img_url) or ""
        )
        assert resolve_public_video_url("catalog/portfolio_videos/nonexistent.mp4", cloudinary_url=vid_url) == vid_url


def test_media_route_redirects_to_cloudinary_when_local_missing(app, client):
    img_url = "https://res.cloudinary.com/demo/image/upload/v1/samarth-graphics/images/portfolio/abc.jpg"
    vid_url = "https://res.cloudinary.com/demo/video/upload/v1/samarth-graphics/videos/portfolio/abc.mp4"
    img_key = "catalog/portfolio/0123456789abcdef0123456789abcdef.jpg"
    vid_key = "catalog/portfolio_videos/0123456789abcdef0123456789abcdef.mp4"

    with app.app_context():
        db.create_all()
        cat = PortfolioCategory(slug="test-cld", name_en="Test Cloud", is_active=True)
        db.session.add(cat)
        db.session.flush()
        proj = PortfolioProject(
            category_id=cat.id,
            slug="test-cloud-post",
            portfolio_domain="bailgada_video",
            video_media_path=vid_key,
            video_cloudinary_url=vid_url,
            video_cloudinary_public_id="samarth-graphics/videos/portfolio/abc",
            is_published=True,
        )
        db.session.add(proj)
        db.session.flush()
        db.session.add(
            PortfolioMedia(
                project_id=proj.id,
                image_path=img_key,
                cloudinary_url=img_url,
                cloudinary_public_id="samarth-graphics/images/portfolio/abc",
                is_cover=True,
            )
        )
        db.session.commit()

    r_img = client.get(f"/media/{img_key}", follow_redirects=False)
    assert r_img.status_code == 302
    assert r_img.headers["Location"] == img_url

    r_vid = client.get(f"/media/{vid_key}", follow_redirects=False)
    assert r_vid.status_code == 302
    assert r_vid.headers["Location"] == vid_url


def test_cloudinary_upload_path_in_media_service(app):
    from werkzeug.datastructures import FileStorage
    from app.services.media_service import save_validated_catalog_image

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (2, 2), color=(200, 120, 40)).save(buf, format="PNG")
    png_bytes = buf.getvalue()
    fake_result = CloudinaryUploadResult(
        secure_url="https://res.cloudinary.com/demo/image/upload/v1/samarth-graphics/images/portfolio/mock.png",
        public_id="samarth-graphics/images/portfolio/mock",
        resource_type="image",
        format="png",
        width=1,
        height=1,
        bytes_size=len(png_bytes),
    )

    with app.app_context():
        app.config["CLOUDINARY_CLOUD_NAME"] = "demo"
        app.config["CLOUDINARY_API_KEY"] = "key"
        app.config["CLOUDINARY_API_SECRET"] = "secret"
        file_obj = FileStorage(
            stream=io.BytesIO(png_bytes),
            filename="banner.png",
            content_type="image/png",
        )
        with patch(
            "app.services.cloudinary_storage.upload_image_to_cloudinary",
            return_value=fake_result,
        ) as mock_upload:
            saved = save_validated_catalog_image(file_obj, bucket="portfolio")

        assert mock_upload.called
        assert saved.cloudinary_url == fake_result.secure_url
        assert saved.cloudinary_public_id == fake_result.public_id
        # Should NOT have persisted permanent files in local upload folder
        assert not saved.display_abs_path.exists()
        assert not saved.original_abs_path.exists()


def test_cloudinary_video_upload_path_in_media_service(app):
    from werkzeug.datastructures import FileStorage
    from app.services.media_service import (
        remove_local_video_if_cloud_backed,
        save_validated_showcase_video,
    )

    # Minimal valid MP4 ftyp header
    mp4_bytes = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2mp41" + (b"\x00" * 64)
    fake_result = CloudinaryUploadResult(
        secure_url="https://res.cloudinary.com/demo/video/upload/v1/samarth-graphics/videos/portfolio/mock.mp4",
        public_id="samarth-graphics/videos/portfolio/mock",
        resource_type="video",
        format="mp4",
        width=1280,
        height=720,
        bytes_size=len(mp4_bytes),
    )

    with app.app_context():
        app.config["CLOUDINARY_CLOUD_NAME"] = "demo"
        app.config["CLOUDINARY_API_KEY"] = "key"
        app.config["CLOUDINARY_API_SECRET"] = "secret"
        file_obj = FileStorage(
            stream=io.BytesIO(mp4_bytes),
            filename="showcase.mp4",
            content_type="video/mp4",
        )
        with patch(
            "app.services.cloudinary_storage.upload_video_to_cloudinary",
            return_value=fake_result,
        ) as mock_upload:
            saved = save_validated_showcase_video(file_obj)

        assert mock_upload.called
        assert saved.cloudinary_url == fake_result.secure_url
        assert saved.cloudinary_public_id == fake_result.public_id
        remove_local_video_if_cloud_backed(saved)
        assert not saved.absolute_path.exists()


def test_post_and_cloudinary_media_persist_across_app_restart(tmp_path):
    """End-to-end persistence simulation across two completely separate app instances."""
    from app.models.portfolio import PortfolioTranslation

    db_file = tmp_path / "persist_test.db"
    db_uri = f"sqlite:///{db_file.as_posix()}"
    upload_dir = tmp_path / "uploads"
    img_url = "https://res.cloudinary.com/demo/image/upload/v1/samarth-graphics/images/portfolio/banner1.webp"
    vid_url = "https://res.cloudinary.com/demo/video/upload/v1/samarth-graphics/videos/portfolio/reel1.mp4"

    # Boot #1: Create unrelated existing post + new Cloudinary post
    app1 = create_app(
        "testing",
        config_overrides={
            "SQLALCHEMY_DATABASE_URI": db_uri,
            "UPLOAD_FOLDER": str(upload_dir),
        },
    )
    with app1.app_context():
        db.create_all()
        cat = PortfolioCategory(slug="banners", name_en="Banners", is_active=True)
        db.session.add(cat)
        db.session.flush()

        existing = PortfolioProject(
            category_id=cat.id,
            slug="existing-post",
            portfolio_domain="banner",
            is_published=True,
        )
        db.session.add(existing)
        db.session.flush()
        db.session.add(
            PortfolioTranslation(
                project_id=existing.id,
                language_code="en",
                title="Existing Banner",
                description="Must remain untouched.",
            )
        )

        new_post = PortfolioProject(
            category_id=cat.id,
            slug="persisted-cloud-post",
            portfolio_domain="bailgada_video",
            video_media_path="catalog/portfolio_videos/0123456789abcdef0123456789abcdef.mp4",
            video_cloudinary_url=vid_url,
            video_cloudinary_public_id="samarth-graphics/videos/portfolio/reel1",
            is_published=True,
        )
        db.session.add(new_post)
        db.session.flush()
        db.session.add(
            PortfolioTranslation(
                project_id=new_post.id,
                language_code="en",
                title="Persisted Cloud Post",
                description="Saved permanently.",
            )
        )
        db.session.add(
            PortfolioMedia(
                project_id=new_post.id,
                image_path="catalog/portfolio/0123456789abcdef0123456789abcdef.webp",
                cloudinary_url=img_url,
                cloudinary_public_id="samarth-graphics/images/portfolio/banner1",
                is_cover=True,
            )
        )
        db.session.commit()
        db.session.remove()
        db.engine.dispose()

    # Boot #2: Completely fresh app instance (simulates restart / redeploy)
    app2 = create_app(
        "testing",
        config_overrides={
            "SQLALCHEMY_DATABASE_URI": db_uri,
            "UPLOAD_FOLDER": str(upload_dir),
        },
    )
    client2 = app2.test_client()
    r_list = client2.get("/en/portfolio/")
    assert r_list.status_code == 200
    body = r_list.get_data(as_text=True)
    assert "Persisted Cloud Post" in body
    assert "Existing Banner" in body
    assert "res.cloudinary.com" in body

    r_detail = client2.get("/en/portfolio/persisted-cloud-post")
    assert r_detail.status_code == 200
    detail_html = r_detail.get_data(as_text=True)
    assert vid_url in detail_html
    assert img_url in detail_html


def test_public_catalog_db_failure_returns_503_not_empty_or_404(app, client):
    from sqlalchemy.exc import OperationalError

    err = OperationalError("SELECT 1", {}, Exception("connection reset"))
    with patch("sqlalchemy.orm.query.Query.all", side_effect=err):
        resp_list = client.get("/en/portfolio/")
        assert resp_list.status_code == 503
        assert resp_list.headers.get("Retry-After") == "5"

    with patch("sqlalchemy.orm.query.Query.first", side_effect=err):
        resp_detail = client.get("/en/portfolio/some-existing-post")
        assert resp_detail.status_code == 503
        assert resp_detail.headers.get("Retry-After") == "5"


def test_rollback_and_cloudinary_cleanup_on_db_error_after_upload(app):
    from PIL import Image
    from sqlalchemy.exc import OperationalError
    from werkzeug.datastructures import FileStorage
    from app.services.catalog_admin_service import create_portfolio_project

    buf = io.BytesIO()
    Image.new("RGB", (2, 2), color=(10, 20, 30)).save(buf, format="PNG")
    png_bytes = buf.getvalue()
    fake_result = CloudinaryUploadResult(
        secure_url="https://res.cloudinary.com/demo/image/upload/v1/samarth-graphics/images/portfolio/rollback.png",
        public_id="samarth-graphics/images/portfolio/rollback",
        resource_type="image",
        format="png",
        width=2,
        height=2,
        bytes_size=len(png_bytes),
    )

    with app.app_context():
        db.create_all()
        cat = PortfolioCategory(slug="rb-cat", name_en="Rollback Cat", is_active=True)
        db.session.add(cat)
        db.session.commit()
        cat_id = cat.id

        app.config["CLOUDINARY_CLOUD_NAME"] = "demo"
        app.config["CLOUDINARY_API_KEY"] = "key"
        app.config["CLOUDINARY_API_SECRET"] = "secret"
        file_obj = FileStorage(
            stream=io.BytesIO(png_bytes),
            filename="rb.png",
            content_type="image/png",
        )
        with (
            patch(
                "app.services.cloudinary_storage.upload_image_to_cloudinary",
                return_value=fake_result,
            ),
            patch(
                "app.services.cloudinary_storage.delete_from_cloudinary",
                return_value=True,
            ) as mock_delete,
            patch.object(
                db.session,
                "commit",
                side_effect=OperationalError("COMMIT", {}, Exception("disk full")),
            ),
        ):
            with pytest.raises(OperationalError):
                create_portfolio_project(
                    category_id=cat_id,
                    slug="should-rollback",
                    title_en="Should Rollback",
                    short_description_en="Short",
                    description_en="Desc",
                    seo_title_en=None,
                    seo_description_en=None,
                    is_published=True,
                    initial_images=[file_obj],
                )

        assert mock_delete.called
        assert (
            db.session.query(PortfolioProject).filter_by(slug="should-rollback").first()
            is None
        )


def test_cms_seo_jsonld_and_csp_handle_cloudinary_urls(app, client):
    from app.models.content import MediaAsset
    from app.services.cms_service import format_cms_section_view
    from app.services.seo_service import build_page_json_ld

    cld_url = "https://res.cloudinary.com/demo/image/upload/v1/samarth-graphics/images/brand/logo.png"
    with app.app_context():
        asset = MediaAsset(
            asset_key="catalog/brand/0123456789abcdef0123456789abcdef.png",
            cloudinary_url=cld_url,
            cloudinary_public_id="samarth-graphics/images/brand/logo",
            category="logo",
            bucket="brand",
            original_filename="logo.png",
            stored_filename="0123456789abcdef0123456789abcdef.png",
            mime_type="image/png",
            file_size_bytes=1234,
            sha256_checksum="a" * 64,
        )
        section = format_cms_section_view(
            {"title": "Hero", "body": "Welcome", "meta": {}},
            section_key="hero",
            lang="en",
            media_asset=asset,
        )
        assert section is not None
        assert section["media_url"] == cld_url

    with app.test_request_context("/en/"):
        items = build_page_json_ld(
            "home",
            "en",
            biz={
                "business_name": "Samarth Graphics",
                "logo_url": cld_url,
                "owner_photo_url": cld_url,
            },
        )
        assert items[0]["logo"] == cld_url
        assert items[0]["image"] == cld_url

    resp = client.get("/health")
    csp = resp.headers.get("Content-Security-Policy", "")
    assert "https://res.cloudinary.com" in csp


def test_media_library_replace_propagates_cloudinary_fields(app):
    from PIL import Image
    from werkzeug.datastructures import FileStorage
    from app.models.admin import Admin
    from app.models.content import MediaAsset
    from app.models.service import Service, ServiceCategory
    from app.services.media_library_service import replace_media_asset_file

    buf = io.BytesIO()
    Image.new("RGB", (2, 2), color=(40, 80, 120)).save(buf, format="PNG")
    png_bytes = buf.getvalue()
    new_cld = CloudinaryUploadResult(
        secure_url="https://res.cloudinary.com/demo/image/upload/v2/samarth-graphics/images/brand/new.png",
        public_id="samarth-graphics/images/brand/new",
        resource_type="image",
        format="png",
        width=2,
        height=2,
        bytes_size=len(png_bytes),
    )

    with app.app_context():
        db.create_all()
        admin = Admin(username="tester", email="tester@example.com", full_name="Tester")
        admin.set_password("StrongPassword123!")
        admin.is_superadmin = True
        db.session.add(admin)
        cat = ServiceCategory(slug="s-cat", name_en="S Cat", is_active=True)
        db.session.add(cat)
        db.session.flush()

        old_key = "catalog/brand/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.png"
        asset = MediaAsset(
            asset_key=old_key,
            cloudinary_url="https://res.cloudinary.com/demo/image/upload/v1/old.png",
            cloudinary_public_id="samarth-graphics/images/brand/old",
            category="brand",
            bucket="brand",
            original_filename="old.png",
            stored_filename="aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.png",
            mime_type="image/png",
            file_size_bytes=500,
            sha256_checksum="b" * 64,
            uploaded_by_admin_id=admin.id,
        )
        svc = Service(
            category_id=cat.id,
            slug="svc-cloud",
            image_path=old_key,
            cloudinary_url=asset.cloudinary_url,
            cloudinary_public_id=asset.cloudinary_public_id,
        )
        db.session.add_all([asset, svc])
        db.session.commit()

        app.config["CLOUDINARY_CLOUD_NAME"] = "demo"
        app.config["CLOUDINARY_API_KEY"] = "key"
        app.config["CLOUDINARY_API_SECRET"] = "secret"
        replacement = FileStorage(
            stream=io.BytesIO(png_bytes),
            filename="new.png",
            content_type="image/png",
        )
        with (
            patch(
                "app.services.cloudinary_storage.upload_image_to_cloudinary",
                return_value=new_cld,
            ),
            patch(
                "app.services.cloudinary_storage.delete_from_cloudinary",
                return_value=True,
            ),
        ):
            replace_media_asset_file(asset, file_obj=replacement, admin=admin)

        db.session.refresh(svc)
        assert svc.cloudinary_url == new_cld.secure_url
        assert svc.cloudinary_public_id == new_cld.public_id


def test_load_project_dotenv_precedence(tmp_path, monkeypatch):
    """Verify precedence: OS env > .env.local > .env."""
    from app import config as cfg

    (tmp_path / ".env").write_text(
        "TEST_DOTENV_ONLY_ENV=from_env\n"
        "TEST_DOTENV_OVERRIDE=from_env\n"
        "TEST_DOTENV_OS_WINS=from_env\n",
        encoding="utf-8",
    )
    (tmp_path / ".env.local").write_text(
        "TEST_DOTENV_LOCAL_ONLY=from_local\n"
        "TEST_DOTENV_OVERRIDE=from_local\n"
        "TEST_DOTENV_OS_WINS=from_local\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(cfg, "BASE_DIR", tmp_path)
    monkeypatch.delenv("TEST_DOTENV_ONLY_ENV", raising=False)
    monkeypatch.delenv("TEST_DOTENV_LOCAL_ONLY", raising=False)
    monkeypatch.delenv("TEST_DOTENV_OVERRIDE", raising=False)
    monkeypatch.setenv("TEST_DOTENV_OS_WINS", "from_os")

    cfg.load_project_dotenv()

    assert cfg.os.environ.get("TEST_DOTENV_ONLY_ENV") == "from_env"
    assert cfg.os.environ.get("TEST_DOTENV_LOCAL_ONLY") == "from_local"
    assert cfg.os.environ.get("TEST_DOTENV_OVERRIDE") == "from_local"
    assert cfg.os.environ.get("TEST_DOTENV_OS_WINS") == "from_os"


def test_load_project_dotenv_supports_env_local_without_env(tmp_path, monkeypatch):
    """Load DATABASE_URL and DATABASE_URL_UNPOOLED from .env.local when .env is absent."""
    from app import config as cfg

    (tmp_path / ".env.local").write_text(
        "TEST_LOCAL_DB_URL=postgresql://u:p@ep-example.neon.tech/neondb?sslmode=require\n"
        "TEST_LOCAL_DB_UNPOOLED=postgresql://u:p@ep-direct.neon.tech/neondb?sslmode=require\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(cfg, "BASE_DIR", tmp_path)
    monkeypatch.delenv("TEST_LOCAL_DB_URL", raising=False)
    monkeypatch.delenv("TEST_LOCAL_DB_UNPOOLED", raising=False)

    cfg.load_project_dotenv()

    assert (
        cfg.os.environ.get("TEST_LOCAL_DB_URL")
        == "postgresql://u:p@ep-example.neon.tech/neondb?sslmode=require"
    )
    assert (
        cfg.os.environ.get("TEST_LOCAL_DB_UNPOOLED")
        == "postgresql://u:p@ep-direct.neon.tech/neondb?sslmode=require"
    )
