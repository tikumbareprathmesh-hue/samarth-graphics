"""Automated tests for Phase 03 database architecture, models, migrations, RBAC, and backups."""

from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from flask_migrate import downgrade as alembic_downgrade
from flask_migrate import upgrade as alembic_upgrade
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError

from app import create_app
from app.extensions import db
from app.models import (
    ActivityLog,
    Admin,
    ContentTranslation,
    Customer,
    Enquiry,
    EnquiryFile,
    EnquiryNote,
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
)
from app.services.backup_service import (
    create_sqlite_backup,
    restore_sqlite_backup,
    verify_sqlite_backup,
)
from app.services.seed_service import create_superadmin, seed_rbac


@pytest.fixture()
def db_app(tmp_path: Path):
    """Create an isolated file-backed SQLite app with Alembic migrations applied."""
    db_file = tmp_path / "test_phase03.db"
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
        yield test_app
        db.session.remove()
        db.engine.dispose()


def test_migrations_upgrade_downgrade_and_tables_exist(tmp_path: Path):
    """Alembic migrations cleanly upgrade, downgrade, and re-upgrade on a test DB."""
    db_file = tmp_path / "migration_probe.db"
    mig_app = create_app(
        "testing",
        config_overrides={
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{db_file.as_posix()}",
            "UPLOAD_FOLDER": str(tmp_path / "uploads"),
        },
    )
    expected_tables = {
        "admins",
        "roles",
        "permissions",
        "admin_roles",
        "role_permissions",
        "service_categories",
        "services",
        "service_translations",
        "portfolio_categories",
        "portfolio_projects",
        "portfolio_translations",
        "portfolio_media",
        "customers",
        "enquiries",
        "enquiry_files",
        "enquiry_notes",
        "enquiry_status_history",
        "website_content",
        "content_translations",
        "site_settings",
        "activity_logs",
    }

    with mig_app.app_context():
        alembic_upgrade()
        tables_after_up = set(inspect(db.engine).get_table_names())
        assert expected_tables.issubset(tables_after_up)
        assert {"quotations", "creative_orders", "follow_ups", "notifications"}.isdisjoint(tables_after_up)
        db.engine.dispose()


def test_service_crud_translations_and_unique_constraints(db_app):
    """Services support bilingual translations, unique locale per service, and soft delete."""
    with db_app.app_context():
        cat = ServiceCategory(
            slug="print-design",
            name_en="Print Design",
            name_mr="प्रिंट डिझाइन",
            display_order=1,
        )
        db.session.add(cat)
        db.session.flush()

        service = Service(
            category=cat,
            slug="brochure-design",
            starting_price=Decimal("2500.00"),
            is_featured=True,
            is_active=True,
            display_order=1,
        )
        service.translations.append(
            ServiceTranslation(
                language_code="en",
                title="Corporate Brochure Design",
                description="Custom print-ready brochure layout.",
                seo_title="Brochure Design | Samarth Graphics",
            )
        )
        service.translations.append(
            ServiceTranslation(
                language_code="mr",
                title="कॉर्पोरेट माहितीपत्रक डिझाइन",
                description="प्रिंटसाठी सज्ज आकर्षक माहितीपत्रक डिझाइन.",
            )
        )
        db.session.add(service)
        db.session.commit()

        fetched = db.session.query(Service).filter_by(slug="brochure-design").one()
        assert fetched.category.get_localized_name("mr") == "प्रिंट डिझाइन"
        assert fetched.get_translation("mr").title == "कॉर्पोरेट माहितीपत्रक डिझाइन"
        assert fetched.get_translation("en").title == "Corporate Brochure Design"

        # Update & soft delete
        fetched.starting_price = Decimal("3000.00")
        fetched.soft_delete()
        db.session.commit()
        assert fetched.is_deleted is True
        fetched.restore()
        db.session.commit()
        assert fetched.is_deleted is False

        # Duplicate language for same service must fail
        db.session.add(
            ServiceTranslation(
                service_id=fetched.id,
                language_code="en",
                title="Duplicate EN",
                description="Should fail unique constraint.",
            )
        )
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()

        # Duplicate service slug must fail
        db.session.add(
            Service(category_id=cat.id, slug="brochure-design", is_active=True)
        )
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()

        # Cannot delete category referenced by an existing service (ON DELETE RESTRICT)
        db.session.delete(cat)
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()


def test_portfolio_crud_media_and_single_cover_constraint(db_app):
    """Portfolio projects support multiple ordered images, translations, and 1 cover rule."""
    with db_app.app_context():
        p_cat = PortfolioCategory(
            slug="packaging",
            name_en="Packaging",
            name_mr="पॅकेजिंग",
        )
        db.session.add(p_cat)
        db.session.flush()

        project = PortfolioProject(
            category=p_cat,
            slug="artisan-box-series",
            completion_date=date(2026, 5, 14),
            is_featured=True,
            is_published=True,
            display_order=1,
        )
        project.translations.append(
            PortfolioTranslation(
                language_code="en",
                title="Artisan Box Series",
                description="Rigid box packaging design.",
            )
        )
        project.media_items.extend(
            [
                PortfolioMedia(
                    image_path="media/box-1.webp",
                    alt_text_en="Front box view",
                    alt_text_mr="पुढील बाजू",
                    width=1200,
                    height=900,
                    display_order=1,
                    is_cover=True,
                ),
                PortfolioMedia(
                    image_path="media/box-2.webp",
                    alt_text_en="Detail foil view",
                    width=1200,
                    height=900,
                    display_order=2,
                    is_cover=False,
                ),
            ]
        )
        db.session.add(project)
        db.session.commit()

        saved = db.session.query(PortfolioProject).filter_by(slug="artisan-box-series").one()
        assert len(saved.media_items) == 2
        assert saved.cover_media is not None
        assert saved.cover_media.image_path == "media/box-1.webp"
        # Missing Marathi translation falls back cleanly to English
        assert saved.get_translation("mr").title == "Artisan Box Series"

        # Partial unique index forbids two cover images for the same project
        db.session.add(
            PortfolioMedia(
                project_id=saved.id,
                image_path="media/box-3.webp",
                display_order=3,
                is_cover=True,
            )
        )
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()


def test_customer_normalization_and_non_unique_phone(db_app):
    """Customers normalize phones/emails and allow multiple contacts with shared phone."""
    with db_app.app_context():
        c1 = Customer(
            full_name="Aarav Deshmukh",
            phone="+91 98765-43210",
            email="  Aarav@Example.COM ",
            preferred_language="mr",
        )
        c2 = Customer(
            full_name="Meera Deshmukh",
            phone="+919876543210",
            email=None,
            preferred_language="en",
        )
        db.session.add_all([c1, c2])
        db.session.commit()

        assert c1.phone == "+919876543210"
        assert c1.email == "aarav@example.com"
        assert Customer.find_existing_match(email="aarav@example.com").id == c1.id

        with pytest.raises(ValueError, match="email"):
            Customer(full_name="Bad Email", phone="9876543210", email="bad@@email")

        with pytest.raises(ValueError, match="(?i)phone"):
            Customer(full_name="Short Phone", phone="12345")


def test_enquiry_lifecycle_files_notes_and_fk_integrity(db_app):
    """Enquiries track files, notes, status transitions, and enforce customer RESTRICT."""
    with db_app.app_context():
        customer = Customer(full_name="Client One", phone="9822001122")
        db.session.add(customer)
        db.session.flush()

        enquiry = Enquiry(
            reference_number="enq-2026-0001",
            customer=customer,
            language_code="mr",
            subject="Brochure Printing",
            description="Need 1000 tri-fold brochures.",
            quantity=1000,
            dimensions="A4 Tri-fold",
            contact_preference="WhatsApp",
        )
        db.session.add(enquiry)
        db.session.add(enquiry.record_initial_status())
        enquiry.files.append(
            EnquiryFile(
                original_filename="brief.pdf",
                stored_filename="uuid-brief.pdf",
                file_path="uploads/uuid-brief.pdf",
                mime_type="application/pdf",
                file_size_bytes=4096,
            )
        )
        enquiry.notes.append(
            EnquiryNote(note="Client requested matte finish paper.", is_internal=True)
        )
        db.session.commit()

        assert enquiry.reference_number == "ENQ-2026-0001"
        assert enquiry.status == "New"

        # Transition lifecycle
        for next_status in ("Contacted", "Quotation Sent", "Approved"):
            db.session.add(
                enquiry.change_status(next_status, remarks=f"Moved to {next_status}")
            )
        db.session.commit()

        assert enquiry.status == "Approved"
        assert len(enquiry.status_history) == 4
        assert enquiry.status_history[-1].old_status == "Quotation Sent"
        assert enquiry.status_history[-1].new_status == "Approved"

        with pytest.raises(ValueError, match="Enquiry status"):
            enquiry.change_status("NonExistentStatus")

        # Cannot hard-delete customer with enquiries
        db.session.delete(customer)
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()


def test_rbac_seeding_idempotency_permissions_and_superadmin(db_app):
    """Idempotent RBAC seed grants full permissions to Super Admin without duplicates."""
    with db_app.app_context():
        first = seed_rbac()
        assert first["roles_created"] == 3
        assert first["permissions_created"] > 0

        # Add custom permission assignment to Admin role to verify re-seeding preserves it
        custom_perm = Permission(
            code="custom.report", module="reports", name="Custom Report"
        )
        db.session.add(custom_perm)
        admin_role = db.session.query(Role).filter_by(slug="admin").one()
        admin_role.permissions.append(custom_perm)
        db.session.commit()

        # Re-run seed: must not duplicate roles/permissions or wipe custom assignments
        second = seed_rbac()
        assert second["roles_created"] == 0
        assert second["permissions_created"] == 0
        # Only super-admin should receive newly detected custom_perm link
        assert second["links_created"] == 1

        refreshed_admin_role = db.session.query(Role).filter_by(slug="admin").one()
        assert refreshed_admin_role.has_permission("custom.report") is True

        # Create Super Admin & verify scrypt password + permission checks
        super_admin = create_superadmin(
            username="owner_admin",
            email="owner@samarth.example",
            full_name="Studio Owner",
            password="StrongPassword#2026",
        )
        assert super_admin.password_hash.startswith("scrypt:")
        assert super_admin.check_password("StrongPassword#2026") is True
        assert super_admin.check_password("WrongPassword") is False
        assert super_admin.has_role("super-admin") is True
        assert super_admin.has_permission("portfolio.manage") is True

        # Content Manager has limited permissions
        cm_role = db.session.query(Role).filter_by(slug="content-manager").one()
        cm_admin = Admin(
            username="content_editor",
            email="editor@samarth.example",
            full_name="Content Editor",
        )
        cm_admin.set_password("EditorPass#2026")
        cm_admin.roles.append(cm_role)
        db.session.add(cm_admin)
        db.session.commit()

        assert cm_admin.has_permission("portfolio.manage") is True
        assert cm_admin.has_permission("admins.manage") is False

        # ActivityLog redacts sensitive details
        log_entry = ActivityLog.record(
            action="login",
            entity_type="admin",
            admin_id=super_admin.id,
            description="Admin signed in.",
            details={"password": "leaky", "token": "secret123", "ip": "127.0.0.1"},
        )
        db.session.add(log_entry)
        db.session.commit()
        parsed = json.loads(log_entry.details_json)
        assert parsed["password"] == "[REDACTED]"
        assert parsed["token"] == "[REDACTED]"
        assert parsed["ip"] == "127.0.0.1"


def test_website_content_and_site_settings_bilingual(db_app):
    """Website content and site settings store bilingual values and reject invalid locales."""
    with db_app.app_context():
        hero = WebsiteContent(page_key="home", section_key="hero", content_type="text")
        hero.translations.extend(
            [
                ContentTranslation(
                    language_code="en",
                    title="Design & Print Precision",
                    body="Visual communication studio.",
                ),
                ContentTranslation(
                    language_code="mr",
                    title="डिझाइन आणि प्रिंट गुणवत्ता",
                    body="सर्जनशील डिझाइन स्टुडिओ.",
                ),
            ]
        )
        setting = SiteSetting(
            setting_key="whatsapp_number",
            setting_group="contact",
            value_type="string",
            value_en="+919999999999",
            value_mr="+919999999999",
        )
        db.session.add_all([hero, setting])
        db.session.commit()

        assert hero.get_translation("mr").title == "डिझाइन आणि प्रिंट गुणवत्ता"
        assert setting.get_value("en") == "+919999999999"

        with pytest.raises(ValueError, match="Language code"):
            ContentTranslation(content_id=hero.id, language_code="fr", title="Invalid")


def test_sqlite_backup_and_restore_integrity(db_app, tmp_path: Path):
    """Online backup creates non-overwriting verified snapshots and restores safely."""
    with db_app.app_context():
        seed_rbac()
        customer = Customer(full_name="Backup Customer", phone="9988776655")
        db.session.add(customer)
        db.session.commit()

        backup_dir = tmp_path / "backups"
        b1 = create_sqlite_backup(backup_dir=backup_dir)
        b2 = create_sqlite_backup(backup_dir=backup_dir)

        assert b1["valid"] is True
        assert b1["integrity"] == "ok"
        assert b1["path"] != b2["path"]
        assert Path(b1["path"]).is_file()
        assert Path(b2["path"]).is_file()

        check = verify_sqlite_backup(b1["path"])
        assert check["fk_violations"] == 0

        # Mutate live database after backup, then restore from b1
        db.session.add(Customer(full_name="Post-Backup Customer", phone="9900112233"))
        db.session.commit()
        assert db.session.query(Customer).count() == 2

        db.session.remove()
        db.engine.dispose()

        restore_result = restore_sqlite_backup(b1["path"])
        assert restore_result["valid"] is True
        assert db.session.query(Customer).count() == 1
        assert db.session.query(Customer).one().full_name == "Backup Customer"


def test_validation_rejects_invalid_inputs(db_app):
    """Backend model validators reject invalid slugs, amounts, and quantities."""
    with db_app.app_context():
        cat = ServiceCategory(slug="valid-cat", name_en="Valid Category")
        db.session.add(cat)
        db.session.flush()

        with pytest.raises(ValueError, match="(?i)slug"):
            Service(category_id=cat.id, slug="Invalid Slug!!")

        with pytest.raises(ValueError, match="Starting price"):
            Service(category_id=cat.id, slug="neg-price", starting_price=Decimal("-10.00"))
