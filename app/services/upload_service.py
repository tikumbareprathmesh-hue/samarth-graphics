"""Untrusted file upload validation, magic-byte inspection, and safe private storage."""

from __future__ import annotations

import hashlib
import os
import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from flask import current_app
from werkzeug.datastructures import FileStorage
from werkzeug.utils import secure_filename

_DANGEROUS_MULTI_EXTS = frozenset(
    {
        "php",
        "phtml",
        "phar",
        "exe",
        "dll",
        "bat",
        "cmd",
        "sh",
        "bash",
        "ps1",
        "vbs",
        "js",
        "mjs",
        "cjs",
        "html",
        "htm",
        "xhtml",
        "svg",
        "xml",
        "asp",
        "aspx",
        "jsp",
        "py",
        "rb",
        "pl",
        "cgi",
        "msi",
        "scr",
        "jar",
    }
)

_DISALLOWED_MAGIC_PREFIXES: tuple[bytes, ...] = (
    b"MZ",  # Windows PE executable / DLL
    b"\x7fELF",  # Linux ELF binary
    b"#!",  # Script shebang
    b"<?php",
    b"<!DOCTYPE",
    b"<html",
    b"<HTML",
    b"<script",
    b"<SCRIPT",
    b"<svg",
    b"<SVG",
    b"<?xml",
    b"PK\x03\x04",  # ZIP / JAR / Office macro container
)

_CANONICAL_MIME_BY_EXT: dict[str, str] = {
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
    "pdf": "application/pdf",
}

_TRAVERSAL_RE = re.compile(r"(\.\.|[/\\]|\x00)")


class UploadValidationError(ValueError):
    """Raised when an uploaded file fails security, signature, or quota checks."""

    def __init__(self, message_key: str, detail: str | None = None) -> None:
        self.message_key = message_key
        super().__init__(detail or message_key)


@dataclass(frozen=True)
class SavedUpload:
    """Metadata for a validated file persisted in private upload storage."""

    original_filename: str
    stored_filename: str
    relative_path: str
    absolute_path: Path
    mime_type: str
    file_size_bytes: int
    sha256_checksum: str


def _validate_magic_signature(ext: str, header: bytes) -> bool:
    """Verify actual binary signature matches the allowlisted extension."""
    if not header:
        return False

    stripped = header.lstrip()
    for bad_prefix in _DISALLOWED_MAGIC_PREFIXES:
        if header.startswith(bad_prefix) or stripped.startswith(bad_prefix):
            return False

    if ext in {"jpg", "jpeg"}:
        # JPEG starts with SOI (FF D8) followed by marker FF
        return len(header) >= 3 and header[:3] == b"\xff\xd8\xff"

    if ext == "png":
        # PNG 8-byte signature + IHDR chunk length/type check
        return (
            len(header) >= 16
            and header[:8] == b"\x89PNG\r\n\x1a\n"
            and header[12:16] == b"IHDR"
        )

    if ext == "webp":
        return len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WEBP"

    if ext == "pdf":
        return header.startswith(b"%PDF-1.") or header.startswith(b"%PDF-2.")

    return False


def _validate_raw_filename(
    raw_name: str, *, allowed_override: Iterable[str] | None = None
) -> tuple[str, str]:
    """Validate untrusted filename for traversal, dangerous parts, and extension."""
    if not raw_name or _TRAVERSAL_RE.search(raw_name):
        raise UploadValidationError(
            "upload.error_invalid_name",
            "Filename contains invalid characters or path traversal sequences.",
        )

    safe_orig = secure_filename(raw_name)
    if not safe_orig or "." not in safe_orig:
        raise UploadValidationError(
            "upload.error_invalid_type",
            "Uploaded file must include a supported file extension.",
        )

    parts = [part.lower() for part in safe_orig.split(".") if part]
    if len(parts) < 2:
        raise UploadValidationError(
            "upload.error_invalid_type",
            "Uploaded file has an invalid filename format.",
        )

    # Block double-extension executable disguises like payload.php.jpg
    for intermediate_ext in parts[1:]:
        if intermediate_ext in _DANGEROUS_MULTI_EXTS:
            raise UploadValidationError(
                "upload.error_invalid_type",
                "Executable or active-content filenames are not permitted.",
            )

    ext = parts[-1]
    if allowed_override is not None:
        allowed = {str(item).lower() for item in allowed_override}
    else:
        allowed = {
            str(item).lower()
            for item in current_app.config.get("ALLOWED_UPLOAD_EXTENSIONS", ())
        }
    if ext not in allowed:
        raise UploadValidationError(
            "upload.error_invalid_type",
            f"Unsupported file extension '.{ext}'.",
        )

    return safe_orig[:255], ext


def _measure_stream_size(stream) -> int:
    """Measure uploaded stream byte length safely without loading unbounded data."""
    stream.seek(0, os.SEEK_END)
    size = stream.tell()
    stream.seek(0)
    return size


def save_validated_enquiry_uploads(
    files: Iterable[FileStorage],
    *,
    subfolder: str = "enquiries",
) -> list[SavedUpload]:
    """Validate and persist uploaded enquiry reference files outside static webroot.

    If any file fails validation or persistence, all files saved in the same
    batch are deleted immediately before raising UploadValidationError.
    """
    non_empty_files = [
        file_obj
        for file_obj in files
        if file_obj is not None and (file_obj.filename or "").strip()
    ]
    if not non_empty_files:
        return []

    max_files = int(current_app.config.get("UPLOAD_MAX_FILES", 5))
    max_file_bytes = int(
        current_app.config.get("UPLOAD_MAX_FILE_BYTES", 5 * 1024 * 1024)
    )
    if len(non_empty_files) > max_files:
        raise UploadValidationError(
            "upload.error_too_many",
            f"At most {max_files} reference files may be uploaded per request.",
        )

    upload_root = Path(current_app.config["UPLOAD_FOLDER"]).resolve()
    target_dir = (upload_root / subfolder).resolve()
    if not target_dir.is_relative_to(upload_root):
        raise ValueError("Resolved upload target escapes UPLOAD_FOLDER.")
    target_dir.mkdir(parents=True, exist_ok=True)

    saved: list[SavedUpload] = []
    try:
        for file_obj in non_empty_files:
            raw_name = file_obj.filename or ""
            safe_orig, ext = _validate_raw_filename(raw_name)

            file_size = _measure_stream_size(file_obj.stream)
            if file_size <= 0:
                raise UploadValidationError(
                    "upload.error_empty",
                    "Uploaded files cannot be empty.",
                )
            if file_size > max_file_bytes:
                raise UploadValidationError(
                    "upload.error_too_large",
                    "Uploaded file exceeds the maximum allowed per-file size.",
                )

            header = file_obj.stream.read(64)
            file_obj.stream.seek(0)
            if not _validate_magic_signature(ext, header):
                raise UploadValidationError(
                    "upload.error_bad_signature",
                    "File contents do not match the declared file type.",
                )

            stored_name = f"{uuid.uuid4().hex}.{ext}"
            dest_path = (target_dir / stored_name).resolve()
            if not dest_path.is_relative_to(target_dir):
                raise UploadValidationError(
                    "upload.error_invalid_name",
                    "Resolved destination escapes upload directory.",
                )

            hasher = hashlib.sha256()
            bytes_written = 0
            with dest_path.open("wb") as handle:
                while True:
                    chunk = file_obj.stream.read(65536)
                    if not chunk:
                        break
                    bytes_written += len(chunk)
                    if bytes_written > max_file_bytes:
                        raise UploadValidationError(
                            "upload.error_too_large",
                            "Uploaded file exceeds the maximum allowed per-file size.",
                        )
                    hasher.update(chunk)
                    handle.write(chunk)

            rel_path = f"{subfolder}/{stored_name}"
            saved.append(
                SavedUpload(
                    original_filename=safe_orig,
                    stored_filename=stored_name,
                    relative_path=rel_path,
                    absolute_path=dest_path,
                    mime_type=_CANONICAL_MIME_BY_EXT[ext],
                    file_size_bytes=bytes_written,
                    sha256_checksum=hasher.hexdigest(),
                )
            )
        return saved
    except Exception:
        cleanup_saved_files(saved)
        raise


def cleanup_saved_files(saved_files: Iterable[SavedUpload]) -> None:
    """Remove persisted upload files when a submission transaction fails."""
    for item in saved_files:
        try:
            if item.absolute_path.is_file():
                item.absolute_path.unlink()
        except OSError:
            current_app.logger.warning(
                "Could not clean up orphaned upload file %s.", item.stored_filename
            )
