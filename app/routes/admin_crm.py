"""Admin RBAC-enforced routes for Enquiry CRM, Customer Directory & private file downloads."""

from __future__ import annotations

from datetime import date

from flask import (
    Blueprint,
    abort,
    flash,
    make_response,
    redirect,
    render_template,
    request,
    send_file,
    url_for,
)

from app.forms.admin_catalog_forms import AdminActionForm
from app.forms.admin_crm_forms import (
    CustomerEditForm,
    EnquiryAssignForm,
    EnquiryNoteForm,
    EnquiryStatusForm,
)
from app.models.enquiry import ENQUIRY_STATUSES
from app.services.auth_service import (
    admin_login_required,
    get_current_admin,
    require_permission,
)
from app.services.crm_service import (
    CrmNotFoundError,
    CrmPermissionError,
    CrmValidationError,
    add_enquiry_note,
    assign_enquiry_admin,
    delete_enquiry_note,
    get_active_assignable_admins,
    get_allowed_next_statuses,
    get_customer_detail_or_404,
    get_enquiry_activity_entries,
    get_enquiry_detail_or_404,
    list_customers_admin,
    list_enquiries_admin,
    record_enquiry_viewed,
    resolve_enquiry_attachment_for_download,
    transition_enquiry_status,
    update_customer_record,
    update_enquiry_note,
)


def _render_enquiry_detail_context(
    enquiry,
    *,
    admin,
    status_form: EnquiryStatusForm | None = None,
    assign_form: EnquiryAssignForm | None = None,
    note_form: EnquiryNoteForm | None = None,
):
    can_manage = bool(admin and admin.has_permission("enquiries.manage"))
    can_customers = bool(admin and admin.has_permission("customers.view"))
    can_files = bool(admin and admin.has_permission("enquiries.files.view"))
    can_activity = bool(admin and admin.has_permission("activity.view"))

    allowed_next = get_allowed_next_statuses(enquiry.status)
    if status_form is None:
        status_form = EnquiryStatusForm()
    status_form.new_status.choices = [(s, s) for s in allowed_next]

    active_admins = get_active_assignable_admins()
    if assign_form is None:
        assign_form = EnquiryAssignForm(
            assigned_admin_id=enquiry.assigned_admin_id or 0
        )
    assign_form.assigned_admin_id.choices = [(0, "— Unassigned —")] + [
        (adm.id, f"{adm.full_name} ({adm.username})") for adm in active_admins
    ]

    if note_form is None:
        note_form = EnquiryNoteForm()

    service_title = None
    if enquiry.service is not None:
        tr = enquiry.service.get_translation("en", fallback="mr")
        service_title = tr.title if tr else enquiry.service.slug

    chronological_notes = sorted(
        enquiry.notes, key=lambda n: (n.created_at, n.id)
    )
    activity_entries = (
        get_enquiry_activity_entries(enquiry) if can_activity else []
    )

    return render_template(
        "admin/crm/enquiry_detail.html",
        enquiry=enquiry,
        service_title=service_title,
        allowed_next=allowed_next,
        chronological_notes=chronological_notes,
        activity_entries=activity_entries,
        status_form=status_form,
        assign_form=assign_form,
        note_form=note_form,
        action_form=AdminActionForm(),
        can_manage=can_manage,
        can_customers=can_customers,
        can_files=can_files,
        can_activity=can_activity,
    )


def register_admin_crm_routes(admin_bp: Blueprint) -> None:
    """Attach Phase 08 Enquiry CRM, Customer Directory & secure file download routes."""

    # ------------------------------------------------------------------
    # Enquiry CRM Listing & Detail
    # ------------------------------------------------------------------

    @admin_bp.get("/enquiries/")
    @admin_login_required
    @require_permission("enquiries.view")
    def enquiries_list():
        admin = get_current_admin()
        assert admin is not None

        search = (request.args.get("q") or "").strip()
        enquiry_type = (request.args.get("type") or "all").strip().lower()
        status_filter = (request.args.get("status") or "all").strip()
        assigned_filter = (request.args.get("assigned") or "all").strip()
        sort_by = (request.args.get("sort") or "newest").strip().lower()
        page = request.args.get("page", default=1, type=int)

        date_from_str = (request.args.get("date_from") or "").strip()
        date_to_str = (request.args.get("date_to") or "").strip()
        date_from: date | None = None
        date_to: date | None = None
        if date_from_str:
            try:
                date_from = date.fromisoformat(date_from_str)
            except ValueError:
                flash("Invalid start date filter.", "warning")
                date_from_str = ""
        if date_to_str:
            try:
                date_to = date.fromisoformat(date_to_str)
            except ValueError:
                flash("Invalid end date filter.", "warning")
                date_to_str = ""

        rows, pagination = list_enquiries_admin(
            viewer=admin,
            search=search,
            enquiry_type=enquiry_type,
            status=status_filter,
            assigned=assigned_filter,
            date_from=date_from,
            date_to=date_to,
            sort_by=sort_by,
            page=page,
            per_page=15,
        )

        return render_template(
            "admin/crm/enquiries_list.html",
            rows=rows,
            pagination=pagination,
            statuses=ENQUIRY_STATUSES,
            assignable_admins=get_active_assignable_admins(),
            search_query=search,
            type_filter=enquiry_type,
            status_filter=status_filter,
            assigned_filter=assigned_filter,
            date_from_str=date_from_str,
            date_to_str=date_to_str,
            sort_by=sort_by,
            can_customers=admin.has_permission("customers.view"),
        )

    @admin_bp.get("/enquiries/<int:enquiry_id>/")
    @admin_login_required
    @require_permission("enquiries.view")
    def enquiry_detail(enquiry_id: int):
        admin = get_current_admin()
        assert admin is not None
        try:
            enquiry = get_enquiry_detail_or_404(enquiry_id)
        except CrmNotFoundError:
            abort(404)

        record_enquiry_viewed(
            enquiry,
            admin=admin,
            client_ip=request.remote_addr,
            user_agent=request.headers.get("User-Agent"),
        )
        return _render_enquiry_detail_context(enquiry, admin=admin)

    @admin_bp.post("/enquiries/<int:enquiry_id>/status/")
    @admin_login_required
    @require_permission("enquiries.manage")
    def enquiry_status_update(enquiry_id: int):
        admin = get_current_admin()
        assert admin is not None
        try:
            enquiry = get_enquiry_detail_or_404(enquiry_id)
        except CrmNotFoundError:
            abort(404)

        form = EnquiryStatusForm()
        form.new_status.choices = [(s, s) for s in ENQUIRY_STATUSES]

        if form.validate_on_submit():
            try:
                transition_enquiry_status(
                    enquiry,
                    new_status=form.new_status.data or "",
                    remarks=form.remarks.data,
                    admin=admin,
                    client_ip=request.remote_addr,
                    user_agent=request.headers.get("User-Agent"),
                )
                flash(
                    f"Enquiry status updated to '{enquiry.status}'.",
                    "success",
                )
                return redirect(url_for("admin.enquiry_detail", enquiry_id=enquiry.id))
            except (CrmValidationError, ValueError) as exc:
                flash(str(exc), "error")
        else:
            flash("Please provide a valid target status and remarks.", "error")

        return (
            _render_enquiry_detail_context(
                enquiry, admin=admin, status_form=form
            ),
            400,
        )

    @admin_bp.post("/enquiries/<int:enquiry_id>/assign/")
    @admin_login_required
    @require_permission("enquiries.manage")
    def enquiry_assign(enquiry_id: int):
        admin = get_current_admin()
        assert admin is not None
        try:
            enquiry = get_enquiry_detail_or_404(enquiry_id)
        except CrmNotFoundError:
            abort(404)

        form = EnquiryAssignForm()
        active_admins = get_active_assignable_admins()
        form.assigned_admin_id.choices = [(0, "— Unassigned —")] + [
            (adm.id, adm.full_name) for adm in active_admins
        ]

        if form.validate_on_submit():
            try:
                assign_enquiry_admin(
                    enquiry,
                    assigned_admin_id=(form.assigned_admin_id.data or None),
                    admin=admin,
                    client_ip=request.remote_addr,
                    user_agent=request.headers.get("User-Agent"),
                )
                flash("Enquiry assignment updated.", "success")
                return redirect(url_for("admin.enquiry_detail", enquiry_id=enquiry.id))
            except CrmValidationError as exc:
                flash(str(exc), "error")
        else:
            flash("Invalid staff assignment submission.", "error")

        return (
            _render_enquiry_detail_context(
                enquiry, admin=admin, assign_form=form
            ),
            400,
        )

    # ------------------------------------------------------------------
    # Internal Notes CRUD
    # ------------------------------------------------------------------

    @admin_bp.post("/enquiries/<int:enquiry_id>/notes/")
    @admin_login_required
    @require_permission("enquiries.manage")
    def enquiry_note_add(enquiry_id: int):
        admin = get_current_admin()
        assert admin is not None
        try:
            enquiry = get_enquiry_detail_or_404(enquiry_id)
        except CrmNotFoundError:
            abort(404)

        form = EnquiryNoteForm()
        if form.validate_on_submit():
            try:
                add_enquiry_note(
                    enquiry,
                    note_text=form.note.data or "",
                    admin=admin,
                    client_ip=request.remote_addr,
                    user_agent=request.headers.get("User-Agent"),
                )
                flash("Internal note recorded.", "success")
                return redirect(url_for("admin.enquiry_detail", enquiry_id=enquiry.id))
            except ValueError as exc:
                flash(str(exc), "error")
        else:
            flash("Internal note text cannot be empty.", "error")

        return (
            _render_enquiry_detail_context(enquiry, admin=admin, note_form=form),
            400,
        )

    @admin_bp.post("/enquiries/<int:enquiry_id>/notes/<int:note_id>/edit/")
    @admin_login_required
    @require_permission("enquiries.manage")
    def enquiry_note_edit(enquiry_id: int, note_id: int):
        admin = get_current_admin()
        assert admin is not None
        try:
            enquiry = get_enquiry_detail_or_404(enquiry_id)
        except CrmNotFoundError:
            abort(404)

        form = EnquiryNoteForm()
        if not form.validate_on_submit():
            flash("Note text cannot be empty.", "error")
            return _render_enquiry_detail_context(enquiry, admin=admin), 400

        try:
            update_enquiry_note(
                enquiry,
                note_id,
                note_text=form.note.data or "",
                admin=admin,
                client_ip=request.remote_addr,
                user_agent=request.headers.get("User-Agent"),
            )
            flash("Internal note updated.", "success")
            return redirect(url_for("admin.enquiry_detail", enquiry_id=enquiry.id))
        except CrmNotFoundError:
            abort(404)
        except CrmPermissionError as exc:
            flash(str(exc), "error")
            return render_template(
                "admin/access_denied.html", required_permission="note.author_or_superadmin"
            ), 403
        except ValueError as exc:
            flash(str(exc), "error")
            return _render_enquiry_detail_context(enquiry, admin=admin), 400

    @admin_bp.post("/enquiries/<int:enquiry_id>/notes/<int:note_id>/delete/")
    @admin_login_required
    @require_permission("enquiries.manage")
    def enquiry_note_delete(enquiry_id: int, note_id: int):
        admin = get_current_admin()
        assert admin is not None
        form = AdminActionForm()
        if not form.validate_on_submit():
            abort(400)

        try:
            enquiry = get_enquiry_detail_or_404(enquiry_id)
            delete_enquiry_note(
                enquiry,
                note_id,
                admin=admin,
                client_ip=request.remote_addr,
                user_agent=request.headers.get("User-Agent"),
            )
            flash("Internal note deleted.", "success")
            return redirect(url_for("admin.enquiry_detail", enquiry_id=enquiry.id))
        except CrmNotFoundError:
            abort(404)
        except CrmPermissionError:
            return render_template(
                "admin/access_denied.html", required_permission="note.author_or_superadmin"
            ), 403

    # ------------------------------------------------------------------
    # Secure Private Enquiry Attachment Download
    # ------------------------------------------------------------------

    @admin_bp.get("/enquiries/<int:enquiry_id>/files/<int:file_id>/download/")
    @admin_login_required
    @require_permission("enquiries.view")
    @require_permission("enquiries.files.view")
    def enquiry_file_download(enquiry_id: int, file_id: int):
        admin = get_current_admin()
        assert admin is not None

        try:
            _enquiry, _attachment, target_path, safe_mime, safe_name = (
                resolve_enquiry_attachment_for_download(
                    enquiry_id,
                    file_id,
                    admin=admin,
                    client_ip=request.remote_addr,
                    user_agent=request.headers.get("User-Agent"),
                )
            )
        except CrmNotFoundError:
            abort(404)

        response = make_response(
            send_file(
                target_path,
                mimetype=safe_mime,
                as_attachment=True,
                download_name=safe_name,
                conditional=False,
            )
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = "sandbox; default-src 'none'"
        return response

    # ------------------------------------------------------------------
    # Customer Directory & Profile Management
    # ------------------------------------------------------------------

    @admin_bp.get("/customers/")
    @admin_login_required
    @require_permission("customers.view")
    def customers_list():
        search = (request.args.get("q") or "").strip()
        sort_by = (request.args.get("sort") or "latest").strip().lower()
        page = request.args.get("page", default=1, type=int)

        rows, pagination = list_customers_admin(
            search=search,
            sort_by=sort_by,
            page=page,
            per_page=15,
        )
        return render_template(
            "admin/crm/customers_list.html",
            rows=rows,
            pagination=pagination,
            search_query=search,
            sort_by=sort_by,
        )

    @admin_bp.get("/customers/<int:customer_id>/")
    @admin_login_required
    @require_permission("customers.view")
    def customer_detail(customer_id: int):
        admin = get_current_admin()
        assert admin is not None
        try:
            ctx = get_customer_detail_or_404(customer_id)
        except CrmNotFoundError:
            abort(404)

        customer = ctx["customer"]
        edit_form = CustomerEditForm(obj=customer)
        return render_template(
            "admin/crm/customer_detail.html",
            edit_form=edit_form,
            action_form=AdminActionForm(),
            can_manage=admin.has_permission("customers.manage"),
            can_enquiries=admin.has_permission("enquiries.view"),
            **ctx,
        )

    @admin_bp.post("/customers/<int:customer_id>/edit/")
    @admin_login_required
    @require_permission("customers.manage")
    def customer_edit(customer_id: int):
        admin = get_current_admin()
        assert admin is not None
        try:
            ctx = get_customer_detail_or_404(customer_id)
        except CrmNotFoundError:
            abort(404)

        customer = ctx["customer"]
        form = CustomerEditForm()
        if form.validate_on_submit():
            try:
                update_customer_record(
                    customer,
                    full_name=form.full_name.data or "",
                    company_name=form.company_name.data,
                    phone=form.phone.data or "",
                    email=form.email.data,
                    preferred_language=form.preferred_language.data or "en",
                    notes=form.notes.data,
                    admin=admin,
                    client_ip=request.remote_addr,
                    user_agent=request.headers.get("User-Agent"),
                )
                flash("Customer profile updated cleanly.", "success")
                return redirect(url_for("admin.customer_detail", customer_id=customer.id))
            except (CrmValidationError, ValueError) as exc:
                field = getattr(exc, "field", None)
                if field and hasattr(form, field):
                    getattr(form, field).errors.append(str(exc))
                flash(str(exc), "error")
        else:
            flash("Please correct the highlighted customer profile fields.", "error")

        return (
            render_template(
                "admin/crm/customer_detail.html",
                edit_form=form,
                action_form=AdminActionForm(),
                can_manage=True,
                can_enquiries=admin.has_permission("enquiries.view"),
                **ctx,
            ),
            400,
        )
