"""Admin Enquiry CRM, controlled status workflow, internal notes, Customer Directory, and private file resolution."""

from __future__ import annotations

import math
import re
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any

from flask import current_app
from sqlalchemy import func, or_
from sqlalchemy.orm import joinedload, selectinload
from werkzeug.utils import secure_filename

from app.extensions import db, db_transaction
from app.models.activity import ActivityLog
from app.models.admin import Admin
from app.models.customer import Customer
from app.models.enquiry import (
    ENQUIRY_STATUSES,
    ENQUIRY_TYPES,
    Enquiry,
    EnquiryFile,
    EnquiryNote,
    EnquiryStatusHistory,
)
from app.models.service import Service
from app.models.validators import (
    normalize_phone,
    require_non_empty,
    validate_email,
    validate_language_code,
)
from app.services.public_catalog import PaginationInfo

ALLOWED_ENQUIRY_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "New": ("Contacted", "Quotation Sent", "Approved", "In Progress", "Cancelled"),
    "Contacted": ("Quotation Sent", "Approved", "In Progress", "Completed", "Cancelled"),
    "Quotation Sent": ("Approved", "In Progress", "Contacted", "Completed", "Cancelled"),
    "Approved": ("In Progress", "Quotation Sent", "Completed", "Cancelled"),
    "In Progress": ("Contacted", "Quotation Sent", "Approved", "Completed", "Cancelled"),
    "Completed": ("In Progress",),
    "Cancelled": ("New",),
}

_SAFE_DOWNLOAD_MIMES: dict[str, str] = {
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
    "pdf": "application/pdf",
}
_SAFE_STORED_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}\.(?:jpg|jpeg|png|webp|pdf)$")


class CrmValidationError(ValueError):
    """Raised when CRM form input or lifecycle transition violates business rules."""

    def __init__(self, field: str | None, message: str) -> None:
        self.field = field
        super().__init__(message)


class CrmPermissionError(PermissionError):
    """Raised when an operation violates note authorship/ownership permissions."""


class CrmNotFoundError(LookupError):
    """Raised when an enquiry, customer, note, or attachment is missing."""


def get_allowed_next_statuses(current_status: str) -> tuple[str, ...]:
    """Return permitted next status targets from `current_status`."""
    return ALLOWED_ENQUIRY_TRANSITIONS.get(current_status, ())


def _audit(
    *,
    admin: Admin | None,
    action: str,
    entity_type: str,
    entity_id: int | str | None,
    description: str,
    details: dict[str, Any] | None = None,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> None:
    db.session.add(
        ActivityLog.record(
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            admin_id=admin.id if admin else None,
            description=description,
            details=details,
            ip_address=client_ip,
            user_agent=user_agent,
        )
    )


def _paginate(query, page: int = 1, per_page: int = 15) -> tuple[list[Any], PaginationInfo]:
    safe_per_page = max(1, min(50, int(per_page or 15)))
    safe_page = max(1, int(page or 1))
    total = query.count()
    pages = max(1, math.ceil(total / safe_per_page)) if total else 1
    if safe_page > pages:
        safe_page = pages

    rows = (
        query.offset((safe_page - 1) * safe_per_page)
        .limit(safe_per_page)
        .all()
    )
    return rows, PaginationInfo(
        page=safe_page,
        per_page=safe_per_page,
        total=total,
        pages=pages,
        has_prev=safe_page > 1,
        has_next=safe_page < pages,
        prev_page=safe_page - 1 if safe_page > 1 else None,
        next_page=safe_page + 1 if safe_page < pages else None,
    )


# =====================================================================
# Enquiry CRM Listing, Filtering, Detail, Status & Assignment
# =====================================================================


def list_enquiries_admin(
    *,
    viewer: Admin,
    search: str | None = None,
    enquiry_type: str = "all",
    status: str = "all",
    assigned: str = "all",
    date_from: date | None = None,
    date_to: date | None = None,
    sort_by: str = "newest",
    page: int = 1,
    per_page: int = 15,
) -> tuple[list[dict[str, Any]], PaginationInfo]:
    """Filter, sort, and paginate non-deleted customer enquiries cleanly."""
    can_customers = viewer.has_permission("customers.view")

    query = (
        db.session.query(Enquiry)
        .join(Customer, Enquiry.customer_id == Customer.id)
        .options(
            joinedload(Enquiry.customer),
            joinedload(Enquiry.service).selectinload(Service.translations),
            joinedload(Enquiry.assigned_admin),
        )
        .filter(Enquiry.deleted_at.is_(None))
    )

    if enquiry_type in ENQUIRY_TYPES:
        query = query.filter(Enquiry.enquiry_type == enquiry_type)
    if status in ENQUIRY_STATUSES:
        query = query.filter(Enquiry.status == status)

    if assigned == "unassigned":
        query = query.filter(Enquiry.assigned_admin_id.is_(None))
    elif assigned == "mine":
        query = query.filter(Enquiry.assigned_admin_id == viewer.id)
    elif assigned not in ("", "all"):
        try:
            assigned_id = int(assigned)
            query = query.filter(Enquiry.assigned_admin_id == assigned_id)
        except ValueError:
            pass

    if date_from is not None:
        start_dt = datetime.combine(date_from, time.min, tzinfo=timezone.utc)
        query = query.filter(Enquiry.created_at >= start_dt)
    if date_to is not None:
        end_dt = datetime.combine(
            date_to + timedelta(days=1), time.min, tzinfo=timezone.utc
        )
        query = query.filter(Enquiry.created_at < end_dt)

    if search and search.strip():
        term = f"%{search.strip()}%"
        conditions = [
            Enquiry.reference_number.ilike(term),
            Enquiry.subject.ilike(term),
        ]
        # Avoid leaking customer emails/phones via search inference when viewer lacks customers.view
        if can_customers:
            conditions.extend(
                [
                    Customer.full_name.ilike(term),
                    Customer.email.ilike(term),
                    Customer.phone.ilike(term),
                ]
            )
        query = query.filter(or_(*conditions))

    sort_map = {
        "oldest": (Enquiry.created_at.asc(), Enquiry.id.asc()),
        "updated": (Enquiry.updated_at.desc(), Enquiry.id.desc()),
        "newest": (Enquiry.created_at.desc(), Enquiry.id.desc()),
    }
    query = query.order_by(*sort_map.get(sort_by, sort_map["newest"]))

    items, pagination = _paginate(query, page=page, per_page=per_page)
    enquiry_ids = [item.id for item in items]

    file_counts: dict[int, int] = {}
    note_counts: dict[int, int] = {}
    if enquiry_ids:
        for eid, cnt in (
            db.session.query(EnquiryFile.enquiry_id, func.count(EnquiryFile.id))
            .filter(EnquiryFile.enquiry_id.in_(enquiry_ids))
            .group_by(EnquiryFile.enquiry_id)
            .all()
        ):
            file_counts[int(eid)] = int(cnt)
        for eid, cnt in (
            db.session.query(EnquiryNote.enquiry_id, func.count(EnquiryNote.id))
            .filter(EnquiryNote.enquiry_id.in_(enquiry_ids))
            .group_by(EnquiryNote.enquiry_id)
            .all()
        ):
            note_counts[int(eid)] = int(cnt)

    rows: list[dict[str, Any]] = []
    for enq in items:
        service_title = None
        if enq.service is not None:
            tr = enq.service.get_translation("en", fallback="mr")
            service_title = tr.title if tr else enq.service.slug

        rows.append(
            {
                "enquiry": enq,
                "service_title": service_title,
                "file_count": file_counts.get(enq.id, 0),
                "note_count": note_counts.get(enq.id, 0),
                "customer_name": enq.customer.full_name if can_customers else None,
                "customer_phone": enq.customer.phone if can_customers else None,
                "customer_email": enq.customer.email if can_customers else None,
            }
        )

    return rows, pagination


def get_active_assignable_admins() -> list[Admin]:
    """Return active administrator accounts available for CRM assignment."""
    return (
        db.session.query(Admin)
        .filter(Admin.is_active.is_(True))
        .order_by(Admin.full_name.asc(), Admin.username.asc())
        .all()
    )


def get_enquiry_detail_or_404(enquiry_id: int) -> Enquiry:
    """Load an active enquiry with related customer, files, notes, and history."""
    enquiry = (
        db.session.query(Enquiry)
        .options(
            joinedload(Enquiry.customer),
            joinedload(Enquiry.service).selectinload(Service.translations),
            joinedload(Enquiry.assigned_admin),
            selectinload(Enquiry.files),
            selectinload(Enquiry.notes).joinedload(EnquiryNote.admin),
            selectinload(Enquiry.status_history).joinedload(
                EnquiryStatusHistory.changed_by_admin
            ),
        )
        .filter(Enquiry.id == enquiry_id, Enquiry.deleted_at.is_(None))
        .first()
    )
    if enquiry is None:
        raise CrmNotFoundError("Enquiry not found.")
    return enquiry


def get_enquiry_activity_entries(enquiry: Enquiry) -> list[ActivityLog]:
    """Fetch bounded non-sensitive ActivityLog entries related to an enquiry."""
    id_str = str(enquiry.id)
    file_ids = [str(f.id) for f in enquiry.files]
    note_ids = [str(n.id) for n in enquiry.notes]

    clauses = [
        (ActivityLog.entity_type == "enquiry") & (ActivityLog.entity_id == id_str)
    ]
    if file_ids:
        clauses.append(
            (ActivityLog.entity_type == "enquiry_file")
            & (ActivityLog.entity_id.in_(file_ids))
        )
    if note_ids:
        clauses.append(
            (ActivityLog.entity_type == "enquiry_note")
            & (ActivityLog.entity_id.in_(note_ids))
        )

    return (
        db.session.query(ActivityLog)
        .options(joinedload(ActivityLog.admin))
        .filter(or_(*clauses))
        .order_by(ActivityLog.created_at.desc(), ActivityLog.id.desc())
        .limit(25)
        .all()
    )


def record_enquiry_viewed(
    enquiry: Enquiry,
    *,
    admin: Admin,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> None:
    """Log structural view event without recording enquiry content or customer PII."""
    with db_transaction():
        _audit(
            admin=admin,
            action="view",
            entity_type="enquiry",
            entity_id=enquiry.id,
            description=f"Viewed enquiry '{enquiry.reference_number}'.",
            details={"reference_number": enquiry.reference_number},
            client_ip=client_ip,
            user_agent=user_agent,
        )


def transition_enquiry_status(
    enquiry: Enquiry,
    *,
    new_status: str,
    remarks: str | None = None,
    admin: Admin,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> EnquiryStatusHistory:
    """Validate lifecycle transition, prevent duplicate history entries, and commit."""
    cleaned_status = (new_status or "").strip()
    if cleaned_status not in ENQUIRY_STATUSES:
        raise CrmValidationError(
            "new_status",
            f"Invalid enquiry status '{cleaned_status}'.",
        )

    if cleaned_status == enquiry.status:
        raise CrmValidationError(
            "new_status",
            f"Enquiry is already marked '{cleaned_status}'.",
        )

    allowed = ALLOWED_ENQUIRY_TRANSITIONS.get(enquiry.status, ())
    if cleaned_status not in allowed:
        raise CrmValidationError(
            "new_status",
            f"Status cannot transition directly from '{enquiry.status}' to '{cleaned_status}'.",
        )

    clean_remarks = (remarks or "").strip() or None
    if clean_remarks and len(clean_remarks) > 500:
        raise CrmValidationError(
            "remarks", "Status remarks cannot exceed 500 characters."
        )

    old_status = enquiry.status
    with db_transaction():
        entry = enquiry.change_status(
            cleaned_status,
            changed_by_admin_id=admin.id,
            remarks=clean_remarks,
        )
        db.session.add(entry)
        db.session.flush()
        _audit(
            admin=admin,
            action="status_change",
            entity_type="enquiry",
            entity_id=enquiry.id,
            description=(
                f"Changed status of enquiry '{enquiry.reference_number}' "
                f"from '{old_status}' to '{cleaned_status}'."
            ),
            details={
                "reference_number": enquiry.reference_number,
                "old_status": old_status,
                "new_status": cleaned_status,
                "has_remarks": bool(clean_remarks),
            },
            client_ip=client_ip,
            user_agent=user_agent,
        )
    return entry


def assign_enquiry_admin(
    enquiry: Enquiry,
    *,
    assigned_admin_id: int | None,
    admin: Admin,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> Enquiry:
    """Assign an enquiry to an active admin account or clear assignment."""
    target_admin: Admin | None = None
    if assigned_admin_id:
        target_admin = (
            db.session.query(Admin)
            .filter(Admin.id == assigned_admin_id, Admin.is_active.is_(True))
            .first()
        )
        if target_admin is None:
            raise CrmValidationError(
                "assigned_admin_id", "Selected assignee is not an active admin."
            )

    prev_id = enquiry.assigned_admin_id
    next_id = target_admin.id if target_admin else None
    if prev_id == next_id:
        return enquiry

    with db_transaction():
        enquiry.assigned_admin_id = next_id
        _audit(
            admin=admin,
            action="assign",
            entity_type="enquiry",
            entity_id=enquiry.id,
            description=(
                f"Assigned enquiry '{enquiry.reference_number}' to '{target_admin.username}'."
                if target_admin
                else f"Cleared assignment on enquiry '{enquiry.reference_number}'."
            ),
            details={
                "reference_number": enquiry.reference_number,
                "assigned_admin_id": next_id,
            },
            client_ip=client_ip,
            user_agent=user_agent,
        )
    return enquiry


# =====================================================================
# Internal Enquiry Notes
# =====================================================================


def add_enquiry_note(
    enquiry: Enquiry,
    *,
    note_text: str,
    admin: Admin,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> EnquiryNote:
    """Create a strictly internal staff note on an enquiry."""
    cleaned = require_non_empty(note_text, "Internal note", max_length=4000)
    with db_transaction():
        note = EnquiryNote(
            enquiry_id=enquiry.id,
            admin_id=admin.id,
            note=cleaned,
            is_internal=True,
        )
        db.session.add(note)
        db.session.flush()
        _audit(
            admin=admin,
            action="create",
            entity_type="enquiry_note",
            entity_id=note.id,
            description=f"Added internal note #{note.id} to enquiry '{enquiry.reference_number}'.",
            details={"enquiry_id": enquiry.id, "reference_number": enquiry.reference_number},
            client_ip=client_ip,
            user_agent=user_agent,
        )
    return note


def _get_authorized_note_or_404(
    enquiry: Enquiry, note_id: int, *, actor: Admin
) -> EnquiryNote:
    note = (
        db.session.query(EnquiryNote)
        .filter(EnquiryNote.id == note_id, EnquiryNote.enquiry_id == enquiry.id)
        .first()
    )
    if note is None:
        raise CrmNotFoundError("Enquiry note not found.")
    if not actor.is_superadmin and note.admin_id != actor.id:
        raise CrmPermissionError(
            "Only the note author or a Super Admin may edit or remove an internal note."
        )
    return note


def update_enquiry_note(
    enquiry: Enquiry,
    note_id: int,
    *,
    note_text: str,
    admin: Admin,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> EnquiryNote:
    note = _get_authorized_note_or_404(enquiry, note_id, actor=admin)
    cleaned = require_non_empty(note_text, "Internal note", max_length=4000)
    with db_transaction():
        note.note = cleaned
        _audit(
            admin=admin,
            action="update",
            entity_type="enquiry_note",
            entity_id=note.id,
            description=f"Updated internal note #{note.id} on enquiry '{enquiry.reference_number}'.",
            details={"enquiry_id": enquiry.id, "reference_number": enquiry.reference_number},
            client_ip=client_ip,
            user_agent=user_agent,
        )
    return note


def delete_enquiry_note(
    enquiry: Enquiry,
    note_id: int,
    *,
    admin: Admin,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> None:
    note = _get_authorized_note_or_404(enquiry, note_id, actor=admin)
    with db_transaction():
        db.session.delete(note)
        _audit(
            admin=admin,
            action="delete",
            entity_type="enquiry_note",
            entity_id=note_id,
            description=f"Deleted internal note #{note_id} from enquiry '{enquiry.reference_number}'.",
            details={"enquiry_id": enquiry.id, "reference_number": enquiry.reference_number},
            client_ip=client_ip,
            user_agent=user_agent,
        )


# =====================================================================
# Secure Private Attachment Resolution
# =====================================================================


def resolve_enquiry_attachment_for_download(
    enquiry_id: int,
    file_id: int,
    *,
    admin: Admin,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> tuple[Enquiry, EnquiryFile, Path, str, str]:
    """Verify ownership, enforce path safety inside private UPLOAD_FOLDER, and log download."""
    enquiry = (
        db.session.query(Enquiry)
        .filter(Enquiry.id == enquiry_id, Enquiry.deleted_at.is_(None))
        .first()
    )
    if enquiry is None:
        raise CrmNotFoundError("Enquiry not found.")

    attachment = (
        db.session.query(EnquiryFile)
        .filter(EnquiryFile.id == file_id, EnquiryFile.enquiry_id == enquiry.id)
        .first()
    )
    if attachment is None:
        raise CrmNotFoundError("Attachment not found on this enquiry.")

    raw_rel = (attachment.file_path or "").strip()
    if (
        not raw_rel
        or "\\" in raw_rel
        or ".." in raw_rel
        or "\x00" in raw_rel
        or raw_rel.startswith("/")
        or not raw_rel.startswith("enquiries/")
    ):
        raise CrmNotFoundError("Attachment path failed integrity validation.")

    stored_rel = raw_rel[len("enquiries/") :]
    if "/" in stored_rel or not _SAFE_STORED_NAME_RE.match(stored_rel):
        raise CrmNotFoundError("Attachment stored filename is not permitted.")

    upload_root = Path(current_app.config["UPLOAD_FOLDER"]).resolve()
    enquiries_dir = (upload_root / "enquiries").resolve()
    if not enquiries_dir.is_relative_to(upload_root):
        raise CrmNotFoundError("Invalid storage root.")

    resolved_target = (enquiries_dir / stored_rel).resolve()
    if not resolved_target.is_relative_to(enquiries_dir) or not resolved_target.is_file():
        raise CrmNotFoundError("Attachment file is missing from private storage.")

    ext = stored_rel.rsplit(".", 1)[1].lower()
    safe_mime = _SAFE_DOWNLOAD_MIMES.get(ext, "application/octet-stream")
    safe_download_name = secure_filename(attachment.original_filename) or stored_rel

    with db_transaction():
        _audit(
            admin=admin,
            action="download_file",
            entity_type="enquiry_file",
            entity_id=attachment.id,
            description=(
                f"Downloaded attachment #{attachment.id} for enquiry '{enquiry.reference_number}'."
            ),
            details={
                "enquiry_id": enquiry.id,
                "reference_number": enquiry.reference_number,
                "stored_filename": attachment.stored_filename,
            },
            client_ip=client_ip,
            user_agent=user_agent,
        )

    return enquiry, attachment, resolved_target, safe_mime, safe_download_name


# =====================================================================
# Customer Directory & Profile Management
# =====================================================================


def list_customers_admin(
    *,
    search: str | None = None,
    sort_by: str = "latest",
    page: int = 1,
    per_page: int = 15,
) -> tuple[list[dict[str, Any]], PaginationInfo]:
    """List non-deleted customers with server-side search and aggregated enquiry stats."""
    enq_stats_sq = (
        db.session.query(
            Enquiry.customer_id.label("cid"),
            func.count(Enquiry.id).label("enquiry_count"),
            func.min(Enquiry.created_at).label("first_enquiry_at"),
            func.max(Enquiry.created_at).label("latest_enquiry_at"),
        )
        .filter(Enquiry.deleted_at.is_(None))
        .group_by(Enquiry.customer_id)
        .subquery()
    )

    query = (
        db.session.query(
            Customer,
            func.coalesce(enq_stats_sq.c.enquiry_count, 0).label("enquiry_count"),
            enq_stats_sq.c.first_enquiry_at.label("first_enquiry_at"),
            enq_stats_sq.c.latest_enquiry_at.label("latest_enquiry_at"),
        )
        .outerjoin(enq_stats_sq, Customer.id == enq_stats_sq.c.cid)
        .filter(Customer.deleted_at.is_(None))
    )

    if search and search.strip():
        raw_q = search.strip()
        term = f"%{raw_q}%"
        digits_only = re.sub(r"\D", "", raw_q)
        clauses = [
            Customer.full_name.ilike(term),
            Customer.company_name.ilike(term),
            Customer.email.ilike(term),
            Customer.phone.ilike(term),
        ]
        if len(digits_only) >= 3:
            clauses.append(Customer.phone.ilike(f"%{digits_only}%"))
        query = query.filter(or_(*clauses))

    if sort_by == "name":
        query = query.order_by(Customer.full_name.asc(), Customer.id.asc())
    elif sort_by == "enquiries":
        query = query.order_by(
            func.coalesce(enq_stats_sq.c.enquiry_count, 0).desc(),
            Customer.id.desc(),
        )
    else:
        query = query.order_by(
            func.coalesce(enq_stats_sq.c.latest_enquiry_at, Customer.created_at).desc(),
            Customer.id.desc(),
        )

    rows, pagination = _paginate(query, page=page, per_page=per_page)
    results = [
        {
            "customer": cust,
            "enquiry_count": int(enq_count or 0),
            "first_enquiry_at": first_at,
            "latest_enquiry_at": latest_at,
        }
        for cust, enq_count, first_at, latest_at in rows
    ]
    return results, pagination


def get_customer_detail_or_404(customer_id: int) -> dict[str, Any]:
    """Load an active customer with linked enquiries and date bounds."""
    customer = (
        db.session.query(Customer)
        .filter(Customer.id == customer_id, Customer.deleted_at.is_(None))
        .first()
    )
    if customer is None:
        raise CrmNotFoundError("Customer not found.")

    enquiries = (
        db.session.query(Enquiry)
        .options(
            joinedload(Enquiry.service).selectinload(Service.translations),
            selectinload(Enquiry.files),
        )
        .filter(Enquiry.customer_id == customer.id, Enquiry.deleted_at.is_(None))
        .order_by(Enquiry.created_at.desc(), Enquiry.id.desc())
        .all()
    )

    first_enquiry_at = enquiries[-1].created_at if enquiries else None
    latest_enquiry_at = enquiries[0].created_at if enquiries else None

    return {
        "customer": customer,
        "enquiries": enquiries,
        "enquiry_count": len(enquiries),
        "first_enquiry_at": first_enquiry_at,
        "latest_enquiry_at": latest_enquiry_at,
    }


def update_customer_record(
    customer: Customer,
    *,
    full_name: str,
    company_name: str | None,
    phone: str,
    email: str | None,
    preferred_language: str,
    notes: str | None,
    admin: Admin,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> Customer:
    """Validate and update customer profile while preserving historical enquiries & quotations."""
    try:
        clean_name = require_non_empty(full_name, "Full name", max_length=140)
    except ValueError as exc:
        raise CrmValidationError("full_name", str(exc)) from exc

    try:
        clean_phone = normalize_phone(phone, required=True)
        assert clean_phone is not None
    except ValueError as exc:
        raise CrmValidationError("phone", str(exc)) from exc

    try:
        clean_email = validate_email(email, required=False)
    except ValueError as exc:
        raise CrmValidationError("email", str(exc)) from exc

    try:
        clean_lang = validate_language_code(preferred_language)
    except ValueError as exc:
        raise CrmValidationError("preferred_language", str(exc)) from exc

    clean_company = (company_name or "").strip() or None
    if clean_company and len(clean_company) > 160:
        raise CrmValidationError(
            "company_name", "Company name cannot exceed 160 characters."
        )

    clean_notes = (notes or "").strip() or None

    changed_fields: list[str] = []
    if customer.full_name != clean_name:
        changed_fields.append("full_name")
    if customer.company_name != clean_company:
        changed_fields.append("company_name")
    if customer.phone != clean_phone:
        changed_fields.append("phone")
    if customer.email != clean_email:
        changed_fields.append("email")
    if customer.preferred_language != clean_lang:
        changed_fields.append("preferred_language")
    if customer.notes != clean_notes:
        changed_fields.append("notes")

    with db_transaction():
        customer.full_name = clean_name
        customer.company_name = clean_company
        customer.phone = clean_phone
        customer.email = clean_email
        customer.preferred_language = clean_lang
        customer.notes = clean_notes

        _audit(
            admin=admin,
            action="update",
            entity_type="customer",
            entity_id=customer.id,
            description=f"Updated customer profile #{customer.id}.",
            details={"customer_id": customer.id, "changed_fields": changed_fields},
            client_ip=client_ip,
            user_agent=user_agent,
        )
    return customer
