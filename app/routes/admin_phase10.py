"""Admin RBAC-enforced routes for Business Settings, Brand Assets, CMS, Media Library & SEO."""

from __future__ import annotations

from typing import Any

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

from app.extensions import db
from app.forms.admin_catalog_forms import AdminActionForm
from app.forms.admin_phase10_forms import (
    BrandAssetsForm,
    BusinessSettingsForm,
    CmsBlockForm,
    MediaMetadataForm,
    MediaReplaceForm,
    MediaUploadForm,
    PageSeoPairForm,
)
from app.models.activity import ActivityLog
from app.models.content import MEDIA_ASSET_CATEGORIES, SEO_PAGE_KEYS, MediaAsset
from app.services.auth_service import (
    admin_login_required,
    get_current_admin,
    require_permission,
)
from app.services.cms_service import (
    CMS_PAGE_OPTIONS,
    CMS_SECTION_CATALOG,
    CmsNotFoundError,
    CmsStateError,
    CmsValidationError,
    create_cms_block,
    get_cms_block_or_404,
    get_cms_editor_state,
    get_cms_preview_context,
    list_cms_blocks_admin,
    publish_cms_block,
    restore_cms_revision_as_draft,
    save_cms_block_draft,
    unpublish_cms_block,
)
from app.services.media_library_service import (
    MediaInUseError,
    MediaNotFoundError,
    MediaValidationError,
    delete_media_asset,
    get_asset_dependencies,
    get_media_asset_or_404,
    list_media_assets_admin,
    list_selectable_media_assets,
    replace_media_asset_file,
    resolve_private_original_for_admin,
    update_media_asset_metadata,
    upload_media_asset,
)
from app.services.public_catalog import resolve_public_media_url
from app.services.seo_service import (
    SeoValidationError,
    get_seo_pair_for_admin,
    list_seo_settings_admin,
    upsert_page_seo_pair,
)
from app.services.site_config_service import (
    SettingsValidationError,
    get_business_settings_bundle,
    update_brand_asset_assignments,
    update_general_business_settings,
)


def _resolve_brand_preview_url(asset_key: str | None) -> str | None:
    if not asset_key:
        return None
    asset = (
        db.session.query(MediaAsset.asset_key, MediaAsset.cloudinary_url)
        .filter(MediaAsset.asset_key == asset_key, MediaAsset.deleted_at.is_(None))
        .first()
    )
    return resolve_public_media_url(
        asset_key, cloudinary_url=(asset[1] if asset else None)
    )


def _deny_permission(admin, perm: str):
    db.session.add(
        ActivityLog.record(
            action="access_denied",
            entity_type="route",
            entity_id=request.path,
            admin_id=admin.id if admin else None,
            description=f"Blocked access to '{request.path}'; missing '{perm}'.",
            details={"required_permission": perm},
            ip_address=request.remote_addr,
            user_agent=request.headers.get("User-Agent"),
        )
    )
    db.session.commit()
    return render_template("admin/access_denied.html", required_permission=perm), 403


def _populate_business_form(form: BusinessSettingsForm, bundle: dict[str, Any]) -> None:
    form.business_name_en.data = bundle["business_name"]["en"]
    form.business_name_mr.data = bundle["business_name"]["mr"]
    form.registered_business_name_en.data = bundle["registered_business_name"]["en"]
    form.registered_business_name_mr.data = bundle["registered_business_name"]["mr"]
    form.owner_name_en.data = bundle["owner_name"]["en"]
    form.owner_name_mr.data = bundle["owner_name"]["mr"]
    form.experience_years_en.data = bundle["experience_years"]["en"]
    form.experience_years_mr.data = bundle["experience_years"]["mr"]
    form.business_tagline_en.data = bundle["business_tagline"]["en"]
    form.business_tagline_mr.data = bundle["business_tagline"]["mr"]
    form.short_description_en.data = bundle["short_description"]["en"]
    form.short_description_mr.data = bundle["short_description"]["mr"]

    form.contact_phone.data = bundle["contact_phone"]
    form.secondary_phone.data = bundle["secondary_phone"]
    form.whatsapp_number.data = bundle["whatsapp_number"]
    form.contact_email.data = bundle["contact_email"]
    form.secondary_email.data = bundle["secondary_email"]

    form.business_address_en.data = bundle["business_address"]["en"]
    form.business_address_mr.data = bundle["business_address"]["mr"]
    form.city_en.data = bundle["city"]["en"]
    form.city_mr.data = bundle["city"]["mr"]
    form.state_en.data = bundle["state"]["en"]
    form.state_mr.data = bundle["state"]["mr"]
    form.pin_code.data = bundle["pin_code"]
    form.country_en.data = bundle["country"]["en"]
    form.country_mr.data = bundle["country"]["mr"]
    form.map_link.data = bundle["map_link"]

    form.business_hours_display.data = bundle["business_hours_display"] or "show"
    form.working_days_en.data = bundle["working_days"]["en"]
    form.working_days_mr.data = bundle["working_days"]["mr"]
    form.opening_time.data = bundle["opening_time"]
    form.closing_time.data = bundle["closing_time"]
    form.holiday_info_en.data = bundle["holiday_info"]["en"]
    form.holiday_info_mr.data = bundle["holiday_info"]["mr"]
    form.business_hours_en.data = bundle["business_hours"]["en"]
    form.business_hours_mr.data = bundle["business_hours"]["mr"]

    form.social_instagram.data = bundle["social_instagram"]
    form.social_facebook.data = bundle["social_facebook"]
    form.social_linkedin.data = bundle["social_linkedin"]
    form.social_youtube.data = bundle["social_youtube"]
    form.social_other_label_en.data = bundle["social_other_label"]["en"]
    form.social_other_label_mr.data = bundle["social_other_label"]["mr"]
    form.social_other_url.data = bundle["social_other_url"]

    form.footer_description_en.data = bundle["footer_description"]["en"]
    form.footer_description_mr.data = bundle["footer_description"]["mr"]
    form.footer_show_contact.data = bool(bundle["footer_show_contact"])
    form.footer_show_address.data = bool(bundle["footer_show_address"])
    form.footer_show_socials.data = bool(bundle["footer_show_socials"])
    form.footer_quick_links.data = "\n".join(
        f"{lnk['label_en']} | {lnk['label_mr']} | {lnk['url']}"
        for lnk in bundle["footer_quick_links"]
    )
    form.footer_copyright_en.data = bundle["footer_copyright"]["en"]
    form.footer_copyright_mr.data = bundle["footer_copyright"]["mr"]
    form.footer_cta_label_en.data = bundle["footer_cta_label"]["en"]
    form.footer_cta_label_mr.data = bundle["footer_cta_label"]["mr"]
    form.footer_cta_url.data = bundle["footer_cta_url"]


def _media_asset_key_choices() -> list[tuple[str, str]]:
    assets = list_selectable_media_assets()
    return [("", "— Not Assigned —")] + [(a["asset_key"], a["label"]) for a in assets]


def _media_asset_id_choices() -> list[tuple[int, str]]:
    assets = list_selectable_media_assets()
    return [(0, "— No Image Attached —")] + [(a["id"], a["label"]) for a in assets]


def register_admin_phase10_routes(admin_bp: Blueprint) -> None:
    """Register Phase 10 Business Settings, Brand, CMS, Media Library & SEO routes."""

    # ------------------------------------------------------------------
    # MODULE A — Business Settings & Brand Assets
    # ------------------------------------------------------------------

    @admin_bp.route("/settings/business/", methods=["GET", "POST"])
    @admin_login_required
    @require_permission("settings.business.view")
    def business_settings():
        admin = get_current_admin()
        assert admin is not None
        bundle = get_business_settings_bundle()
        can_edit = admin.has_permission("settings.business.edit")
        can_brand = admin.has_permission("settings.brand.manage")
        form = BusinessSettingsForm()

        if request.method == "GET":
            _populate_business_form(form, bundle)
            return render_template(
                "admin/phase10/business_settings.html",
                form=form,
                bundle=bundle,
                can_edit=can_edit,
                can_brand=can_brand,
            )

        if not can_edit:
            return _deny_permission(admin, "settings.business.edit")

        if form.validate_on_submit():
            payload: dict[str, Any] = {
                "business_name_en": form.business_name_en.data,
                "business_name_mr": form.business_name_mr.data,
                "registered_business_name_en": form.registered_business_name_en.data,
                "registered_business_name_mr": form.registered_business_name_mr.data,
                "owner_name_en": form.owner_name_en.data,
                "owner_name_mr": form.owner_name_mr.data,
                "experience_years_en": form.experience_years_en.data,
                "experience_years_mr": form.experience_years_mr.data,
                "business_tagline_en": form.business_tagline_en.data,
                "business_tagline_mr": form.business_tagline_mr.data,
                "short_description_en": form.short_description_en.data,
                "short_description_mr": form.short_description_mr.data,
                "contact_phone": form.contact_phone.data,
                "secondary_phone": form.secondary_phone.data,
                "whatsapp_number": form.whatsapp_number.data,
                "contact_email": form.contact_email.data,
                "secondary_email": form.secondary_email.data,
                "business_address_en": form.business_address_en.data,
                "business_address_mr": form.business_address_mr.data,
                "city_en": form.city_en.data,
                "city_mr": form.city_mr.data,
                "state_en": form.state_en.data,
                "state_mr": form.state_mr.data,
                "pin_code": form.pin_code.data,
                "country_en": form.country_en.data,
                "country_mr": form.country_mr.data,
                "map_link": form.map_link.data,
                "business_hours_display": form.business_hours_display.data,
                "working_days_en": form.working_days_en.data,
                "working_days_mr": form.working_days_mr.data,
                "opening_time": form.opening_time.data,
                "closing_time": form.closing_time.data,
                "holiday_info_en": form.holiday_info_en.data,
                "holiday_info_mr": form.holiday_info_mr.data,
                "business_hours_en": form.business_hours_en.data,
                "business_hours_mr": form.business_hours_mr.data,
                "social_instagram": form.social_instagram.data,
                "social_facebook": form.social_facebook.data,
                "social_linkedin": form.social_linkedin.data,
                "social_youtube": form.social_youtube.data,
                "social_other_label_en": form.social_other_label_en.data,
                "social_other_label_mr": form.social_other_label_mr.data,
                "social_other_url": form.social_other_url.data,
                "footer_description_en": form.footer_description_en.data,
                "footer_description_mr": form.footer_description_mr.data,
                "footer_show_contact": bool(form.footer_show_contact.data),
                "footer_show_address": bool(form.footer_show_address.data),
                "footer_show_socials": bool(form.footer_show_socials.data),
                "footer_quick_links": form.footer_quick_links.data,
                "footer_copyright_en": form.footer_copyright_en.data,
                "footer_copyright_mr": form.footer_copyright_mr.data,
                "footer_cta_label_en": form.footer_cta_label_en.data,
                "footer_cta_label_mr": form.footer_cta_label_mr.data,
                "footer_cta_url": form.footer_cta_url.data,
            }
            try:
                update_general_business_settings(
                    payload,
                    admin=admin,
                    client_ip=request.remote_addr,
                    user_agent=request.headers.get("User-Agent"),
                )
                flash("Business settings updated cleanly.", "success")
                return redirect(url_for("admin.business_settings"))
            except SettingsValidationError as exc:
                if exc.field and hasattr(form, exc.field):
                    getattr(form, exc.field).errors.append(str(exc))
                flash(str(exc), "error")
        else:
            flash("Please review the highlighted settings fields.", "error")

        return (
            render_template(
                "admin/phase10/business_settings.html",
                form=form,
                bundle=bundle,
                can_edit=can_edit,
                can_brand=can_brand,
            ),
            400,
        )

    @admin_bp.route("/settings/brand/", methods=["GET", "POST"])
    @admin_login_required
    @require_permission("settings.brand.manage")
    def brand_assets():
        admin = get_current_admin()
        assert admin is not None
        bundle = get_business_settings_bundle()
        form = BrandAssetsForm()
        key_choices = _media_asset_key_choices()
        form.logo_asset_key.choices = key_choices
        form.logo_dark_asset_key.choices = key_choices
        form.favicon_asset_key.choices = key_choices
        form.og_image_asset_key.choices = key_choices
        form.owner_photo_asset_key.choices = key_choices

        if request.method == "GET":
            form.logo_asset_key.data = bundle["logo_path"]
            form.logo_dark_asset_key.data = bundle["logo_dark_path"]
            form.favicon_asset_key.data = bundle["favicon_path"]
            form.og_image_asset_key.data = bundle["default_og_image_path"]
            form.owner_photo_asset_key.data = bundle["owner_photo_path"]
            return render_template(
                "admin/phase10/brand_assets.html",
                form=form,
                bundle=bundle,
                logo_url=_resolve_brand_preview_url(bundle["logo_path"]),
                logo_dark_url=_resolve_brand_preview_url(bundle["logo_dark_path"]),
                favicon_url=_resolve_brand_preview_url(bundle["favicon_path"]),
                og_url=_resolve_brand_preview_url(bundle["default_og_image_path"]),
                owner_photo_url=_resolve_brand_preview_url(bundle["owner_photo_path"]),
            )

        if form.validate_on_submit():
            logo_key = form.logo_asset_key.data or None
            logo_dark_key = form.logo_dark_asset_key.data or None
            favicon_key = form.favicon_asset_key.data or None
            og_key = form.og_image_asset_key.data or None
            owner_key = form.owner_photo_asset_key.data or None

            try:
                brand_label = bundle["business_name"]["en"] or "Samarth Graphics"
                upload_slots = (
                    (form.logo_file.data, "logo", "logo_file", f"{brand_label} Logo", "logo"),
                    (form.logo_dark_file.data, "logo", "logo_dark_file", f"{brand_label} Alternate Logo", "logo_dark"),
                    (form.favicon_file.data, "favicon", "favicon_file", "Favicon", "favicon"),
                    (form.og_image_file.data, "seo", "og_image_file", f"{brand_label} Social Preview", "og"),
                    (form.owner_photo_file.data, "brand", "owner_photo_file", f"{brand_label} Owner & Studio Photo", "owner"),
                )
                uploaded_keys: dict[str, str] = {}
                for fobj, cat, err_field, default_alt, tag in upload_slots:
                    if fobj and (fobj.filename or "").strip():
                        if not admin.has_permission("media.upload"):
                            return _deny_permission(admin, "media.upload")
                        try:
                            asset = upload_media_asset(
                                fobj,
                                category=cat,
                                alt_text_en=default_alt,
                                is_decorative=(cat == "favicon"),
                                require_alt=False,
                                admin=admin,
                                client_ip=request.remote_addr,
                                user_agent=request.headers.get("User-Agent"),
                            )
                            uploaded_keys[tag] = asset.asset_key
                        except MediaValidationError as exc:
                            getattr(form, err_field).errors.append(str(exc))
                            raise SettingsValidationError(err_field, str(exc)) from exc

                update_brand_asset_assignments(
                    logo_asset_key=uploaded_keys.get("logo", logo_key),
                    logo_dark_asset_key=uploaded_keys.get("logo_dark", logo_dark_key),
                    favicon_asset_key=uploaded_keys.get("favicon", favicon_key),
                    og_image_asset_key=uploaded_keys.get("og", og_key),
                    owner_photo_asset_key=uploaded_keys.get("owner", owner_key),
                    admin=admin,
                    client_ip=request.remote_addr,
                    user_agent=request.headers.get("User-Agent"),
                )
                flash("Brand logos, favicon & studio photos updated cleanly.", "success")
                return redirect(url_for("admin.brand_assets"))
            except SettingsValidationError as exc:
                flash(str(exc), "error")
        else:
            flash("Please review the highlighted brand asset selections.", "error")

        return (
            render_template(
                "admin/phase10/brand_assets.html",
                form=form,
                bundle=bundle,
                logo_url=_resolve_brand_preview_url(bundle["logo_path"]),
                logo_dark_url=_resolve_brand_preview_url(bundle["logo_dark_path"]),
                favicon_url=_resolve_brand_preview_url(bundle["favicon_path"]),
                og_url=_resolve_brand_preview_url(bundle["default_og_image_path"]),
                owner_photo_url=_resolve_brand_preview_url(bundle["owner_photo_path"]),
            ),
            400,
        )

    # ------------------------------------------------------------------
    # MODULE B — Website CMS (Draft / Preview / Publish / Unpublish / History)
    # ------------------------------------------------------------------

    @admin_bp.get("/cms/")
    @admin_login_required
    @require_permission("cms.view")
    def cms_list():
        admin = get_current_admin()
        assert admin is not None
        page_filter = (request.args.get("page") or "all").strip().lower()
        status_filter = (request.args.get("status") or "all").strip().lower()
        blocks = list_cms_blocks_admin(
            page_filter=page_filter,
            status_filter=status_filter,
        )
        return render_template(
            "admin/phase10/cms_list.html",
            blocks=blocks,
            page_options=CMS_PAGE_OPTIONS,
            section_catalog=CMS_SECTION_CATALOG,
            page_filter=page_filter,
            status_filter=status_filter,
            action_form=AdminActionForm(),
            can_create=admin.has_permission("cms.create"),
            can_edit=admin.has_permission("cms.edit"),
            can_publish=admin.has_permission("cms.publish"),
            can_unpublish=admin.has_permission("cms.unpublish"),
        )

    @admin_bp.route("/cms/new/", methods=["GET", "POST"])
    @admin_login_required
    @require_permission("cms.create")
    def cms_create():
        admin = get_current_admin()
        assert admin is not None
        form = CmsBlockForm()
        form.page_key.choices = list(CMS_PAGE_OPTIONS)
        form.media_asset_id.choices = _media_asset_id_choices()

        if request.method == "GET":
            pre_page = (request.args.get("page_key") or "").strip().lower()
            pre_sec = (request.args.get("section_key") or "").strip().lower()
            if pre_page in dict(CMS_PAGE_OPTIONS):
                form.page_key.data = pre_page
            if pre_sec:
                form.section_key.data = pre_sec
            return render_template(
                "admin/phase10/cms_form.html",
                mode="create",
                content=None,
                form=form,
                section_catalog=CMS_SECTION_CATALOG,
                can_publish=admin.has_permission("cms.publish"),
            )

        save_action = (request.form.get("save_action") or "draft").strip().lower()
        if save_action == "publish" and not admin.has_permission("cms.publish"):
            return _deny_permission(admin, "cms.publish")

        if form.validate_on_submit():
            try:
                content = create_cms_block(
                    page_key=form.page_key.data or "",
                    section_key=form.section_key.data or "",
                    display_order=form.display_order.data or 0,
                    is_active=bool(form.is_active.data),
                    media_asset_id=form.media_asset_id.data or None,
                    title_en=form.title_en.data,
                    body_en=form.body_en.data,
                    eyebrow_en=form.eyebrow_en.data,
                    primary_cta_label_en=form.primary_cta_label_en.data,
                    primary_cta_url_en=form.primary_cta_url_en.data,
                    secondary_cta_label_en=form.secondary_cta_label_en.data,
                    secondary_cta_url_en=form.secondary_cta_url_en.data,
                    title_mr=form.title_mr.data,
                    body_mr=form.body_mr.data,
                    eyebrow_mr=form.eyebrow_mr.data,
                    primary_cta_label_mr=form.primary_cta_label_mr.data,
                    primary_cta_url_mr=form.primary_cta_url_mr.data,
                    secondary_cta_label_mr=form.secondary_cta_label_mr.data,
                    secondary_cta_url_mr=form.secondary_cta_url_mr.data,
                    admin=admin,
                    client_ip=request.remote_addr,
                    user_agent=request.headers.get("User-Agent"),
                )
                if save_action == "publish":
                    publish_cms_block(
                        content,
                        admin=admin,
                        client_ip=request.remote_addr,
                        user_agent=request.headers.get("User-Agent"),
                    )
                    flash(
                        f"CMS section '{content.page_key}.{content.section_key}' created and published.",
                        "success",
                    )
                else:
                    flash(
                        f"CMS section '{content.page_key}.{content.section_key}' saved cleanly as Draft.",
                        "success",
                    )
                return redirect(url_for("admin.cms_edit", content_id=content.id))
            except CmsValidationError as exc:
                if exc.field and hasattr(form, exc.field):
                    getattr(form, exc.field).errors.append(str(exc))
                flash(str(exc), "error")
        else:
            flash("Please correct the highlighted CMS fields.", "error")

        return (
            render_template(
                "admin/phase10/cms_form.html",
                mode="create",
                content=None,
                form=form,
                section_catalog=CMS_SECTION_CATALOG,
                can_publish=admin.has_permission("cms.publish"),
            ),
            400,
        )

    @admin_bp.route("/cms/<int:content_id>/edit/", methods=["GET", "POST"])
    @admin_login_required
    @require_permission("cms.edit")
    def cms_edit(content_id: int):
        admin = get_current_admin()
        assert admin is not None
        try:
            content = get_cms_block_or_404(content_id)
        except CmsNotFoundError:
            abort(404)

        form = CmsBlockForm()
        page_opts = list(CMS_PAGE_OPTIONS)
        if content.page_key not in dict(page_opts):
            page_opts.append((content.page_key, content.page_key.title()))
        form.page_key.choices = page_opts
        form.media_asset_id.choices = _media_asset_id_choices()

        if request.method == "GET":
            state = get_cms_editor_state(content)
            form.page_key.data = content.page_key
            form.section_key.data = content.section_key
            form.display_order.data = int(state.get("display_order", content.display_order))
            form.is_active.data = bool(state.get("is_active", content.is_active))
            form.media_asset_id.data = int(state.get("media_asset_id") or 0)

            en = state.get("en") or {}
            en_meta = en.get("meta") or {}
            form.title_en.data = en.get("title", "")
            form.body_en.data = en.get("body", "")
            form.eyebrow_en.data = en_meta.get("eyebrow", "")
            form.primary_cta_label_en.data = en_meta.get("primary_cta_label", "")
            form.primary_cta_url_en.data = en_meta.get("primary_cta_url", "")
            form.secondary_cta_label_en.data = en_meta.get("secondary_cta_label", "")
            form.secondary_cta_url_en.data = en_meta.get("secondary_cta_url", "")

            mr = state.get("mr") or {}
            mr_meta = mr.get("meta") or {}
            form.title_mr.data = mr.get("title", "")
            form.body_mr.data = mr.get("body", "")
            form.eyebrow_mr.data = mr_meta.get("eyebrow", "")
            form.primary_cta_label_mr.data = mr_meta.get("primary_cta_label", "")
            form.primary_cta_url_mr.data = mr_meta.get("primary_cta_url", "")
            form.secondary_cta_label_mr.data = mr_meta.get("secondary_cta_label", "")
            form.secondary_cta_url_mr.data = mr_meta.get("secondary_cta_url", "")

            return render_template(
                "admin/phase10/cms_form.html",
                mode="edit",
                content=content,
                form=form,
                section_catalog=CMS_SECTION_CATALOG,
                action_form=AdminActionForm(),
                can_publish=admin.has_permission("cms.publish"),
                can_unpublish=admin.has_permission("cms.unpublish"),
            )

        save_action = (request.form.get("save_action") or "draft").strip().lower()
        if save_action == "publish" and not admin.has_permission("cms.publish"):
            return _deny_permission(admin, "cms.publish")

        # Keep page/section immutable cleanly in edit mode
        form.page_key.data = content.page_key
        form.section_key.data = content.section_key

        if form.validate_on_submit():
            try:
                save_cms_block_draft(
                    content,
                    display_order=form.display_order.data or 0,
                    is_active=bool(form.is_active.data),
                    media_asset_id=form.media_asset_id.data or None,
                    title_en=form.title_en.data,
                    body_en=form.body_en.data,
                    eyebrow_en=form.eyebrow_en.data,
                    primary_cta_label_en=form.primary_cta_label_en.data,
                    primary_cta_url_en=form.primary_cta_url_en.data,
                    secondary_cta_label_en=form.secondary_cta_label_en.data,
                    secondary_cta_url_en=form.secondary_cta_url_en.data,
                    title_mr=form.title_mr.data,
                    body_mr=form.body_mr.data,
                    eyebrow_mr=form.eyebrow_mr.data,
                    primary_cta_label_mr=form.primary_cta_label_mr.data,
                    primary_cta_url_mr=form.primary_cta_url_mr.data,
                    secondary_cta_label_mr=form.secondary_cta_label_mr.data,
                    secondary_cta_url_mr=form.secondary_cta_url_mr.data,
                    admin=admin,
                    client_ip=request.remote_addr,
                    user_agent=request.headers.get("User-Agent"),
                )
                if save_action == "publish":
                    publish_cms_block(
                        content,
                        admin=admin,
                        client_ip=request.remote_addr,
                        user_agent=request.headers.get("User-Agent"),
                    )
                    flash("CMS changes published cleanly to live pages.", "success")
                else:
                    flash("CMS edits saved safely as Draft (live site unchanged).", "success")
                return redirect(url_for("admin.cms_edit", content_id=content.id))
            except (CmsValidationError, CmsStateError) as exc:
                if getattr(exc, "field", None) and hasattr(form, exc.field):
                    getattr(form, exc.field).errors.append(str(exc))
                flash(str(exc), "error")
        else:
            flash("Please correct the highlighted CMS fields.", "error")

        return (
            render_template(
                "admin/phase10/cms_form.html",
                mode="edit",
                content=content,
                form=form,
                section_catalog=CMS_SECTION_CATALOG,
                action_form=AdminActionForm(),
                can_publish=admin.has_permission("cms.publish"),
                can_unpublish=admin.has_permission("cms.unpublish"),
            ),
            400,
        )

    @admin_bp.get("/cms/<int:content_id>/preview/")
    @admin_login_required
    @require_permission("cms.view")
    def cms_preview(content_id: int):
        admin = get_current_admin()
        assert admin is not None
        try:
            content = get_cms_block_or_404(content_id)
        except CmsNotFoundError:
            abort(404)

        lang = (request.args.get("lang") or "en").strip().lower()
        mode = (request.args.get("mode") or "draft").strip().lower()
        ctx = get_cms_preview_context(content, lang=lang, mode=mode)
        return render_template(
            "admin/phase10/cms_preview.html",
            action_form=AdminActionForm(),
            can_edit=admin.has_permission("cms.edit"),
            can_publish=admin.has_permission("cms.publish"),
            **ctx,
        )

    @admin_bp.post("/cms/<int:content_id>/publish/")
    @admin_login_required
    @require_permission("cms.publish")
    def cms_publish(content_id: int):
        admin = get_current_admin()
        assert admin is not None
        try:
            content = get_cms_block_or_404(content_id)
        except CmsNotFoundError:
            abort(404)

        form = AdminActionForm()
        if not form.validate_on_submit():
            flash("Invalid security token.", "error")
            return redirect(url_for("admin.cms_edit", content_id=content.id)), 400

        publish_cms_block(
            content,
            admin=admin,
            client_ip=request.remote_addr,
            user_agent=request.headers.get("User-Agent"),
        )
        flash(f"CMS section '{content.page_key}.{content.section_key}' published cleanly.", "success")
        return redirect(url_for("admin.cms_edit", content_id=content.id))

    @admin_bp.post("/cms/<int:content_id>/unpublish/")
    @admin_login_required
    @require_permission("cms.unpublish")
    def cms_unpublish(content_id: int):
        admin = get_current_admin()
        assert admin is not None
        try:
            content = get_cms_block_or_404(content_id)
        except CmsNotFoundError:
            abort(404)

        form = AdminActionForm()
        if not form.validate_on_submit():
            flash("Invalid security token.", "error")
            return redirect(url_for("admin.cms_edit", content_id=content.id)), 400

        try:
            unpublish_cms_block(
                content,
                admin=admin,
                client_ip=request.remote_addr,
                user_agent=request.headers.get("User-Agent"),
            )
            flash(f"CMS section '{content.page_key}.{content.section_key}' moved to Draft.", "success")
            return redirect(url_for("admin.cms_edit", content_id=content.id))
        except CmsStateError as exc:
            flash(str(exc), "warning")
            return redirect(url_for("admin.cms_edit", content_id=content.id)), 400

    @admin_bp.post("/cms/<int:content_id>/revisions/<int:rev_id>/restore/")
    @admin_login_required
    @require_permission("cms.edit")
    def cms_restore_revision(content_id: int, rev_id: int):
        admin = get_current_admin()
        assert admin is not None
        try:
            content = get_cms_block_or_404(content_id)
        except CmsNotFoundError:
            abort(404)

        form = AdminActionForm()
        if not form.validate_on_submit():
            flash("Invalid security token.", "error")
            return redirect(url_for("admin.cms_edit", content_id=content.id)), 400

        try:
            restore_cms_revision_as_draft(
                content,
                rev_id,
                admin=admin,
                client_ip=request.remote_addr,
                user_agent=request.headers.get("User-Agent"),
            )
            flash("Historical revision restored to Draft. Preview & Publish when ready.", "success")
            return redirect(url_for("admin.cms_edit", content_id=content.id))
        except (CmsNotFoundError, CmsStateError) as exc:
            flash(str(exc), "error")
            return redirect(url_for("admin.cms_edit", content_id=content.id)), 404

    # ------------------------------------------------------------------
    # MODULE C — Centralized Media Library & Brand Asset Security
    # ------------------------------------------------------------------

    @admin_bp.get("/media/")
    @admin_login_required
    @require_permission("media.view")
    def media_list():
        admin = get_current_admin()
        assert admin is not None
        search = (request.args.get("q") or "").strip()
        category = (request.args.get("category") or "all").strip().lower()
        page = request.args.get("page", default=1, type=int)

        items, pagination = list_media_assets_admin(
            search=search,
            category=category,
            page=page,
            per_page=16,
        )
        return render_template(
            "admin/phase10/media_list.html",
            items=items,
            pagination=pagination,
            categories=MEDIA_ASSET_CATEGORIES,
            search_query=search,
            category_filter=category,
            action_form=AdminActionForm(),
            can_upload=admin.has_permission("media.upload"),
            can_edit=admin.has_permission("media.edit"),
            can_delete=admin.has_permission("media.delete"),
        )

    @admin_bp.route("/media/upload/", methods=["GET", "POST"])
    @admin_login_required
    @require_permission("media.upload")
    def media_upload():
        admin = get_current_admin()
        assert admin is not None
        form = MediaUploadForm()

        if request.method == "GET":
            return render_template("admin/phase10/media_upload.html", form=form)

        if form.validate_on_submit():
            try:
                asset = upload_media_asset(
                    form.image_file.data,
                    category=form.category.data or "cms",
                    alt_text_en=form.alt_text_en.data,
                    alt_text_mr=form.alt_text_mr.data,
                    caption_en=form.caption_en.data,
                    caption_mr=form.caption_mr.data,
                    is_decorative=bool(form.is_decorative.data),
                    admin=admin,
                    client_ip=request.remote_addr,
                    user_agent=request.headers.get("User-Agent"),
                )
                flash(f"Uploaded '{asset.original_filename}' cleanly to Media Library.", "success")
                return redirect(url_for("admin.media_detail", asset_id=asset.id))
            except MediaValidationError as exc:
                field = exc.field if exc.field != "file" else "image_file"
                if hasattr(form, field):
                    getattr(form, field).errors.append(str(exc))
                flash(str(exc), "error")
        else:
            flash("Please review the highlighted upload fields.", "error")

        return render_template("admin/phase10/media_upload.html", form=form), 400

    @admin_bp.route("/media/<int:asset_id>/", methods=["GET", "POST"])
    @admin_login_required
    @require_permission("media.view")
    def media_detail(asset_id: int):
        admin = get_current_admin()
        assert admin is not None
        try:
            asset = get_media_asset_or_404(asset_id)
        except MediaNotFoundError:
            abort(404)

        deps = get_asset_dependencies(asset)
        meta_form = MediaMetadataForm(obj=asset)
        replace_form = MediaReplaceForm()
        can_edit = admin.has_permission("media.edit")
        can_delete = admin.has_permission("media.delete")

        if request.method == "POST":
            if not can_edit:
                return _deny_permission(admin, "media.edit")
            if meta_form.validate_on_submit():
                try:
                    update_media_asset_metadata(
                        asset,
                        category=meta_form.category.data or asset.category,
                        alt_text_en=meta_form.alt_text_en.data,
                        alt_text_mr=meta_form.alt_text_mr.data,
                        caption_en=meta_form.caption_en.data,
                        caption_mr=meta_form.caption_mr.data,
                        is_decorative=bool(meta_form.is_decorative.data),
                        admin=admin,
                        client_ip=request.remote_addr,
                        user_agent=request.headers.get("User-Agent"),
                    )
                    flash("Media metadata updated cleanly.", "success")
                    return redirect(url_for("admin.media_detail", asset_id=asset.id))
                except MediaValidationError as exc:
                    if exc.field and hasattr(meta_form, exc.field):
                        getattr(meta_form, exc.field).errors.append(str(exc))
                    flash(str(exc), "error")
            else:
                flash("Please review metadata fields.", "error")

            return (
                render_template(
                    "admin/phase10/media_detail.html",
                    asset=asset,
                    public_url=resolve_public_media_url(
                        asset.asset_key, cloudinary_url=asset.cloudinary_url
                    ),
                    dependencies=deps,
                    meta_form=meta_form,
                    replace_form=replace_form,
                    action_form=AdminActionForm(),
                    can_edit=can_edit,
                    can_delete=can_delete,
                ),
                400,
            )

        return render_template(
            "admin/phase10/media_detail.html",
            asset=asset,
            public_url=resolve_public_media_url(asset.asset_key),
            dependencies=deps,
            meta_form=meta_form,
            replace_form=replace_form,
            action_form=AdminActionForm(),
            can_edit=can_edit,
            can_delete=can_delete,
        )

    @admin_bp.post("/media/<int:asset_id>/replace/")
    @admin_login_required
    @require_permission("media.edit")
    def media_replace(asset_id: int):
        admin = get_current_admin()
        assert admin is not None
        try:
            asset = get_media_asset_or_404(asset_id)
        except MediaNotFoundError:
            abort(404)

        form = MediaReplaceForm()
        if form.validate_on_submit():
            try:
                replace_media_asset_file(
                    asset,
                    file_obj=form.replacement_file.data,
                    admin=admin,
                    client_ip=request.remote_addr,
                    user_agent=request.headers.get("User-Agent"),
                )
                flash("Media asset binary replaced cleanly across references.", "success")
                return redirect(url_for("admin.media_detail", asset_id=asset.id))
            except MediaValidationError as exc:
                flash(str(exc), "error")
        else:
            flash("Select a valid replacement image file.", "error")

        return redirect(url_for("admin.media_detail", asset_id=asset.id)), 400

    @admin_bp.post("/media/<int:asset_id>/delete/")
    @admin_login_required
    @require_permission("media.delete")
    def media_delete(asset_id: int):
        admin = get_current_admin()
        assert admin is not None
        try:
            asset = get_media_asset_or_404(asset_id)
        except MediaNotFoundError:
            abort(404)

        form = AdminActionForm()
        if not form.validate_on_submit():
            flash("Invalid security token.", "error")
            return redirect(url_for("admin.media_detail", asset_id=asset.id)), 400

        try:
            delete_media_asset(
                asset,
                admin=admin,
                client_ip=request.remote_addr,
                user_agent=request.headers.get("User-Agent"),
            )
            flash("Unused media asset deleted permanently.", "success")
            return redirect(url_for("admin.media_list"))
        except MediaInUseError as exc:
            flash(str(exc), "error")
            deps = exc.dependencies
            return (
                render_template(
                    "admin/phase10/media_detail.html",
                    asset=asset,
                    public_url=resolve_public_media_url(
                        asset.asset_key, cloudinary_url=asset.cloudinary_url
                    ),
                    dependencies=deps,
                    meta_form=MediaMetadataForm(obj=asset),
                    replace_form=MediaReplaceForm(),
                    action_form=AdminActionForm(),
                    can_edit=admin.has_permission("media.edit"),
                    can_delete=True,
                ),
                409,
            )

    @admin_bp.get("/media/<int:asset_id>/original/")
    @admin_login_required
    @require_permission("media.view")
    def media_download_original(asset_id: int):
        """Serve verified private unstripped original exclusively to authenticated admins."""
        try:
            asset = get_media_asset_or_404(asset_id)
            orig_path, mime_type, orig_name = resolve_private_original_for_admin(asset)
        except MediaNotFoundError:
            abort(404)

        response = make_response(
            send_file(
                orig_path,
                mimetype=mime_type,
                as_attachment=True,
                download_name=orig_name,
                conditional=False,
            )
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = "sandbox; default-src 'none'"
        return response

    # ------------------------------------------------------------------
    # MODULE D — Per-Page Bilingual SEO & Sitemap Overview
    # ------------------------------------------------------------------

    @admin_bp.get("/seo/")
    @admin_login_required
    @require_permission("seo.view")
    def seo_list():
        admin = get_current_admin()
        assert admin is not None
        rows = list_seo_settings_admin()
        return render_template(
            "admin/phase10/seo_list.html",
            rows=rows,
            can_manage=admin.has_permission("seo.manage"),
        )

    @admin_bp.route("/seo/<page_key>/", methods=["GET", "POST"])
    @admin_login_required
    @require_permission("seo.view")
    def seo_edit(page_key: str):
        admin = get_current_admin()
        assert admin is not None
        if page_key not in SEO_PAGE_KEYS:
            abort(404)

        pair = get_seo_pair_for_admin(page_key)
        can_manage = admin.has_permission("seo.manage")
        form = PageSeoPairForm()
        og_choices = _media_asset_id_choices()
        form.en_og_image_asset_id.choices = og_choices
        form.mr_og_image_asset_id.choices = og_choices

        if request.method == "GET":
            en_row = pair["en"]
            mr_row = pair["mr"]
            if en_row:
                form.en_seo_title.data = en_row.seo_title or ""
                form.en_meta_description.data = en_row.meta_description or ""
                form.en_canonical_url.data = en_row.canonical_url or ""
                form.en_og_title.data = en_row.og_title or ""
                form.en_og_description.data = en_row.og_description or ""
                form.en_og_image_asset_id.data = en_row.og_image_asset_id or 0
                form.en_robots_directive.data = en_row.robots_directive or "index, follow"
            if mr_row:
                form.mr_seo_title.data = mr_row.seo_title or ""
                form.mr_meta_description.data = mr_row.meta_description or ""
                form.mr_canonical_url.data = mr_row.canonical_url or ""
                form.mr_og_title.data = mr_row.og_title or ""
                form.mr_og_description.data = mr_row.og_description or ""
                form.mr_og_image_asset_id.data = mr_row.og_image_asset_id or 0
                form.mr_robots_directive.data = mr_row.robots_directive or "index, follow"

            return render_template(
                "admin/phase10/seo_edit.html",
                pair=pair,
                form=form,
                can_manage=can_manage,
            )

        if not can_manage:
            return _deny_permission(admin, "seo.manage")

        if form.validate_on_submit():
            try:
                upsert_page_seo_pair(
                    page_key,
                    en_data={
                        "seo_title": form.en_seo_title.data,
                        "meta_description": form.en_meta_description.data,
                        "canonical_url": form.en_canonical_url.data,
                        "og_title": form.en_og_title.data,
                        "og_description": form.en_og_description.data,
                        "og_image_asset_id": form.en_og_image_asset_id.data,
                        "robots_directive": form.en_robots_directive.data,
                    },
                    mr_data={
                        "seo_title": form.mr_seo_title.data,
                        "meta_description": form.mr_meta_description.data,
                        "canonical_url": form.mr_canonical_url.data,
                        "og_title": form.mr_og_title.data,
                        "og_description": form.mr_og_description.data,
                        "og_image_asset_id": form.mr_og_image_asset_id.data,
                        "robots_directive": form.mr_robots_directive.data,
                    },
                    admin=admin,
                    client_ip=request.remote_addr,
                    user_agent=request.headers.get("User-Agent"),
                )
                flash(f"SEO metadata saved cleanly for {pair['label']}.", "success")
                return redirect(url_for("admin.seo_edit", page_key=page_key))
            except SeoValidationError as exc:
                if exc.field and hasattr(form, exc.field):
                    getattr(form, exc.field).errors.append(str(exc))
                flash(str(exc), "error")
        else:
            flash("Please correct the highlighted SEO metadata fields.", "error")

        return (
            render_template(
                "admin/phase10/seo_edit.html",
                pair=pair,
                form=form,
                can_manage=can_manage,
            ),
            400,
        )
