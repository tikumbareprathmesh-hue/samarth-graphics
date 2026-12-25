"""Enquiry, attachment files, internal notes, and status history models."""

from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.extensions import db
from app.models import SoftDeleteMixin, TimestampMixin, utc_now
from app.models.validators import (
    require_non_empty,
    validate_language_code,
    validate_quantity,
)

if TYPE_CHECKING:
    from app.models.admin import Admin
    from app.models.customer import Customer
    from app.models.service import Service

ENQUIRY_STATUSES: tuple[str, ...] = (
    "New",
    "Contacted",
    "Quotation Sent",
    "Approved",
    "In Progress",
    "Completed",
    "Cancelled",
)

CONTACT_PREFERENCES: tuple[str, ...] = (
    "Phone",
    "WhatsApp",
    "Email",
    "Any",
)

ENQUIRY_TYPES: tuple[str, ...] = (
    "contact",
    "quote",
)


class Enquiry(TimestampMixin, SoftDeleteMixin, db.Model):
    """Customer enquiry or quote request with lifecycle tracking."""

    __tablename__ = "enquiries"
    __table_args__ = (
        CheckConstraint(
            "quantity IS NULL OR quantity > 0",
            name="quantity_positive",
        ),
        CheckConstraint(
            "language_code IN ('en', 'mr')",
            name="valid_language_code",
        ),
        CheckConstraint(
            "contact_preference IN ('Phone', 'WhatsApp', 'Email', 'Any')",
            name="valid_contact_preference",
        ),
        CheckConstraint(
            "status IN ('New', 'Contacted', 'Quotation Sent', 'Approved', "
            "'In Progress', 'Completed', 'Cancelled')",
            name="valid_status",
        ),
        CheckConstraint(
            "enquiry_type IN ('contact', 'quote')",
            name="valid_enquiry_type",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    reference_number: Mapped[str] = mapped_column(
        String(40), unique=True, nullable=False, index=True
    )
    enquiry_type: Mapped[str] = mapped_column(
        String(20), default="contact", server_default="contact", nullable=False, index=True
    )
    customer_id: Mapped[int] = mapped_column(
        ForeignKey("customers.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    service_id: Mapped[int | None] = mapped_column(
        ForeignKey("services.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    assigned_admin_id: Mapped[int | None] = mapped_column(
        ForeignKey("admins.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    language_code: Mapped[str] = mapped_column(
        String(5), default="en", nullable=False
    )
    subject: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    quantity: Mapped[int | None] = mapped_column(Integer, nullable=True)
    dimensions: Mapped[str | None] = mapped_column(String(120), nullable=True)
    deadline: Mapped[date | None] = mapped_column(Date, nullable=True)
    contact_preference: Mapped[str] = mapped_column(
        String(30), default="WhatsApp", nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(30), default="New", nullable=False, index=True
    )

    customer: Mapped[Customer] = relationship(
        "Customer",
        back_populates="enquiries",
    )
    service: Mapped[Service | None] = relationship(
        "Service",
        back_populates="enquiries",
    )
    assigned_admin: Mapped[Admin | None] = relationship(
        "Admin",
        back_populates="assigned_enquiries",
    )
    files: Mapped[list[EnquiryFile]] = relationship(
        "EnquiryFile",
        back_populates="enquiry",
        cascade="all, delete-orphan",
    )
    notes: Mapped[list[EnquiryNote]] = relationship(
        "EnquiryNote",
        back_populates="enquiry",
        cascade="all, delete-orphan",
        order_by="EnquiryNote.created_at.desc()",
    )
    status_history: Mapped[list[EnquiryStatusHistory]] = relationship(
        "EnquiryStatusHistory",
        back_populates="enquiry",
        cascade="all, delete-orphan",
        order_by="EnquiryStatusHistory.changed_at.asc(), EnquiryStatusHistory.id.asc()",
    )

    def __init__(self, **kwargs) -> None:
        kwargs.setdefault("enquiry_type", "contact")
        kwargs.setdefault("language_code", "en")
        kwargs.setdefault("contact_preference", "WhatsApp")
        kwargs.setdefault("status", "New")
        super().__init__(**kwargs)

    @validates("enquiry_type")
    def _validate_enquiry_type(self, _key: str, value: str) -> str:
        cleaned = require_non_empty(value, "Enquiry type", max_length=20).lower()
        if cleaned not in ENQUIRY_TYPES:
            raise ValueError(
                f"Enquiry type must be one of: {', '.join(ENQUIRY_TYPES)}."
            )
        return cleaned

    @validates("reference_number")
    def _validate_reference_number(self, _key: str, value: str) -> str:
        return require_non_empty(value, "Reference number", max_length=40).upper()

    @validates("language_code")
    def _validate_language_code(self, _key: str, value: str) -> str:
        return validate_language_code(value)

    @validates("subject")
    def _validate_subject(self, _key: str, value: str) -> str:
        return require_non_empty(value, "Enquiry subject", max_length=200)

    @validates("description")
    def _validate_description(self, _key: str, value: str) -> str:
        return require_non_empty(value, "Enquiry description")

    @validates("quantity")
    def _validate_quantity(self, _key: str, value) -> int | None:
        validated = validate_quantity(
            value, "Quantity", allow_decimal=False, allow_null=True
        )
        assert validated is None or isinstance(validated, int)
        return validated

    @validates("contact_preference")
    def _validate_contact_preference(self, _key: str, value: str) -> str:
        cleaned = require_non_empty(value, "Contact preference", max_length=30)
        if cleaned not in CONTACT_PREFERENCES:
            raise ValueError(
                f"Contact preference must be one of: {', '.join(CONTACT_PREFERENCES)}."
            )
        return cleaned

    @validates("status")
    def _validate_status(self, _key: str, value: str) -> str:
        cleaned = require_non_empty(value, "Enquiry status", max_length=30)
        if cleaned not in ENQUIRY_STATUSES:
            raise ValueError(
                f"Enquiry status must be one of: {', '.join(ENQUIRY_STATUSES)}."
            )
        return cleaned

    def record_initial_status(self, remarks: str | None = None) -> EnquiryStatusHistory:
        """Record the initial status history entry for a newly created enquiry."""
        entry = EnquiryStatusHistory(
            enquiry=self,
            old_status=None,
            new_status=self.status,
            remarks=remarks or "Enquiry created.",
        )
        return entry

    def change_status(
        self,
        new_status: str,
        *,
        changed_by_admin_id: int | None = None,
        remarks: str | None = None,
    ) -> EnquiryStatusHistory:
        """Transition enquiry status and append an immutable audit history record."""
        validated = self._validate_status("status", new_status)
        previous = self.status
        self.status = validated
        entry = EnquiryStatusHistory(
            enquiry=self,
            changed_by_admin_id=changed_by_admin_id,
            old_status=previous,
            new_status=validated,
            remarks=remarks,
        )
        return entry

    def __repr__(self) -> str:
        return (
            f"<Enquiry id={self.id} ref={self.reference_number!r} "
            f"status={self.status!r}>"
        )


class EnquiryFile(TimestampMixin, db.Model):
    """Reference image or document uploaded alongside an enquiry."""

    __tablename__ = "enquiry_files"
    __table_args__ = (
        CheckConstraint("file_size_bytes > 0", name="file_size_positive"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    enquiry_id: Mapped[int] = mapped_column(
        ForeignKey("enquiries.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    stored_filename: Mapped[str] = mapped_column(
        String(255), unique=True, nullable=False
    )
    file_path: Mapped[str] = mapped_column(String(500), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(120), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256_checksum: Mapped[str | None] = mapped_column(String(64), nullable=True)

    enquiry: Mapped[Enquiry] = relationship(
        "Enquiry",
        back_populates="files",
    )

    @validates("original_filename", "stored_filename")
    def _validate_filename(self, _key: str, value: str) -> str:
        return require_non_empty(value, "Filename", max_length=255)

    @validates("file_path")
    def _validate_file_path(self, _key: str, value: str) -> str:
        return require_non_empty(value, "File path", max_length=500)

    @validates("file_size_bytes")
    def _validate_file_size(self, _key: str, value: int) -> int:
        if value is None or int(value) <= 0:
            raise ValueError("File size must be positive.")
        return int(value)

    def __repr__(self) -> str:
        return f"<EnquiryFile id={self.id} stored={self.stored_filename!r}>"


class EnquiryNote(TimestampMixin, db.Model):
    """Internal admin note attached to a customer enquiry."""

    __tablename__ = "enquiry_notes"

    id: Mapped[int] = mapped_column(primary_key=True)
    enquiry_id: Mapped[int] = mapped_column(
        ForeignKey("enquiries.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    admin_id: Mapped[int | None] = mapped_column(
        ForeignKey("admins.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    note: Mapped[str] = mapped_column(Text, nullable=False)
    is_internal: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    enquiry: Mapped[Enquiry] = relationship(
        "Enquiry",
        back_populates="notes",
    )
    admin: Mapped[Admin | None] = relationship(
        "Admin",
        back_populates="enquiry_notes",
    )

    @validates("note")
    def _validate_note(self, _key: str, value: str) -> str:
        return require_non_empty(value, "Enquiry note")

    def __repr__(self) -> str:
        return f"<EnquiryNote id={self.id} enquiry_id={self.enquiry_id}>"


class EnquiryStatusHistory(db.Model):
    """Immutable audit trail of status transitions for each enquiry."""

    __tablename__ = "enquiry_status_history"

    id: Mapped[int] = mapped_column(primary_key=True)
    enquiry_id: Mapped[int] = mapped_column(
        ForeignKey("enquiries.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    changed_by_admin_id: Mapped[int | None] = mapped_column(
        ForeignKey("admins.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    old_status: Mapped[str | None] = mapped_column(String(30), nullable=True)
    new_status: Mapped[str] = mapped_column(String(30), nullable=False)
    remarks: Mapped[str | None] = mapped_column(String(500), nullable=True)
    changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
        index=True,
    )

    enquiry: Mapped[Enquiry] = relationship(
        "Enquiry",
        back_populates="status_history",
    )
    changed_by_admin: Mapped[Admin | None] = relationship(
        "Admin",
        back_populates="enquiry_status_changes",
    )

    @validates("new_status")
    def _validate_new_status(self, _key: str, value: str) -> str:
        cleaned = require_non_empty(value, "New status", max_length=30)
        if cleaned not in ENQUIRY_STATUSES:
            raise ValueError(
                f"Enquiry status must be one of: {', '.join(ENQUIRY_STATUSES)}."
            )
        return cleaned

    def __repr__(self) -> str:
        return (
            f"<EnquiryStatusHistory enquiry_id={self.enquiry_id} "
            f"{self.old_status!r}->{self.new_status!r}>"
        )
