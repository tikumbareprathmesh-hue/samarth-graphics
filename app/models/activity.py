"""Immutable admin and system activity audit log model."""

from __future__ import annotations

import json
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.extensions import db
from app.models import utc_now
from app.models.validators import require_non_empty

if TYPE_CHECKING:
    from app.models.admin import Admin

_SENSITIVE_DETAIL_KEYS = frozenset(
    {
        "password",
        "password_hash",
        "secret",
        "secret_key",
        "token",
        "csrf_token",
        "session",
        "session_id",
        "authorization",
        "cookie",
    }
)


def sanitize_audit_details(details: dict[str, Any] | None) -> str | None:
    """Serialize structured audit details while scrubbing sensitive keys."""
    if not details:
        return None

    def _scrub(obj: Any) -> Any:
        if isinstance(obj, dict):
            cleaned: dict[str, Any] = {}
            for key, val in obj.items():
                key_lower = str(key).lower()
                if key_lower in _SENSITIVE_DETAIL_KEYS or any(
                    marker in key_lower for marker in ("password", "secret", "token")
                ):
                    cleaned[key] = "[REDACTED]"
                else:
                    cleaned[key] = _scrub(val)
            return cleaned
        if isinstance(obj, list):
            return [_scrub(item) for item in obj]
        return obj

    return json.dumps(_scrub(details), ensure_ascii=False, default=str)


class ActivityLog(db.Model):
    """Audit trail recording admin operations, logins, and state transitions."""

    __tablename__ = "activity_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    admin_id: Mapped[int | None] = mapped_column(
        ForeignKey("admins.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    action: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    entity_type: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    entity_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    description: Mapped[str] = mapped_column(String(500), nullable=False)
    details_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    ip_address: Mapped[str | None] = mapped_column(String(45), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
        index=True,
    )

    admin: Mapped[Admin | None] = relationship(
        "Admin",
        back_populates="activity_logs",
    )

    @validates("action")
    def _validate_action(self, _key: str, value: str) -> str:
        return require_non_empty(value, "Activity action", max_length=60).lower()

    @validates("entity_type")
    def _validate_entity_type(self, _key: str, value: str) -> str:
        return require_non_empty(value, "Entity type", max_length=80).lower()

    @validates("description")
    def _validate_description(self, _key: str, value: str) -> str:
        return require_non_empty(value, "Activity description", max_length=500)

    @classmethod
    def record(
        cls,
        *,
        action: str,
        entity_type: str,
        description: str,
        admin_id: int | None = None,
        entity_id: int | str | None = None,
        details: dict[str, Any] | None = None,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> ActivityLog:
        """Construct an activity log entry with automatic sensitive-key redaction."""
        return cls(
            admin_id=admin_id,
            action=action,
            entity_type=entity_type,
            entity_id=str(entity_id) if entity_id is not None else None,
            description=description,
            details_json=sanitize_audit_details(details),
            ip_address=ip_address[:45] if ip_address else None,
            user_agent=user_agent[:255] if user_agent else None,
        )

    def __repr__(self) -> str:
        return (
            f"<ActivityLog id={self.id} action={self.action!r} "
            f"entity={self.entity_type!r}>"
        )
