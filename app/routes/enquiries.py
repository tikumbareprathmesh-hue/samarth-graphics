"""Enquiries and Request-a-Quote blueprint routes."""

from __future__ import annotations

from flask import (
    Blueprint,
    current_app,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from app.forms.public_forms import QuoteRequestForm
from app.services.enquiry_service import (
    SubmissionRejectedError,
    generate_form_timestamp_token,
    submit_customer_enquiry,
)
from app.services.i18n import get_active_language, set_active_language, translate
from app.services.public_catalog import get_all_active_service_choices
from app.services.upload_service import UploadValidationError

enquiries_bp = Blueprint("enquiries", __name__)


def _render_quote_page(lang: str):
    """Shared GET/POST handler for Request a Quote and /enquiries/ GET view."""
    service_choices = get_all_active_service_choices(lang)
    form = QuoteRequestForm(service_choices=service_choices)
    form_error_message: str | None = None
    upload_error_message: str | None = None
    status_code = 200

    if request.method == "GET":
        form.form_ts.data = generate_form_timestamp_token()
        preselect = (request.args.get("service") or "").strip().lower()
        valid_slugs = {item["slug"] for item in service_choices}
        if preselect and preselect in valid_slugs:
            form.service_slug.data = preselect
    elif form.validate_on_submit():
        try:
            uploaded_files = request.files.getlist("reference_files")
            enquiry = submit_customer_enquiry(
                full_name=form.full_name.data or "",
                phone=form.phone.data or "",
                email=form.email.data,
                subject=form.subject.data or "",
                description=form.description.data or "",
                contact_preference=form.contact_preference.data or "WhatsApp",
                language_code=lang,
                client_ip=request.remote_addr or "unknown",
                honeypot_value=form.website_hp.data,
                form_ts_token=form.form_ts.data,
                service_slug=form.service_slug.data or None,
                quantity=form.quantity.data,
                dimensions=form.dimensions.data,
                deadline=form.deadline.data,
                uploaded_files=uploaded_files,
                source_label="quote",
                privacy_consented=bool(form.privacy_consent.data),
            )
            session["last_enquiry_ref"] = {
                "reference_number": enquiry.reference_number,
                "kind": "quote",
            }
            return redirect(url_for("enquiries.quote_confirmation", lang_code=lang))
        except UploadValidationError as exc:
            upload_error_message = translate(exc.message_key, lang)
            form_error_message = upload_error_message
            status_code = 400
        except SubmissionRejectedError as exc:
            form_error_message = translate(exc.message_key, lang)
            status_code = exc.status_code
        except ValueError:
            form_error_message = translate("forms.fix_errors", lang)
            status_code = 400
    else:
        form_error_message = translate("forms.fix_errors", lang)
        status_code = 400

    max_files = int(current_app.config.get("UPLOAD_MAX_FILES", 5))
    max_mb = max(1, int(current_app.config.get("UPLOAD_MAX_FILE_BYTES", 5 * 1024 * 1024)) // (1024 * 1024))

    return (
        render_template(
            "public/quote.html",
            form=form,
            form_error_message=form_error_message,
            upload_error_message=upload_error_message,
            max_files=max_files,
            max_mb=max_mb,
        ),
        status_code,
    )


@enquiries_bp.route("/enquiries/", methods=["GET", "POST"])
@enquiries_bp.route("/<any(en, mr):lang_code>/enquiries/", methods=["GET", "POST"])
def index(lang_code: str | None = None):
    """Render and process Request-a-Quote page cleanly at /enquiries/ for continuity."""
    if lang_code:
        set_active_language(lang_code, persist=True)
    return _render_quote_page(get_active_language())


@enquiries_bp.route("/quote/", methods=["GET", "POST"])
@enquiries_bp.route("/<any(en, mr):lang_code>/quote/", methods=["GET", "POST"])
def quote(lang_code: str | None = None):
    """Render and process the customer Request-a-Quote workflow."""
    if lang_code:
        set_active_language(lang_code, persist=True)
    return _render_quote_page(get_active_language())


@enquiries_bp.get("/quote/thank-you/")
@enquiries_bp.get("/<any(en, mr):lang_code>/quote/thank-you/")
def quote_confirmation(lang_code: str | None = None):
    """Render confirmation for the current session's quote submission only."""
    if lang_code:
        set_active_language(lang_code, persist=True)
    receipt = session.get("last_enquiry_ref")
    ref_number = (
        receipt.get("reference_number")
        if isinstance(receipt, dict) and receipt.get("kind") == "quote"
        else None
    )
    return (
        render_template(
            "public/confirmation.html",
            kind="quote",
            reference_number=ref_number,
        ),
        200,
    )
