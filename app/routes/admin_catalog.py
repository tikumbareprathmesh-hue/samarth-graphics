"""Admin RBAC-enforced routes for Service Categories, Services, Portfolio Categories, Projects & Media."""

from __future__ import annotations

from datetime import date

from sqlalchemy import func
from sqlalchemy.exc import SQLAlchemyError
from flask import (
    Blueprint,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)
from werkzeug.datastructures import FileStorage

from app.extensions import db
from app.forms.admin_catalog_forms import (
    AdminActionForm,
    CategoryForm,
    PortfolioMediaUpdateForm,
    PortfolioMediaUploadForm,
    PortfolioProjectForm,
    ServiceForm,
)
from app.models.portfolio import PortfolioCategory, PortfolioLike, PortfolioProject
from app.models.service import Service, ServiceCategory
from app.services.auth_service import (
    admin_login_required,
    get_current_admin,
    require_permission,
)
from app.services.catalog_admin_service import (
    CatalogConflictError,
    CatalogNotFoundError,
    CatalogValidationError,
    add_project_media_batch,
    archive_portfolio_project,
    archive_service,
    create_portfolio_category,
    create_portfolio_project,
    create_service,
    create_service_category,
    delete_portfolio_category,
    delete_project_media_item,
    delete_service_category,
    get_portfolio_category_or_404,
    get_portfolio_project_or_404,
    get_service_category_or_404,
    get_service_impact_counts,
    get_service_or_404,
    list_portfolio_categories_admin,
    list_portfolio_projects_admin,
    list_service_categories_admin,
    list_services_admin,
    move_project_media,
    reorder_project_media,
    set_project_cover_media,
    toggle_portfolio_category_status,
    toggle_portfolio_published,
    toggle_service_category_status,
    toggle_service_status,
    update_portfolio_category,
    update_portfolio_project,
    update_project_media_item,
    update_service,
    update_service_category,
    slugify_text,
)
from app.services.media_service import CatalogImageError
from app.services.public_catalog import (
    resolve_public_media_url,
    resolve_public_thumbnail_url,
    resolve_public_video_url,
)


def _attach_field_error(form, field_name: str | None, message: str) -> None:
    if field_name and hasattr(form, field_name):
        getattr(form, field_name).errors.append(message)
    flash(message, "error")


def _parent_service_category_choices(exclude_id: int | None = None) -> list[tuple[int, str]]:
    cats = (
        db.session.query(ServiceCategory)
        .filter(ServiceCategory.deleted_at.is_(None))
        .order_by(ServiceCategory.display_order.asc(), ServiceCategory.name_en.asc())
        .all()
    )
    choices: list[tuple[int, str]] = [(0, "— Top-level Category —")]
    for cat in cats:
        if exclude_id and cat.id == exclude_id:
            continue
        choices.append((cat.id, f"{cat.name_en} ({cat.service_domain})"))
    return choices


def _active_service_category_choices() -> list[tuple[int, str]]:
    cats = (
        db.session.query(ServiceCategory)
        .filter(ServiceCategory.deleted_at.is_(None))
        .order_by(ServiceCategory.display_order.asc(), ServiceCategory.name_en.asc())
        .all()
    )
    return [
        (cat.id, f"{cat.name_en}" + ("" if cat.is_active else " (Inactive)"))
        for cat in cats
    ]


def _active_portfolio_category_choices() -> list[tuple[int, str]]:
    cats = (
        db.session.query(PortfolioCategory)
        .filter(PortfolioCategory.deleted_at.is_(None))
        .order_by(PortfolioCategory.display_order.asc(), PortfolioCategory.name_en.asc())
        .all()
    )
    return [
        (cat.id, f"{cat.name_en}" + ("" if cat.is_active else " (Inactive)"))
        for cat in cats
    ]


def _related_service_choices() -> list[tuple[int, str]]:
    rows = (
        db.session.query(Service)
        .filter(Service.deleted_at.is_(None))
        .order_by(Service.display_order.asc(), Service.id.asc())
        .all()
    )
    choices: list[tuple[int, str]] = [(0, "— None —")]
    for svc in rows:
        tr = svc.get_translation("en", fallback="mr")
        label = tr.title if tr else svc.slug
        if not svc.is_active:
            label = f"{label} (Inactive)"
        choices.append((svc.id, label))
    return choices


def _hydrate_service_form(svc: Service) -> ServiceForm:
    tr_en = svc.get_translation("en", fallback="__none__")
    tr_mr = svc.get_translation("mr", fallback="__none__")
    form = ServiceForm(
        category_id=svc.category_id,
        slug=svc.slug,
        service_domain=svc.service_domain or "general",
        pricing_mode=svc.pricing_mode or "starting_from",
        estimated_turnaround=svc.estimated_turnaround or "",
        starting_price=str(svc.starting_price) if svc.starting_price is not None else "",
        display_order=svc.display_order,
        is_active=svc.is_active,
        is_featured=svc.is_featured,
        image_alt_en=svc.image_alt_en or "",
        image_alt_mr=svc.image_alt_mr or "",
        title_en=tr_en.title if tr_en else "",
        short_description_en=tr_en.short_description or "" if tr_en else "",
        description_en=tr_en.description if tr_en else "",
        seo_title_en=tr_en.seo_title or "" if tr_en else "",
        seo_description_en=tr_en.seo_description or "" if tr_en else "",
        title_mr=tr_mr.title if tr_mr else "",
        short_description_mr=tr_mr.short_description or "" if tr_mr else "",
        description_mr=tr_mr.description if tr_mr else "",
        seo_title_mr=tr_mr.seo_title or "" if tr_mr else "",
        seo_description_mr=tr_mr.seo_description or "" if tr_mr else "",
    )
    return form


def _hydrate_project_form(proj: PortfolioProject) -> PortfolioProjectForm:
    tr_en = proj.get_translation("en", fallback="__none__")
    tr_mr = proj.get_translation("mr", fallback="__none__")
    form = PortfolioProjectForm(
        category_id=proj.category_id,
        service_id=proj.service_id or 0,
        slug=proj.slug,
        portfolio_domain=proj.portfolio_domain or "general",
        dimensions_label=proj.dimensions_label or "",
        tags=proj.tags or "",
        event_name=proj.event_name or "",
        event_location=proj.event_location or "",
        external_embed_url=proj.external_embed_url or "",
        client_showcase_consent=bool(proj.client_showcase_consent),
        client_name=proj.client_name or "",
        completion_date=proj.completion_date,
        display_order=proj.display_order,
        is_published=proj.is_published,
        is_featured=proj.is_featured,
        title_en=tr_en.title if tr_en else "",
        short_description_en=tr_en.short_description or "" if tr_en else "",
        description_en=tr_en.description if tr_en else "",
        seo_title_en=tr_en.seo_title or "" if tr_en else "",
        seo_description_en=tr_en.seo_description or "" if tr_en else "",
        title_mr=tr_mr.title if tr_mr else "",
        short_description_mr=tr_mr.short_description or "" if tr_mr else "",
        description_mr=tr_mr.description if tr_mr else "",
        seo_title_mr=tr_mr.seo_title or "" if tr_mr else "",
        seo_description_mr=tr_mr.seo_description or "" if tr_mr else "",
    )
    return form


def _automatic_portfolio_slug(title: str) -> str:
    base = slugify_text(title) or "post"
    candidate = base
    suffix = 2
    while db.session.query(PortfolioProject.id).filter_by(slug=candidate).first():
        suffix_text = f"-{suffix}"
        candidate = f"{base[:140 - len(suffix_text)]}{suffix_text}"
        suffix += 1
    return candidate


def _next_portfolio_display_order() -> int:
    highest = db.session.query(func.max(PortfolioProject.display_order)).scalar()
    return 0 if highest is None else highest + 1


def _validate_portfolio_publish_media(
    *,
    post_type: str,
    video_file: FileStorage | None,
    image_files: list[FileStorage],
    external_embed_url: str | None,
    remove_video: bool = False,
    project: PortfolioProject | None = None,
) -> tuple[str | None, str | None]:
    if post_type == "video":
        has_existing_video = bool(
            project
            and (
                (
                    resolve_public_video_url(
                        project.video_media_path,
                        cloudinary_url=project.video_cloudinary_url,
                    )
                    and not remove_video
                )
                or external_embed_url
            )
        )
        if not (
            (video_file is not None and (video_file.filename or "").strip())
            or external_embed_url
            or has_existing_video
        ):
            return "video_file", "Add a video before publishing this post."
        return None, None

    has_existing_image = bool(
        project
        and any(
            resolve_public_media_url(
                item.image_path, cloudinary_url=item.cloudinary_url
            )
            for item in project.media_items
        )
    )
    if not any(file and (file.filename or "").strip() for file in image_files) and not has_existing_image:
        return "initial_images", "Add at least one image before publishing this post."
    return None, None


def register_admin_catalog_routes(admin_bp: Blueprint) -> None:
    """Attach Phase 07 Services, Portfolio & Media routes onto the `admin` blueprint."""

    # ------------------------------------------------------------------
    # Service Categories
    # ------------------------------------------------------------------

    @admin_bp.get("/services/categories/")
    @admin_login_required
    @require_permission("services.view")
    def service_categories_list():
        search = (request.args.get("q") or "").strip()
        status_filter = (request.args.get("status") or "all").strip().lower()
        rows = list_service_categories_admin(search=search, status_filter=status_filter)
        return render_template(
            "admin/catalog/categories_list.html",
            kind="service",
            page_title="Service Categories",
            entity_singular="Service Category",
            rows=rows,
            search_query=search,
            status_filter=status_filter,
            action_form=AdminActionForm(),
            create_endpoint="admin.service_category_create",
            edit_endpoint="admin.service_category_edit",
            toggle_endpoint="admin.service_category_toggle",
            delete_endpoint="admin.service_category_delete",
            back_endpoint="admin.services_list",
            back_label="All Services",
            can_manage=bool(
                get_current_admin() and get_current_admin().has_permission("services.manage")
            ),
        )

    @admin_bp.route("/services/categories/new/", methods=["GET", "POST"])
    @admin_login_required
    @require_permission("services.manage")
    def service_category_create():
        form = CategoryForm()
        form.parent_category_id.choices = _parent_service_category_choices()
        if request.method == "POST":
            if form.validate_on_submit():
                try:
                    create_service_category(
                        name_en=form.name_en.data or "",
                        name_mr=form.name_mr.data,
                        description_en=form.description_en.data,
                        description_mr=form.description_mr.data,
                        slug=form.slug.data,
                        display_order=form.display_order.data or 0,
                        is_active=bool(form.is_active.data),
                        service_domain=(form.service_domain.data or "general"),
                        parent_category_id=(form.parent_category_id.data or None),
                        admin=get_current_admin(),
                        client_ip=request.remote_addr,
                        user_agent=request.headers.get("User-Agent"),
                    )
                    flash("Service category created cleanly.", "success")
                    return redirect(url_for("admin.service_categories_list"))
                except CatalogValidationError as exc:
                    _attach_field_error(form, exc.field, str(exc))
            else:
                flash("Please fix the highlighted category fields.", "error")
            return (
                render_template(
                    "admin/catalog/category_form.html",
                    kind="service",
                    is_edit=False,
                    form=form,
                    category=None,
                    list_endpoint="admin.service_categories_list",
                    parent_endpoint="admin.services_list",
                    parent_label="Services",
                ),
                400,
            )

        return render_template(
            "admin/catalog/category_form.html",
            kind="service",
            is_edit=False,
            form=form,
            category=None,
            list_endpoint="admin.service_categories_list",
            parent_endpoint="admin.services_list",
            parent_label="Services",
        )

    @admin_bp.route("/services/categories/<int:category_id>/edit/", methods=["GET", "POST"])
    @admin_login_required
    @require_permission("services.manage")
    def service_category_edit(category_id: int):
        try:
            cat = get_service_category_or_404(category_id)
        except CatalogNotFoundError:
            abort(404)

        form = CategoryForm(obj=cat) if request.method == "GET" else CategoryForm()
        form.parent_category_id.choices = _parent_service_category_choices(exclude_id=cat.id)
        if request.method == "GET" and cat.parent_category_id is None:
            form.parent_category_id.data = 0
        if request.method == "POST":
            if form.validate_on_submit():
                try:
                    update_service_category(
                        cat,
                        name_en=form.name_en.data or "",
                        name_mr=form.name_mr.data,
                        description_en=form.description_en.data,
                        description_mr=form.description_mr.data,
                        slug=form.slug.data,
                        display_order=form.display_order.data or 0,
                        is_active=bool(form.is_active.data),
                        service_domain=(form.service_domain.data or cat.service_domain or "general"),
                        parent_category_id=(form.parent_category_id.data or None),
                        admin=get_current_admin(),
                        client_ip=request.remote_addr,
                        user_agent=request.headers.get("User-Agent"),
                    )
                    flash("Service category updated cleanly.", "success")
                    return redirect(url_for("admin.service_categories_list"))
                except CatalogValidationError as exc:
                    _attach_field_error(form, exc.field, str(exc))
            else:
                flash("Please fix the highlighted category fields.", "error")
            return (
                render_template(
                    "admin/catalog/category_form.html",
                    kind="service",
                    is_edit=True,
                    form=form,
                    category=cat,
                    list_endpoint="admin.service_categories_list",
                    parent_endpoint="admin.services_list",
                    parent_label="Services",
                ),
                400,
            )

        return render_template(
            "admin/catalog/category_form.html",
            kind="service",
            is_edit=True,
            form=form,
            category=cat,
            list_endpoint="admin.service_categories_list",
            parent_endpoint="admin.services_list",
            parent_label="Services",
        )

    @admin_bp.post("/services/categories/<int:category_id>/toggle/")
    @admin_login_required
    @require_permission("services.manage")
    def service_category_toggle(category_id: int):
        form = AdminActionForm()
        if not form.validate_on_submit():
            abort(400)
        try:
            cat = get_service_category_or_404(category_id)
        except CatalogNotFoundError:
            abort(404)
        toggle_service_category_status(
            cat,
            admin=get_current_admin(),
            client_ip=request.remote_addr,
            user_agent=request.headers.get("User-Agent"),
        )
        flash(
            f"Service category '{cat.name_en}' is now "
            f"{'active' if cat.is_active else 'inactive'}.",
            "success",
        )
        return redirect(url_for("admin.service_categories_list"))

    @admin_bp.post("/services/categories/<int:category_id>/delete/")
    @admin_login_required
    @require_permission("services.manage")
    def service_category_delete(category_id: int):
        form = AdminActionForm()
        if not form.validate_on_submit():
            abort(400)
        try:
            cat = get_service_category_or_404(category_id)
        except CatalogNotFoundError:
            abort(404)
        try:
            delete_service_category(
                cat,
                admin=get_current_admin(),
                client_ip=request.remote_addr,
                user_agent=request.headers.get("User-Agent"),
            )
            flash(f"Archived empty service category '{cat.name_en}'.", "success")
        except CatalogConflictError as exc:
            flash(str(exc), "error")
        return redirect(url_for("admin.service_categories_list"))

    # ------------------------------------------------------------------
    # Services CRUD
    # ------------------------------------------------------------------

    @admin_bp.get("/services/")
    @admin_login_required
    @require_permission("services.view")
    def services_list():
        search = (request.args.get("q") or "").strip()
        cat_raw = request.args.get("category", type=int)
        status_filter = (request.args.get("status") or "all").strip().lower()
        featured_filter = (request.args.get("featured") or "all").strip().lower()
        domain_filter = (request.args.get("domain") or "all").strip().lower()
        sort_by = (request.args.get("sort") or "order").strip().lower()
        page = request.args.get("page", default=1, type=int)

        services, pagination = list_services_admin(
            search=search,
            category_id=cat_raw,
            status_filter=status_filter,
            featured_filter=featured_filter,
            domain_filter=domain_filter,
            sort_by=sort_by,
            page=page,
            per_page=15,
        )
        categories = (
            db.session.query(ServiceCategory)
            .filter(ServiceCategory.deleted_at.is_(None))
            .order_by(ServiceCategory.display_order.asc(), ServiceCategory.name_en.asc())
            .all()
        )
        rows = []
        for svc in services:
            tr_en = svc.get_translation("en", fallback="__none__")
            tr_mr = svc.get_translation("mr", fallback="__none__")
            rows.append(
                {
                    "service": svc,
                    "title_en": tr_en.title if tr_en else svc.slug,
                    "title_mr": tr_mr.title if tr_mr else None,
                    "thumb_url": resolve_public_thumbnail_url(
                        svc.image_path, cloudinary_url=svc.cloudinary_url
                    )
                    or resolve_public_media_url(
                        svc.image_path, cloudinary_url=svc.cloudinary_url
                    ),
                    "impact": get_service_impact_counts(svc.id),
                }
            )

        return render_template(
            "admin/catalog/services_list.html",
            rows=rows,
            pagination=pagination,
            categories=categories,
            search_query=search,
            selected_category=cat_raw,
            status_filter=status_filter,
            featured_filter=featured_filter,
            domain_filter=domain_filter,
            sort_by=sort_by,
            action_form=AdminActionForm(),
            can_manage=bool(
                get_current_admin() and get_current_admin().has_permission("services.manage")
            ),
        )

    @admin_bp.route("/services/new/", methods=["GET", "POST"])
    @admin_login_required
    @require_permission("services.manage")
    def service_create():
        choices = _active_service_category_choices()
        if not choices:
            flash(
                "Create at least one Service Category before adding a service.",
                "warning",
            )
            return redirect(url_for("admin.service_category_create"))

        form = ServiceForm()
        form.category_id.choices = choices
        if request.method == "POST":
            if form.validate_on_submit():
                try:
                    create_service(
                        category_id=form.category_id.data,
                        slug=form.slug.data,
                        service_domain=(form.service_domain.data or "general"),
                        pricing_mode=(form.pricing_mode.data or "starting_from"),
                        estimated_turnaround=form.estimated_turnaround.data,
                        starting_price=form.starting_price.data,
                        display_order=form.display_order.data or 0,
                        is_featured=bool(form.is_featured.data),
                        is_active=bool(form.is_active.data),
                        image_file=request.files.get(form.cover_image.name),
                        image_alt_en=form.image_alt_en.data,
                        image_alt_mr=form.image_alt_mr.data,
                        title_en=form.title_en.data or "",
                        short_description_en=form.short_description_en.data,
                        description_en=form.description_en.data or "",
                        seo_title_en=form.seo_title_en.data,
                        seo_description_en=form.seo_description_en.data,
                        title_mr=form.title_mr.data,
                        short_description_mr=form.short_description_mr.data,
                        description_mr=form.description_mr.data,
                        seo_title_mr=form.seo_title_mr.data,
                        seo_description_mr=form.seo_description_mr.data,
                        admin=get_current_admin(),
                        client_ip=request.remote_addr,
                        user_agent=request.headers.get("User-Agent"),
                    )
                    flash("Service created and saved cleanly.", "success")
                    return redirect(url_for("admin.services_list"))
                except (CatalogValidationError, CatalogImageError, ValueError) as exc:
                    field_name = getattr(exc, "field", None) or (
                        "cover_image" if isinstance(exc, CatalogImageError) else None
                    )
                    _attach_field_error(form, field_name, str(exc))
            else:
                flash("Please fix the highlighted service fields.", "error")
            return (
                render_template(
                    "admin/catalog/service_form.html",
                    is_edit=False,
                    form=form,
                    service=None,
                    preview_url=None,
                    impact=None,
                ),
                400,
            )

        return render_template(
            "admin/catalog/service_form.html",
            is_edit=False,
            form=form,
            service=None,
            preview_url=None,
            impact=None,
        )

    @admin_bp.route("/services/<int:service_id>/edit/", methods=["GET", "POST"])
    @admin_login_required
    @require_permission("services.manage")
    def service_edit(service_id: int):
        try:
            svc = get_service_or_404(service_id)
        except CatalogNotFoundError:
            abort(404)

        choices = _active_service_category_choices()
        form = _hydrate_service_form(svc) if request.method == "GET" else ServiceForm()
        form.category_id.choices = choices
        preview_url = resolve_public_media_url(
            svc.image_path, cloudinary_url=svc.cloudinary_url
        )
        impact = get_service_impact_counts(svc.id)

        if request.method == "POST":
            if form.validate_on_submit():
                try:
                    update_service(
                        svc,
                        category_id=form.category_id.data,
                        slug=form.slug.data,
                        service_domain=(form.service_domain.data or svc.service_domain or "general"),
                        pricing_mode=(form.pricing_mode.data or svc.pricing_mode or "starting_from"),
                        estimated_turnaround=form.estimated_turnaround.data,
                        starting_price=form.starting_price.data,
                        display_order=form.display_order.data or 0,
                        is_featured=bool(form.is_featured.data),
                        is_active=bool(form.is_active.data),
                        image_file=request.files.get(form.cover_image.name),
                        remove_image=bool(form.remove_cover_image.data),
                        image_alt_en=form.image_alt_en.data,
                        image_alt_mr=form.image_alt_mr.data,
                        title_en=form.title_en.data or "",
                        short_description_en=form.short_description_en.data,
                        description_en=form.description_en.data or "",
                        seo_title_en=form.seo_title_en.data,
                        seo_description_en=form.seo_description_en.data,
                        title_mr=form.title_mr.data,
                        short_description_mr=form.short_description_mr.data,
                        description_mr=form.description_mr.data,
                        seo_title_mr=form.seo_title_mr.data,
                        seo_description_mr=form.seo_description_mr.data,
                        admin=get_current_admin(),
                        client_ip=request.remote_addr,
                        user_agent=request.headers.get("User-Agent"),
                    )
                    flash("Service updated cleanly.", "success")
                    return redirect(url_for("admin.services_list"))
                except (CatalogValidationError, CatalogImageError, ValueError) as exc:
                    field_name = getattr(exc, "field", None) or (
                        "cover_image" if isinstance(exc, CatalogImageError) else None
                    )
                    _attach_field_error(form, field_name, str(exc))
            else:
                flash("Please fix the highlighted service fields.", "error")
            return (
                render_template(
                    "admin/catalog/service_form.html",
                    is_edit=True,
                    form=form,
                    service=svc,
                    preview_url=preview_url,
                    impact=impact,
                ),
                400,
            )

        return render_template(
            "admin/catalog/service_form.html",
            is_edit=True,
            form=form,
            service=svc,
            preview_url=preview_url,
            impact=impact,
        )

    @admin_bp.post("/services/<int:service_id>/toggle/")
    @admin_login_required
    @require_permission("services.manage")
    def service_toggle(service_id: int):
        form = AdminActionForm()
        if not form.validate_on_submit():
            abort(400)
        try:
            svc = get_service_or_404(service_id)
        except CatalogNotFoundError:
            abort(404)
        toggle_service_status(
            svc,
            admin=get_current_admin(),
            client_ip=request.remote_addr,
            user_agent=request.headers.get("User-Agent"),
        )
        flash(
            f"Service '{svc.slug}' is now {'active' if svc.is_active else 'inactive'}.",
            "success",
        )
        return redirect(url_for("admin.services_list"))

    @admin_bp.post("/services/<int:service_id>/delete/")
    @admin_login_required
    @require_permission("services.manage")
    def service_delete(service_id: int):
        form = AdminActionForm()
        if not form.validate_on_submit():
            abort(400)
        try:
            svc = get_service_or_404(service_id)
        except CatalogNotFoundError:
            abort(404)
        impact = archive_service(
            svc,
            admin=get_current_admin(),
            client_ip=request.remote_addr,
            user_agent=request.headers.get("User-Agent"),
        )
        msg = f"Archived service '{svc.slug}' cleanly from public catalog."
        if impact["enquiries_count"]:
            msg += f" Preserved {impact['enquiries_count']} enquiry record(s)."
        flash(msg, "success")
        return redirect(url_for("admin.services_list"))

    # ------------------------------------------------------------------
    # Portfolio Categories
    # ------------------------------------------------------------------

    @admin_bp.get("/portfolio/categories/")
    @admin_login_required
    @require_permission("portfolio.view")
    def portfolio_categories_list():
        search = (request.args.get("q") or "").strip()
        status_filter = (request.args.get("status") or "all").strip().lower()
        rows = list_portfolio_categories_admin(search=search, status_filter=status_filter)
        return render_template(
            "admin/catalog/categories_list.html",
            kind="portfolio",
            page_title="Portfolio Categories",
            entity_singular="Portfolio Category",
            rows=rows,
            search_query=search,
            status_filter=status_filter,
            action_form=AdminActionForm(),
            create_endpoint="admin.portfolio_category_create",
            edit_endpoint="admin.portfolio_category_edit",
            toggle_endpoint="admin.portfolio_category_toggle",
            delete_endpoint="admin.portfolio_category_delete",
            back_endpoint="admin.portfolio_list",
            back_label="All Projects",
            can_manage=bool(
                get_current_admin() and get_current_admin().has_permission("portfolio.manage")
            ),
        )

    @admin_bp.route("/portfolio/categories/new/", methods=["GET", "POST"])
    @admin_login_required
    @require_permission("portfolio.manage")
    def portfolio_category_create():
        form = CategoryForm()
        if request.method == "POST":
            if form.validate_on_submit():
                try:
                    create_portfolio_category(
                        name_en=form.name_en.data or "",
                        name_mr=form.name_mr.data,
                        description_en=form.description_en.data,
                        description_mr=form.description_mr.data,
                        slug=form.slug.data,
                        display_order=form.display_order.data or 0,
                        is_active=bool(form.is_active.data),
                        admin=get_current_admin(),
                        client_ip=request.remote_addr,
                        user_agent=request.headers.get("User-Agent"),
                    )
                    flash("Portfolio category created cleanly.", "success")
                    return redirect(url_for("admin.portfolio_categories_list"))
                except CatalogValidationError as exc:
                    _attach_field_error(form, exc.field, str(exc))
            else:
                flash("Please fix the highlighted category fields.", "error")
            return (
                render_template(
                    "admin/catalog/category_form.html",
                    kind="portfolio",
                    is_edit=False,
                    form=form,
                    category=None,
                    list_endpoint="admin.portfolio_categories_list",
                    parent_endpoint="admin.portfolio_list",
                    parent_label="Portfolio",
                ),
                400,
            )

        return render_template(
            "admin/catalog/category_form.html",
            kind="portfolio",
            is_edit=False,
            form=form,
            category=None,
            list_endpoint="admin.portfolio_categories_list",
            parent_endpoint="admin.portfolio_list",
            parent_label="Portfolio",
        )

    @admin_bp.route("/portfolio/categories/<int:category_id>/edit/", methods=["GET", "POST"])
    @admin_login_required
    @require_permission("portfolio.manage")
    def portfolio_category_edit(category_id: int):
        try:
            cat = get_portfolio_category_or_404(category_id)
        except CatalogNotFoundError:
            abort(404)

        form = CategoryForm(obj=cat) if request.method == "GET" else CategoryForm()
        if request.method == "POST":
            if form.validate_on_submit():
                try:
                    update_portfolio_category(
                        cat,
                        name_en=form.name_en.data or "",
                        name_mr=form.name_mr.data,
                        description_en=form.description_en.data,
                        description_mr=form.description_mr.data,
                        slug=form.slug.data,
                        display_order=form.display_order.data or 0,
                        is_active=bool(form.is_active.data),
                        admin=get_current_admin(),
                        client_ip=request.remote_addr,
                        user_agent=request.headers.get("User-Agent"),
                    )
                    flash("Portfolio category updated cleanly.", "success")
                    return redirect(url_for("admin.portfolio_categories_list"))
                except CatalogValidationError as exc:
                    _attach_field_error(form, exc.field, str(exc))
            else:
                flash("Please fix the highlighted category fields.", "error")
            return (
                render_template(
                    "admin/catalog/category_form.html",
                    kind="portfolio",
                    is_edit=True,
                    form=form,
                    category=cat,
                    list_endpoint="admin.portfolio_categories_list",
                    parent_endpoint="admin.portfolio_list",
                    parent_label="Portfolio",
                ),
                400,
            )

        return render_template(
            "admin/catalog/category_form.html",
            kind="portfolio",
            is_edit=True,
            form=form,
            category=cat,
            list_endpoint="admin.portfolio_categories_list",
            parent_endpoint="admin.portfolio_list",
            parent_label="Portfolio",
        )

    @admin_bp.post("/portfolio/categories/<int:category_id>/toggle/")
    @admin_login_required
    @require_permission("portfolio.manage")
    def portfolio_category_toggle(category_id: int):
        form = AdminActionForm()
        if not form.validate_on_submit():
            abort(400)
        try:
            cat = get_portfolio_category_or_404(category_id)
        except CatalogNotFoundError:
            abort(404)
        toggle_portfolio_category_status(
            cat,
            admin=get_current_admin(),
            client_ip=request.remote_addr,
            user_agent=request.headers.get("User-Agent"),
        )
        flash(
            f"Portfolio category '{cat.name_en}' is now "
            f"{'active' if cat.is_active else 'inactive'}.",
            "success",
        )
        return redirect(url_for("admin.portfolio_categories_list"))

    @admin_bp.post("/portfolio/categories/<int:category_id>/delete/")
    @admin_login_required
    @require_permission("portfolio.manage")
    def portfolio_category_delete(category_id: int):
        form = AdminActionForm()
        if not form.validate_on_submit():
            abort(400)
        try:
            cat = get_portfolio_category_or_404(category_id)
        except CatalogNotFoundError:
            abort(404)
        try:
            delete_portfolio_category(
                cat,
                admin=get_current_admin(),
                client_ip=request.remote_addr,
                user_agent=request.headers.get("User-Agent"),
            )
            flash(f"Archived empty portfolio category '{cat.name_en}'.", "success")
        except CatalogConflictError as exc:
            flash(str(exc), "error")
        return redirect(url_for("admin.portfolio_categories_list"))

    # ------------------------------------------------------------------
    # Portfolio Projects & Gallery Media Management
    # ------------------------------------------------------------------

    @admin_bp.get("/portfolio/")
    @admin_login_required
    @require_permission("portfolio.view")
    def portfolio_list():
        search = (request.args.get("q") or "").strip()
        cat_raw = request.args.get("category", type=int)
        status_filter = (request.args.get("status") or "all").strip().lower()
        media_filter = (request.args.get("media") or "all").strip().lower()
        featured_filter = (request.args.get("featured") or "all").strip().lower()
        domain_filter = (request.args.get("domain") or "all").strip().lower()
        sort_by = (request.args.get("sort") or "order").strip().lower()
        page = request.args.get("page", default=1, type=int)

        date_from_str = (request.args.get("date_from") or "").strip()
        date_to_str = (request.args.get("date_to") or "").strip()
        date_from: date | None = None
        date_to: date | None = None
        if date_from_str:
            try:
                date_from = date.fromisoformat(date_from_str)
            except ValueError:
                flash("Invalid 'from' completion date filter.", "warning")
                date_from_str = ""
        if date_to_str:
            try:
                date_to = date.fromisoformat(date_to_str)
            except ValueError:
                flash("Invalid 'to' completion date filter.", "warning")
                date_to_str = ""

        projects, pagination = list_portfolio_projects_admin(
            search=search,
            category_id=cat_raw,
            status_filter=status_filter,
            media_filter=media_filter,
            featured_filter=featured_filter,
            domain_filter=domain_filter,
            date_from=date_from,
            date_to=date_to,
            sort_by=sort_by,
            page=page,
            per_page=15,
        )
        categories = (
            db.session.query(PortfolioCategory)
            .filter(PortfolioCategory.deleted_at.is_(None))
            .order_by(PortfolioCategory.display_order.asc(), PortfolioCategory.name_en.asc())
            .all()
        )
        rows = []
        like_counts = dict(
            db.session.query(PortfolioLike.project_id, func.count(PortfolioLike.id))
            .filter(PortfolioLike.project_id.in_([proj.id for proj in projects]))
            .group_by(PortfolioLike.project_id)
            .all()
        ) if projects else {}
        for proj in projects:
            tr_en = proj.get_translation("en", fallback="__none__")
            tr_mr = proj.get_translation("mr", fallback="__none__")
            cover = proj.cover_media
            thumb_url = (
                resolve_public_thumbnail_url(
                    cover.image_path, cloudinary_url=cover.cloudinary_url
                )
                or resolve_public_media_url(
                    cover.image_path, cloudinary_url=cover.cloudinary_url
                )
                if cover
                else None
            )
            rows.append(
                {
                    "project": proj,
                    "title_en": tr_en.title if tr_en else proj.slug,
                    "title_mr": tr_mr.title if tr_mr else None,
                    "thumb_url": thumb_url,
                    "media_count": len(proj.media_items),
                    "likes_count": int(like_counts.get(proj.id, 0)),
                }
            )

        return render_template(
            "admin/catalog/portfolio_list.html",
            rows=rows,
            pagination=pagination,
            categories=categories,
            search_query=search,
            selected_category=cat_raw,
            status_filter=status_filter,
            media_filter=media_filter,
            featured_filter=featured_filter,
            domain_filter=domain_filter,
            date_from_str=date_from_str,
            date_to_str=date_to_str,
            sort_by=sort_by,
            action_form=AdminActionForm(),
            can_manage=bool(
                get_current_admin() and get_current_admin().has_permission("portfolio.manage")
            ),
        )

    @admin_bp.route("/portfolio/new/", methods=["GET", "POST"])
    @admin_login_required
    @require_permission("portfolio.manage")
    def portfolio_create():
        cat_choices = _active_portfolio_category_choices()
        if not cat_choices:
            flash(
                "Create at least one Portfolio Category before adding a project.",
                "warning",
            )
            return redirect(url_for("admin.portfolio_category_create"))

        form = PortfolioProjectForm()
        form.category_id.choices = cat_choices
        form.service_id.choices = _related_service_choices()
        post_type = "image"

        if request.method == "POST":
            post_type = request.form.get("post_type")
            if post_type is None:
                post_type = (
                    "video"
                    if request.form.get("portfolio_domain") == "bailgada_video"
                    else "image"
                )
            publish_action = request.form.get("publish_action")
            if publish_action is None:
                publish_action = "publish" if form.is_published.data else "draft"
            type_error = post_type not in {"image", "video"}
            if post_type not in {"image", "video"}:
                post_type = "image"
            media_field = None
            media_error = None
            if publish_action == "publish":
                media_field, media_error = _validate_portfolio_publish_media(
                    post_type=post_type,
                    video_file=request.files.get(form.video_file.name),
                    image_files=request.files.getlist(form.initial_images.name),
                    external_embed_url=form.external_embed_url.data,
                )

            if form.validate_on_submit() and not type_error and not media_error:
                try:
                    raw_display_order = request.form.get(form.display_order.name, "").strip()
                    entered_slug = (form.slug.data or "").strip()
                    title_en = form.title_en.data or ""
                    if not entered_slug or entered_slug == slugify_text(title_en):
                        entered_slug = _automatic_portfolio_slug(title_en)
                    proj = create_portfolio_project(
                        category_id=form.category_id.data,
                        service_id=(form.service_id.data or None),
                        slug=entered_slug,
                        portfolio_domain="bailgada_video" if post_type == "video" else "banner",
                        dimensions_label=form.dimensions_label.data,
                        tags=form.tags.data,
                        event_name=form.event_name.data,
                        event_location=form.event_location.data,
                        video_file=request.files.get(form.video_file.name),
                        external_embed_url=form.external_embed_url.data,
                        client_showcase_consent=bool(form.client_showcase_consent.data),
                        client_name=form.client_name.data,
                        completion_date=form.completion_date.data,
                        display_order=(
                            int(raw_display_order)
                            if raw_display_order
                            else _next_portfolio_display_order()
                        ),
                        is_featured=bool(form.is_featured.data),
                        is_published=publish_action == "publish",
                        title_en=title_en,
                        short_description_en=form.short_description_en.data,
                        description_en=form.description_en.data or form.short_description_en.data or "",
                        seo_title_en=form.seo_title_en.data,
                        seo_description_en=form.seo_description_en.data,
                        title_mr=form.title_mr.data,
                        short_description_mr=form.short_description_mr.data,
                        description_mr=form.description_mr.data or form.short_description_mr.data,
                        seo_title_mr=form.seo_title_mr.data,
                        seo_description_mr=form.seo_description_mr.data,
                        initial_images=request.files.getlist(form.initial_images.name),
                        initial_cover_index=request.form.get("initial_cover_index", "0") or "0",
                        admin=get_current_admin(),
                        client_ip=request.remote_addr,
                        user_agent=request.headers.get("User-Agent"),
                    )
                    flash(
                        "Post published successfully."
                        if publish_action == "publish"
                        else "Draft saved successfully.",
                        "success",
                    )
                    return redirect(url_for("admin.portfolio_media", project_id=proj.id))
                except (CatalogValidationError, CatalogImageError, ValueError) as exc:
                    field_name = getattr(exc, "field", None) or (
                        "initial_images" if isinstance(exc, CatalogImageError) else None
                    )
                    _attach_field_error(form, field_name, str(exc))
                except SQLAlchemyError:
                    db.session.rollback()
                    flash(
                        "Could not save post due to a temporary database error. Nothing was lost; please try again.",
                        "error",
                    )
                    return (
                        render_template(
                            "admin/catalog/portfolio_form.html",
                            is_edit=False,
                            form=form,
                            project=None,
                            post_type=post_type,
                        ),
                        503,
                    )
            else:
                if type_error:
                    _attach_field_error(form, None, "Choose Banner / Photo or Video.")
                elif media_error:
                    _attach_field_error(form, media_field, media_error)
                flash("Please fix the highlighted project fields.", "error")
            return (
                render_template(
                    "admin/catalog/portfolio_form.html",
                    is_edit=False,
                    form=form,
                    project=None,
                    post_type=post_type,
                ),
                400,
            )

        return render_template(
            "admin/catalog/portfolio_form.html",
            is_edit=False,
            form=form,
            project=None,
            post_type=post_type,
        )

    @admin_bp.route("/portfolio/<int:project_id>/edit/", methods=["GET", "POST"])
    @admin_login_required
    @require_permission("portfolio.manage")
    def portfolio_edit(project_id: int):
        try:
            proj = get_portfolio_project_or_404(project_id)
        except CatalogNotFoundError:
            abort(404)

        form = _hydrate_project_form(proj) if request.method == "GET" else PortfolioProjectForm()
        form.category_id.choices = _active_portfolio_category_choices()
        form.service_id.choices = _related_service_choices()
        video_url = resolve_public_video_url(
            proj.video_media_path, cloudinary_url=proj.video_cloudinary_url
        )
        cover_url = (
            resolve_public_media_url(
                proj.cover_media.image_path,
                cloudinary_url=proj.cover_media.cloudinary_url,
            )
            if proj.cover_media
            else None
        )
        post_type = (
            "video"
            if proj.video_media_path
            or proj.video_cloudinary_url
            or proj.external_embed_url
            or proj.portfolio_domain == "bailgada_video"
            else "image"
        )

        if request.method == "POST":
            publish_action = request.form.get("publish_action")
            if publish_action is None:
                publish_action = "publish" if form.is_published.data else "draft"
            type_error = post_type not in {"image", "video"}
            if post_type not in {"image", "video"}:
                post_type = "image"
            media_field = None
            media_error = None
            if publish_action == "publish":
                media_field, media_error = _validate_portfolio_publish_media(
                    post_type=post_type,
                    video_file=request.files.get(form.video_file.name),
                    image_files=[],
                    external_embed_url=form.external_embed_url.data,
                    remove_video=bool(form.remove_video.data),
                    project=proj,
                )

            if form.validate_on_submit() and not type_error and not media_error:
                try:
                    raw_display_order = request.form.get(form.display_order.name, "").strip()
                    update_portfolio_project(
                        proj,
                        category_id=form.category_id.data,
                        service_id=(form.service_id.data or None),
                        slug=form.slug.data,
                        portfolio_domain="bailgada_video" if post_type == "video" else "banner",
                        dimensions_label=form.dimensions_label.data,
                        tags=form.tags.data,
                        event_name=form.event_name.data,
                        event_location=form.event_location.data,
                        video_file=request.files.get(form.video_file.name),
                        remove_video=bool(form.remove_video.data),
                        external_embed_url=form.external_embed_url.data,
                        client_showcase_consent=bool(form.client_showcase_consent.data),
                        client_name=form.client_name.data,
                        completion_date=form.completion_date.data,
                        display_order=(
                            int(raw_display_order)
                            if raw_display_order
                            else proj.display_order
                        ),
                        is_featured=bool(form.is_featured.data),
                        is_published=publish_action == "publish",
                        title_en=form.title_en.data or "",
                        short_description_en=form.short_description_en.data,
                        description_en=form.description_en.data or form.short_description_en.data or "",
                        seo_title_en=form.seo_title_en.data,
                        seo_description_en=form.seo_description_en.data,
                        title_mr=form.title_mr.data,
                        short_description_mr=form.short_description_mr.data,
                        description_mr=form.description_mr.data or form.short_description_mr.data,
                        seo_title_mr=form.seo_title_mr.data,
                        seo_description_mr=form.seo_description_mr.data,
                        admin=get_current_admin(),
                        client_ip=request.remote_addr,
                        user_agent=request.headers.get("User-Agent"),
                    )
                    flash(
                        "Post published successfully."
                        if publish_action == "publish"
                        else "Post saved as a draft.",
                        "success",
                    )
                    return redirect(url_for("admin.portfolio_list"))
                except (CatalogValidationError, ValueError) as exc:
                    _attach_field_error(form, getattr(exc, "field", None), str(exc))
                except SQLAlchemyError:
                    db.session.rollback()
                    flash(
                        "Could not update post due to a temporary database error. Previous saved data is preserved; please try again.",
                        "error",
                    )
                    return (
                        render_template(
                            "admin/catalog/portfolio_form.html",
                            is_edit=True,
                            form=form,
                            project=proj,
                            video_url=video_url,
                            cover_url=cover_url,
                            post_type=post_type,
                        ),
                        503,
                    )
            else:
                if type_error:
                    _attach_field_error(form, None, "Choose Banner / Photo or Video.")
                elif media_error:
                    _attach_field_error(form, media_field, media_error)
                flash("Please fix the highlighted project fields.", "error")
            return (
                render_template(
                    "admin/catalog/portfolio_form.html",
                    is_edit=True,
                    form=form,
                    project=proj,
                    video_url=video_url,
                    cover_url=cover_url,
                    post_type=post_type,
                ),
                400,
            )

        return render_template(
            "admin/catalog/portfolio_form.html",
            is_edit=True,
            form=form,
            project=proj,
            video_url=video_url,
            cover_url=cover_url,
            post_type=post_type,
        )

    @admin_bp.post("/portfolio/<int:project_id>/toggle/")
    @admin_login_required
    @require_permission("portfolio.manage")
    def portfolio_toggle(project_id: int):
        form = AdminActionForm()
        if not form.validate_on_submit():
            abort(400)
        try:
            proj = get_portfolio_project_or_404(project_id)
        except CatalogNotFoundError:
            abort(404)
        toggle_portfolio_published(
            proj,
            admin=get_current_admin(),
            client_ip=request.remote_addr,
            user_agent=request.headers.get("User-Agent"),
        )
        flash(
            f"Project '{proj.slug}' is now "
            f"{'published' if proj.is_published else 'draft (private)'}.",
            "success",
        )
        return redirect(url_for("admin.portfolio_list"))

    @admin_bp.post("/portfolio/<int:project_id>/delete/")
    @admin_login_required
    @require_permission("portfolio.manage")
    def portfolio_delete(project_id: int):
        form = AdminActionForm()
        if not form.validate_on_submit():
            abort(400)
        try:
            proj = get_portfolio_project_or_404(project_id)
        except CatalogNotFoundError:
            abort(404)
        archive_portfolio_project(
            proj,
            admin=get_current_admin(),
            client_ip=request.remote_addr,
            user_agent=request.headers.get("User-Agent"),
        )
        flash(f"Archived portfolio project '{proj.slug}'.", "success")
        return redirect(url_for("admin.portfolio_list"))

    @admin_bp.get("/portfolio/<int:project_id>/media/")
    @admin_login_required
    @require_permission("portfolio.view")
    def portfolio_media(project_id: int):
        try:
            proj = get_portfolio_project_or_404(project_id)
        except CatalogNotFoundError:
            abort(404)

        tr_en = proj.get_translation("en", fallback="mr")
        upload_form = PortfolioMediaUploadForm()
        action_form = AdminActionForm()

        gallery_rows = []
        for item in proj.media_items:
            item_form = PortfolioMediaUpdateForm(
                alt_text_en=item.alt_text_en or "",
                alt_text_mr=item.alt_text_mr or "",
                display_order=item.display_order,
                is_cover=item.is_cover,
            )
            gallery_rows.append(
                {
                    "media": item,
                    "url": resolve_public_media_url(
                        item.image_path, cloudinary_url=item.cloudinary_url
                    ),
                    "thumb_url": resolve_public_thumbnail_url(
                        item.image_path, cloudinary_url=item.cloudinary_url
                    )
                    or resolve_public_media_url(
                        item.image_path, cloudinary_url=item.cloudinary_url
                    ),
                    "form": item_form,
                }
            )

        return render_template(
            "admin/catalog/portfolio_media.html",
            project=proj,
            project_title=tr_en.title if tr_en else proj.slug,
            gallery_rows=gallery_rows,
            upload_form=upload_form,
            action_form=action_form,
            can_manage=bool(
                get_current_admin() and get_current_admin().has_permission("portfolio.manage")
            ),
        )

    @admin_bp.post("/portfolio/<int:project_id>/media/upload/")
    @admin_login_required
    @require_permission("portfolio.manage")
    def portfolio_media_upload(project_id: int):
        try:
            proj = get_portfolio_project_or_404(project_id)
        except CatalogNotFoundError:
            abort(404)

        form = PortfolioMediaUploadForm()
        if not form.validate_on_submit():
            flash("Invalid image upload submission.", "error")
            return redirect(url_for("admin.portfolio_media", project_id=proj.id))

        try:
            created = add_project_media_batch(
                proj,
                files=request.files.getlist(form.images.name),
                alt_text_en=form.alt_text_en.data,
                alt_text_mr=form.alt_text_mr.data,
                make_first_cover=bool(form.make_first_cover.data),
                admin=get_current_admin(),
                client_ip=request.remote_addr,
                user_agent=request.headers.get("User-Agent"),
            )
            flash(f"Uploaded {len(created)} gallery image(s) cleanly.", "success")
            return redirect(url_for("admin.portfolio_media", project_id=proj.id))
        except (CatalogValidationError, CatalogImageError, ValueError) as exc:
            flash(str(exc), "error")
            gallery_rows = [
                {
                    "media": item,
                    "url": resolve_public_media_url(
                        item.image_path, cloudinary_url=item.cloudinary_url
                    ),
                    "thumb_url": resolve_public_thumbnail_url(
                        item.image_path, cloudinary_url=item.cloudinary_url
                    )
                    or resolve_public_media_url(
                        item.image_path, cloudinary_url=item.cloudinary_url
                    ),
                    "form": PortfolioMediaUpdateForm(
                        alt_text_en=item.alt_text_en or "",
                        alt_text_mr=item.alt_text_mr or "",
                        display_order=item.display_order,
                        is_cover=item.is_cover,
                    ),
                }
                for item in proj.media_items
            ]
            tr_en = proj.get_translation("en", fallback="mr")
            return (
                render_template(
                    "admin/catalog/portfolio_media.html",
                    project=proj,
                    project_title=tr_en.title if tr_en else proj.slug,
                    gallery_rows=gallery_rows,
                    upload_form=form,
                    action_form=AdminActionForm(),
                    can_manage=True,
                ),
                400,
            )

    @admin_bp.post("/portfolio/<int:project_id>/media/<int:media_id>/update/")
    @admin_login_required
    @require_permission("portfolio.manage")
    def portfolio_media_update(project_id: int, media_id: int):
        try:
            proj = get_portfolio_project_or_404(project_id)
        except CatalogNotFoundError:
            abort(404)

        form = PortfolioMediaUpdateForm()
        if not form.validate_on_submit():
            flash("Please check gallery image metadata fields.", "error")
            return redirect(url_for("admin.portfolio_media", project_id=proj.id))

        try:
            update_project_media_item(
                proj,
                media_id,
                alt_text_en=form.alt_text_en.data,
                alt_text_mr=form.alt_text_mr.data,
                display_order=form.display_order.data or 0,
                is_cover=bool(form.is_cover.data),
                replacement_file=request.files.get(form.replacement_image.name),
                admin=get_current_admin(),
                client_ip=request.remote_addr,
                user_agent=request.headers.get("User-Agent"),
            )
            flash("Gallery image updated cleanly.", "success")
        except CatalogNotFoundError:
            abort(404)
        except (CatalogValidationError, CatalogImageError, ValueError) as exc:
            flash(str(exc), "error")

        return redirect(url_for("admin.portfolio_media", project_id=proj.id))

    @admin_bp.post("/portfolio/<int:project_id>/media/<int:media_id>/set-cover/")
    @admin_login_required
    @require_permission("portfolio.manage")
    def portfolio_media_set_cover(project_id: int, media_id: int):
        form = AdminActionForm()
        if not form.validate_on_submit():
            abort(400)
        try:
            proj = get_portfolio_project_or_404(project_id)
            set_project_cover_media(
                proj,
                media_id,
                admin=get_current_admin(),
                client_ip=request.remote_addr,
                user_agent=request.headers.get("User-Agent"),
            )
        except CatalogNotFoundError:
            abort(404)
        flash("Cover image updated.", "success")
        return redirect(url_for("admin.portfolio_media", project_id=proj.id))

    @admin_bp.post("/portfolio/<int:project_id>/media/<int:media_id>/move/")
    @admin_login_required
    @require_permission("portfolio.manage")
    def portfolio_media_move(project_id: int, media_id: int):
        form = AdminActionForm()
        if not form.validate_on_submit():
            abort(400)
        direction = (request.form.get("direction") or "").strip().lower()
        if direction not in {"up", "down"}:
            abort(400)
        try:
            proj = get_portfolio_project_or_404(project_id)
            move_project_media(
                proj,
                media_id,
                direction,
                admin=get_current_admin(),
                client_ip=request.remote_addr,
                user_agent=request.headers.get("User-Agent"),
            )
        except CatalogNotFoundError:
            abort(404)
        flash("Gallery order updated.", "success")
        return redirect(url_for("admin.portfolio_media", project_id=proj.id))

    @admin_bp.post("/portfolio/<int:project_id>/media/reorder/")
    @admin_login_required
    @require_permission("portfolio.manage")
    def portfolio_media_reorder(project_id: int):
        try:
            proj = get_portfolio_project_or_404(project_id)
        except CatalogNotFoundError:
            abort(404)

        payload = request.get_json(silent=True) or {}
        raw_ids = payload.get("order") or []
        try:
            ordered_ids = [int(item) for item in raw_ids]
            reorder_project_media(
                proj,
                ordered_ids,
                admin=get_current_admin(),
                client_ip=request.remote_addr,
                user_agent=request.headers.get("User-Agent"),
            )
            return jsonify({"status": "ok", "order": ordered_ids}), 200
        except (CatalogValidationError, TypeError, ValueError) as exc:
            return jsonify({"error": str(exc)}), 400

    @admin_bp.post("/portfolio/<int:project_id>/media/<int:media_id>/delete/")
    @admin_login_required
    @require_permission("portfolio.manage")
    def portfolio_media_delete(project_id: int, media_id: int):
        form = AdminActionForm()
        if not form.validate_on_submit():
            abort(400)
        try:
            proj = get_portfolio_project_or_404(project_id)
            delete_project_media_item(
                proj,
                media_id,
                admin=get_current_admin(),
                client_ip=request.remote_addr,
                user_agent=request.headers.get("User-Agent"),
            )
        except CatalogNotFoundError:
            abort(404)
        flash("Gallery image deleted cleanly.", "success")
        return redirect(url_for("admin.portfolio_media", project_id=proj.id))
