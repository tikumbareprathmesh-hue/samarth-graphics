"""Admin authentication, session hardening, RBAC enforcement, and profile services."""

from __future__ import annotations

import functools
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from typing import Callable
from urllib.parse import urlsplit

from flask import current_app, g, redirect, render_template, request, session, url_for
from sqlalchemy import or_
from sqlalchemy.orm import selectinload
from werkzeug.security import check_password_hash, generate_password_hash

from app.extensions import db, db_transaction
from app.models import utc_now
from app.models.activity import ActivityLog
from app.models.admin import Admin
from app.models.rbac import Role

_DUMMY_HASH = generate_password_hash("dummy-timing-equalizer-secret", method="scrypt")
_LOGIN_LOCK = threading.Lock()
_LOGIN_BUCKETS: dict[str, deque[float]] = defaultdict(deque)

_ADMIN_ID_KEY = "_admin_id"
_ADMIN_SV_KEY = "_admin_sv"
_ADMIN_ACTIVE_KEY = "_admin_last_active"


class AuthenticationError(ValueError):
    """Raised when login credentials or account status cannot be authenticated."""


class LoginRateLimitError(ValueError):
    """Raised when repeated login attempts exceed the configured IP rate limit."""


def reset_login_rate_limiter() -> None:
    """Clear in-memory admin login rate-limit buckets (intended for testing)."""
    with _LOGIN_LOCK:
        _LOGIN_BUCKETS.clear()


def check_login_rate_limit(client_ip: str) -> None:
    """Enforce sliding-window rate limits on admin login attempts per IP."""
    max_attempts = int(current_app.config.get("ADMIN_LOGIN_RATE_LIMIT_MAX", 10))
    window_seconds = int(
        current_app.config.get("ADMIN_LOGIN_RATE_LIMIT_WINDOW_SECONDS", 300)
    )
    now = time.monotonic()
    cutoff = now - window_seconds

    with _LOGIN_LOCK:
        bucket = _LOGIN_BUCKETS[client_ip]
        while bucket and bucket[0] < cutoff:
            bucket.popleft()
        if len(bucket) >= max_attempts:
            raise LoginRateLimitError("Too many login attempts. Please try again later.")
        bucket.append(now)


def _as_utc_aware(dt: datetime | None) -> datetime | None:
    """Normalize SQLite-returned naive datetimes into UTC-aware datetimes."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def resolve_safe_admin_next(raw_next: str | None) -> str:
    """Allow post-login redirects strictly to safe relative /admin/ paths."""
    default_target = url_for("admin.dashboard")
    if not raw_next or not isinstance(raw_next, str):
        return default_target

    candidate = raw_next.strip()
    if (
        not candidate
        or "\\" in candidate
        or "@" in candidate
        or candidate.startswith("//")
        or any(ord(ch) < 32 for ch in candidate)
    ):
        return default_target

    parsed = urlsplit(candidate)
    if parsed.scheme or parsed.netloc or not parsed.path.startswith("/admin/"):
        return default_target

    if parsed.path in {"/admin/login/", "/admin/logout/"}:
        return default_target

    return f"{parsed.path}?{parsed.query}" if parsed.query else parsed.path


def authenticate_admin(
    *,
    identifier: str,
    password: str,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> Admin:
    """Authenticate an active administrator with generic errors and audit logging."""
    ip = (client_ip or "unknown")[:45]
    check_login_rate_limit(ip)

    normalized_ident = (identifier or "").strip().lower()
    generic_msg = "Invalid credentials or account unavailable."

    admin: Admin | None = None
    if normalized_ident:
        admin = (
            db.session.query(Admin)
            .options(selectinload(Admin.roles).selectinload(Role.permissions))
            .filter(
                or_(
                    Admin.username == normalized_ident,
                    Admin.email == normalized_ident,
                )
            )
            .first()
        )

    if admin is None:
        # Equalize timing so non-existent usernames cannot be enumerated via response latency
        check_password_hash(_DUMMY_HASH, password or "")
        with db_transaction() as session_db:
            session_db.add(
                ActivityLog.record(
                    action="login_failed",
                    entity_type="admin",
                    description="Failed admin login attempt for unknown identifier.",
                    details={"reason": "unknown_identifier", "identifier": normalized_ident[:64]},
                    ip_address=ip,
                    user_agent=user_agent,
                )
            )
        raise AuthenticationError(generic_msg)

    now = utc_now()
    locked_until = _as_utc_aware(admin.locked_until)
    if locked_until and locked_until > now:
        check_password_hash(_DUMMY_HASH, password or "")
        with db_transaction() as session_db:
            session_db.add(
                ActivityLog.record(
                    action="login_failed",
                    entity_type="admin",
                    entity_id=admin.id,
                    admin_id=admin.id,
                    description=f"Blocked login attempt on temporarily locked account '{admin.username}'.",
                    details={"reason": "account_locked"},
                    ip_address=ip,
                    user_agent=user_agent,
                )
            )
        raise AuthenticationError(generic_msg)

    if not admin.is_active:
        check_password_hash(_DUMMY_HASH, password or "")
        with db_transaction() as session_db:
            session_db.add(
                ActivityLog.record(
                    action="login_failed",
                    entity_type="admin",
                    entity_id=admin.id,
                    admin_id=admin.id,
                    description=f"Blocked login attempt on inactive account '{admin.username}'.",
                    details={"reason": "inactive_account"},
                    ip_address=ip,
                    user_agent=user_agent,
                )
            )
        raise AuthenticationError(generic_msg)

    if not admin.check_password(password):
        max_failures = int(current_app.config.get("ADMIN_LOCKOUT_MAX_ATTEMPTS", 5))
        lock_minutes = int(current_app.config.get("ADMIN_LOCKOUT_MINUTES", 15))
        with db_transaction() as session_db:
            admin.failed_login_attempts = (admin.failed_login_attempts or 0) + 1
            if admin.failed_login_attempts >= max_failures:
                admin.locked_until = now + timedelta(minutes=lock_minutes)
            session_db.add(
                ActivityLog.record(
                    action="login_failed",
                    entity_type="admin",
                    entity_id=admin.id,
                    admin_id=admin.id,
                    description=f"Invalid password attempt for '{admin.username}'.",
                    details={
                        "reason": "invalid_password",
                        "failed_attempts": admin.failed_login_attempts,
                    },
                    ip_address=ip,
                    user_agent=user_agent,
                )
            )
        raise AuthenticationError(generic_msg)

    with db_transaction() as session_db:
        admin.failed_login_attempts = 0
        admin.locked_until = None
        admin.last_login_at = now
        admin.last_login_ip = ip
        session_db.add(
            ActivityLog.record(
                action="login",
                entity_type="admin",
                entity_id=admin.id,
                admin_id=admin.id,
                description=f"Admin '{admin.username}' signed in successfully.",
                details={"roles": [role.slug for role in admin.roles]},
                ip_address=ip,
                user_agent=user_agent,
            )
        )

    return admin


def login_admin_session(admin: Admin) -> None:
    """Regenerate session state on login to prevent session fixation."""
    preserved_lang = session.get("lang")
    session.clear()
    if preserved_lang in ("en", "mr"):
        session["lang"] = preserved_lang
    session.permanent = True
    session[_ADMIN_ID_KEY] = admin.id
    session[_ADMIN_SV_KEY] = admin.session_version
    session[_ADMIN_ACTIVE_KEY] = int(time.time())
    session.modified = True
    g.current_admin = admin


def logout_admin_session(
    *, client_ip: str | None = None, user_agent: str | None = None
) -> None:
    """Clear authenticated admin session and record logout audit event."""
    admin = get_current_admin()
    if admin is not None:
        with db_transaction() as session_db:
            session_db.add(
                ActivityLog.record(
                    action="logout",
                    entity_type="admin",
                    entity_id=admin.id,
                    admin_id=admin.id,
                    description=f"Admin '{admin.username}' signed out.",
                    ip_address=client_ip,
                    user_agent=user_agent,
                )
            )

    preserved_lang = session.get("lang")
    session.clear()
    if preserved_lang in ("en", "mr"):
        session["lang"] = preserved_lang
    session.modified = True
    g.current_admin = None


def _clear_admin_session_keys() -> None:
    for key in (_ADMIN_ID_KEY, _ADMIN_SV_KEY, _ADMIN_ACTIVE_KEY):
        session.pop(key, None)
    g.current_admin = None


def get_current_admin() -> Admin | None:
    """Resolve and validate the currently authenticated active Admin from session."""
    if hasattr(g, "current_admin") and g.current_admin is not None:
        return g.current_admin

    admin_id = session.get(_ADMIN_ID_KEY)
    session_ver = session.get(_ADMIN_SV_KEY)
    last_active = session.get(_ADMIN_ACTIVE_KEY)

    if not isinstance(admin_id, int) or not isinstance(session_ver, int):
        return None

    timeout_seconds = int(
        current_app.config.get("ADMIN_INACTIVITY_TIMEOUT_SECONDS", 1800)
    )
    now_epoch = int(time.time())
    if not isinstance(last_active, int) or (now_epoch - last_active) > timeout_seconds:
        _clear_admin_session_keys()
        return None

    admin = (
        db.session.query(Admin)
        .options(selectinload(Admin.roles).selectinload(Role.permissions))
        .filter(Admin.id == admin_id)
        .first()
    )
    if (
        admin is None
        or not admin.is_active
        or admin.session_version != session_ver
    ):
        _clear_admin_session_keys()
        return None

    session[_ADMIN_ACTIVE_KEY] = now_epoch
    g.current_admin = admin
    return admin


def admin_login_required(view_func: Callable):
    """Require a valid authenticated admin session; redirect unauthenticated requests."""

    @functools.wraps(view_func)
    def wrapped(*args, **kwargs):
        admin = get_current_admin()
        if admin is None:
            next_target = request.full_path.rstrip("?")
            return redirect(url_for("admin.login", next=next_target))
        return view_func(*args, **kwargs)

    return wrapped


def require_permission(permission_code: str):
    """Enforce server-side RBAC authorization for an authenticated admin."""

    def decorator(view_func: Callable):
        @functools.wraps(view_func)
        def wrapped(*args, **kwargs):
            admin = get_current_admin()
            if admin is None:
                next_target = request.full_path.rstrip("?")
                return redirect(url_for("admin.login", next=next_target))

            if not admin.has_permission(permission_code):
                with db_transaction() as session_db:
                    session_db.add(
                        ActivityLog.record(
                            action="access_denied",
                            entity_type="rbac",
                            entity_id=permission_code,
                            admin_id=admin.id,
                            description=(
                                f"Admin '{admin.username}' denied access to "
                                f"'{request.path}' (requires '{permission_code}')."
                            ),
                            details={
                                "required_permission": permission_code,
                                "path": request.path,
                            },
                            ip_address=request.remote_addr,
                            user_agent=request.headers.get("User-Agent"),
                        )
                    )
                return (
                    render_template(
                        "admin/access_denied.html",
                        required_permission=permission_code,
                    ),
                    403,
                )

            return view_func(*args, **kwargs)

        return wrapped

    return decorator


def update_admin_profile(
    admin: Admin,
    *,
    full_name: str,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> Admin:
    """Update strictly safe profile display fields (never roles or privileges)."""
    cleaned_name = (full_name or "").strip()
    if len(cleaned_name) < 2:
        raise ValueError("Full name must be at least 2 characters.")

    with db_transaction() as session_db:
        old_name = admin.full_name
        admin.full_name = cleaned_name
        session_db.add(
            ActivityLog.record(
                action="update",
                entity_type="admin_profile",
                entity_id=admin.id,
                admin_id=admin.id,
                description=f"Admin '{admin.username}' updated profile display name.",
                details={"old_full_name": old_name, "new_full_name": cleaned_name},
                ip_address=client_ip,
                user_agent=user_agent,
            )
        )
    return admin


def change_admin_password(
    admin: Admin,
    *,
    current_password: str,
    new_password: str,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> Admin:
    """Verify current password, rotate scrypt hash, and refresh active session token."""
    if not admin.check_password(current_password):
        raise AuthenticationError("Current password is incorrect.")

    if new_password == current_password:
        raise ValueError("New password must differ from the current password.")

    with db_transaction() as session_db:
        admin.set_password(new_password)
        session_db.add(
            ActivityLog.record(
                action="password_change",
                entity_type="admin",
                entity_id=admin.id,
                admin_id=admin.id,
                description=f"Admin '{admin.username}' rotated account password.",
                details={"session_version": admin.session_version},
                ip_address=client_ip,
                user_agent=user_agent,
            )
        )

    # Keep current session valid while invalidating all prior/other sessions
    session[_ADMIN_SV_KEY] = admin.session_version
    session.modified = True
    return admin
