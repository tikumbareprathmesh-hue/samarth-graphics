"""Comprehensive tests for Phase 07 Admin Services, Portfolio, Media Security & Public Integration."""

from __future__ import annotations

import io
import re
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from PIL import Image, PngImagePlugin
from flask_migrate import upgrade as alembic_upgrade

from app import create_app
from app.extensions import db
from app.models import (
    ActivityLog,
    Admin,
    Customer,
    Enquiry,
    Permission,
    PortfolioCategory,
    PortfolioMedia,
    PortfolioProject,
    PortfolioTranslation,
    Role,
    Service,
    ServiceCategory,
)
from app.services.auth_service import reset_login_rate_limiter
from app.services.catalog_admin_service import (
    archive_service,
    create_service,
    delete_project_media_item,
)
from app.services.media_service import resolve_catalog_storage_paths
from app.services.seed_service import seed_rbac


def _make_valid_png(width: int = 2, height: int = 2, *, include_exif: bool = False) -> bytes:
    """Build a fully decodable PNG in memory with optional private metadata."""
    image = Image.new("RGB", (width, height), (64, 128, 192))
    metadata = PngImagePlugin.PngInfo()
    options = {"pnginfo": metadata}
    if include_exif:
        metadata.add_text("Author", "SensitiveMetadata")
        exif = Image.Exif()
        exif[0x010E] = "SECRET_CAMERA_GPS_EXIF"
        options["exif"] = exif.tobytes()
    output = io.BytesIO()
    image.save(output, format="PNG", **options)
    return output.getvalue()


def _make_valid_jpeg_with_exif(width: int = 120, height: int = 80) -> bytes:
    """Build a decodable JPEG containing an EXIF metadata marker."""
    exif = Image.Exif()
    exif[0x010E] = "SECRET_GPS_COORD_DATA"
    output = io.BytesIO()
    Image.new("RGB", (width, height), (64, 128, 192)).save(
        output, format="JPEG", exif=exif.tobytes()
    )
    return output.getvalue()


def _make_valid_webp_vp8x_with_exif(width: int = 64, height: int = 48) -> bytes:
    """Build a decodable WebP containing an EXIF metadata marker."""
    exif = Image.Exif()
    exif[0x010E] = "ExifSecretData12"
    output = io.BytesIO()
    Image.new("RGB", (width, height), (64, 128, 192)).save(
        output, format="WEBP", exif=exif.tobytes()
    )
    return output.getvalue()


def _extract_csrf(html: str) -> str:
    match = re.search(
        r'name="csrf_token"[^>]*value="([^"]+)"', html
    ) or re.search(r'value="([^"]+)"[^>]*name="csrf_token"', html)
    assert match is not None, "CSRF token missing from HTML page"
    return match.group(1)


@pytest.fixture()
def catalog_app(tmp_path: Path):
    """Isolated migrated Flask app with strict image size/dimension test limits."""
    reset_login_rate_limiter()
    db_file = tmp_path / "phase07_catalog.db"
    upload_dir = tmp_path / "uploads"
    test_app = create_app(
        "testing",
        config_overrides={
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{db_file.as_posix()}",
            "UPLOAD_FOLDER": str(upload_dir),
            "CATALOG_IMAGE_MAX_BYTES": 8192,
            "CATALOG_IMAGE_MAX_WIDTH": 800,
            "CATALOG_IMAGE_MAX_HEIGHT": 800,
            "CATALOG_IMAGE_MAX_PIXELS": 640000,
            "CATALOG_IMAGE_MAX_BATCH": 4,
        },
    )
    with test_app.app_context():
        alembic_upgrade()
        seed_rbac()

        # Users for RBAC verification: Content Manager (has services/portfolio),
        # Admin, and Support-only role lacking services/portfolio permissions.
        cm_role = db.session.query(Role).filter_by(slug="content-manager").one()
        cm = Admin(username="cm_cat", email="cm@samarth.test", full_name="CM Cat")
        cm.set_password("CatalogPass!2026CM")
        cm.roles.append(cm_role)
        db.session.add(cm)

        desk_role = Role(slug="support-desk", name="Support Desk", is_system=False)
        db.session.add(desk_role)
        desk_role.permissions.append(
            db.session.query(Permission).filter_by(code="dashboard.view").one()
        )
        desk_role.permissions.append(
            db.session.query(Permission).filter_by(code="enquiries.view").one()
        )
        desk = Admin(username="desk_cat", email="desk@samarth.test", full_name="Desk Cat")
        desk.set_password("CatalogPass!2026DK")
        desk.roles.append(desk_role)

        db.session.add(desk)
        db.session.commit()

    yield test_app
    with test_app.app_context():
        db.session.remove()
        db.engine.dispose()


def _login(client, username: str, password: str) -> None:
    res = client.get("/admin/login/")
    csrf = _extract_csrf(res.get_data(as_text=True))
    post = client.post(
        "/admin/login/",
        data={"csrf_token": csrf, "identifier": username, "password": password},
        follow_redirects=False,
    )
    assert post.status_code == 302


# ---------------------------------------------------------------------------
# 1. Service Categories & Services CRUD + Public Website Integration
# ---------------------------------------------------------------------------


def test_service_category_crud_duplicate_slug_and_safe_deletion(catalog_app):
    """Create, edit, block duplicate slug, prevent unsafe deletion with linked service, archive empty."""
    c = catalog_app.test_client()
    _login(c, "cm_cat", "CatalogPass!2026CM")

    # Create
    new_html = c.get("/admin/services/categories/new/").get_data(as_text=True)
    res = c.post(
        "/admin/services/categories/new/",
        data={
            "csrf_token": _extract_csrf(new_html),
            "name_en": "Commercial Offset",
            "name_mr": "व्यावसायिक ऑफसेट",
            "description_en": "Bulk offset jobs",
            "description_mr": "मोठ्या प्रमाणावर ऑफसेट",
            "slug": "commercial-offset",
            "display_order": "1",
            "is_active": "y",
        },
        follow_redirects=False,
    )
    assert res.status_code == 302

    # Duplicate slug -> 400 validation error
    dup_res = c.post(
        "/admin/services/categories/new/",
        data={
            "csrf_token": _extract_csrf(c.get("/admin/services/categories/new/").get_data(as_text=True)),
            "name_en": "Duplicate Offset",
            "slug": "commercial-offset",
            "display_order": "2",
        },
    )
    assert dup_res.status_code == 400
    assert "already assigned" in dup_res.get_data(as_text=True)

    # Validation error (missing EN name, negative order)
    bad_res = c.post(
        "/admin/services/categories/new/",
        data={
            "csrf_token": _extract_csrf(c.get("/admin/services/categories/new/").get_data(as_text=True)),
            "name_en": "   ",
            "display_order": "-5",
        },
    )
    assert bad_res.status_code == 400

    with catalog_app.app_context():
        cat = db.session.query(ServiceCategory).filter_by(slug="commercial-offset").one()
        cat_id = cat.id
        create_service(
            category_id=cat_id,
            slug="brochure-pack",
            starting_price="950.00",
            title_en="Tri-fold Brochures",
            short_description_en="Short brochure",
            description_en="Full brochure printing specs",
            seo_title_en="Brochures SEO",
            seo_description_en="Brochures meta",
            title_mr="माहितीपत्रक छपाई",
            short_description_mr="संक्षिप्त माहिती",
            description_mr="पूर्ण माहितीपत्रक छपाई तपशील",
            seo_title_mr=None,
            seo_description_mr=None,
        )

    # Edit category
    edit_html = c.get(f"/admin/services/categories/{cat_id}/edit/").get_data(as_text=True)
    edit_res = c.post(
        f"/admin/services/categories/{cat_id}/edit/",
        data={
            "csrf_token": _extract_csrf(edit_html),
            "name_en": "Commercial Offset Plus",
            "name_mr": "ऑफसेट प्लस",
            "slug": "commercial-offset",
            "display_order": "3",
            "is_active": "y",
        },
        follow_redirects=False,
    )
    assert edit_res.status_code == 302

    # Attempt delete while service exists -> blocked! Category survives
    list_html = c.get("/admin/services/categories/").get_data(as_text=True)
    block_del = c.post(
        f"/admin/services/categories/{cat_id}/delete/",
        data={"csrf_token": _extract_csrf(list_html)},
        follow_redirects=True,
    )
    assert "Cannot archive category" in block_del.get_data(as_text=True)

    # Archive linked service, then archive empty category safely
    with catalog_app.app_context():
        svc = db.session.query(Service).filter_by(slug="brochure-pack").one()
        archive_service(svc)

    ok_del = c.post(
        f"/admin/services/categories/{cat_id}/delete/",
        data={"csrf_token": _extract_csrf(c.get("/admin/services/categories/").get_data(as_text=True))},
        follow_redirects=True,
    )
    assert "Archived empty service category" in ok_del.get_data(as_text=True)


def test_services_crud_media_pagination_public_sync_and_history_safety(catalog_app):
    """Services CRUD reflects publicly in EN/MR, replaces cover safely, and preserves enquiry history."""
    with catalog_app.app_context():
        cat = ServiceCategory(slug="brand-print", name_en="Brand Print", name_mr="ब्रँड प्रिंट")
        db.session.add(cat)
        db.session.commit()
        cat_id = cat.id

    c = catalog_app.test_client()
    _login(c, "cm_cat", "CatalogPass!2026CM")

    # Create service with EXIF PNG cover + Marathi translations
    new_html = c.get("/admin/services/new/").get_data(as_text=True)
    png_data = _make_valid_png(100, 80, include_exif=True)
    res = c.post(
        "/admin/services/new/",
        data={
            "csrf_token": _extract_csrf(new_html),
            "category_id": str(cat_id),
            "slug": "business-cards",
            "starting_price": "499.50",
            "display_order": "1",
            "is_active": "y",
            "is_featured": "y",
            "cover_image": (io.BytesIO(png_data), "cards.png"),
            "image_alt_en": "Textured Business Cards",
            "image_alt_mr": "टेक्सचर व्हिजिटिंग कार्ड्स",
            "title_en": "Luxury Business Cards",
            "short_description_en": "Embossed card stock in crisp finishes.",
            "description_en": "Full specification for luxury matte laminated business cards.",
            "seo_title_en": "Business Cards Printing",
            "seo_description_en": "Order bespoke business cards.",
            "title_mr": "प्रीमियम व्हिजिटिंग कार्ड्स",
            "short_description_mr": "मॅट फिनिश व्हिजिटिंग कार्ड्स.",
            "description_mr": "व्यवसायासाठी आकर्षक आणि दर्जेदार व्हिजिटिंग कार्ड्स छपाई.",
        },
        content_type="multipart/form-data",
        follow_redirects=False,
    )
    assert res.status_code == 302

    with catalog_app.app_context():
        svc = db.session.query(Service).filter_by(slug="business-cards").one()
        svc_id = svc.id
        first_img_path = svc.image_path
        resolved = resolve_catalog_storage_paths(first_img_path)
        assert resolved is not None
        display_p, thumb_p, orig_p = resolved
        assert display_p.is_file() and thumb_p.is_file() and orig_p.is_file()
        # Verify EXIF stripped on public copy while private original preserved intact
        assert b"SECRET_CAMERA_GPS_EXIF" not in display_p.read_bytes()
        assert b"SECRET_CAMERA_GPS_EXIF" in orig_p.read_bytes()

    # Public website EN & MR + Homepage featured reflect newly created service & controlled media URL
    home_en = c.get("/en/").get_data(as_text=True)
    assert "Luxury Business Cards" in home_en
    assert "/media/catalog/services/" in home_en
    detail_en = c.get("/en/services/business-cards").get_data(as_text=True)
    assert "Embossed card stock" in detail_en
    assert 'alt="Textured Business Cards"' in detail_en
    assert "499.50" in detail_en

    detail_mr = c.get("/mr/services/business-cards").get_data(as_text=True)
    assert "प्रीमियम व्हिजिटिंग कार्ड्स" in detail_mr
    assert 'alt="टेक्सचर व्हिजिटिंग कार्ड्स"' in detail_mr

    # Edit: replace cover image -> verify old files deleted from disk after commit!
    edit_html = c.get(f"/admin/services/{svc_id}/edit/").get_data(as_text=True)
    jpg_data = _make_valid_jpeg_with_exif(150, 100)
    up_res = c.post(
        f"/admin/services/{svc_id}/edit/",
        data={
            "csrf_token": _extract_csrf(edit_html),
            "category_id": str(cat_id),
            "slug": "business-cards",
            "starting_price": "599.00",
            "display_order": "2",
            "is_active": "y",
            "is_featured": "y",
            "cover_image": (io.BytesIO(jpg_data), "new_cover.jpg"),
            "image_alt_en": "Updated Cards Cover",
            "title_en": "Luxury Business Cards Updated",
            "short_description_en": "Updated short card summary.",
            "description_en": "Updated full card specs.",
            "title_mr": "अपडेटेड व्हिजिटिंग कार्ड्स",
            "description_mr": "अपडेटेड सविस्तर माहिती.",
        },
        content_type="multipart/form-data",
        follow_redirects=False,
    )
    assert up_res.status_code == 302
    assert not display_p.exists()
    assert not thumb_p.exists()
    assert not orig_p.exists()

    with catalog_app.app_context():
        svc = db.session.query(Service).filter_by(id=svc_id).one()
        second_display, _t, _o = resolve_catalog_storage_paths(svc.image_path)
        assert b"SECRET_GPS_COORD_DATA" not in second_display.read_bytes()

        # Attach historical Enquiry linked to this service
        cust = Customer(full_name="Meera Joshi", phone="9811122334")
        db.session.add(cust)
        db.session.flush()
        enq = Enquiry(
            reference_number="ENQ-HIST-001",
            customer_id=cust.id,
            service_id=svc_id,
            subject="Card Quote",
            description="500 cards",
            status="New",
        )
        db.session.add(enq)
        db.session.commit()

    # Toggle inactive -> public URL returns 404 cleanly
    svc_list_html = c.get("/admin/services/").get_data(as_text=True)
    c.post(
        f"/admin/services/{svc_id}/toggle/",
        data={"csrf_token": _extract_csrf(svc_list_html)},
    )
    assert c.get("/en/services/business-cards").status_code == 404

    # Archive service -> Enquiry MUST survive intact!
    del_res = c.post(
        f"/admin/services/{svc_id}/delete/",
        data={"csrf_token": _extract_csrf(c.get("/admin/services/").get_data(as_text=True))},
        follow_redirects=True,
    )
    assert "Preserved 1 enquiry record(s)." in del_res.get_data(as_text=True)

    with catalog_app.app_context():
        assert db.session.query(Enquiry).filter_by(reference_number="ENQ-HIST-001").count() == 1

    # Server-side pagination + search check across 18 services
    with catalog_app.app_context():
        for i in range(18):
            create_service(
                category_id=cat_id,
                slug=f"paginated-svc-{i:02d}",
                starting_price=None,
                title_en=f"Catalog Item {i:02d}",
                short_description_en=None,
                description_en=f"Desc {i:02d}",
                seo_title_en=None,
                seo_description_en=None,
            )

    page1 = c.get("/admin/services/?page=1").get_data(as_text=True)
    page2 = c.get("/admin/services/?page=2").get_data(as_text=True)
    search_page = c.get("/admin/services/?q=Catalog+Item+15").get_data(as_text=True)
    assert "Showing page 1 of 2" in page1
    assert "Showing page 2 of 2" in page2
    assert "Catalog Item 15" in search_page


# ---------------------------------------------------------------------------
# 2. Portfolio Categories, Projects & Media Gallery CRUD + Public Integration
# ---------------------------------------------------------------------------


def test_portfolio_category_project_media_lifecycle_and_public_sync(catalog_app):
    """Full Portfolio Category -> Draft Project -> Multi-Image Upload -> Reorder/Cover/Replace/Delete -> Publish."""
    c = catalog_app.test_client()
    _login(c, "cm_cat", "CatalogPass!2026CM")

    # Portfolio category create & safe delete guard
    pcat_html = c.get("/admin/portfolio/categories/new/").get_data(as_text=True)
    c.post(
        "/admin/portfolio/categories/new/",
        data={
            "csrf_token": _extract_csrf(pcat_html),
            "name_en": "Packaging Studies",
            "name_mr": "पॅकेजिंग अभ्यास",
            "description_en": "Box and label studies",
            "description_mr": "बॉक्स व लेबल डिझाइन",
            "slug": "packaging-studies",
            "display_order": "1",
            "is_active": "y",
        },
    )

    with catalog_app.app_context():
        pcat = db.session.query(PortfolioCategory).filter_by(slug="packaging-studies").one()
        pcat_id = pcat.id

    # Create DRAFT project with initial WebP upload
    new_proj_html = c.get("/admin/portfolio/new/").get_data(as_text=True)
    webp_bytes = _make_valid_webp_vp8x_with_exif(120, 90)
    proj_res = c.post(
        "/admin/portfolio/new/",
        data={
            "csrf_token": _extract_csrf(new_proj_html),
            "category_id": str(pcat_id),
            "service_id": "0",
            "slug": "artisan-tea-box",
            "completion_date": "2026-10-15",
            "display_order": "1",
            "is_featured": "y",
            "initial_images": (io.BytesIO(webp_bytes), "tea_box.webp"),
            "title_en": "Artisan Tea Box",
            "short_description_en": "Foil-stamped retail box.",
            "description_en": "Complete carton dieline and matte packaging.",
            "seo_title_en": "Tea Box SEO",
            "seo_description_en": "Tea packaging portfolio item.",
            "title_mr": "चहा पॅकेजिंग बॉक्स",
            "short_description_mr": "फॉइल स्टॅम्प बॉक्स डिझाइन.",
            "description_mr": "संपूर्ण पॅकेजिंग प्रकल्प.",
        },
        content_type="multipart/form-data",
        follow_redirects=False,
    )
    assert proj_res.status_code == 302

    with catalog_app.app_context():
        proj = db.session.query(PortfolioProject).filter_by(slug="artisan-tea-box").one()
        proj_id = proj.id
        assert proj.is_published is False
        assert len(proj.media_items) == 1
        m1_id = proj.media_items[0].id
        m1_display, _t, _o = resolve_catalog_storage_paths(proj.media_items[0].image_path)
        assert b"ExifSecretData12" not in m1_display.read_bytes()

    # Draft project NEVER leaks publicly (404 + omitted from /en/ and /en/portfolio/)
    assert c.get("/en/portfolio/artisan-tea-box").status_code == 404
    assert "Artisan Tea Box" not in c.get("/en/portfolio/").get_data(as_text=True)

    # Attempting to delete category containing project -> blocked cleanly
    cat_list_html = c.get("/admin/portfolio/categories/").get_data(as_text=True)
    blocked = c.post(
        f"/admin/portfolio/categories/{pcat_id}/delete/",
        data={"csrf_token": _extract_csrf(cat_list_html)},
        follow_redirects=True,
    )
    assert "Cannot archive category" in blocked.get_data(as_text=True)

    # Batch upload 2 more images in Gallery Manager
    gal_html = c.get(f"/admin/portfolio/{proj_id}/media/").get_data(as_text=True)
    png_bytes = _make_valid_png(140, 100)
    jpg_bytes = _make_valid_jpeg_with_exif(160, 110)
    up_batch = c.post(
        f"/admin/portfolio/{proj_id}/media/upload/",
        data={
            "csrf_token": _extract_csrf(gal_html),
            "images": [
                (io.BytesIO(png_bytes), "angle2.png"),
                (io.BytesIO(jpg_bytes), "angle3.jpg"),
            ],
            "alt_text_en": "Detail Angle",
            "alt_text_mr": "तपशीलवार छायाचित्र",
        },
        content_type="multipart/form-data",
        follow_redirects=False,
    )
    assert up_batch.status_code == 302

    with catalog_app.app_context():
        proj = db.session.query(PortfolioProject).filter_by(id=proj_id).one()
        media_ids = [m.id for m in proj.media_items]
        assert len(media_ids) == 3
        m2_id, m3_id = media_ids[1], media_ids[2]

    # Set image #3 as cover & reorder cleanly via JSON endpoint [m3, m1, m2]
    gal_html2 = c.get(f"/admin/portfolio/{proj_id}/media/").get_data(as_text=True)
    csrf_gal = _extract_csrf(gal_html2)
    cov_res = c.post(
        f"/admin/portfolio/{proj_id}/media/{m3_id}/set-cover/",
        data={"csrf_token": csrf_gal},
        follow_redirects=False,
    )
    assert cov_res.status_code == 302

    reorder_res = c.post(
        f"/admin/portfolio/{proj_id}/media/reorder/",
        json={"order": [m3_id, m1_id, m2_id]},
        headers={"X-CSRFToken": csrf_gal},
    )
    assert reorder_res.status_code == 200

    # Replace image #2 and delete image #1 cleanly
    c.post(
        f"/admin/portfolio/{proj_id}/media/{m2_id}/update/",
        data={
            "csrf_token": csrf_gal,
            "alt_text_en": "Replaced Angle Two",
            "alt_text_mr": "बदललेले छायाचित्र दोन",
            "display_order": "2",
            "replacement_image": (io.BytesIO(_make_valid_png(90, 90)), "replaced2.png"),
        },
        content_type="multipart/form-data",
        follow_redirects=False,
    )
    c.post(
        f"/admin/portfolio/{proj_id}/media/{m1_id}/delete/",
        data={"csrf_token": csrf_gal},
        follow_redirects=False,
    )
    assert not m1_display.exists()

    # Publish project & verify EN/MR public pages reflect new cover + remaining 2 ordered items
    plist_html = c.get("/admin/portfolio/").get_data(as_text=True)
    c.post(
        f"/admin/portfolio/{proj_id}/toggle/",
        data={"csrf_token": _extract_csrf(plist_html)},
    )

    pub_detail_en = c.get("/en/portfolio/artisan-tea-box").get_data(as_text=True)
    pub_detail_mr = c.get("/mr/portfolio/artisan-tea-box").get_data(as_text=True)
    assert "Artisan Tea Box" in pub_detail_en
    assert "Foil-stamped retail box." in pub_detail_en
    assert "Replaced Angle Two" in pub_detail_en
    assert "चहा पॅकेजिंग बॉक्स" in pub_detail_mr
    assert "बदललेले छायाचित्र दोन" in pub_detail_mr
    assert "/media/catalog/portfolio/" in pub_detail_en

    # Filter portfolio admin list by search + date range
    filtered = c.get("/admin/portfolio/?q=Artisan&status=published&date_from=2026-10-01&date_to=2026-10-31").get_data(as_text=True)
    assert "Artisan Tea Box" in filtered


def test_create_post_workflow_validates_media_and_publishes_image_and_video(catalog_app):
    with catalog_app.app_context():
        category = PortfolioCategory(slug="create-posts", name_en="Create Posts")
        db.session.add(category)
        db.session.commit()
        category_id = category.id

    client = catalog_app.test_client()
    _login(client, "cm_cat", "CatalogPass!2026CM")
    form_html = client.get("/admin/portfolio/new/").get_data(as_text=True)
    assert "Create New Post" in form_html
    assert "Share your latest banner designs, photos and video creations." in form_html
    assert 'data-language-panel="mr" lang="mr" hidden' in form_html
    assert "Advanced Settings (Optional)" in form_html

    token = _extract_csrf(form_html)
    missing_media = client.post(
        "/admin/portfolio/new/",
        data={
            "csrf_token": token,
            "category_id": str(category_id),
            "post_type": "image",
            "publish_action": "publish",
            "title_en": "Banner With No Image",
        },
    )
    assert missing_media.status_code == 400
    assert "Add at least one image before publishing this post." in missing_media.get_data(as_text=True)

    image_post = client.post(
        "/admin/portfolio/new/",
        data={
            "csrf_token": token,
            "category_id": str(category_id),
            "post_type": "image",
            "publish_action": "publish",
            "is_featured": "y",
            "title_en": "Fresh Banner Design",
            "initial_cover_index": "1",
            "initial_images": [
                (io.BytesIO(_make_valid_jpeg_with_exif(24, 24)), "banner-main.JPG"),
                (io.BytesIO(_make_valid_png(32, 24)), "banner-detail.png"),
            ],
        },
        content_type="multipart/form-data",
        follow_redirects=False,
    )
    assert image_post.status_code == 302, image_post.get_data(as_text=True)

    with catalog_app.app_context():
        image_project = db.session.query(PortfolioProject).filter_by(slug="fresh-banner-design").one()
        assert image_project.is_published is True
        assert image_project.is_featured is True
        assert image_project.portfolio_domain == "banner"
        assert len(image_project.media_items) == 2
        assert image_project.media_items[0].is_cover is False
        assert image_project.media_items[1].is_cover is True
        image_project_id = image_project.id

    assert client.get("/en/portfolio/fresh-banner-design").status_code == 200
    video_form_html = client.get("/admin/portfolio/new/").get_data(as_text=True)
    video_post = client.post(
        "/admin/portfolio/new/",
        data={
            "csrf_token": _extract_csrf(video_form_html),
            "category_id": str(category_id),
            "post_type": "video",
            "publish_action": "publish",
            "title_en": "Studio Motion Post",
            "video_file": (io.BytesIO(_minimal_mp4_bytes()), "studio-motion.mp4"),
            "initial_images": (io.BytesIO(_make_valid_png(32, 24)), "studio-cover.png"),
        },
        content_type="multipart/form-data",
        follow_redirects=False,
    )
    assert video_post.status_code == 302

    with catalog_app.app_context():
        video_project = db.session.query(PortfolioProject).filter_by(slug="studio-motion-post").one()
        assert video_project.is_published is True
        assert video_project.portfolio_domain == "bailgada_video"
        assert video_project.video_media_path
        assert len(video_project.media_items) == 1
        assert video_project.media_items[0].is_cover is True
        assert db.session.query(PortfolioProject).filter_by(id=image_project_id).one().is_featured


def test_edit_post_preserves_existing_bilingual_details_when_marathi_is_omitted(catalog_app):
    with catalog_app.app_context():
        category = PortfolioCategory(slug="bilingual-posts", name_en="Bilingual Posts")
        db.session.add(category)
        db.session.flush()
        project = PortfolioProject(category_id=category.id, slug="existing-bilingual-post")
        project.translations.extend(
            [
                PortfolioTranslation(
                    language_code="en",
                    title="Existing English Title",
                    short_description="Existing English caption",
                    description="Existing English detailed description",
                ),
                PortfolioTranslation(
                    language_code="mr",
                    title="विद्यमान मराठी शीर्षक",
                    short_description="विद्यमान मराठी कॅप्शन",
                    description="विद्यमान मराठी सविस्तर वर्णन",
                ),
            ]
        )
        db.session.add(project)
        db.session.commit()
        project_id = project.id
        category_id = category.id

    client = catalog_app.test_client()
    _login(client, "cm_cat", "CatalogPass!2026CM")
    edit_html = client.get(f"/admin/portfolio/{project_id}/edit/").get_data(as_text=True)
    response = client.post(
        f"/admin/portfolio/{project_id}/edit/",
        data={
            "csrf_token": _extract_csrf(edit_html),
            "category_id": str(category_id),
            "post_type": "image",
            "publish_action": "draft",
            "slug": "existing-bilingual-post",
            "title_en": "Updated English Title",
            "short_description_en": "Updated English caption",
            "description_en": "Existing English detailed description",
        },
        follow_redirects=False,
    )
    assert response.status_code == 302

    with catalog_app.app_context():
        project = db.session.query(PortfolioProject).filter_by(id=project_id).one()
        english = project.get_translation("en")
        marathi = project.get_translation("mr")
        assert english.title == "Updated English Title"
        assert english.description == "Existing English detailed description"
        assert marathi.title == "विद्यमान मराठी शीर्षक"
        assert marathi.short_description == "विद्यमान मराठी कॅप्शन"
        assert marathi.description == "विद्यमान मराठी सविस्तर वर्णन"


# ---------------------------------------------------------------------------
# 3. Hardened Image Upload Security, Rollback & Private Isolation Tests
# ---------------------------------------------------------------------------


def test_image_upload_security_rejects_all_malicious_inputs_and_preserves_media_on_error(
    catalog_app, monkeypatch
):
    """Reject SVG/EXE/double-ext/corrupt/oversized/high-res/traversal, preserve shared media & clean rollback."""
    with catalog_app.app_context():
        pcat = PortfolioCategory(slug="sec-cat", name_en="Sec Cat")
        db.session.add(pcat)
        db.session.flush()
        proj1 = PortfolioProject(category_id=pcat.id, slug="sec-proj-1")
        proj2 = PortfolioProject(category_id=pcat.id, slug="sec-proj-2")
        db.session.add_all([proj1, proj2])
        db.session.commit()
        p1_id, p2_id = proj1.id, proj2.id

    c = catalog_app.test_client()
    _login(c, "cm_cat", "CatalogPass!2026CM")
    csrf = _extract_csrf(c.get(f"/admin/portfolio/{p1_id}/media/").get_data(as_text=True))

    malicious_payloads = [
        ("vector.svg", b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>"),
        ("shell.php.jpg", _make_valid_png(10, 10)),
        ("../escape.png", _make_valid_png(10, 10)),
        ("fake_exe.jpg", b"MZ\x90\x00\x03\x00\x00\x00"),
        ("fake_pdf.webp", b"%PDF-1.5\n1 0 obj\n"),
        ("bad_crc.png", _make_valid_png(10, 10)[:-8] + b"\xff\xff\xff\xff" + _make_valid_png(10, 10)[-4:]),
        ("truncated.jpg", b"\xff\xd8\xff\xe0\x00\x10JFIF"),
        ("oversized.png", _make_valid_png(10, 10) + (b"A" * 9000)),
        ("too_wide.png", _make_valid_png(950, 10)),  # > CATALOG_IMAGE_MAX_WIDTH=800
    ]

    for fname, payload in malicious_payloads:
        bad_res = c.post(
            f"/admin/portfolio/{p1_id}/media/upload/",
            data={"csrf_token": csrf, "images": (io.BytesIO(payload), fname)},
            content_type="multipart/form-data",
        )
        assert bad_res.status_code == 400, f"Expected 400 rejection for {fname}"
        if fname == "fake_exe.jpg":
            assert (
                "This image&#39;s contents do not match its file extension."
                in bad_res.get_data(as_text=True)
            )

    # Upload 1 valid image cleanly
    good_res = c.post(
        f"/admin/portfolio/{p1_id}/media/upload/",
        data={"csrf_token": csrf, "images": (io.BytesIO(_make_valid_png(20, 20)), "valid.png")},
        content_type="multipart/form-data",
        follow_redirects=False,
    )
    assert good_res.status_code == 302

    with catalog_app.app_context():
        media = db.session.query(PortfolioMedia).filter_by(project_id=p1_id).one()
        shared_path = media.image_path
        disp, thumb, orig = resolve_catalog_storage_paths(shared_path)
        assert disp.is_file() and orig.is_file()

        # Simulate another record referencing same image_path -> deleting media #1 MUST preserve file on disk!
        shared_m2 = PortfolioMedia(project_id=p2_id, image_path=shared_path, is_cover=True)
        db.session.add(shared_m2)
        db.session.commit()
        delete_project_media_item(db.session.query(PortfolioProject).filter_by(id=p1_id).one(), media.id)
        assert disp.is_file() and thumb.is_file() and orig.is_file()

        # Transaction failure during upload: simulate DB error -> rolled-back file must be unlinked!
        upload_dir = Path(catalog_app.config["UPLOAD_FOLDER"]) / "catalog_display" / "portfolio"
        before_files = set(p.name for p in upload_dir.glob("*"))

        def _boom(*_args, **_kwargs):
            raise RuntimeError("Simulated DB commit failure")

        monkeypatch.setattr(db.session, "commit", _boom)
        with pytest.raises(RuntimeError):
            from werkzeug.datastructures import FileStorage
            from app.services.catalog_admin_service import add_project_media_batch

            fs = FileStorage(io.BytesIO(_make_valid_png(12, 12)), filename="rollback.png")
            add_project_media_batch(
                db.session.query(PortfolioProject).filter_by(id=p2_id).one(),
                files=[fs],
            )
        after_files = set(p.name for p in upload_dir.glob("*"))
        assert before_files == after_files

    # Verify private files, enquiry PDFs, traversal, and SVG are NEVER reachable via /media/catalog/
    # (Ensure enquiry artifact file on disk cannot be served via controlled catalog media route)
    enq_dir = Path(catalog_app.config["UPLOAD_FOLDER"]) / "enquiries"
    enq_dir.mkdir(parents=True, exist_ok=True)
    (enq_dir / f"{'a' * 32}.png").write_bytes(_make_valid_png(4, 4))

    anon = catalog_app.test_client()
    assert anon.get(f"/media/catalog/enquiries/{'a' * 32}.png").status_code == 404
    assert anon.get("/media/catalog/services/../../enquiries/secret.pdf").status_code == 404
    assert anon.get(f"/media/catalog/portfolio/{'a' * 32}.svg").status_code == 404
    assert anon.get("/media/catalog/portfolio/not-canonical.png").status_code == 404

    # Controlled public image response carries nosniff & valid MIME
    pub_img_res = anon.get(f"/media/catalog/portfolio/{disp.name}")
    assert pub_img_res.status_code == 200
    assert pub_img_res.headers.get("X-Content-Type-Options") == "nosniff"
    assert pub_img_res.mimetype == "image/png"


# ---------------------------------------------------------------------------
# 4. RBAC Enforcement & Audit Trail Coverage Tests
# ---------------------------------------------------------------------------


def test_rbac_blocks_unauthorized_roles_and_records_audit_logs(catalog_app):
    """Unauthenticated gets 302; Support Desk role without services/portfolio perms gets 403 everywhere."""
    anon = catalog_app.test_client()
    for path in (
        "/admin/services/",
        "/admin/services/new/",
        "/admin/services/categories/",
        "/admin/portfolio/",
        "/admin/portfolio/new/",
        "/admin/portfolio/categories/",
    ):
        r = anon.get(path, follow_redirects=False)
        assert r.status_code == 302
        assert "/admin/login/" in r.headers["Location"]

    desk = catalog_app.test_client()
    _login(desk, "desk_cat", "CatalogPass!2026DK")
    for path in (
        "/admin/services/",
        "/admin/services/new/",
        "/admin/services/categories/",
        "/admin/portfolio/",
        "/admin/portfolio/new/",
        "/admin/portfolio/categories/",
    ):
        assert desk.get(path).status_code == 403

    # Content Manager has permissions -> 200 + sidebar shows the content management links.
    cm = catalog_app.test_client()
    _login(cm, "cm_cat", "CatalogPass!2026CM")
    nav_html = cm.get("/admin/services/").get_data(as_text=True)
    assert "All Services" in nav_html
    assert "Add Service" in nav_html
    assert "All Posts" in nav_html
    assert "Add New Post" in nav_html

    # Confirm CSRF protection enforced on catalog POST routes
    assert cm.post("/admin/services/categories/new/", data={"name_en": "NoCSRF"}).status_code == 400

    with catalog_app.app_context():
        assert db.session.query(ActivityLog).filter_by(action="access_denied").count() >= 6


def _minimal_mp4_bytes(size_pad: int = 32) -> bytes:
    return b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2avc1mp41" + (b"\x00" * size_pad)


def test_video_gallery_mp4_streaming_youtube_normalization_and_whatsapp_links(catalog_app):
    """MP4 video upload + 206 streaming, YouTube watch URL normalization, /videos/ page, and WhatsApp service links work cleanly."""
    from app.services.seed_service import seed_portfolio_catalog

    with catalog_app.app_context():
        seed_counts = seed_portfolio_catalog()
        assert seed_counts["services_created"] == 10
        assert seed_counts["portfolio_categories_created"] == 8
        vid_cat = db.session.query(PortfolioCategory).filter_by(slug="flex-banners").one()
        vid_cat_id = vid_cat.id

    c = catalog_app.test_client()
    _login(c, "cm_cat", "CatalogPass!2026CM")
    pf_csrf = _extract_csrf(c.get("/admin/portfolio/new/").get_data(as_text=True))

    # Reject non-HTTPS or unsafe video URLs
    bad_pf = c.post(
        "/admin/portfolio/new/",
        data={
            "csrf_token": pf_csrf,
            "category_id": str(vid_cat_id),
            "service_id": "0",
            "portfolio_domain": "bailgada_video",
            "slug": "bad-link-showcase",
            "title_en": "Bad URL Showcase",
            "description_en": "Should fail URL validation.",
            "external_embed_url": "http://youtube.com/watch?v=12345678",
        },
    )
    assert bad_pf.status_code == 400

    # Reject fake/executable spoofing an MP4
    bad_vid = c.post(
        "/admin/portfolio/new/",
        data={
            "csrf_token": pf_csrf,
            "category_id": str(vid_cat_id),
            "service_id": "0",
            "portfolio_domain": "bailgada_video",
            "slug": "bad-vid-showcase",
            "title_en": "Bad Video Showcase",
            "description_en": "Should reject spoofed executable.",
            "video_file": (io.BytesIO(b"MZ_fake_exe"), "exploit.mp4"),
        },
    )
    assert bad_vid.status_code == 400

    # Upload real MP4 showcase video -> 206 range streaming & /videos/ gallery
    good_pf = c.post(
        "/admin/portfolio/new/",
        data={
            "csrf_token": pf_csrf,
            "category_id": str(vid_cat_id),
            "service_id": "0",
            "portfolio_domain": "bailgada_video",
            "dimensions_label": "1080p Full HD",
            "event_name": "Promo Reel",
            "is_published": "y",
            "is_featured": "y",
            "slug": "studio-promo-reel",
            "title_en": "Studio Promo Video",
            "description_en": "Promotional motion graphics reel.",
            "video_file": (io.BytesIO(_minimal_mp4_bytes(120)), "promo_reel.mp4"),
        },
        follow_redirects=True,
    )
    assert good_pf.status_code == 200

    # Upload YouTube watch?v= link -> automatically normalized to youtube-nocookie.com/embed/...
    yt_csrf = _extract_csrf(c.get("/admin/portfolio/new/").get_data(as_text=True))
    yt_pf = c.post(
        "/admin/portfolio/new/",
        data={
            "csrf_token": yt_csrf,
            "category_id": str(vid_cat_id),
            "service_id": "0",
            "portfolio_domain": "bailgada_video",
            "is_published": "y",
            "slug": "yt-promo-edit",
            "title_en": "YouTube Showcase Edit",
            "description_en": "Promotional YouTube showcase.",
            "external_embed_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        },
        follow_redirects=True,
    )
    assert yt_pf.status_code == 200

    with catalog_app.app_context():
        yt_row = db.session.query(PortfolioProject).filter_by(slug="yt-promo-edit").one()
        assert yt_row.external_embed_url == "https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ"

    # Public /videos/ gallery renders both videos cleanly (no autoplay!)
    videos_html = c.get("/en/videos/").get_data(as_text=True)
    assert "Studio Promo Video" in videos_html
    assert "YouTube Showcase Edit" in videos_html
    assert "autoplay" not in videos_html.lower()
    m = re.search(r'src="(/media/catalog/portfolio_videos/[a-f0-9]+\.mp4)"', videos_html)
    assert m is not None
    vresp = c.get(m.group(1), headers={"Range": "bytes=0-15"})
    assert vresp.status_code == 206
    vresp.close()

    # Homepage verifies English hero copy, portfolio filters, videos, and WhatsApp service links
    home_html = c.get("/en/").get_data(as_text=True)
    assert "Creative Designs. Powerful Visual Stories." in home_html
    assert "https://wa.me/918329298812?text=" in home_html
    assert 'data-portfolio-filter="flex-banners"' in home_html
    assert "Studio Promo Video" in home_html
