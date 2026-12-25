"""Admin account model with secure password hashing and RBAC helpers."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates
from werkzeug.security import check_password_hash, generate_password_hash

from app.extensions import db
from app.models import TimestampMixin
from app.models.validators import require_non_empty, validate_email, validate_username

if TYPE_CHECKING:
    from app.models.activity import ActivityLog
    from app.models.enquiry import Enquiry, EnquiryNote, EnquiryStatusHistory
    from app.models.rbac import Role

_MIN_ADMIN_PASSWORD_LENGTH = 12


class Admin(TimestampMixin, db.Model):
    """Authenticated administrator account (no public self-registration)."""

    __tablename__ = "admins"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(
        String(64), unique=True, nullable=False, index=True
    )
    email: Mapped[str] = mapped_column(
        String(254), unique=True, nullable=False, index=True
    )
    full_name: Mapped[str] = mapped_column(String(120), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, nullable=False, index=True
    )
    is_superadmin: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )
    session_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    failed_login_attempts: Mapped[int] = mapped_column(
        Integer, default=0, nullable=False
    )
    locked_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_login_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_login_ip: Mapped[str | None] = mapped_column(String(45), nullable=True)

    roles: Mapped[list[Role]] = relationship(
        "Role",
        secondary="admin_roles",
        back_populates="admins",
    )
    assigned_enquiries: Mapped[list[Enquiry]] = relationship(
        "Enquiry",
        back_populates="assigned_admin",
    )
    enquiry_notes: Mapped[list[EnquiryNote]] = relationship(
        "EnquiryNote",
        back_populates="admin",
    )
    enquiry_status_changes: Mapped[list[EnquiryStatusHistory]] = relationship(
        "EnquiryStatusHistory",
        back_populates="changed_by_admin",
    )
    activity_logs: Mapped[list[ActivityLog]] = relationship(
        "ActivityLog",
        back_populates="admin",
    )

    @validates("username")
    def _validate_username(self, _key: str, value: str) -> str:
        return validate_username(value)

    @validates("email")
    def _validate_email(self, _key: str, value: str) -> str:
        validated = validate_email(value, required=True)
        assert validated is not None
        return validated

    @validates("full_name")
    def _validate_full_name(self, _key: str, value: str) -> str:
        return require_non_empty(value, "Full name", max_length=120)

    def set_password(self, raw_password: str) -> None:
        """Hash and store a password using memory-hard scrypt."""
        if not isinstance(raw_password, str) or len(raw_password) < _MIN_ADMIN_PASSWORD_LENGTH:
            raise ValueError(
                f"Password must be at least {_MIN_ADMIN_PASSWORD_LENGTH} characters long."
            )
        self.password_hash = generate_password_hash(raw_password, method="scrypt")
        if self.session_version is not None:
            self.session_version += 1

    def check_password(self, raw_password: str) -> bool:
        """Verify a candidate password against the stored scrypt hash."""
        if not raw_password or not self.password_hash:
            return False
        return check_password_hash(self.password_hash, raw_password)

    def get_permissions(self) -> set[str]:
        """Collect all unique permission codes granted across active roles."""
        return {
            perm.code
            for role in self.roles
            for perm in role.permissions
        }

    def has_role(self, role_slug: str) -> bool:
        """Return True if the admin is assigned the given role slug."""
        return any(role.slug == role_slug for role in self.roles)

    def has_permission(self, permission_code: str) -> bool:
        """Return True if the admin holds the permission (or is an active Super Admin)."""
        if not self.is_active:
            return False
        if self.is_superadmin:
            return True
        return permission_code in self.get_permissions()

    def __repr__(self) -> str:
        return f"<Admin id={self.id} username={self.username!r} active={self.is_active}>"
