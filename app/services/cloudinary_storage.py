"""Cloudinary cloud media storage backend for persistent images and videos.

Uses environment variables:
  - CLOUDINARY_CLOUD_NAME, CLOUDINARY_API_KEY, CLOUDINARY_API_SECRET
  - OR CLOUDINARY_URL (cloudinary://<api_key>:<api_secret>@<cloud_name>)
  - Optional: CLOUDINARY_FOLDER (defaults to 'samarth-graphics')

All imports of the `cloudinary` SDK are lazy so local development and automated
tests run fast even when Cloudinary is not configured or installed.
"""

from __future__ import annotations

import logging
import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from flask import current_app, has_app_context

logger = logging.getLogger(__name__)

_CONFIG_LOCK = threading.Lock()
_LAST_CONFIG_SIG: tuple[str, str, str, str] | None = None

_CLOUDINARY_ALLOWED_HOSTS = frozenset({"res.cloudinary.com"})
_CLOUDINARY_FOLDER_DEFAULT = "samarth-graphics"


class CloudinaryStorageError(RuntimeError):
    """Raised when a Cloudinary upload or operation fails."""


@dataclass(frozen=True)
class CloudinaryUploadResult:
    """Metadata returned by a successful Cloudinary upload."""

    secure_url: str
    public_id: str
    resource_type: str  # "image" or "video"
    format: str | None = None
    width: int | None = None
    height: int | None = None
    bytes_size: int | None = None


def _get_setting(key: str, default: str = "") -> str:
    if has_app_context():
        val = current_app.config.get(key)
        if val is not None and str(val).strip():
            return str(val).strip()
    return os.environ.get(key, default).strip()


def _parse_cloudinary_url(raw_url: str) -> tuple[str, str, str] | None:
    """Parse cloudinary://<api_key>:<api_secret>@<cloud_name> safely."""
    cleaned = (raw_url or "").strip()
    if not cleaned.startswith("cloudinary://"):
        return None
    parsed = urlsplit(cleaned)
    cloud_name = (parsed.hostname or "").strip()
    api_key = (parsed.username or "").strip()
    api_secret = (parsed.password or "").strip()
    if cloud_name and api_key and api_secret:
        return cloud_name, api_key, api_secret
    return None


def _get_credentials() -> tuple[str, str, str, str] | None:
    """Return (cloud_name, api_key, api_secret, folder) if configured."""
    cloud_name = _get_setting("CLOUDINARY_CLOUD_NAME")
    api_key = _get_setting("CLOUDINARY_API_KEY")
    api_secret = _get_setting("CLOUDINARY_API_SECRET")
    if not (cloud_name and api_key and api_secret):
        parsed = _parse_cloudinary_url(_get_setting("CLOUDINARY_URL"))
        if parsed is None:
            return None
        cloud_name, api_key, api_secret = parsed

    folder = (
        _get_setting("CLOUDINARY_FOLDER", _CLOUDINARY_FOLDER_DEFAULT).strip("/")
        or _CLOUDINARY_FOLDER_DEFAULT
    )
    return cloud_name, api_key, api_secret, folder


def cloudinary_enabled() -> bool:
    """Return True when Cloudinary credentials are configured."""
    return _get_credentials() is not None


def cloudinary_origin() -> str:
    """Return the HTTPS delivery origin for Content-Security-Policy headers."""
    return "https://res.cloudinary.com"


def is_valid_cloudinary_url(url: str | None) -> bool:
    """Return True when `url` is a safe HTTPS Cloudinary delivery URL."""
    if not url or not isinstance(url, str):
        return False
    cleaned = url.strip()
    if not cleaned.startswith("https://"):
        return False
    parsed = urlsplit(cleaned)
    host = (parsed.hostname or "").lower()
    return host in _CLOUDINARY_ALLOWED_HOSTS or host.endswith(".cloudinary.com")


def _configure_sdk() -> tuple[Any, Any, str]:
    """Lazily import and configure the Cloudinary SDK cleanly."""
    global _LAST_CONFIG_SIG
    creds = _get_credentials()
    if creds is None:
        raise CloudinaryStorageError("Cloudinary credentials are not configured.")
    cloud_name, api_key, api_secret, folder = creds

    try:
        import cloudinary  # type: ignore[import-not-found]
        import cloudinary.uploader  # type: ignore[import-not-found]
    except ImportError as exc:
        raise CloudinaryStorageError(
            "The 'cloudinary' Python package is not installed. Run: pip install cloudinary"
        ) from exc

    sig = (cloud_name, api_key, api_secret, folder)
    with _CONFIG_LOCK:
        if _LAST_CONFIG_SIG != sig:
            cloudinary.config(
                cloud_name=cloud_name,
                api_key=api_key,
                api_secret=api_secret,
                secure=True,
            )
            _LAST_CONFIG_SIG = sig

    return cloudinary, cloudinary.uploader, folder


def _build_public_id(folder: str, bucket: str, stem: str) -> str:
    clean_bucket = (bucket or "general").strip("/").replace("\\", "/")
    clean_stem = (stem or "").strip("/").replace("\\", "/")
    return f"{folder}/{clean_bucket}/{clean_stem}"


def upload_image_to_cloudinary(
    local_path: Path,
    *,
    bucket: str,
    public_id_stem: str | None = None,
    tags: list[str] | None = None,
) -> CloudinaryUploadResult:
    """Upload a validated image file to Cloudinary and return its URL and public_id."""
    if not local_path.is_file():
        raise CloudinaryStorageError("Image file does not exist for Cloudinary upload.")

    _cloudinary, uploader, folder = _configure_sdk()
    stem = public_id_stem or local_path.stem
    public_id = _build_public_id(folder, f"images/{bucket}", stem)

    options: dict[str, Any] = {
        "public_id": public_id,
        "resource_type": "image",
        "overwrite": True,
        "unique_filename": False,
        "use_filename": False,
        "invalidate": True,
    }
    if tags:
        options["tags"] = tags

    try:
        result = uploader.upload(str(local_path), **options)
    except Exception as exc:
        logger.exception("Cloudinary image upload failed for bucket=%s.", bucket)
        raise CloudinaryStorageError(f"Failed to upload image to Cloudinary: {exc}") from exc

    secure_url = str(result.get("secure_url") or "").strip()
    returned_id = str(result.get("public_id") or "").strip()
    if not secure_url or not returned_id:
        raise CloudinaryStorageError("Cloudinary returned an incomplete image upload response.")

    return CloudinaryUploadResult(
        secure_url=secure_url,
        public_id=returned_id,
        resource_type="image",
        format=result.get("format"),
        width=int(result["width"]) if result.get("width") is not None else None,
        height=int(result["height"]) if result.get("height") is not None else None,
        bytes_size=int(result["bytes"]) if result.get("bytes") is not None else None,
    )


def upload_video_to_cloudinary(
    local_path: Path,
    *,
    public_id_stem: str | None = None,
    tags: list[str] | None = None,
) -> CloudinaryUploadResult:
    """Upload a validated video file to Cloudinary using chunked upload."""
    if not local_path.is_file():
        raise CloudinaryStorageError("Video file does not exist for Cloudinary upload.")

    _cloudinary, uploader, folder = _configure_sdk()
    stem = public_id_stem or local_path.stem
    public_id = _build_public_id(folder, "videos/portfolio", stem)

    options: dict[str, Any] = {
        "public_id": public_id,
        "resource_type": "video",
        "overwrite": True,
        "unique_filename": False,
        "use_filename": False,
        "invalidate": True,
        "chunk_size": 6 * 1024 * 1024,  # 6 MB chunks for reliable large video uploads
    }
    if tags:
        options["tags"] = tags

    try:
        result = uploader.upload_large(str(local_path), **options)
    except Exception as exc:
        logger.exception("Cloudinary video upload failed.")
        raise CloudinaryStorageError(f"Failed to upload video to Cloudinary: {exc}") from exc

    secure_url = str(result.get("secure_url") or "").strip()
    returned_id = str(result.get("public_id") or "").strip()
    if not secure_url or not returned_id:
        raise CloudinaryStorageError("Cloudinary returned an incomplete video upload response.")

    return CloudinaryUploadResult(
        secure_url=secure_url,
        public_id=returned_id,
        resource_type="video",
        format=result.get("format"),
        width=int(result["width"]) if result.get("width") is not None else None,
        height=int(result["height"]) if result.get("height") is not None else None,
        bytes_size=int(result["bytes"]) if result.get("bytes") is not None else None,
    )


def delete_from_cloudinary(
    public_id: str | None,
    *,
    resource_type: str = "image",
) -> bool:
    """Best-effort delete an asset from Cloudinary by public_id."""
    cleaned_id = (public_id or "").strip()
    if not cleaned_id or not cloudinary_enabled():
        return False

    try:
        _cloudinary, uploader, _folder = _configure_sdk()
        res = uploader.destroy(
            cleaned_id,
            resource_type=resource_type,
            invalidate=True,
        )
        return str(res.get("result") or "").lower() in {"ok", "not found"}
    except Exception:
        logger.warning(
            "Could not delete Cloudinary %s asset '%s'.",
            resource_type,
            cleaned_id,
            exc_info=True,
        )
        return False


def build_cloudinary_thumbnail_url(secure_url: str | None, *, max_width: int = 480) -> str | None:
    """Inject lightweight auto-format/quality resize transform into a Cloudinary image URL."""
    if not is_valid_cloudinary_url(secure_url):
        return None
    assert secure_url is not None
    marker = "/upload/"
    if marker not in secure_url:
        return secure_url
    transform = f"f_auto,q_auto,w_{int(max_width)},c_limit"
    prefix, suffix = secure_url.split(marker, 1)
    # Avoid double-transform if already transformed
    if suffix.startswith(("f_auto,", "c_limit,", "w_")):
        return secure_url
    return f"{prefix}{marker}{transform}/{suffix}"
