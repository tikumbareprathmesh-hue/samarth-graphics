"""Controlled read-only delivery route for verified catalog raster images."""

from __future__ import annotations

from flask import Blueprint, abort, redirect, send_from_directory

from app.services.cloudinary_storage import is_valid_cloudinary_url
from app.services.media_service import (
    get_catalog_display_dir,
    safe_read_mime_for_catalog_filename,
)
from app.services.object_storage import (
    generate_presigned_get_url,
    object_storage_enabled,
)

media_bp = Blueprint("media", __name__, url_prefix="/media")


def _lookup_image_cloudinary_url(image_key: str) -> str | None:
    """Resolve stored Cloudinary URL for a legacy `catalog/<bucket>/<file>` key."""
    from flask import current_app
    from sqlalchemy.exc import SQLAlchemyError

    from app.extensions import db
    from app.models.content import MediaAsset
    from app.models.portfolio import PortfolioMedia
    from app.models.service import Service

    try:
        row = (
            db.session.query(PortfolioMedia.cloudinary_url)
            .filter(PortfolioMedia.image_path == image_key)
            .first()
        )
        if row and row[0]:
            return str(row[0])
        row = (
            db.session.query(Service.cloudinary_url)
            .filter(Service.image_path == image_key)
            .first()
        )
        if row and row[0]:
            return str(row[0])
        row = (
            db.session.query(MediaAsset.cloudinary_url)
            .filter(MediaAsset.asset_key == image_key, MediaAsset.deleted_at.is_(None))
            .first()
        )
        if row and row[0]:
            return str(row[0])
    except SQLAlchemyError as exc:
        try:
            db.session.rollback()
        except SQLAlchemyError:
            pass
        current_app.logger.error(
            "Cloudinary image URL lookup failed for %s: %s",
            image_key,
            exc.__class__.__name__,
        )
    return None


def _lookup_video_cloudinary_url(video_key: str) -> str | None:
    """Resolve stored Cloudinary video URL for a legacy `catalog/portfolio_videos/<file>` key."""
    from flask import current_app
    from sqlalchemy.exc import SQLAlchemyError

    from app.extensions import db
    from app.models.portfolio import PortfolioProject

    try:
        row = (
            db.session.query(PortfolioProject.video_cloudinary_url)
            .filter(PortfolioProject.video_media_path == video_key)
            .first()
        )
        if row and row[0]:
            return str(row[0])
    except SQLAlchemyError as exc:
        try:
            db.session.rollback()
        except SQLAlchemyError:
            pass
        current_app.logger.error(
            "Cloudinary video URL lookup failed for %s: %s",
            video_key,
            exc.__class__.__name__,
        )
    return None


@media_bp.get("/catalog/<any(services, portfolio, brand, cms, seo):bucket>/<filename>")
def catalog_image(bucket: str, filename: str):
    """Serve verified EXIF-stripped display/thumbnail raster images outside private storage.

    Explicitly blocks enquiry uploads, private catalog originals, PDFs, SVGs,
    executable suffixes, and path traversal sequences.
    """
    mimetype = safe_read_mime_for_catalog_filename(filename)
    if mimetype is None:
        abort(404)

    display_dir = get_catalog_display_dir(bucket)
    candidate = (display_dir / filename).resolve()
    if not candidate.is_relative_to(display_dir):
        abort(404)

    if not candidate.is_file():
        key = f"catalog/{bucket}/{filename}"
        # Strip _thumb suffix when looking up the parent record's Cloudinary URL
        base_filename = filename.replace("_thumb.", ".")
        base_key = f"catalog/{bucket}/{base_filename}"
        cld_url = _lookup_image_cloudinary_url(key) or (
            _lookup_image_cloudinary_url(base_key) if base_key != key else None
        )
        if is_valid_cloudinary_url(cld_url):
            resp = redirect(str(cld_url), code=302)
            resp.headers["Cache-Control"] = "public, max-age=86400"
            return resp
        if object_storage_enabled():
            signed_url = generate_presigned_get_url(key)
            if signed_url:
                resp = redirect(signed_url, code=302)
                resp.headers["Cache-Control"] = "private, max-age=300"
                return resp
        abort(404)

    response = send_from_directory(
        directory=display_dir,
        path=filename,
        mimetype=mimetype,
        as_attachment=False,
        conditional=True,
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "public, max-age=86400"
    return response


@media_bp.get("/catalog/portfolio_videos/<filename>")
def catalog_showcase_video(filename: str):
    """Serve verified admin-published portfolio showcase videos with byte-range streaming."""
    from app.services.media_service import (
        get_showcase_video_dir,
        safe_read_mime_for_showcase_video,
    )

    mimetype = safe_read_mime_for_showcase_video(filename)
    if mimetype is None:
        abort(404)

    video_dir = get_showcase_video_dir()
    candidate = (video_dir / filename).resolve()
    if not candidate.is_relative_to(video_dir):
        abort(404)

    if not candidate.is_file():
        key = f"catalog/portfolio_videos/{filename}"
        cld_url = _lookup_video_cloudinary_url(key)
        if is_valid_cloudinary_url(cld_url):
            resp = redirect(str(cld_url), code=302)
            resp.headers["Cache-Control"] = "public, max-age=86400"
            return resp
        if object_storage_enabled():
            signed_url = generate_presigned_get_url(key)
            if signed_url:
                resp = redirect(signed_url, code=302)
                resp.headers["Cache-Control"] = "private, max-age=300"
                return resp
        abort(404)

    response = send_from_directory(
        directory=video_dir,
        path=filename,
        mimetype=mimetype,
        as_attachment=False,
        conditional=True,
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "public, max-age=86400"
    return response
