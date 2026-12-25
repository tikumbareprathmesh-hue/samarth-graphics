"""Customer enquiry, quotation-request persistence, and anti-spam workflows."""

from __future__ import annotations

import threading
import time
import uuid
from collections import defaultdict, deque
from datetime import date, datetime, timedelta, timezone
from typing import Iterable

from flask import current_app
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from werkzeug.datastructures import FileStorage

from app.extensions import db, db_transaction
from app.models.customer import Customer
from app.models.enquiry import Enquiry, EnquiryFile
from app.models.service import Service
from app.models.validators import normalize_phone, validate_email
from app.services.upload_service import (
    SavedUpload,
    cleanup_saved_files,
    save_validated_enquiry_uploads,
)

_RATE_LOCK = threading.Lock()
_RATE_BUCKETS: dict[str, deque[float]] = defaultdict(deque)


class SubmissionRejectedError(ValueError):
    """Raised when anti-spam, rate-limit, or duplicate guards block a request."""

    def __init__(self, message_key: str, *, status_code: int = 400) -> None:
        self.message_key = message_key
        self.status_code = status_code
        super().__init__(message_key)


def reset_enquiry_rate_limiter() -> None:
    """Clear in-memory rate-limit counters (intended for isolated test cleanup)."""
    with _RATE_LOCK:
        _RATE_BUCKETS.clear()


def check_enquiry_rate_limit(client_key: str) -> None:
    """Enforce sliding-window submission limits per client IP."""
    max_requests = int(current_app.config.get("ENQUIRY_RATE_LIMIT_MAX", 8))
    window_seconds = int(current_app.config.get("ENQUIRY_RATE_LIMIT_WINDOW_SECONDS", 600))
    now = time.monotonic()
    cutoff = now - window_seconds

    with _RATE_LOCK:
        bucket = _RATE_BUCKETS[client_key]
        while bucket and bucket[0] < cutoff:
            bucket.popleft()
        if len(bucket) >= max_requests:
            raise SubmissionRejectedError("enquiry.error_rate_limited", status_code=429)
        bucket.append(now)


def generate_form_timestamp_token() -> str:
    """Create a signed timestamp token to detect instant automated submissions."""
    serializer = URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt="sg-form-ts")
    return serializer.dumps({"iat": int(time.time())})


def validate_form_timestamp_token(token: str | None) -> None:
    """Verify form timestamp integrity and optional minimum human fill duration."""
    min_seconds = int(current_app.config.get("MIN_FORM_FILL_SECONDS", 0))
    if not token:
        if min_seconds > 0:
            raise SubmissionRejectedError("enquiry.error_spam_detected", status_code=400)
        return

    serializer = URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt="sg-form-ts")
    try:
        payload = serializer.loads(token, max_age=7200)
    except (BadSignature, SignatureExpired) as exc:
        raise SubmissionRejectedError("enquiry.error_spam_detected", status_code=400) from exc

    if min_seconds > 0:
        issued_at = int(payload.get("iat", 0))
        if (time.time() - issued_at) < min_seconds:
            raise SubmissionRejectedError("enquiry.error_too_fast", status_code=400)


def _generate_unique_reference_number() -> str:
    """Generate a collision-checked public enquiry reference code."""
    today = datetime.now(timezone.utc).strftime("%Y%m%d")
    for _ in range(10):
        suffix = uuid.uuid4().hex[:6].upper()
        ref = f"SG-ENQ-{today}-{suffix}"
        if not db.session.query(Enquiry.id).filter_by(reference_number=ref).first():
            return ref
    raise RuntimeError("Unable to allocate unique enquiry reference number.")


def _resolve_or_create_customer(
    *,
    full_name: str,
    phone: str,
    email: str | None,
    language_code: str,
) -> Customer:
    """Reuse an existing active customer cleanly or create a new customer record."""
    normalized_phone = normalize_phone(phone, required=True)
    normalized_email = validate_email(email, required=False)

    # Match strictly on exact normalized (phone + email) if email supplied,
    # or exact normalized email if unique match, or exact normalized phone + full_name
    # so distinct individuals sharing one phone number remain separate records.
    existing: Customer | None = None
    if normalized_email:
        existing = (
            db.session.query(Customer)
            .filter(
                Customer.email == normalized_email,
                Customer.deleted_at.is_(None),
            )
            .first()
        )
    if existing is None:
        existing = (
            db.session.query(Customer)
            .filter(
                Customer.phone == normalized_phone,
                Customer.full_name == full_name.strip(),
                Customer.deleted_at.is_(None),
            )
            .first()
        )

    if existing is not None:
        existing.preferred_language = language_code
        if normalized_email and not existing.email:
            existing.email = normalized_email
        return existing

    customer = Customer(
        full_name=full_name.strip(),
        phone=normalized_phone,
        email=normalized_email,
        preferred_language=language_code,
    )
    db.session.add(customer)
    db.session.flush()
    return customer


def _guard_against_duplicate_submission(
    *,
    customer_id: int,
    subject: str,
    description: str,
) -> None:
    """Prevent accidental double-submits of identical enquiries within a short window."""
    window_secs = int(current_app.config.get("ENQUIRY_DUPLICATE_WINDOW_SECONDS", 120))
    if window_secs <= 0:
        return
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=window_secs)
    recent = (
        db.session.query(Enquiry)
        .filter(
            Enquiry.customer_id == customer_id,
            Enquiry.subject == subject.strip(),
            Enquiry.description == description.strip(),
            Enquiry.created_at >= cutoff,
            Enquiry.deleted_at.is_(None),
        )
        .first()
    )
    if recent is not None:
        raise SubmissionRejectedError("enquiry.error_duplicate", status_code=409)


def submit_customer_enquiry(
    *,
    full_name: str,
    phone: str,
    email: str | None,
    subject: str,
    description: str,
    contact_preference: str,
    language_code: str,
    client_ip: str,
    honeypot_value: str | None = None,
    form_ts_token: str | None = None,
    service_slug: str | None = None,
    quantity: int | None = None,
    dimensions: str | None = None,
    deadline: date | None = None,
    uploaded_files: Iterable[FileStorage] = (),
    source_label: str = "contact",
    privacy_consented: bool = False,
) -> Enquiry:
    """Validate anti-spam guards, persist customer + enquiry + files atomically."""
    if honeypot_value and honeypot_value.strip():
        raise SubmissionRejectedError("enquiry.error_spam_detected", status_code=400)

    validate_form_timestamp_token(form_ts_token)
    check_enquiry_rate_limit(client_ip or "unknown")

    saved_uploads: list[SavedUpload] = []
    files_list = list(uploaded_files)
    if files_list:
        saved_uploads = save_validated_enquiry_uploads(files_list)

    try:
        with db_transaction() as session:
            customer = _resolve_or_create_customer(
                full_name=full_name,
                phone=phone,
                email=email,
                language_code=language_code,
            )

            _guard_against_duplicate_submission(
                customer_id=customer.id,
                subject=subject,
                description=description,
            )

            selected_service: Service | None = None
            if service_slug and service_slug.strip():
                selected_service = (
                    session.query(Service)
                    .filter(
                        Service.slug == service_slug.strip().lower(),
                        Service.is_active.is_(True),
                        Service.deleted_at.is_(None),
                    )
                    .first()
                )
                if selected_service is None:
                    raise ValueError("Selected service is not available.")

            ref_number = _generate_unique_reference_number()
            resolved_type = "quote" if source_label == "quote" else "contact"
            enquiry = Enquiry(
                reference_number=ref_number,
                enquiry_type=resolved_type,
                customer=customer,
                service=selected_service,
                language_code=language_code,
                subject=subject.strip(),
                description=description.strip(),
                quantity=quantity,
                dimensions=dimensions.strip() if dimensions and dimensions.strip() else None,
                deadline=deadline,
                contact_preference=contact_preference,
                status="New",
            )
            session.add(enquiry)
            session.flush()

            remarks = f"Submitted via public {source_label} form."
            if privacy_consented:
                remarks += " Privacy notice acknowledged."
            session.add(enquiry.record_initial_status(remarks=remarks))

            for upload in saved_uploads:
                session.add(
                    EnquiryFile(
                        enquiry=enquiry,
                        original_filename=upload.original_filename,
                        stored_filename=upload.stored_filename,
                        file_path=upload.relative_path,
                        mime_type=upload.mime_type,
                        file_size_bytes=upload.file_size_bytes,
                        sha256_checksum=upload.sha256_checksum,
                    )
                )

        current_app.logger.info(
            "Recorded public %s enquiry %s with %d attachment(s).",
            source_label,
            enquiry.reference_number,
            len(saved_uploads),
        )
        return enquiry
    except Exception:
        cleanup_saved_files(saved_uploads)
        raise
