"""Role-Based Access Control (RBAC) models and association tables."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.extensions import db
from app.models import TimestampMixin, utc_now
from app.models.validators import require_non_empty, validate_slug

if TYPE_CHECKING:
    from app.models.admin import Admin


class AdminRole(db.Model):
    """Association table linking admins to assigned RBAC roles."""

    __tablename__ = "admin_roles"

    admin_id: Mapped[int] = mapped_column(
        ForeignKey("admins.id", ondelete="CASCADE"),
        primary_key=True,
    )
    role_id: Mapped[int] = mapped_column(
        ForeignKey("roles.id", ondelete="CASCADE"),
        primary_key=True,
    )
    assigned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )


class RolePermission(db.Model):
    """Association table linking roles to granted permissions."""

    __tablename__ = "role_permissions"

    role_id: Mapped[int] = mapped_column(
        ForeignKey("roles.id", ondelete="CASCADE"),
        primary_key=True,
    )
    permission_id: Mapped[int] = mapped_column(
        ForeignKey("permissions.id", ondelete="CASCADE"),
        primary_key=True,
    )
    granted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )


class Role(TimestampMixin, db.Model):
    """RBAC role grouping permissions for admin users."""

    __tablename__ = "roles"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    slug: Mapped[str] = mapped_column(
        String(80), unique=True, nullable=False, index=True
    )
    description: Mapped[str | None] = mapped_column(String(255), nullable=True)
    is_system: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    admins: Mapped[list[Admin]] = relationship(
        "Admin",
        secondary="admin_roles",
        back_populates="roles",
    )
    permissions: Mapped[list[Permission]] = relationship(
        "Permission",
        secondary="role_permissions",
        back_populates="roles",
    )

    @validates("name")
    def _validate_name(self, _key: str, value: str) -> str:
        return require_non_empty(value, "Role name", max_length=80)

    @validates("slug")
    def _validate_slug(self, _key: str, value: str) -> str:
        return validate_slug(value, "Role slug")

    def has_permission(self, permission_code: str) -> bool:
        """Return True if this role includes the specified permission code."""
        return any(perm.code == permission_code for perm in self.permissions)

    def __repr__(self) -> str:
        return f"<Role id={self.id} slug={self.slug!r}>"


class Permission(TimestampMixin, db.Model):
    """Granular authorization permission attached to roles."""

    __tablename__ = "permissions"
    __table_args__ = (
        UniqueConstraint("module", "code", name="uq_permissions_module_code"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(
        String(100), unique=True, nullable=False, index=True
    )
    module: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(String(255), nullable=True)

    roles: Mapped[list[Role]] = relationship(
        "Role",
        secondary="role_permissions",
        back_populates="permissions",
    )

    @validates("code")
    def _validate_code(self, _key: str, value: str) -> str:
        return require_non_empty(value, "Permission code", max_length=100).lower()

    @validates("module")
    def _validate_module(self, _key: str, value: str) -> str:
        return require_non_empty(value, "Permission module", max_length=60).lower()

    @validates("name")
    def _validate_name(self, _key: str, value: str) -> str:
        return require_non_empty(value, "Permission name", max_length=120)

    def __repr__(self) -> str:
        return f"<Permission id={self.id} code={self.code!r}>"
