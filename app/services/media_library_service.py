"""Centralized Media & Brand Asset Library management with dependency guards."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from sqlalchemy import or_
from sqlalchemy.orm import joinedload
from werkzeug.datastructures import FileStorage

from app.extensions import db, db_transaction
from app.models import (
    ActivityLog,
    Admin,
    MediaAsset,
    PageSeoSetting,
    PortfolioMedia,
    Service,
    SiteSetting,
    WebsiteContent,
)
from app.models.content import MEDIA_ASSET_CATEGORIES
from app.services.media_service import (
    CatalogImageError,
    cleanup_catalog_images,
    delete_catalog_image_if_unreferenced,
    resolve_catalog_storage_paths,
    save_validated_catalog_image,
)
from app.services.upload_service import UploadValidationError
from app.services.public_cache import invalidate_public_cache
from app.services.public_catalog import (
    PaginationInfo,
    resolve_public_media_url,
    resolve_public_thumbnail_url,
)

_CATEGORY_TO_BUCKET: dict[str, str] = {
    "brand": "brand",
    "logo": "brand",
    "favicon": "brand",
    "cms": "cms",
    "banner": "cms",
    "general": "cms",
    "seo": "seo",
}


class MediaValidationError(ValueError):
    """Raised when uploaded media metadata or binary contents fail validation."""

    def __init__(self, field: str | None, message: str) -> None:
        self.field = field
        super().__init__(message)


class MediaNotFoundError(LookupError):
    """Raised when a requested MediaAsset record cannot be located."""


class MediaInUseError(ValueError):
    """Raised when attempting to delete a media asset referenced by active records."""

    def __init__(self, dependencies: list[str]) -> None:
        self.dependencies = dependencies
        summary = "; ".join(dependencies)
        super().__init__(
            f"Cannot delete this asset because it is currently in use by: {summary}"
        )


def _audit(
    *,
    admin: Admin | None,
    action: str,
    entity_id: int | str | None,
    description: str,
    details: dict[str, Any] | None = None,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> None:
    db.session.add(
        ActivityLog.record(
            action=action,
            entity_type="media_asset",
            entity_id=entity_id,
            admin_id=admin.id if admin else None,
            description=description,
            details=details,
            ip_address=client_ip,
            user_agent=user_agent,
        )
    )


def get_media_asset_or_404(asset_id: int) -> MediaAsset:
    """Return an active MediaAsset or raise MediaNotFoundError."""
    asset = (
        db.session.query(MediaAsset)
        .options(joinedload(MediaAsset.uploaded_by_admin))
        .filter(MediaAsset.id == asset_id, MediaAsset.deleted_at.is_(None))
        .first()
    )
    if asset is None:
        raise MediaNotFoundError("Media asset not found.")
    return asset


def get_asset_dependencies(asset: MediaAsset) -> list[str]:
    """Return human-readable dependency labels preventing unsafe deletion."""
    deps: list[str] = []

    settings = (
        db.session.query(SiteSetting)
        .filter(
            (SiteSetting.value_en == asset.asset_key)
            | (SiteSetting.value_mr == asset.asset_key)
        )
        .all()
    )
    for row in settings:
        deps.append(f"Business Setting '{row.setting_key}'")

    cms_blocks = (
        db.session.query(WebsiteContent)
        .filter(WebsiteContent.media_asset_id == asset.id)
        .all()
    )
    for blk in cms_blocks:
        deps.append(
            f"CMS Block '{blk.page_key}.{blk.section_key}' ({blk.publish_status})"
        )

    seo_rows = (
        db.session.query(PageSeoSetting)
        .filter(PageSeoSetting.og_image_asset_id == asset.id)
        .all()
    )
    for seo in seo_rows:
        deps.append(f"SEO Setting '{seo.page_key}' ({seo.language_code.upper()})")

    services = (
        db.session.query(Service)
        .filter(Service.image_path == asset.asset_key, Service.deleted_at.is_(None))
        .all()
    )
    for svc in services:
        deps.append(f"Service '{svc.slug}'")

    port_media = (
        db.session.query(PortfolioMedia)
        .filter(PortfolioMedia.image_path == asset.asset_key)
        .all()
    )
    for pm in port_media:
        deps.append(f"Portfolio Project Media #{pm.id}")

    return deps


def upload_media_asset(
    file_obj: FileStorage | None,
    *,
    category: str = "cms",
    alt_text_en: str | None = None,
    alt_text_mr: str | None = None,
    caption_en: str | None = None,
    caption_mr: str | None = None,
    is_decorative: bool = False,
    require_alt: bool = True,
    admin: Admin,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> MediaAsset:
    """Validate binary file signature, persist safe display/original copies, and record MediaAsset."""
    if file_obj is None or not (file_obj.filename or "").strip():
        raise MediaValidationError("file", "Select an image file to upload.")

    clean_cat = (category or "cms").strip().lower()
    if clean_cat not in MEDIA_ASSET_CATEGORIES:
        raise MediaValidationError("category", "Unsupported media asset category.")

    alt_en = (alt_text_en or "").strip() or None
    alt_mr = (alt_text_mr or "").strip() or None
    cap_en = (caption_en or "").strip() or None
    cap_mr = (caption_mr or "").strip() or None

    if len(alt_en or "") > 255 or len(alt_mr or "") > 255:
        raise MediaValidationError("alt_text_en", "Alt text cannot exceed 255 characters.")
    if len(cap_en or "") > 400 or len(cap_mr or "") > 400:
        raise MediaValidationError("caption_en", "Caption cannot exceed 400 characters.")

    if require_alt and not is_decorative and clean_cat not in {"favicon"}:
        if not alt_en and not alt_mr:
            raise MediaValidationError(
                "alt_text_en",
                "Provide meaningful alt text (English or Marathi) or mark the image decorative.",
            )

    if is_decorative:
        alt_en = None
        alt_mr = None

    bucket = _CATEGORY_TO_BUCKET[clean_cat]
    try:
        saved = save_validated_catalog_image(
            file_obj,
            bucket=bucket,
            allow_ico=(clean_cat == "favicon"),
        )
    except (CatalogImageError, UploadValidationError) as exc:
        raise MediaValidationError("file", str(exc)) from exc

    try:
        with db_transaction() as session:
            asset = MediaAsset(
                asset_key=saved.image_path,
                cloudinary_url=saved.cloudinary_url,
                cloudinary_public_id=saved.cloudinary_public_id,
                category=clean_cat,
                bucket=bucket,
                original_filename=saved.original_filename[:255],
                stored_filename=saved.stored_filename,
                mime_type=saved.mime_type,
                file_size_bytes=saved.file_size_bytes,
                width=saved.width,
                height=saved.height,
                sha256_checksum=saved.sha256_checksum,
                alt_text_en=alt_en,
                alt_text_mr=alt_mr,
                caption_en=cap_en,
                caption_mr=cap_mr,
                is_decorative=bool(is_decorative),
                uploaded_by_admin_id=admin.id,
            )
            session.add(asset)
            session.flush()
            _audit(
                admin=admin,
                action="upload",
                entity_id=asset.id,
                description=f"Uploaded media asset '{asset.original_filename}' ({clean_cat}).",
                details={
                    "category": clean_cat,
                    "bucket": bucket,
                    "mime_type": asset.mime_type,
                    "size_bytes": asset.file_size_bytes,
                    "dimensions": f"{asset.width}x{asset.height}",
                },
                client_ip=client_ip,
                user_agent=user_agent,
            )
        invalidate_public_cache()
        return asset
    except Exception:
        cleanup_catalog_images([saved])
        raise


def update_media_asset_metadata(
    asset: MediaAsset,
    *,
    category: str,
    alt_text_en: str | None,
    alt_text_mr: str | None,
    caption_en: str | None,
    caption_mr: str | None,
    is_decorative: bool,
    admin: Admin,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> MediaAsset:
    """Update asset metadata, accessibility alt text, and decorative flag safely."""
    clean_cat = (category or asset.category).strip().lower()
    if clean_cat not in MEDIA_ASSET_CATEGORIES:
        raise MediaValidationError("category", "Unsupported media asset category.")

    alt_en = (alt_text_en or "").strip() or None
    alt_mr = (alt_text_mr or "").strip() or None
    cap_en = (caption_en or "").strip() or None
    cap_mr = (caption_mr or "").strip() or None

    if len(alt_en or "") > 255 or len(alt_mr or "") > 255:
        raise MediaValidationError("alt_text_en", "Alt text cannot exceed 255 characters.")
    if len(cap_en or "") > 400 or len(cap_mr or "") > 400:
        raise MediaValidationError("caption_en", "Caption cannot exceed 400 characters.")

    if not is_decorative and clean_cat not in {"favicon"} and not alt_en and not alt_mr:
        raise MediaValidationError(
            "alt_text_en",
            "Provide alt text (English or Marathi) or mark the image decorative.",
        )

    with db_transaction():
        asset.category = clean_cat
        asset.is_decorative = bool(is_decorative)
        asset.alt_text_en = None if is_decorative else alt_en
        asset.alt_text_mr = None if is_decorative else alt_mr
        asset.caption_en = cap_en
        asset.caption_mr = cap_mr
        _audit(
            admin=admin,
            action="update",
            entity_id=asset.id,
            description=f"Updated metadata for media asset #{asset.id}.",
            details={"category": clean_cat, "is_decorative": asset.is_decorative},
            client_ip=client_ip,
            user_agent=user_agent,
        )
    invalidate_public_cache()
    return asset


def replace_media_asset_file(
    asset: MediaAsset,
    *,
    file_obj: FileStorage | None,
    admin: Admin,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> MediaAsset:
    """Atomically swap binary file backing an existing MediaAsset and propagate key updates."""
    if file_obj is None or not (file_obj.filename or "").strip():
        raise MediaValidationError("file", "Select a replacement image file.")

    try:
        saved = save_validated_catalog_image(
            file_obj,
            bucket=asset.bucket,
            allow_ico=(asset.category == "favicon"),
        )
    except (CatalogImageError, UploadValidationError) as exc:
        raise MediaValidationError("file", str(exc)) from exc

    old_key = asset.asset_key
    old_public_id = asset.cloudinary_public_id
    try:
        with db_transaction() as session:
            asset.asset_key = saved.image_path
            asset.cloudinary_url = saved.cloudinary_url
            asset.cloudinary_public_id = saved.cloudinary_public_id
            asset.original_filename = saved.original_filename[:255]
            asset.stored_filename = saved.stored_filename
            asset.mime_type = saved.mime_type
            asset.file_size_bytes = saved.file_size_bytes
            asset.width = saved.width
            asset.height = saved.height
            asset.sha256_checksum = saved.sha256_checksum

            # Propagate updated asset_key to SiteSetting references pointing at old_key
            setting_rows = (
                session.query(SiteSetting)
                .filter(
                    (SiteSetting.value_en == old_key)
                    | (SiteSetting.value_mr == old_key)
                )
                .all()
            )
            for row in setting_rows:
                if row.value_en == old_key:
                    row.value_en = saved.image_path
                if row.value_mr == old_key:
                    row.value_mr = saved.image_path

            svc_rows = (
                session.query(Service).filter(Service.image_path == old_key).all()
            )
            for svc in svc_rows:
                svc.image_path = saved.image_path
                svc.cloudinary_url = saved.cloudinary_url
                svc.cloudinary_public_id = saved.cloudinary_public_id

            port_rows = (
                session.query(PortfolioMedia)
                .filter(PortfolioMedia.image_path == old_key)
                .all()
            )
            for pm in port_rows:
                pm.image_path = saved.image_path
                pm.cloudinary_url = saved.cloudinary_url
                pm.cloudinary_public_id = saved.cloudinary_public_id

            _audit(
                admin=admin,
                action="replace",
                entity_id=asset.id,
                description=f"Replaced media binary for asset #{asset.id} ({asset.original_filename}).",
                details={"mime_type": asset.mime_type, "size_bytes": asset.file_size_bytes},
                client_ip=client_ip,
                user_agent=user_agent,
            )
        delete_catalog_image_if_unreferenced(old_key, cloudinary_public_id=old_public_id)
        invalidate_public_cache()
        return asset
    except Exception:
        cleanup_catalog_images([saved])
        raise


def delete_media_asset(
    asset: MediaAsset,
    *,
    admin: Admin,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> None:
    """Safely delete an unreferenced media asset or block with dependency list."""
    deps = get_asset_dependencies(asset)
    if deps:
        raise MediaInUseError(deps)

    key_to_remove = asset.asset_key
    public_id_to_remove = asset.cloudinary_public_id
    asset_id = asset.id
    orig_name = asset.original_filename
    with db_transaction() as session:
        session.delete(asset)
        session.flush()
        _audit(
            admin=admin,
            action="delete",
            entity_id=asset_id,
            description=f"Deleted unreferenced media asset '{orig_name}'.",
            details={"asset_key": key_to_remove},
            client_ip=client_ip,
            user_agent=user_agent,
        )
    delete_catalog_image_if_unreferenced(
        key_to_remove, cloudinary_public_id=public_id_to_remove
    )
    invalidate_public_cache()


def resolve_private_original_for_admin(asset: MediaAsset) -> tuple[Path, str, str]:
    """Locate verified private original file strictly inside UPLOAD_FOLDER for admin download."""
    resolved = resolve_catalog_storage_paths(asset.asset_key)
    if resolved is None:
        raise MediaNotFoundError("Media storage path could not be resolved.")
    _display_path, _thumb_path, orig_path = resolved
    if not orig_path.is_file():
        raise MediaNotFoundError("Original media file is unavailable on disk.")
    return orig_path, asset.mime_type, asset.original_filename


def list_media_assets_admin(
    *,
    search: str = "",
    category: str = "all",
    page: int = 1,
    per_page: int = 16,
) -> tuple[list[dict[str, Any]], PaginationInfo]:
    """Search, filter, and paginate media assets with resolved URLs & dependency badges."""
    query = (
        db.session.query(MediaAsset)
        .options(joinedload(MediaAsset.uploaded_by_admin))
        .filter(MediaAsset.deleted_at.is_(None))
    )
    clean_q = search.strip()
    if clean_q:
        like_term = f"%{clean_q}%"
        query = query.filter(
            or_(
                MediaAsset.original_filename.ilike(like_term),
                MediaAsset.alt_text_en.ilike(like_term),
                MediaAsset.alt_text_mr.ilike(like_term),
                MediaAsset.caption_en.ilike(like_term),
            )
        )
    if category and category != "all" and category in MEDIA_ASSET_CATEGORIES:
        query = query.filter(MediaAsset.category == category)

    query = query.order_by(MediaAsset.created_at.desc(), MediaAsset.id.desc())
    total = query.count()
    safe_per_page = max(1, min(per_page, 48))
    total_pages = max(1, math.ceil(total / safe_per_page))
    safe_page = max(1, min(page, total_pages))

    rows = query.offset((safe_page - 1) * safe_per_page).limit(safe_per_page).all()
    presented: list[dict[str, Any]] = []
    for item in rows:
        deps = get_asset_dependencies(item)
        presented.append(
            {
                "asset": item,
                "url": resolve_public_media_url(
                    item.asset_key, cloudinary_url=item.cloudinary_url
                ),
                "thumb_url": resolve_public_thumbnail_url(
                    item.asset_key, cloudinary_url=item.cloudinary_url
                )
                or resolve_public_media_url(
                    item.asset_key, cloudinary_url=item.cloudinary_url
                ),
                "dependencies": deps,
                "in_use": bool(deps),
            }
        )

    pagination = PaginationInfo(
        page=safe_page,
        per_page=safe_per_page,
        total=total,
        pages=total_pages,
        has_prev=safe_page > 1,
        has_next=safe_page < total_pages,
        prev_page=safe_page - 1 if safe_page > 1 else None,
        next_page=safe_page + 1 if safe_page < total_pages else None,
    )
    return presented, pagination


def list_selectable_media_assets(
    categories: tuple[str, ...] | None = None,
) -> list[dict[str, Any]]:
    """Return active media assets formatted for CMS, Brand, and SEO pickers."""
    query = db.session.query(MediaAsset).filter(MediaAsset.deleted_at.is_(None))
    if categories:
        query = query.filter(MediaAsset.category.in_(categories))
    rows = query.order_by(MediaAsset.created_at.desc(), MediaAsset.id.desc()).limit(100).all()
    return [
        {
            "id": row.id,
            "asset_key": row.asset_key,
            "label": f"{row.original_filename} ({row.category}, {row.width}x{row.height})",
            "url": resolve_public_media_url(
                row.asset_key, cloudinary_url=row.cloudinary_url
            ),
            "thumb_url": resolve_public_thumbnail_url(
                row.asset_key, cloudinary_url=row.cloudinary_url
            ),
            "category": row.category,
        }
        for row in rows
    ]
