"""Protected administration routes, authentication, RBAC views, and real-data dashboard."""

from __future__ import annotations

from flask import (
    Blueprint,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from sqlalchemy import func
from sqlalchemy.orm import joinedload, selectinload

from app.extensions import db
from app.forms.admin_catalog_forms import AdminActionForm
from app.forms.admin_forms import (
    AdminLoginForm,
    AdminLogoutForm,
    AdminPasswordForm,
    AdminProfileForm,
)
from app.models.admin import Admin
from app.models.enquiry import Enquiry
from app.models.portfolio import PortfolioLike, PortfolioProject
from app.services.auth_service import (
    AuthenticationError,
    LoginRateLimitError,
    admin_login_required,
    authenticate_admin,
    change_admin_password,
    get_current_admin,
    login_admin_session,
    logout_admin_session,
    require_permission,
    resolve_safe_admin_next,
    update_admin_profile,
)
from app.routes.admin_catalog import register_admin_catalog_routes
from app.routes.admin_crm import register_admin_crm_routes
from app.routes.admin_phase10 import register_admin_phase10_routes
from app.services.dashboard_service import (
    get_dashboard_analytics,
    get_dashboard_operational_queue,
    get_dashboard_summary,
    get_recent_dashboard_activity,
    parse_dashboard_date_range,
)
from app.services.public_catalog import resolve_public_media_url, resolve_public_thumbnail_url


def resolve_admin_lang() -> str:
    """Resolve and persist active admin UI locale ('en' or 'mr'), defaulting cleanly to 'en'."""
    req_lang = (request.args.get("lang") or "").strip().lower()
    if req_lang in {"en", "mr"}:
        session["admin_lang"] = req_lang
        return req_lang
    stored = (session.get("admin_lang") or "en").strip().lower()
    return "mr" if stored == "mr" else "en"

admin_bp = Blueprint("admin", __name__, url_prefix="/admin")

_NAV_MODULE_DEFS: tuple[dict[str, object], ...] = (
    {
        "key": "dashboard",
        "label": "Dashboard",
        "permission": "dashboard.view",
        "endpoint": "admin.dashboard",
        "match_endpoints": ("admin.dashboard",),
        "icon": "dashboard",
    },
    {
        "key": "posts",
        "label": "All Posts",
        "permission": "portfolio.view",
        "endpoint": "admin.portfolio_list",
        "match_endpoints": (
            "admin.portfolio_list",
            "admin.portfolio_edit",
            "admin.portfolio_media",
        ),
        "icon": "portfolio",
    },
    {
        "key": "add-post",
        "label": "Add New Post",
        "permission": "portfolio.manage",
        "endpoint": "admin.portfolio_create",
        "match_endpoints": ("admin.portfolio_create",),
        "icon": "content",
    },
    {
        "key": "banners",
        "label": "Banner Designs",
        "permission": "portfolio.view",
        "endpoint": "admin.portfolio_list",
        "query": {"domain": "banner"},
        "match_endpoints": ("admin.portfolio_list",),
        "active_query": {"domain": "banner"},
        "icon": "portfolio",
    },
    {
        "key": "photos",
        "label": "Photos",
        "permission": "portfolio.view",
        "endpoint": "admin.portfolio_list",
        "query": {"media": "photo"},
        "match_endpoints": ("admin.portfolio_list",),
        "active_query": {"media": "photo"},
        "icon": "media",
    },
    {
        "key": "videos",
        "label": "Videos",
        "permission": "portfolio.view",
        "endpoint": "admin.portfolio_list",
        "query": {"media": "video"},
        "match_endpoints": ("admin.portfolio_list",),
        "active_query": {"media": "video"},
        "icon": "media",
    },
    {
        "key": "categories",
        "label": "Categories",
        "permission": "portfolio.view",
        "endpoint": "admin.portfolio_categories_list",
        "match_endpoints": (
            "admin.portfolio_categories_list",
            "admin.portfolio_category_create",
            "admin.portfolio_category_edit",
        ),
        "icon": "portfolio",
    },
    {
        "key": "enquiries",
        "label": "Enquiries",
        "permission": "enquiries.view",
        "endpoint": "admin.enquiries_list",
        "match_endpoints": ("admin.enquiries_list", "admin.enquiry_detail"),
        "icon": "enquiries",
    },
    {
        "key": "settings",
        "label": "Settings",
        "permission": ("settings.business.view", "settings.brand.manage"),
        "endpoint": "admin.business_settings",
        "match_endpoints": ("admin.business_settings", "admin.brand_assets"),
        "icon": "settings",
    },
)


def _build_admin_nav(admin: Admin | None) -> list[dict[str, object]]:
    """Return permission-filtered sidebar navigation entries and sub-navigation."""
    if admin is None:
        return []

    current_endpoint = request.endpoint or ""
    items: list[dict[str, object]] = []
    for item in _NAV_MODULE_DEFS:
        perm = item["permission"]
        if isinstance(perm, str) and not admin.has_permission(perm):
            continue
        if isinstance(perm, (tuple, list)) and not any(
            admin.has_permission(p) for p in perm
        ):
            continue
        endpoint = item["endpoint"]
        match_set = item["match_endpoints"]
        if item["key"] == "settings" and not admin.has_permission("settings.business.view"):
            endpoint = "admin.brand_assets"
            match_set = ("admin.brand_assets",)
        query = item.get("query", {})
        active_query = item.get("active_query")
        if active_query:
            query_active = all(
                request.args.get(key) == value
                for key, value in active_query.items()
            )
        elif item["key"] == "posts":
            query_active = (
                not any(request.args.get(key) for key in ("domain", "media"))
                and current_endpoint
                in ("admin.portfolio_list", "admin.portfolio_edit", "admin.portfolio_media")
            )
        else:
            query_active = True

        items.append(
            {
                "key": item["key"],
                "label": item["label"],
                "href": url_for(endpoint, **query) if isinstance(endpoint, str) else None,
                "active": current_endpoint in match_set and query_active,  # type: ignore[operator]
                "icon": item["icon"],
                "children": (),
            }
        )
    return items


@admin_bp.app_context_processor
def inject_admin_context() -> dict[str, object]:
    """Provide authenticated identity, role labels, logout CSRF form, and sidebar nav on /admin paths."""
    if not request.path.startswith("/admin"):
        return {}

    admin = get_current_admin()
    role_names = [role.name for role in admin.roles] if admin is not None else []
    if admin is not None and admin.is_superadmin and "Super Admin" not in role_names:
        role_names.insert(0, "Super Admin")

    return {
        "current_admin": admin,
        "admin_roles": role_names,
        "admin_logout_form": AdminLogoutForm(),
        "admin_nav_modules": _build_admin_nav(admin),
        "admin_active_lang": resolve_admin_lang(),
    }


@admin_bp.route("/login/", methods=["GET", "POST"])
def login():
    """Authenticate an existing administrator account securely."""
    if get_current_admin() is not None:
        return redirect(resolve_safe_admin_next(request.args.get("next")))

    form = AdminLoginForm()
    if request.method == "GET":
        form.next_url.data = request.args.get("next", "")
        return render_template("admin/login.html", form=form), 200

    status_code = 400
    if form.validate_on_submit():
        try:
            admin = authenticate_admin(
                identifier=form.identifier.data or "",
                password=form.password.data or "",
                client_ip=request.remote_addr,
                user_agent=request.headers.get("User-Agent"),
            )
            login_admin_session(admin)
            target = resolve_safe_admin_next(
                form.next_url.data or request.args.get("next")
            )
            return redirect(target)
        except LoginRateLimitError as exc:
            form.password.data = ""
            flash(str(exc), "error")
            status_code = 429
        except AuthenticationError as exc:
            form.password.data = ""
            flash(str(exc), "error")
            status_code = 401
    else:
        form.password.data = ""
        flash("Invalid login credentials.", "error")
        status_code = 400

    return render_template("admin/login.html", form=form), status_code


@admin_bp.post("/logout/")
def logout():
    """Terminate the active administrator session via CSRF-protected POST."""
    form = AdminLogoutForm()
    if not form.validate_on_submit():
        flash("Invalid logout request.", "error")
        if get_current_admin() is not None:
            return redirect(url_for("admin.dashboard"))
        return redirect(url_for("admin.login"))

    logout_admin_session(
        client_ip=request.remote_addr,
        user_agent=request.headers.get("User-Agent"),
    )
    flash("You have been signed out cleanly.", "success")
    return redirect(url_for("admin.login"))


@admin_bp.get("/")
@admin_login_required
@require_permission("dashboard.view")
def dashboard():
    """Render operational summary metrics, date-filtered analytics, and RBAC-gated activity."""
    admin = get_current_admin()
    assert admin is not None

    date_filter = parse_dashboard_date_range(
        preset=request.args.get("range"),
        start_str=request.args.get("start"),
        end_str=request.args.get("end"),
    )
    if date_filter.warning:
        flash(date_filter.warning, "warning")

    summary = get_dashboard_summary(admin)
    analytics = get_dashboard_analytics(admin, date_filter)
    recent = get_recent_dashboard_activity(admin)
    ops_queue = get_dashboard_operational_queue(admin)
    active_lang = resolve_admin_lang()
    can_view_posts = admin.has_permission("portfolio.view")
    recent_projects = (
        db.session.query(PortfolioProject)
        .options(
            joinedload(PortfolioProject.category),
            selectinload(PortfolioProject.translations),
            selectinload(PortfolioProject.media_items),
        )
        .filter(PortfolioProject.deleted_at.is_(None))
        .order_by(PortfolioProject.created_at.desc(), PortfolioProject.id.desc())
        .limit(5)
        .all()
        if can_view_posts
        else []
    )
    popular_project_counts = (
        db.session.query(PortfolioLike.project_id, func.count(PortfolioLike.id).label("like_count"))
        .join(PortfolioProject, PortfolioProject.id == PortfolioLike.project_id)
        .filter(
            PortfolioProject.deleted_at.is_(None),
            PortfolioProject.is_published.is_(True),
        )
        .group_by(PortfolioLike.project_id)
        .order_by(func.count(PortfolioLike.id).desc(), PortfolioLike.project_id.desc())
        .limit(5)
        .all()
        if can_view_posts
        else []
    )
    popular_ids = [project_id for project_id, _count in popular_project_counts]
    popular_projects = (
        db.session.query(PortfolioProject)
        .options(
            joinedload(PortfolioProject.category),
            selectinload(PortfolioProject.translations),
            selectinload(PortfolioProject.media_items),
        )
        .filter(PortfolioProject.id.in_(popular_ids))
        .all()
        if popular_ids
        else []
    )
    popular_by_id = {project.id: project for project in popular_projects}
    popular_rows = [
        {
            "project": popular_by_id[project_id],
            "title": (
                popular_by_id[project_id].get_translation("en", fallback="mr").title
                if popular_by_id[project_id].get_translation("en", fallback="mr")
                else popular_by_id[project_id].slug
            ),
            "likes": int(like_count),
            "thumb_url": (
                resolve_public_thumbnail_url(
                    popular_by_id[project_id].cover_media.image_path,
                    cloudinary_url=popular_by_id[project_id].cover_media.cloudinary_url,
                )
                or resolve_public_media_url(
                    popular_by_id[project_id].cover_media.image_path,
                    cloudinary_url=popular_by_id[project_id].cover_media.cloudinary_url,
                )
                if popular_by_id[project_id].cover_media
                else None
            ),
        }
        for project_id, like_count in popular_project_counts
        if project_id in popular_by_id
    ]
    recent_post_rows = [
        {
            "project": project,
            "title": (
                project.get_translation("en", fallback="mr").title
                if project.get_translation("en", fallback="mr")
                else project.slug
            ),
            "thumb_url": (
                resolve_public_thumbnail_url(
                    project.cover_media.image_path,
                    cloudinary_url=project.cover_media.cloudinary_url,
                )
                or resolve_public_media_url(
                    project.cover_media.image_path,
                    cloudinary_url=project.cover_media.cloudinary_url,
                )
                if project.cover_media
                else None
            ),
        }
        for project in recent_projects
    ]
    recent_enquiries = (
        db.session.query(Enquiry)
        .filter(Enquiry.deleted_at.is_(None))
        .order_by(Enquiry.created_at.desc(), Enquiry.id.desc())
        .limit(5)
        .all()
        if admin.has_permission("enquiries.view")
        else []
    )

    return render_template(
        "admin/dashboard.html",
        date_filter=date_filter,
        summary=summary,
        analytics=analytics,
        recent=recent,
        ops_queue=ops_queue,
        recent_posts=recent_post_rows,
        popular_posts=popular_rows,
        recent_enquiries=recent_enquiries,
        active_lang=active_lang,
        action_form=AdminActionForm(),
    )


@admin_bp.route("/profile/", methods=["GET", "POST"])
@admin_login_required
def profile():
    """View administrator identity/roles and update restricted safe profile fields."""
    admin = get_current_admin()
    assert admin is not None

    profile_form = AdminProfileForm(obj=admin)
    password_form = AdminPasswordForm()

    if request.method == "POST":
        if profile_form.validate_on_submit():
            try:
                update_admin_profile(
                    admin,
                    full_name=profile_form.full_name.data or "",
                    client_ip=request.remote_addr,
                    user_agent=request.headers.get("User-Agent"),
                )
                flash("Your profile display name has been updated.", "success")
                return redirect(url_for("admin.profile"))
            except ValueError as exc:
                flash(str(exc), "error")
        else:
            flash("Please correct the highlighted profile fields.", "error")
        return (
            render_template(
                "admin/profile.html",
                profile_form=profile_form,
                password_form=password_form,
            ),
            400,
        )

    return render_template(
        "admin/profile.html",
        profile_form=profile_form,
        password_form=password_form,
    )


@admin_bp.post("/profile/password/")
@admin_login_required
def change_password():
    """Rotate administrator password after verifying the current password."""
    admin = get_current_admin()
    assert admin is not None

    profile_form = AdminProfileForm(obj=admin)
    password_form = AdminPasswordForm()

    if password_form.validate_on_submit():
        try:
            change_admin_password(
                admin,
                current_password=password_form.current_password.data or "",
                new_password=password_form.new_password.data or "",
                client_ip=request.remote_addr,
                user_agent=request.headers.get("User-Agent"),
            )
            flash("Your password has been updated securely.", "success")
            return redirect(url_for("admin.profile"))
        except (AuthenticationError, ValueError) as exc:
            flash(str(exc), "error")
            return (
                render_template(
                    "admin/profile.html",
                    profile_form=profile_form,
                    password_form=password_form,
                ),
                400,
            )

    flash("Please verify your password fields and try again.", "error")
    return (
        render_template(
            "admin/profile.html",
            profile_form=profile_form,
            password_form=password_form,
        ),
        400,
    )


@admin_bp.get("/access-denied/")
@admin_login_required
def access_denied():
    """Render an authenticated 403 access-denied notice."""
    return render_template("admin/access_denied.html", required_permission=None), 403


register_admin_catalog_routes(admin_bp)
register_admin_crm_routes(admin_bp)
register_admin_phase10_routes(admin_bp)
