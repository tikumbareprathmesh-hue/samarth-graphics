"""Main website blueprint: Home, About, Contact, Legal pages, language switch, and health."""

from __future__ import annotations

from flask import (
    Blueprint,
    current_app,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from app.forms.public_forms import ContactForm
from app.services import check_database_health
from app.services.enquiry_service import (
    SubmissionRejectedError,
    generate_form_timestamp_token,
    submit_customer_enquiry,
)
from app.services.i18n import (
    get_active_language,
    resolve_language_switch_target,
    set_active_language,
    translate,
)
from app.services.public_catalog import (
    get_active_portfolio_categories,
    get_all_active_services,
    get_featured_projects,
    get_featured_services,
    get_home_portfolio_projects,
    get_page_sections,
    get_published_videos,
    resolve_public_media_url,
)

main_bp = Blueprint("main", __name__)


@main_bp.get("/")
@main_bp.get("/<any(en, mr):lang_code>/")
def index(lang_code: str | None = None):
    """Render the Samarth Graphics editorial portfolio & enquiry homepage."""
    if lang_code:
        set_active_language(lang_code, persist=True)
    lang = get_active_language()
    contact_form = ContactForm()
    contact_form.form_ts.data = generate_form_timestamp_token()
    return (
        render_template(
            "public/home.html",
            services_list=get_all_active_services(lang, limit=12),
            featured_services=get_featured_services(lang, limit=6),
            portfolio_categories=get_active_portfolio_categories(lang),
            portfolio_projects=get_home_portfolio_projects(lang, limit=18),
            featured_projects=get_featured_projects(lang, limit=4),
            video_projects=get_published_videos(lang, limit=6),
            contact_form=contact_form,
            cms_sections=get_page_sections("home", lang),
        ),
        200,
    )


@main_bp.get("/about/")
@main_bp.get("/<any(en, mr):lang_code>/about/")
def about(lang_code: str | None = None):
    """Render the redesigned editorial About Us page."""
    if lang_code:
        set_active_language(lang_code, persist=True)
    lang = get_active_language()
    return (
        render_template(
            "public/about.html",
            cms_sections=get_page_sections("about", lang),
            portfolio_projects=get_home_portfolio_projects(lang, limit=12),
            devotional_image_url=resolve_public_media_url("static/images/about-devotional-header.jpg"),
            owner_static_photo_url=resolve_public_media_url("static/images/owner-photo.jpg"),
        ),
        200,
    )


@main_bp.route("/contact/", methods=["GET", "POST"])
@main_bp.route("/<any(en, mr):lang_code>/contact/", methods=["GET", "POST"])
def contact(lang_code: str | None = None):
    """Render and process the Contact Us enquiry page."""
    if lang_code:
        set_active_language(lang_code, persist=True)
    lang = get_active_language()
    form = ContactForm()
    form_error_message: str | None = None
    status_code = 200

    if request.method == "GET":
        form.form_ts.data = generate_form_timestamp_token()
    elif form.validate_on_submit():
        try:
            enquiry = submit_customer_enquiry(
                full_name=form.full_name.data or "",
                phone=form.phone.data or "",
                email=form.email.data,
                subject=form.subject.data or "",
                description=form.message.data or "",
                contact_preference=form.contact_preference.data or "WhatsApp",
                language_code=lang,
                client_ip=request.remote_addr or "unknown",
                honeypot_value=form.website_hp.data,
                form_ts_token=form.form_ts.data,
                source_label="contact",
            )
            session["last_enquiry_ref"] = {
                "reference_number": enquiry.reference_number,
                "kind": "contact",
            }
            return redirect(url_for("main.contact_confirmation", lang_code=lang))
        except SubmissionRejectedError as exc:
            form_error_message = translate(exc.message_key, lang)
            status_code = exc.status_code
        except ValueError:
            form_error_message = translate("forms.fix_errors", lang)
            status_code = 400
    else:
        form_error_message = translate("forms.fix_errors", lang)
        status_code = 400

    return (
        render_template(
            "public/contact.html",
            form=form,
            form_error_message=form_error_message,
            cms_sections=get_page_sections("contact", lang),
        ),
        status_code,
    )


@main_bp.get("/contact/thank-you/")
@main_bp.get("/<any(en, mr):lang_code>/contact/thank-you/")
def contact_confirmation(lang_code: str | None = None):
    """Render confirmation for the current session's contact submission only."""
    if lang_code:
        set_active_language(lang_code, persist=True)
    receipt = session.get("last_enquiry_ref")
    ref_number = (
        receipt.get("reference_number")
        if isinstance(receipt, dict) and receipt.get("kind") == "contact"
        else None
    )
    return (
        render_template(
            "public/confirmation.html",
            kind="contact",
            reference_number=ref_number,
        ),
        200,
    )


@main_bp.get("/privacy-policy/")
@main_bp.get("/<any(en, mr):lang_code>/privacy-policy/")
def privacy(lang_code: str | None = None):
    """Render the configurable bilingual Privacy Policy page."""
    if lang_code:
        set_active_language(lang_code, persist=True)
    lang = get_active_language()
    cms_sections = get_page_sections("privacy", lang)
    legal_sections = [
        {
            "id": f"legal-section-{index:02d}",
            "number": f"{index:02d}",
            "title": translate(f"privacy.section_{index}_title", lang),
            "paragraphs": [translate(f"privacy.section_{index}_body", lang)],
        }
        for index in range(1, 6)
    ]
    for index, (_key, section) in enumerate(cms_sections.items(), start=6):
        legal_sections.append(
            {
                "id": f"legal-section-{index:02d}",
                "number": f"{index:02d}",
                "title": section["title"],
                "paragraphs": section["paragraphs"],
            }
        )
    return (
        render_template(
            "public/legal.html",
            page_key="privacy",
            page_title=translate("privacy.page_title", lang),
            meta_description=translate("privacy.meta_description", lang),
            heading=translate("privacy.heading", lang),
            eyebrow=translate("privacy.eyebrow", lang),
            lead=translate("privacy.lead", lang),
            breadcrumb_label=translate("nav.privacy", lang),
            placeholder_title=translate("privacy.placeholder_title", lang),
            placeholder_body=translate("privacy.placeholder_body", lang),
            toc_title=translate("legal.toc_title", lang),
            legal_sections=legal_sections,
            contact_title=translate("privacy.contact_title", lang),
            contact_body=translate("privacy.contact_body", lang),
        ),
        200,
    )


@main_bp.get("/terms/")
@main_bp.get("/<any(en, mr):lang_code>/terms/")
def terms(lang_code: str | None = None):
    """Render the configurable bilingual Terms & Conditions page."""
    if lang_code:
        set_active_language(lang_code, persist=True)
    lang = get_active_language()
    cms_sections = get_page_sections("terms", lang)
    if cms_sections:
        legal_sections = [
            {
                "id": f"legal-section-{index:02d}",
                "number": f"{index:02d}",
                "title": section["title"],
                "paragraphs": section["paragraphs"],
            }
            for index, section in enumerate(cms_sections.values(), start=1)
        ]
    else:
        legal_sections = [
            {
                "id": f"legal-section-{index:02d}",
                "number": f"{index:02d}",
                "title": translate(f"terms.section_{index}_title", lang),
                "paragraphs": [translate(f"terms.section_{index}_body", lang)],
            }
            for index in range(1, 4)
        ]
    return (
        render_template(
            "public/legal.html",
            page_key="terms",
            page_title=translate("terms.page_title", lang),
            meta_description=translate("terms.meta_description", lang),
            heading=translate("terms.heading", lang),
            eyebrow=translate("terms.eyebrow", lang),
            lead=translate("terms.lead", lang),
            breadcrumb_label=translate("nav.terms", lang),
            toc_title=translate("legal.toc_title", lang),
            legal_sections=legal_sections,
        ),
        200,
    )


@main_bp.get("/switch-language/<any(en, mr):lang_code>")
def switch_language(lang_code: str):
    """Persist selected language and redirect safely to equivalent route."""
    set_active_language(lang_code, persist=True)
    target = resolve_language_switch_target(request.args.get("next"), lang_code)
    return redirect(target, code=302)


@main_bp.get("/health")
def health():
    """Lightweight liveness check for Render (no DB wake-up penalty by default).

    Pass `?db=1` or call `/health/db` to actively probe PostgreSQL connectivity.
    """
    if request.args.get("db") in {"1", "true", "yes"}:
        db_ok, db_state = check_database_health()
        status_code = 200 if db_ok else 503
        return (
            jsonify(
                {
                    "status": "ok" if db_ok else "degraded",
                    "database": db_state,
                }
            ),
            status_code,
        )
    return jsonify({"status": "ok"}), 200


@main_bp.get("/health/db")
def health_db():
    """Readiness check that verifies Neon PostgreSQL connectivity safely."""
    db_ok, db_state = check_database_health()
    status_code = 200 if db_ok else 503
    return (
        jsonify(
            {
                "status": "ok" if db_ok else "degraded",
                "database": db_state,
            }
        ),
        status_code,
    )
