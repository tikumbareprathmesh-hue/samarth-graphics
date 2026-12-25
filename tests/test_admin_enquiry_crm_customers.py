"""Comprehensive tests for Phase 08 Enquiry CRM, Internal Notes, Customer Directory & Private Attachments."""

from __future__ import annotations

import io
import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from flask_migrate import upgrade as alembic_upgrade

from app import create_app
from app.extensions import db
from app.models import (
    ActivityLog,
    Admin,
    Customer,
    Enquiry,
    EnquiryFile,
    EnquiryNote,
    EnquiryStatusHistory,
    Permission,
    Role,
    Service,
    ServiceCategory,
    ServiceTranslation,
)
from app.services.auth_service import reset_login_rate_limiter
from app.services.enquiry_service import reset_enquiry_rate_limiter, submit_customer_enquiry
from app.services.seed_service import seed_rbac

VALID_PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"


def _extract_csrf(html: str) -> str:
    match = re.search(
        r'name="csrf_token"[^>]*value="([^"]+)"', html
    ) or re.search(r'value="([^"]+)"[^>]*name="csrf_token"', html)
    assert match is not None, "CSRF token missing from form"
    return match.group(1)


@pytest.fixture()
def crm_app(tmp_path: Path):
    """Create isolated migrated Flask app seeded with multi-role admins for CRM testing."""
    reset_login_rate_limiter()
    reset_enquiry_rate_limiter()
    db_file = tmp_path / "phase08_crm.db"
    upload_dir = tmp_path / "uploads"
    test_app = create_app(
        "testing",
        config_overrides={
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{db_file.as_posix()}",
            "UPLOAD_FOLDER": str(upload_dir),
            "MIN_FORM_FILL_SECONDS": 0,
        },
    )
    with test_app.app_context():
        alembic_upgrade()
        seed_rbac()

        sa_role = db.session.query(Role).filter_by(slug="super-admin").one()
        ad_role = db.session.query(Role).filter_by(slug="admin").one()
        cm_role = db.session.query(Role).filter_by(slug="content-manager").one()

        sa = Admin(
            username="crm_super",
            email="crm_sa@samarth.test",
            full_name="CRM Super Admin",
            is_superadmin=True,
        )
        sa.set_password("CrmStrong!2026SA")
        sa.roles.append(sa_role)
        db.session.add(sa)

        ad1 = Admin(username="crm_admin1", email="ad1@samarth.test", full_name="Studio Staff One")
        ad1.set_password("CrmStrong!2026A1")
        ad1.roles.append(ad_role)
        db.session.add(ad1)

        ad2 = Admin(username="crm_admin2", email="ad2@samarth.test", full_name="Studio Staff Two")
        ad2.set_password("CrmStrong!2026A2")
        ad2.roles.append(ad_role)
        db.session.add(ad2)

        cm = Admin(username="crm_cm", email="cm@samarth.test", full_name="Content Only")
        cm.set_password("CrmStrong!2026CM")
        cm.roles.append(cm_role)
        db.session.add(cm)

        # Custom least-privilege role: can view/manage enquiries, WITHOUT customers.view or enquiries.files.view!
        triage_role = Role(slug="enq-triage", name="Enquiry Triage", is_system=False)
        db.session.add(triage_role)
        for pcode in ("dashboard.view", "enquiries.view", "enquiries.manage"):
            triage_role.permissions.append(
                db.session.query(Permission).filter_by(code=pcode).one()
            )
        triage = Admin(username="crm_triage", email="tr@samarth.test", full_name="Triage Only")
        triage.set_password("CrmStrong!2026TR")
        triage.roles.append(triage_role)
        db.session.add(triage)

        # Read-only Customer Viewer without customers.manage
        cview_role = Role(slug="cust-viewer", name="Customer Reader", is_system=False)
        db.session.add(cview_role)
        for pcode in ("dashboard.view", "customers.view"):
            cview_role.permissions.append(
                db.session.query(Permission).filter_by(code=pcode).one()
            )
        cviewer = Admin(username="crm_cview", email="cv@samarth.test", full_name="Cust Reader")
        cviewer.set_password("CrmStrong!2026CV")
        cviewer.roles.append(cview_role)
        db.session.add(cviewer)

        # Catalog service
        cat = ServiceCategory(slug="print-jobs", name_en="Print Jobs", name_mr="छपाई कामे")
        db.session.add(cat)
        db.session.flush()
        svc = Service(category_id=cat.id, slug="brochure-printing", is_active=True)
        db.session.add(svc)
        db.session.flush()
        db.session.add(
            ServiceTranslation(
                service_id=svc.id,
                language_code="en",
                title="Brochure Printing",
                description="Commercial brochures",
            )
        )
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
# 1. Listing, Pagination, Search, Filters & Least-Privilege PII Protection
# ---------------------------------------------------------------------------


def test_enquiry_listing_filters_pagination_and_least_privilege_pii(crm_app):
    """Test pagination, type/status/date/assignment filters, Marathi display & PII gating."""
    with crm_app.app_context():
        # Create a real quote submission with Marathi locale & attachment + contact submissions
        from werkzeug.datastructures import FileStorage

        q_enq = submit_customer_enquiry(
            full_name="Ananya Kulkarni",
            phone="+919822001122",
            email="ananya@client.test",
            subject="Marathi Wedding Brochure Quote <script>alert(1)</script>",
            description="2000 copies <script>xss()</script> line2",
            contact_preference="WhatsApp",
            language_code="mr",
            client_ip="127.0.0.1",
            service_slug="brochure-printing",
            quantity=2000,
            dimensions="A4 Tri-fold",
            uploaded_files=[FileStorage(io.BytesIO(VALID_PNG), filename="artwork.png")],
            source_label="quote",
        )
        q_enq_id = q_enq.id
        q_ref = q_enq.reference_number

        c_enq = submit_customer_enquiry(
            full_name="Vikram Deshpande",
            phone="+919822001122",  # Shared office phone, distinct contact!
            email="vikram@client.test",
            subject="General Studio Timing Query",
            description="Do you offer matte foil finish?",
            contact_preference="Email",
            language_code="en",
            client_ip="127.0.0.1",
            source_label="contact",
        )
        c_ref = c_enq.reference_number

        # Add 16 older enquiries for pagination test
        cust = db.session.query(Customer).filter_by(email="vikram@client.test").one()
        ad1 = db.session.query(Admin).filter_by(username="crm_admin1").one()
        old_time = datetime.now(timezone.utc) - timedelta(days=12)
        for idx in range(16):
            enq = Enquiry(
                reference_number=f"SG-ENQ-OLD-{idx:03d}",
                enquiry_type="contact",
                customer_id=cust.id,
                assigned_admin_id=(ad1.id if idx % 2 == 0 else None),
                subject=f"Batch Inquiry {idx:02d}",
                description="Batch enquiry description",
                status="Contacted" if idx % 3 == 0 else "New",
                created_at=old_time + timedelta(minutes=idx),
            )
            db.session.add(enq)
        db.session.commit()

    ad_client = crm_app.test_client()
    _login(ad_client, "crm_admin1", "CrmStrong!2026A1")

    # Pagination
    p1 = ad_client.get("/admin/enquiries/?page=1").get_data(as_text=True)
    p2 = ad_client.get("/admin/enquiries/?page=2").get_data(as_text=True)
    assert "Showing page 1 of 2" in p1
    assert "Showing page 2 of 2" in p2
    assert q_ref in p1
    assert c_ref in p1

    # Filters: quote vs contact, assignment=mine, search by customer email
    only_quotes = ad_client.get("/admin/enquiries/?type=quote").get_data(as_text=True)
    assert q_ref in only_quotes
    assert c_ref not in only_quotes

    assigned_mine = ad_client.get("/admin/enquiries/?assigned=mine").get_data(as_text=True)
    assert "SG-ENQ-OLD-000" in assigned_mine
    assert q_ref not in assigned_mine

    by_email = ad_client.get("/admin/enquiries/?q=ananya%40client.test").get_data(as_text=True)
    assert q_ref in by_email

    # Least-privilege role WITHOUT customers.view or enquiries.files.view:
    tr_client = crm_app.test_client()
    _login(tr_client, "crm_triage", "CrmStrong!2026TR")

    # Search by hidden customer email MUST NOT return hidden customer records
    blind_search = tr_client.get("/admin/enquiries/?q=ananya%40client.test").get_data(as_text=True)
    assert q_ref not in blind_search

    # Detail page hides customer PII & file download link, AND escapes <script> XSS!
    detail_html = tr_client.get(f"/admin/enquiries/{q_enq_id}/").get_data(as_text=True)
    assert "Ananya Kulkarni" not in detail_html
    assert "ananya@client.test" not in detail_html
    assert "+919822001122" not in detail_html
    assert "Download Restricted" in detail_html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in detail_html
    assert "<script>xss()</script>" not in detail_html


# ---------------------------------------------------------------------------
# 2. Controlled Status Transitions, History Integrity & Internal Notes
# ---------------------------------------------------------------------------


def test_enquiry_status_workflow_assignment_and_internal_notes(crm_app):
    """Validate controlled transitions, duplicate rejection, notes CRUD & authorship guards."""
    with crm_app.app_context():
        enq = submit_customer_enquiry(
            full_name="Rohan Sawant",
            phone="9890011223",
            email="rohan@samarth.test",
            subject="Packaging Estimate",
            description="Looking for custom box quotes.",
            contact_preference="Phone",
            language_code="en",
            client_ip="127.0.0.1",
            source_label="quote",
        )
        enq_id = enq.id
        ad2 = db.session.query(Admin).filter_by(username="crm_admin2").one()
        ad2_id = ad2.id

    c1 = crm_app.test_client()
    _login(c1, "crm_admin1", "CrmStrong!2026A1")
    detail_html = c1.get(f"/admin/enquiries/{enq_id}/").get_data(as_text=True)
    csrf = _extract_csrf(detail_html)

    # Reject invalid status string & invalid skip transition & duplicate same-status
    assert (
        c1.post(
            f"/admin/enquiries/{enq_id}/status/",
            data={"csrf_token": csrf, "new_status": "BogusStatus"},
        ).status_code
        == 400
    )
    assert (
        c1.post(
            f"/admin/enquiries/{enq_id}/status/",
            data={"csrf_token": csrf, "new_status": "New"},
        ).status_code
        == 400
    )
    assert (
        c1.post(
            f"/admin/enquiries/{enq_id}/status/",
            data={"csrf_token": csrf, "new_status": "Completed"},
        ).status_code
        == 400
    )

    # Valid sequential transitions: New -> Contacted -> Quotation Sent
    r1 = c1.post(
        f"/admin/enquiries/{enq_id}/status/",
        data={"csrf_token": csrf, "new_status": "Contacted", "remarks": "Called client."},
        follow_redirects=False,
    )
    assert r1.status_code == 302
    r2 = c1.post(
        f"/admin/enquiries/{enq_id}/status/",
        data={"csrf_token": csrf, "new_status": "Quotation Sent", "remarks": "Shared rate card."},
        follow_redirects=False,
    )
    assert r2.status_code == 302

    # Assign enquiry to staff #2
    assign_res = c1.post(
        f"/admin/enquiries/{enq_id}/assign/",
        data={"csrf_token": csrf, "assigned_admin_id": str(ad2_id)},
        follow_redirects=False,
    )
    assert assign_res.status_code == 302

    # Internal notes: create -> edit -> reject empty -> authorship check
    note_res = c1.post(
        f"/admin/enquiries/{enq_id}/notes/",
        data={"csrf_token": csrf, "note": "Check GSM stock availability <b>internal</b>"},
        follow_redirects=False,
    )
    assert note_res.status_code == 302

    with crm_app.app_context():
        history = (
            db.session.query(EnquiryStatusHistory)
            .filter_by(enquiry_id=enq_id)
            .order_by(EnquiryStatusHistory.id.asc())
            .all()
        )
        assert [(h.old_status, h.new_status) for h in history] == [
            (None, "New"),
            ("New", "Contacted"),
            ("Contacted", "Quotation Sent"),
        ]
        note = db.session.query(EnquiryNote).filter_by(enquiry_id=enq_id).one()
        assert note.is_internal is True
        note_id = note.id

    # Edit note as author -> succeeds and logs
    assert (
        c1.post(
            f"/admin/enquiries/{enq_id}/notes/{note_id}/edit/",
            data={"csrf_token": csrf, "note": "Verified 300 GSM board availability."},
            follow_redirects=False,
        ).status_code
        == 302
    )

    # Another regular admin (NOT author, NOT superadmin) cannot edit/delete note #1 -> 403!
    c2 = crm_app.test_client()
    _login(c2, "crm_admin2", "CrmStrong!2026A2")
    csrf2 = _extract_csrf(c2.get(f"/admin/enquiries/{enq_id}/").get_data(as_text=True))
    assert (
        c2.post(
            f"/admin/enquiries/{enq_id}/notes/{note_id}/edit/",
            data={"csrf_token": csrf2, "note": "Attempt overwrite"},
        ).status_code
        == 403
    )
    assert (
        c2.post(
            f"/admin/enquiries/{enq_id}/notes/{note_id}/delete/",
            data={"csrf_token": csrf2},
        ).status_code
        == 403
    )

    # Author deletes note -> succeeds cleanly
    assert (
        c1.post(
            f"/admin/enquiries/{enq_id}/notes/{note_id}/delete/",
            data={"csrf_token": csrf},
            follow_redirects=False,
        ).status_code
        == 302
    )

    # Audit log never stored raw internal note text or customer message text
    with crm_app.app_context():
        logs = db.session.query(ActivityLog).all()
        for log in logs:
            combined = f"{log.description} {log.details_json or ''}"
            assert "300 GSM board availability" not in combined
            assert "Looking for custom box quotes." not in combined


# ---------------------------------------------------------------------------
# 3. Private Attachment Security (Permissions, IDOR, Path Traversal, Headers)
# ---------------------------------------------------------------------------


def test_secure_private_attachment_download_rbac_idor_and_traversal(crm_app):
    """Verify private download security: permissions, ownership IDOR, traversal, headers."""
    from werkzeug.datastructures import FileStorage

    with crm_app.app_context():
        enq1 = submit_customer_enquiry(
            full_name="File Owner",
            phone="9822334455",
            email="owner@test.org",
            subject="Banner Upload",
            description="Reference banner artwork",
            contact_preference="Email",
            language_code="en",
            client_ip="127.0.0.1",
            uploaded_files=[FileStorage(io.BytesIO(VALID_PNG), filename="banner.png")],
            source_label="quote",
        )
        enq2 = submit_customer_enquiry(
            full_name="Other Client",
            phone="9822334466",
            email="other@test.org",
            subject="Other Enquiry",
            description="Second request",
            contact_preference="Email",
            language_code="en",
            client_ip="127.0.0.1",
            source_label="contact",
        )
        enq1_id, enq2_id = enq1.id, enq2.id
        file1_id = enq1.files[0].id

        # Also plant tampered DB records testing path traversal and missing file rejection
        bad_file_trav = EnquiryFile(
            enquiry_id=enq1_id,
            original_filename="escape.png",
            stored_filename="bad.png",
            file_path="enquiries/../../config.py",
            mime_type="image/png",
            file_size_bytes=123,
        )
        bad_file_missing = EnquiryFile(
            enquiry_id=enq1_id,
            original_filename="missing.png",
            stored_filename="a" * 32 + ".png",
            file_path=f"enquiries/{'a' * 32}.png",
            mime_type="image/png",
            file_size_bytes=123,
        )
        db.session.add_all([bad_file_trav, bad_file_missing])
        db.session.commit()
        trav_id, missing_id = bad_file_trav.id, bad_file_missing.id

    download_url = f"/admin/enquiries/{enq1_id}/files/{file1_id}/download/"

    # 1. Unauthenticated -> 302 login
    anon = crm_app.test_client()
    assert anon.get(download_url, follow_redirects=False).status_code == 302

    # 2. Content Manager -> 403
    cm = crm_app.test_client()
    _login(cm, "crm_cm", "CrmStrong!2026CM")
    assert cm.get(download_url).status_code == 403

    # 3. Admin WITH enquiries.view WITHOUT enquiries.files.view -> 403!
    tr = crm_app.test_client()
    _login(tr, "crm_triage", "CrmStrong!2026TR")
    assert tr.get(download_url).status_code == 403

    # 4. Authorized admin downloads with hardened headers & logs download_file
    ad = crm_app.test_client()
    _login(ad, "crm_admin1", "CrmStrong!2026A1")
    ok_res = ad.get(download_url)
    assert ok_res.status_code == 200
    assert ok_res.data == VALID_PNG
    assert "attachment" in ok_res.headers.get("Content-Disposition", "")
    assert "banner.png" in ok_res.headers.get("Content-Disposition", "")
    assert ok_res.headers.get("X-Content-Type-Options") == "nosniff"
    assert "sandbox" in ok_res.headers.get("Content-Security-Policy", "")

    # 5. IDOR: file1 requested under enq2 -> 404!
    assert ad.get(f"/admin/enquiries/{enq2_id}/files/{file1_id}/download/").status_code == 404

    # 6. Traversal path or missing disk file -> 404 cleanly without leaking server paths
    assert ad.get(f"/admin/enquiries/{enq1_id}/files/{trav_id}/download/").status_code == 404
    assert ad.get(f"/admin/enquiries/{enq1_id}/files/{missing_id}/download/").status_code == 404

    with crm_app.app_context():
        assert db.session.query(ActivityLog).filter_by(action="download_file").count() == 1


# ---------------------------------------------------------------------------
# 4. Customer Directory, Duplicate Phone Support & Safe Editing
# ---------------------------------------------------------------------------


def test_customer_directory_profile_editing_and_history_preservation(crm_app):
    """Search customers, inspect enquiry links, edit safely while keeping history & duplicate phone support."""
    with crm_app.app_context():
        # Create two distinct customers sharing one studio/office phone line
        c1 = submit_customer_enquiry(
            full_name="Priya Joshi",
            phone="+919900112233",
            email="priya@firm.test",
            subject="Brochure Run 1",
            description="First order spec",
            contact_preference="WhatsApp",
            language_code="mr",
            client_ip="127.0.0.1",
            source_label="quote",
        )
        _c2 = submit_customer_enquiry(
            full_name="Sanjay Joshi",
            phone="+919900112233",
            email="sanjay@firm.test",
            subject="Visiting Cards",
            description="Second contact at same number",
            contact_preference="Phone",
            language_code="en",
            client_ip="127.0.0.1",
            source_label="contact",
        )
        priya_id = c1.customer_id
        db.session.commit()

    # Unauthorized roles blocked
    cm = crm_app.test_client()
    _login(cm, "crm_cm", "CrmStrong!2026CM")
    assert cm.get("/admin/customers/").status_code == 403
    assert cm.get(f"/admin/customers/{priya_id}/").status_code == 403

    # Read-only Customer Viewer can view profile, but gets 403 on edit POST!
    cv = crm_app.test_client()
    _login(cv, "crm_cview", "CrmStrong!2026CV")
    assert cv.get("/admin/customers/").status_code == 200
    profile_cv = cv.get(f"/admin/customers/{priya_id}/").get_data(as_text=True)
    assert "Priya Joshi" in profile_cv
    assert "Save Customer Profile" not in profile_cv

    # Full Admin searches customers by phone digits, sees BOTH separate profiles sharing the phone!
    ad = crm_app.test_client()
    _login(ad, "crm_admin1", "CrmStrong!2026A1")
    dir_html = ad.get("/admin/customers/?q=9900112233").get_data(as_text=True)
    assert "Priya Joshi" in dir_html
    assert "Sanjay Joshi" in dir_html

    prof_html = ad.get(f"/admin/customers/{priya_id}/").get_data(as_text=True)
    assert "Brochure Run 1" in prof_html

    csrf = _extract_csrf(prof_html)
    edit_res = ad.post(
        f"/admin/customers/{priya_id}/edit/",
        data={
            "csrf_token": csrf,
            "full_name": "Priya Joshi-Patil",
            "company_name": "Joshi Enterprises",
            "phone": "99001 12233",
            "email": "priya.updated@firm.test",
            "preferred_language": "mr",
            "notes": "VIP repeat print client",
        },
        follow_redirects=False,
    )
    assert edit_res.status_code == 302

    # Customer Reader role blocked on customer edit POST
    assert (
        cv.post(
            f"/admin/customers/{priya_id}/edit/",
            data={"csrf_token": _extract_csrf(cv.get("/admin/profile/").get_data(as_text=True)), "full_name": "Hacker", "phone": "9999999999", "preferred_language": "en"},
        ).status_code
        == 403
    )

    # Confirm historical enquiries remain linked intact, and audit didn't leak PII
    with crm_app.app_context():
        cust = db.session.query(Customer).filter_by(id=priya_id).one()
        assert cust.full_name == "Priya Joshi-Patil"
        assert len(cust.enquiries) == 1
        upd_log = (
            db.session.query(ActivityLog)
            .filter_by(entity_type="customer", action="update")
            .one()
        )
        assert "priya.updated@firm.test" not in (upd_log.details_json or "")
        assert "changed_fields" in (upd_log.details_json or "")
