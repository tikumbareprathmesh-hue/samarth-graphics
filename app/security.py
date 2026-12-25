"""HTTP response security headers and boundary enforcement."""

from __future__ import annotations

from typing import TYPE_CHECKING

from flask import request

if TYPE_CHECKING:
    from flask import Flask, Response

_CSP_POLICY = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "img-src 'self' data: blob:; "
    "media-src 'self' blob:; "
    "frame-src https://www.youtube.com https://www.youtube-nocookie.com https://player.vimeo.com; "
    "font-src 'self'; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "frame-ancestors 'none'; "
    "form-action 'self'"
)
_CSP_POLICY_WITH_GOOGLE_FONTS = _CSP_POLICY.replace(
    "style-src 'self';", "style-src 'self' https://fonts.googleapis.com;"
).replace(
    "font-src 'self';", "font-src 'self' https://fonts.gstatic.com;"
)


def register_security_headers(app: Flask) -> None:
    """Attach hardened security headers to every HTTP response."""

    @app.after_request
    def _apply_security_headers(response: Response) -> Response:
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault(
            "Referrer-Policy", "strict-origin-when-cross-origin"
        )
        response.headers.setdefault(
            "Permissions-Policy", "geolocation=(), microphone=(), camera=()"
        )
        response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        csp_policy = (
            _CSP_POLICY_WITH_GOOGLE_FONTS
            if request.endpoint == "main.index"
            else _CSP_POLICY
        )
        from app.services.object_storage import object_storage_origin
        from app.services.cloudinary_storage import cloudinary_enabled, cloudinary_origin

        extra_media_origins: list[str] = []
        s3_origin = object_storage_origin()
        if s3_origin:
            extra_media_origins.append(s3_origin)
        # Always allow Cloudinary HTTPS delivery origin so persisted Cloudinary
        # URLs render even in read-only or staging environments without upload keys.
        cld_origin = cloudinary_origin()
        if cld_origin and cld_origin not in extra_media_origins:
            extra_media_origins.append(cld_origin)
        if extra_media_origins:
            origin_list = " ".join(extra_media_origins)
            csp_policy = csp_policy.replace(
                "img-src 'self' data: blob:;",
                f"img-src 'self' data: blob: {origin_list};",
            ).replace(
                "media-src 'self' blob:;",
                f"media-src 'self' blob: {origin_list};",
            )
        response.headers.setdefault("Content-Security-Policy", csp_policy)

        if app.config.get("ENV_NAME") == "production" or request.is_secure:
            response.headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
            )

        if request.path.startswith("/admin"):
            response.headers["Cache-Control"] = "no-store, max-age=0"
            response.headers["Pragma"] = "no-cache"

        return response
