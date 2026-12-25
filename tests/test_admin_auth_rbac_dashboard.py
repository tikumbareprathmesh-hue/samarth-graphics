"""Comprehensive tests for Phase 06 Admin Authentication, RBAC, Profile, Logging & Dashboard."""

from __future__ import annotations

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
    PortfolioCategory,
    PortfolioProject,
    Role,
    Service,
    ServiceCategory,
    ServiceTranslation,
)
from app.services.auth_service import (
    _ADMIN_ACTIVE_KEY,
    _ADMIN_ID_KEY,
    require_permission,
    reset_login_rate_limiter,
)
from app.services.seed_service import seed_rbac


def _extract_csrf(html: str) -> str:
    match = re.search(
        r'name="csrf_token"[^>]*value="([^"]+)"', html
    ) or re.search(r'value="([^"]+)"[^>]*name="csrf_token"', html)
    assert match is not None, "CSRF token input missing in HTML form"
    return match.group(1)


@pytest.fixture()
def admin_app(tmp_path: Path):
    """Create an isolated migrated Flask app seeded with RBAC roles/permissions."""
    reset_login_rate_limiter()
    db_file = tmp_path / "phase06_admin.db"
    upload_dir = tmp_path / "uploads"
    test_app = create_app(
        "testing",
        config_overrides={
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{db_file.as_posix()}",
            "UPLOAD_FOLDER": str(upload_dir),
            "ADMIN_LOGIN_RATE_LIMIT_MAX": 5,
            "ADMIN_LOGIN_RATE_LIMIT_WINDOW_SECONDS": 300,
            "ADMIN_LOCKOUT_MAX_ATTEMPTS": 4,
            "ADMIN_LOCKOUT_MINUTES": 15,
            "ADMIN_INACTIVITY_TIMEOUT_SECONDS": 600,
        },
    )
    with test_app.app_context():
        alembic_upgrade()
        seed_rbac()

    # Register test-only RBAC-guarded probe routes to test HTTP 403/200 enforcement
    # directly on future module permissions without adding fake production CRUD pages.
    @test_app.get("/admin/_test-probe/enquiries/")
    @require_permission("enquiries.view")
    def _probe_enquiries():
        return "enquiries-ok", 200

    @test_app.get("/admin/_test-probe/backups/")
    @require_permission("backups.manage")
    def _probe_backups():
        return "backups-ok", 200

    @test_app.get("/admin/_test-probe/admins/")
    @require_permission("admins.manage")
    def _probe_admins():
        return "admins-ok", 200

    yield test_app
    with test_app.app_context():
        db.session.remove()
        db.engine.dispose()


def _create_admin(
    username: str,
    email: str,
    password: str,
    role_slug: str,
    *,
    is_active: bool = True,
    is_superadmin: bool = False,
) -> Admin:
    admin = Admin(
        username=username,
        email=email,
        full_name=f"{username.title()} User",
        is_active=is_active,
        is_superadmin=is_superadmin,
    )
    admin.set_password(password)
    role = db.session.query(Role).filter_by(slug=role_slug).one()
    admin.roles.append(role)
    db.session.add(admin)
    db.session.commit()
    return admin


def _login_as(client, identifier: str, password: str, *, next_url: str = "") -> object:
    url = "/admin/login/" if not next_url else f"/admin/login/?next={next_url}"
    get_res = client.get(url)
    csrf = _extract_csrf(get_res.get_data(as_text=True))
    return client.post(
        "/admin/login/",
        data={"csrf_token": csrf, "identifier": identifier, "password": password, "next_url": next_url},
        follow_redirects=False,
    )


# ---------------------------------------------------------------------------
# 1. Authentication & Security Tests
# ---------------------------------------------------------------------------


def test_login_page_renders_distinct_layout_and_security_headers(admin_app):
    """Login page renders standalone admin UI without public nav/footer and has no-store."""
    client = admin_app.test_client()
    res = client.get("/admin/login/")
    html = res.get_data(as_text=True)

    assert res.status_code == 200
    assert "no-store" in res.headers.get("Cache-Control", "")
    assert "Administrator Sign In" in html
    assert 'data-toggle-password="password"' in html
    assert "robots" in html and "noindex" in html
    assert "site-header" not in html


def test_valid_login_username_and_email_with_audit_and_open_redirect_protection(admin_app):
    """Valid login authenticates via username or email, logs audit, and rejects unsafe next URLs."""
    with admin_app.app_context():
        _create_admin("studioadmin", "studio@samarth.test", "StrongPass!2026A", "admin")

    client = admin_app.test_client()
    # Username login with unsafe external next URL -> stripped safely to /admin/
    res = _login_as(client, "studioadmin", "StrongPass!2026A", next_url="https://evil.example/steal")
    assert res.status_code == 302
    assert res.headers["Location"].endswith("/admin/")

    dash_res = client.get("/admin/")
    assert dash_res.status_code == 200
    dash_html = dash_res.get_data(as_text=True)
    assert "Studio Dashboard" in dash_html
    assert "scrypt:" not in dash_html

    # Sign out via CSRF POST
    logout_csrf = _extract_csrf(dash_html)
    out_res = client.post("/admin/logout/", data={"csrf_token": logout_csrf}, follow_redirects=False)
    assert out_res.status_code == 302
    assert out_res.headers["Location"].endswith("/admin/login/")

    # Email login with double-slash protocol-relative next URL -> blocked safely
    res_email = _login_as(client, "studio@samarth.test", "StrongPass!2026A", next_url="//evil.example")
    assert res_email.status_code == 302
    assert res_email.headers["Location"].endswith("/admin/")

    with admin_app.app_context():
        actions = [row.action for row in db.session.query(ActivityLog).order_by(ActivityLog.id.asc()).all()]
        assert "login" in actions
        assert "logout" in actions


def test_invalid_login_generic_errors_no_secrets_logged(admin_app):
    """Wrong password and unknown username return identical generic error without password leaks."""
    with admin_app.app_context():
        _create_admin("mgr1", "mgr1@samarth.test", "StrongPass!2026B", "content-manager")

    client = admin_app.test_client()
    wrong_pw = _login_as(client, "mgr1", "TotallyWrongSecret999")
    unknown_user = _login_as(client, "nonexistent_user", "TotallyWrongSecret999")

    assert wrong_pw.status_code == 401
    assert unknown_user.status_code == 401
    wrong_html = wrong_pw.get_data(as_text=True)
    unknown_html = unknown_user.get_data(as_text=True)
    assert "Invalid credentials or account unavailable." in wrong_html
    assert "Invalid credentials or account unavailable." in unknown_html

    with admin_app.app_context():
        logs = db.session.query(ActivityLog).all()
        for entry in logs:
            serialized = f"{entry.description} {entry.details_json or ''}"
            assert "TotallyWrongSecret999" not in serialized
            assert "StrongPass!2026B" not in serialized


def test_inactive_admin_cannot_login_and_deactivation_invalidates_session(admin_app):
    """Inactive admin is rejected at login; deactivating active admin invalidates session."""
    with admin_app.app_context():
        _create_admin("inactive_mgr", "inact@samarth.test", "StrongPass!2026C", "admin", is_active=False)
        _create_admin("active_mgr", "act@samarth.test", "StrongPass!2026D", "admin", is_active=True)

    client = admin_app.test_client()
    res_inact = _login_as(client, "inactive_mgr", "StrongPass!2026C")
    assert res_inact.status_code == 401

    res_act = _login_as(client, "active_mgr", "StrongPass!2026D")
    assert res_act.status_code == 302
    assert client.get("/admin/").status_code == 200

    # Deactivate mid-session -> immediate kick-out on next request
    with admin_app.app_context():
        adm = db.session.query(Admin).filter_by(username="active_mgr").one()
        adm.is_active = False
        db.session.commit()

    kicked = client.get("/admin/", follow_redirects=False)
    assert kicked.status_code == 302
    assert "/admin/login/" in kicked.headers["Location"]


def test_csrf_protection_and_post_only_logout(admin_app):
    """Missing/invalid CSRF fails with 400; GET logout is 405."""
    with admin_app.app_context():
        _create_admin("csrf_adm", "csrf@samarth.test", "StrongPass!2026E", "admin")

    client = admin_app.test_client()
    bad_login = client.post(
        "/admin/login/",
        data={"identifier": "csrf_adm", "password": "StrongPass!2026E"},
    )
    assert bad_login.status_code == 400

    assert _login_as(client, "csrf_adm", "StrongPass!2026E").status_code == 302
    assert client.get("/admin/logout/").status_code == 405
    bad_logout = client.post("/admin/logout/", data={})
    assert bad_logout.status_code == 400


def test_login_rate_limiting_and_account_lockout(admin_app):
    """Repeated failed logins hit IP rate limit (429) and account lockout."""
    with admin_app.app_context():
        _create_admin("lock_adm", "lock@samarth.test", "StrongPass!2026F", "admin")

    client = admin_app.test_client()
    for _ in range(4):
        res = _login_as(client, "lock_adm", "WrongPassword123")
        assert res.status_code == 401

    with admin_app.app_context():
        adm = db.session.query(Admin).filter_by(username="lock_adm").one()
        assert adm.locked_until is not None

    # Even with correct password while locked, fails with generic 401; next hit exceeds IP limit (max=5)
    locked_res = _login_as(client, "lock_adm", "StrongPass!2026F")
    assert locked_res.status_code == 401

    rate_limited = _login_as(client, "lock_adm", "StrongPass!2026F")
    assert rate_limited.status_code == 429


def test_inactivity_timeout_and_password_rotation_invalidates_other_sessions(admin_app):
    """Inactivity timeout expires sessions; password change invalidates prior sessions."""
    with admin_app.app_context():
        _create_admin("rot_adm", "rot@samarth.test", "OldStrongPass!2026", "admin")

    client_a = admin_app.test_client()
    client_b = admin_app.test_client()
    assert _login_as(client_a, "rot_adm", "OldStrongPass!2026").status_code == 302
    assert _login_as(client_b, "rot_adm", "OldStrongPass!2026").status_code == 302

    # Client A changes password -> stays logged in, while Client B's older session_version is kicked out
    prof_html = client_a.get("/admin/profile/").get_data(as_text=True)
    csrf = _extract_csrf(prof_html)
    pw_res = client_a.post(
        "/admin/profile/password/",
        data={
            "csrf_token": csrf,
            "current_password": "OldStrongPass!2026",
            "new_password": "NewStrongPass!2027",
            "confirm_password": "NewStrongPass!2027",
        },
        follow_redirects=False,
    )
    assert pw_res.status_code == 302
    assert client_a.get("/admin/").status_code == 200
    assert client_b.get("/admin/", follow_redirects=False).status_code == 302

    # Simulate expired inactivity timestamp in Client A's session
    with client_a.session_transaction() as sess:
        assert isinstance(sess.get(_ADMIN_ID_KEY), int)
        sess[_ADMIN_ACTIVE_KEY] = sess[_ADMIN_ACTIVE_KEY] - 3600

    expired_res = client_a.get("/admin/", follow_redirects=False)
    assert expired_res.status_code == 302
    assert "/admin/login/" in expired_res.headers["Location"]


# ---------------------------------------------------------------------------
# 2. RBAC Authorization & Privilege Escalation Prevention Tests
# ---------------------------------------------------------------------------


def test_unauthenticated_admin_routes_redirect_to_login(admin_app):
    """All protected admin endpoints redirect unauthenticated requests cleanly."""
    client = admin_app.test_client()
    for path in (
        "/admin/",
        "/admin/profile/",
        "/admin/access-denied/",
        "/admin/_test-probe/enquiries/",
        "/admin/_test-probe/backups/",
        "/admin/_test-probe/admins/",
    ):
        res = client.get(path, follow_redirects=False)
        assert res.status_code == 302
        assert "/admin/login/" in res.headers["Location"]


def test_rbac_role_permissions_and_direct_url_enforcement(admin_app):
    """Super Admin, Admin, Content Manager, and zero-perm roles enforce 200 vs 403 server-side."""
    with admin_app.app_context():
        _create_admin("sa_user", "sa@samarth.test", "StrongPass!2026SA", "super-admin", is_superadmin=True)
        _create_admin("ad_user", "ad@samarth.test", "StrongPass!2026AD", "admin")
        _create_admin("cm_user", "cm@samarth.test", "StrongPass!2026CM", "content-manager")

        limited_role = Role(slug="limited-viewer", name="Limited Viewer", is_system=False)
        db.session.add(limited_role)
        db.session.commit()
        _create_admin("lim_user", "lim@samarth.test", "StrongPass!2026LM", "limited-viewer")

    # Zero-permission user hits /admin/ -> 403 access denied
    c_lim = admin_app.test_client()
    assert _login_as(c_lim, "lim_user", "StrongPass!2026LM").status_code == 302
    lim_res = c_lim.get("/admin/")
    assert lim_res.status_code == 403
    assert "403 — Permission Required" in lim_res.get_data(as_text=True)

    # Content Manager: dashboard + CMS/portfolio only; 403 on enquiries, backups, admins
    c_cm = admin_app.test_client()
    assert _login_as(c_cm, "cm_user", "StrongPass!2026CM").status_code == 302
    assert c_cm.get("/admin/").status_code == 200
    assert c_cm.get("/admin/_test-probe/enquiries/").status_code == 403
    assert c_cm.get("/admin/_test-probe/backups/").status_code == 403
    assert c_cm.get("/admin/_test-probe/admins/").status_code == 403

    # Admin: dashboard, enquiries, backups; 403 on super-admin admins.manage
    c_ad = admin_app.test_client()
    assert _login_as(c_ad, "ad_user", "StrongPass!2026AD").status_code == 302
    assert c_ad.get("/admin/").status_code == 200
    assert c_ad.get("/admin/_test-probe/enquiries/").status_code == 200
    assert c_ad.get("/admin/_test-probe/backups/").status_code == 200
    assert c_ad.get("/admin/_test-probe/admins/").status_code == 403

    # Super Admin: full access across all endpoints
    c_sa = admin_app.test_client()
    assert _login_as(c_sa, "sa_user", "StrongPass!2026SA").status_code == 302
    assert c_sa.get("/admin/").status_code == 200
    assert c_sa.get("/admin/_test-probe/enquiries/").status_code == 200
    assert c_sa.get("/admin/_test-probe/backups/").status_code == 200
    assert c_sa.get("/admin/_test-probe/admins/").status_code == 200

    with admin_app.app_context():
        denied_count = db.session.query(ActivityLog).filter_by(action="access_denied").count()
        assert denied_count >= 5


def test_profile_update_prevents_role_escalation(admin_app):
    """Tampering with role or is_superadmin fields on /admin/profile/ never elevates privileges."""
    with admin_app.app_context():
        _create_admin("cm_escalate", "esc@samarth.test", "StrongPass!2026ES", "content-manager")

    client = admin_app.test_client()
    assert _login_as(client, "cm_escalate", "StrongPass!2026ES").status_code == 302
    csrf = _extract_csrf(client.get("/admin/profile/").get_data(as_text=True))

    res = client.post(
        "/admin/profile/",
        data={
            "csrf_token": csrf,
            "full_name": "Updated Content Editor",
            "is_superadmin": "true",
            "username": "hacked_root",
            "roles": "super-admin",
            "role_ids": "1",
        },
        follow_redirects=False,
    )
    assert res.status_code == 302

    with admin_app.app_context():
        adm = db.session.query(Admin).filter_by(username="cm_escalate").one()
        assert adm.full_name == "Updated Content Editor"
        assert adm.is_superadmin is False
        assert adm.username == "cm_escalate"
        assert [r.slug for r in adm.roles] == ["content-manager"]


# ---------------------------------------------------------------------------
# 3. Real-Data Dashboard, Filters, Financial Safeguard & PII Protection Tests
# ---------------------------------------------------------------------------


def test_dashboard_empty_database_zero_metrics_and_empty_states(admin_app):
    """Empty operational tables render exact 0 metrics and empty-state banners cleanly."""
    with admin_app.app_context():
        _create_admin("sa_empty", "empty@samarth.test", "StrongPass!2026EM", "super-admin", is_superadmin=True)

    client = admin_app.test_client()
    assert _login_as(client, "sa_empty", "StrongPass!2026EM").status_code == 302

    res = client.get("/admin/")
    html = res.get_data(as_text=True)
    assert res.status_code == 200
    assert "Your gallery starts here" in html
    assert "No enquiries have arrived yet." in html
    assert "Total Posts" in html
    assert "Videos" in html


def test_dashboard_recent_enquiries_and_pii_isolation(admin_app):
    """Verify recent enquiries and RBAC privacy rules on the redesigned dashboard."""
    now = datetime.now(timezone.utc)
    yesterday = now - timedelta(days=1)
    forty_days_ago = now - timedelta(days=40)

    with admin_app.app_context():
        _create_admin("sa_data", "sadata@samarth.test", "StrongPass!2026DA", "super-admin", is_superadmin=True)
        _create_admin("cm_data", "cmdata@samarth.test", "StrongPass!2026CM", "content-manager")

        # Role with enquiries.view WITHOUT customers.view -> tests partial PII hiding!
        from app.models.rbac import Permission
        enq_only_role = Role(slug="enq-only", name="Enquiry Desk", is_system=False)
        db.session.add(enq_only_role)
        for pcode in ("dashboard.view", "enquiries.view", "services.view"):
            enq_only_role.permissions.append(
                db.session.query(Permission).filter_by(code=pcode).one()
            )
        db.session.commit()
        _create_admin("desk_user", "desk@samarth.test", "StrongPass!2026DK", "enq-only")

        # Catalog seed
        cat = ServiceCategory(slug="offset-print", name_en="Offset Printing", name_mr="ऑफसेट प्रिंटिंग")
        db.session.add(cat)
        db.session.flush()

        s_active = Service(category_id=cat.id, slug="brochures", is_active=True)
        s_inactive = Service(category_id=cat.id, slug="legacy-cards", is_active=False)
        db.session.add_all([s_active, s_inactive])
        db.session.flush()
        db.session.add(
            ServiceTranslation(service_id=s_active.id, language_code="en", title="Brochures", description="Print brochures")
        )

        pcat = PortfolioCategory(slug="branding", name_en="Branding", name_mr="ब्रँडिंग")
        db.session.add(pcat)
        db.session.flush()
        p_pub = PortfolioProject(category_id=pcat.id, slug="pub-1", is_published=True)
        p_draft = PortfolioProject(category_id=pcat.id, slug="draft-1", is_published=False)
        db.session.add_all([p_pub, p_draft])

        # Customer with private contact details that must NEVER appear on dashboard
        cust = Customer(
            full_name="Aarav Deshmukh",
            phone="+919876543210",
            email="secret.client@example.org",
        )
        db.session.add(cust)
        db.session.flush()

        # Recent enquiries & old enquiry outside 30d window
        e_new = Enquiry(
            reference_number="ENQ-2026-0001",
            customer_id=cust.id,
            service_id=s_active.id,
            subject="Private Print Spec",
            description="Confidential interior layout text",
            status="New",
            created_at=yesterday,
        )
        e_done = Enquiry(
            reference_number="ENQ-2026-0002",
            customer_id=cust.id,
            service_id=s_active.id,
            subject="Completed Flyer Batch",
            description="Private flysheet details",
            status="Completed",
            created_at=forty_days_ago,
        )
        db.session.add_all([e_new, e_done])
        db.session.commit()

    # 1. Super Admin sees recent enquiry references without customer PII.
    c_sa = admin_app.test_client()
    assert _login_as(c_sa, "sa_data", "StrongPass!2026DA").status_code == 302

    html_sa = c_sa.get("/admin/").get_data(as_text=True)
    assert "Recent Enquiries" in html_sa
    assert "ENQ-2026-0001" in html_sa
    assert "ENQ-2026-0002" in html_sa
    assert "Aarav Deshmukh" not in html_sa
    assert "secret.client@example.org" not in html_sa
    assert "+919876543210" not in html_sa
    assert "Confidential interior layout text" not in html_sa

    # 2. Content Manager cannot view enquiry/customer data.
    c_cm = admin_app.test_client()
    assert _login_as(c_cm, "cm_data", "StrongPass!2026CM").status_code == 302
    html_cm = c_cm.get("/admin/").get_data(as_text=True)
    assert "Your account does not have permission to view enquiries." in html_cm
    assert "Aarav Deshmukh" not in html_cm
    assert "ENQ-2026-0001" not in html_cm

    # 3. Enquiry-only Admin WITHOUT customers.view sees refs, not customer identity.
    c_desk = admin_app.test_client()
    assert _login_as(c_desk, "desk_user", "StrongPass!2026DK").status_code == 302
    html_desk = c_desk.get("/admin/").get_data(as_text=True)
    assert "ENQ-2026-0001" in html_desk
    assert "Aarav Deshmukh" not in html_desk
    assert "secret.client@example.org" not in html_desk
