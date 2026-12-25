"""Controlled read-only delivery route for verified catalog raster images."""

from __future__ import annotations

from flask import Blueprint, abort, send_from_directory

from app.services.media_service import (
    get_catalog_display_dir,
    safe_read_mime_for_catalog_filename,
)

media_bp = Blueprint("media", __name__, url_prefix="/media")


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
    if not candidate.is_relative_to(display_dir) or not candidate.is_file():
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
    if not candidate.is_relative_to(video_dir) or not candidate.is_file():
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
