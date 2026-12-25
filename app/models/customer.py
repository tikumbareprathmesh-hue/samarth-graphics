"""Customer CRM record model."""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.extensions import db
from app.models import SoftDeleteMixin, TimestampMixin
from app.models.validators import (
    normalize_phone,
    require_non_empty,
    validate_email,
    validate_language_code,
)

if TYPE_CHECKING:
    from app.models.enquiry import Enquiry


class Customer(TimestampMixin, SoftDeleteMixin, db.Model):
    """Client contact record linked to enquiries.

    Phone numbers are normalized and indexed for lookup, but intentionally not
    globally unique because multiple contacts or departments may share a line.
    """

    __tablename__ = "customers"
    __table_args__ = (
        CheckConstraint(
            "preferred_language IN ('en', 'mr')",
            name="valid_preferred_language",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    full_name: Mapped[str] = mapped_column(String(140), nullable=False)
    company_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    phone: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    email: Mapped[str | None] = mapped_column(String(254), nullable=True, index=True)
    preferred_language: Mapped[str] = mapped_column(
        String(5), default="en", nullable=False
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    enquiries: Mapped[list[Enquiry]] = relationship(
        "Enquiry",
        back_populates="customer",
        passive_deletes=True,
    )

    @validates("full_name")
    def _validate_full_name(self, _key: str, value: str) -> str:
        return require_non_empty(value, "Customer full name", max_length=140)

    @validates("phone")
    def _validate_phone(self, _key: str, value: str) -> str:
        normalized = normalize_phone(value, required=True)
        assert normalized is not None
        return normalized

    @validates("email")
    def _validate_email(self, _key: str, value: str | None) -> str | None:
        return validate_email(value, required=False)

    @validates("preferred_language")
    def _validate_preferred_language(self, _key: str, value: str) -> str:
        return validate_language_code(value)

    @classmethod
    def find_existing_match(
        cls, *, phone: str | None = None, email: str | None = None
    ) -> Customer | None:
        """Locate an active matching customer by normalized email or phone."""
        normalized_email = validate_email(email, required=False)
        if normalized_email:
            match = (
                db.session.query(cls)
                .filter(cls.email == normalized_email, cls.deleted_at.is_(None))
                .first()
            )
            if match:
                return match

        normalized_phone = normalize_phone(phone, required=False)
        if normalized_phone:
            return (
                db.session.query(cls)
                .filter(cls.phone == normalized_phone, cls.deleted_at.is_(None))
                .first()
            )
        return None

    def __repr__(self) -> str:
        return f"<Customer id={self.id} full_name={self.full_name!r}>"
