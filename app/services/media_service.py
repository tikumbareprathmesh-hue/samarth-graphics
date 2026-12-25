"""Hardened raster image verification, metadata stripping, and dual-layer catalog storage."""

from __future__ import annotations

import hashlib
import io
import os
import re
import struct
import tempfile
import uuid
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable
from urllib.parse import parse_qs, urlparse

from flask import current_app
from werkzeug.datastructures import FileStorage

from app.extensions import db
from app.models.content import MediaAsset, PageSeoSetting, SiteSetting, WebsiteContent
from app.models.portfolio import PortfolioMedia, PortfolioProject
from app.models.service import Service
from app.services.upload_service import (
    UploadValidationError,
    _validate_magic_signature,
    _validate_raw_filename,
)

try:
    from PIL import Image, ImageOps  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - optional runtime enhancement
    Image = None  # type: ignore[assignment]
    ImageOps = None  # type: ignore[assignment]

_CANONICAL_CATALOG_FILENAME_RE = re.compile(
    r"^[a-f0-9]{32}(?:_thumb)?\.(?:jpg|jpeg|png|webp|ico)$"
)
_CANONICAL_SHOWCASE_VIDEO_PATH_RE = re.compile(
    r"^catalog/portfolio_videos/[a-f0-9]{32}\.(?:mp4|webm|mov)$"
)
_CANONICAL_SHOWCASE_VIDEO_FILE_RE = re.compile(
    r"^[a-f0-9]{32}\.(?:mp4|webm|mov)$"
)
_SHOWCASE_VIDEO_CHUNK_SIZE = 65536
_SHOWCASE_VIDEO_EXTS = frozenset({"mp4", "webm", "mov"})
_SHOWCASE_VIDEO_MIME_BY_EXT: dict[str, str] = {
    "mp4": "video/mp4",
    "mov": "video/quicktime",
    "webm": "video/webm",
}
_DISALLOWED_VIDEO_MAGIC: tuple[bytes, ...] = (
    b"MZ",
    b"\x7fELF",
    b"#!",
    b"<?php",
    b"<!DOCTYPE",
    b"<html",
    b"<HTML",
    b"<script",
    b"<SCRIPT",
    b"<svg",
    b"<SVG",
    b"<?xml",
    b"PK\x03\x04",
    b"%PDF-",
    b"\xff\xd8\xff",
    b"\x89PNG\r\n\x1a\n",
)
_DISALLOWED_VIDEO_DECLARED_MIMES = frozenset(
    {
        "text/html",
        "application/xhtml+xml",
        "image/svg+xml",
        "application/javascript",
        "text/javascript",
        "application/x-javascript",
        "application/x-msdownload",
        "application/x-dosexec",
        "application/x-sh",
        "application/x-httpd-php",
        "text/x-php",
        "application/x-executable",
    }
)
_ALLOWED_CATALOG_BUCKETS = frozenset({"services", "portfolio", "brand", "cms", "seo"})
_ALLOWED_DECLARED_MIMES: dict[str, frozenset[str]] = {
    "jpg": frozenset({"image/jpeg", "image/jpg", "image/pjpeg"}),
    "png": frozenset({"image/png", "image/x-png"}),
    "webp": frozenset({"image/webp"}),
    "ico": frozenset(
        {
            "image/x-icon",
            "image/vnd.microsoft.icon",
            "image/ico",
            "image/icon",
        }
    ),
}

# Safe JPEG markers kept when stripping APP1..APP15 / COM metadata.
# APP0 (FFE0 = JFIF) is retained; APP1 (EXIF/XMP), APP2..APP15, and COM (FFFE) are stripped.
_JPEG_STRIP_MARKERS = set(range(0xFFE1, 0xFFF0)) | {0xFFFE}
_JPEG_SOF_MARKERS = {
    0xFFC0,
    0xFFC1,
    0xFFC2,
    0xFFC3,
    0xFFC5,
    0xFFC6,
    0xFFC7,
    0xFFC9,
    0xFFCA,
    0xFFCB,
    0xFFCD,
    0xFFCE,
    0xFFCF,
}
_JPEG_STANDALONE_MARKERS = set(range(0xFFD0, 0xFFD8)) | {0xFFD8, 0xFFD9, 0xFF01}

# Safe PNG visual/critical chunks (excludes eXIf, tEXt, zTXt, iTXt, tIME).
_PNG_SAFE_CHUNKS = frozenset(
    {b"IHDR", b"PLTE", b"tRNS", b"gAMA", b"cHRM", b"sRGB", b"IDAT", b"IEND"}
)


@dataclass(frozen=True)
class SavedCatalogImage:
    """Persisted original and EXIF-stripped display image metadata."""

    image_path: str  # canonical public lookup key: "catalog/<bucket>/<uuid>.<ext>"
    original_filename: str
    stored_filename: str
    display_abs_path: Path
    thumb_abs_path: Path
    original_abs_path: Path
    width: int
    height: int
    file_size_bytes: int
    mime_type: str
    sha256_checksum: str
    cloudinary_url: str | None = None
    cloudinary_public_id: str | None = None


class CatalogImageError(UploadValidationError):
    """Raised when an uploaded catalog image fails format, signature, size, or pixel limits."""


def _validate_catalog_filename(
    raw_name: str, *, allow_ico: bool = False
) -> tuple[str, str]:
    """Validate untrusted filename strictly against approved raster/favicon extensions."""
    allowed_exts = {
        str(item).lower()
        for item in current_app.config.get(
            "CATALOG_ALLOWED_IMAGE_EXTENSIONS", ("jpg", "jpeg", "png", "webp")
        )
    }
    if allow_ico:
        allowed_exts.add("ico")
    if not raw_name or "." not in raw_name:
        raise CatalogImageError(
            "catalog.image_invalid_type",
            "Image filename must include a supported image extension (JPG, PNG, WebP).",
        )

    safe_orig, ext = _validate_raw_filename(raw_name, allowed_override=allowed_exts)
    if ext not in allowed_exts:
        raise CatalogImageError(
            "catalog.image_invalid_type",
            "Only approved raster image formats are supported.",
        )
    return safe_orig, ("jpg" if ext == "jpeg" else ext)


def _inspect_ico_image(data: bytes) -> tuple[int, int, bytes]:
    """Validate Windows ICO header/directory entries cleanly for favicon assets."""
    if len(data) < 22:
        raise CatalogImageError("catalog.image_corrupt", "Corrupt or truncated ICO file.")
    reserved, img_type, count = struct.unpack("<HHH", data[:6])
    if reserved != 0 or img_type != 1 or count < 1 or count > 16:
        raise CatalogImageError("catalog.image_bad_signature", "Invalid ICO binary header.")
    header_end = 6 + count * 16
    if len(data) < header_end:
        raise CatalogImageError("catalog.image_corrupt", "Truncated ICO directory entries.")

    max_w, max_h = 0, 0
    for idx in range(count):
        off = 6 + idx * 16
        bw, bh, _cc, _res, _planes, _bpp, size_bytes, data_offset = struct.unpack(
            "<BBBBHHII", data[off : off + 16]
        )
        w = 256 if bw == 0 else bw
        h = 256 if bh == 0 else bh
        if size_bytes <= 0 or data_offset < header_end or (data_offset + size_bytes) > len(data):
            raise CatalogImageError("catalog.image_corrupt", "Invalid ICO image frame bounds.")
        frame = data[data_offset : data_offset + size_bytes]
        if not (frame.startswith(b"\x89PNG\r\n\x1a\n") or (len(frame) >= 40 and struct.unpack("<I", frame[:4])[0] >= 40)):
            raise CatalogImageError("catalog.image_corrupt", "Invalid ICO payload frame.")
        max_w = max(max_w, w)
        max_h = max(max_h, h)

    _check_pixel_bounds(max_w, max_h)
    return max_w, max_h, data


def _check_pixel_bounds(width: int, height: int) -> None:
    """Enforce configurable minimum and maximum image dimensions and pixel count."""
    max_w = int(current_app.config.get("CATALOG_IMAGE_MAX_WIDTH", 4096))
    max_h = int(current_app.config.get("CATALOG_IMAGE_MAX_HEIGHT", 4096))
    max_pixels = int(current_app.config.get("CATALOG_IMAGE_MAX_PIXELS", 16 * 1024 * 1024))

    if width <= 0 or height <= 0:
        raise CatalogImageError(
            "catalog.image_corrupt",
            "Image dimensions must be positive.",
        )
    if width > max_w or height > max_h or (width * height) > max_pixels:
        raise CatalogImageError(
            "catalog.image_dimensions_exceeded",
            f"Image dimensions ({width}x{height}) exceed allowed limits (max {max_w}x{max_h}).",
        )


def _inspect_and_strip_png(data: bytes) -> tuple[int, int, bytes]:
    """Verify full PNG chunk CRC32 integrity, decompress IDAT stream, and strip metadata."""
    if len(data) < 33 or data[:8] != b"\x89PNG\r\n\x1a\n":
        raise CatalogImageError("catalog.image_corrupt", "Corrupt or invalid PNG header.")

    pos = 8
    width = 0
    height = 0
    ihdr_seen = False
    iend_seen = False
    idat_parts: list[bytes] = []
    rebuilt_chunks: list[bytes] = [b"\x89PNG\r\n\x1a\n"]

    while pos < len(data):
        if pos + 8 > len(data):
            raise CatalogImageError("catalog.image_corrupt", "Truncated PNG chunk header.")
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        chunk_type = data[pos + 4 : pos + 8]
        chunk_end = pos + 8 + length + 4
        if length > len(data) or chunk_end > len(data):
            raise CatalogImageError("catalog.image_corrupt", "Truncated PNG chunk body.")

        payload = data[pos + 8 : pos + 8 + length]
        expected_crc = struct.unpack(">I", data[pos + 8 + length : chunk_end])[0]
        actual_crc = zlib.crc32(chunk_type + payload) & 0xFFFFFFFF
        if actual_crc != expected_crc:
            raise CatalogImageError("catalog.image_corrupt", "Corrupt PNG chunk checksum.")

        if not ihdr_seen:
            if chunk_type != b"IHDR" or length != 13:
                raise CatalogImageError("catalog.image_corrupt", "Missing valid PNG IHDR chunk.")
            width, height = struct.unpack(">II", payload[:8])
            _check_pixel_bounds(width, height)
            ihdr_seen = True

        if chunk_type == b"IDAT":
            idat_parts.append(payload)

        if chunk_type in _PNG_SAFE_CHUNKS:
            rebuilt_chunks.append(data[pos:chunk_end])

        pos = chunk_end
        if chunk_type == b"IEND":
            iend_seen = True
            break

    if not ihdr_seen or not iend_seen or not idat_parts:
        raise CatalogImageError("catalog.image_corrupt", "Incomplete PNG image stream.")

    try:
        max_uncompressed = max(65536, (width * height * 4) + height + 1024)
        decomp = zlib.decompressobj()
        raw_scanlines = decomp.decompress(b"".join(idat_parts), max_uncompressed)
        if decomp.unconsumed_tail:
            raise CatalogImageError(
                "catalog.image_corrupt",
                "PNG compressed image stream exceeds expected scanline bounds.",
            )
        if not raw_scanlines and (width * height) > 0:
            raise CatalogImageError("catalog.image_corrupt", "Empty PNG pixel stream.")
    except zlib.error as exc:
        raise CatalogImageError("catalog.image_corrupt", "Corrupt PNG pixel stream.") from exc

    return width, height, b"".join(rebuilt_chunks)


def _inspect_and_strip_jpeg(data: bytes) -> tuple[int, int, bytes]:
    """Validate JPEG framing, extract SOF dimensions, and strip EXIF/XMP/comment markers."""
    if len(data) < 20 or data[:2] != b"\xff\xd8":
        raise CatalogImageError("catalog.image_corrupt", "Corrupt or invalid JPEG header.")

    pos = 2
    width = 0
    height = 0
    sof_seen = False
    sos_seen = False
    rebuilt: list[bytes] = [b"\xff\xd8"]

    while pos < len(data):
        # Skip padding FF bytes cleanly
        while pos < len(data) and data[pos] != 0xFF:
            raise CatalogImageError("catalog.image_corrupt", "Invalid JPEG marker framing.")
        if pos >= len(data) - 1:
            break
        while pos + 1 < len(data) and data[pos + 1] == 0xFF:
            pos += 1
        if pos + 1 >= len(data):
            raise CatalogImageError("catalog.image_corrupt", "Truncated JPEG marker.")

        marker = struct.unpack(">H", data[pos : pos + 2])[0]
        if marker in _JPEG_STANDALONE_MARKERS:
            if marker == 0xFFD9:  # EOI
                rebuilt.append(b"\xff\xd9")
                pos += 2
                break
            rebuilt.append(data[pos : pos + 2])
            pos += 2
            continue

        if pos + 4 > len(data):
            raise CatalogImageError("catalog.image_corrupt", "Truncated JPEG segment length.")
        seg_len = struct.unpack(">H", data[pos + 2 : pos + 4])[0]
        if seg_len < 2 or pos + 2 + seg_len > len(data):
            raise CatalogImageError("catalog.image_corrupt", "Corrupt JPEG segment length.")

        seg_end = pos + 2 + seg_len
        if marker in _JPEG_SOF_MARKERS:
            if seg_len < 7:
                raise CatalogImageError("catalog.image_corrupt", "Invalid JPEG frame header.")
            height, width = struct.unpack(">HH", data[pos + 5 : pos + 9])
            _check_pixel_bounds(width, height)
            sof_seen = True

        if marker == 0xFFDA:  # Start of Scan (entropy-coded data until EOI)
            sos_seen = True
            eoi_pos = data.rfind(b"\xff\xd9")
            if eoi_pos < seg_end:
                raise CatalogImageError("catalog.image_corrupt", "Truncated JPEG scan stream.")
            rebuilt.append(data[pos : eoi_pos + 2])
            pos = eoi_pos + 2
            break

        if marker not in _JPEG_STRIP_MARKERS:
            rebuilt.append(data[pos:seg_end])
        pos = seg_end

    if not sof_seen or not sos_seen:
        raise CatalogImageError("catalog.image_corrupt", "Incomplete JPEG frame data.")

    return width, height, b"".join(rebuilt)


def _inspect_and_strip_webp(data: bytes) -> tuple[int, int, bytes]:
    """Validate RIFF WebP chunks, extract pixel dimensions, and strip EXIF/XMP chunks."""
    if len(data) < 20 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        raise CatalogImageError("catalog.image_corrupt", "Corrupt or invalid WebP header.")

    riff_size = struct.unpack("<I", data[4:8])[0]
    if riff_size + 8 > len(data) or riff_size < 12:
        raise CatalogImageError("catalog.image_corrupt", "Truncated WebP RIFF container.")

    end_limit = min(len(data), riff_size + 8)
    pos = 12
    width = 0
    height = 0
    dim_found = False
    kept_chunks: list[bytes] = []

    while pos + 8 <= end_limit:
        fourcc = data[pos : pos + 4]
        chunk_size = struct.unpack("<I", data[pos + 4 : pos + 8])[0]
        padded_size = chunk_size + (chunk_size % 2)
        if pos + 8 + chunk_size > end_limit:
            raise CatalogImageError("catalog.image_corrupt", "Truncated WebP sub-chunk.")

        payload = data[pos + 8 : pos + 8 + chunk_size]
        raw_chunk = data[pos : pos + 8 + padded_size]

        if fourcc == b"VP8 " and len(payload) >= 10:
            if payload[3:6] != b"\x9d\x01\x2a":
                raise CatalogImageError("catalog.image_corrupt", "Invalid WebP VP8 bitstream.")
            raw_w, raw_h = struct.unpack("<HH", payload[6:10])
            width = raw_w & 0x3FFF
            height = raw_h & 0x3FFF
            dim_found = True
        elif fourcc == b"VP8L" and len(payload) >= 5:
            if payload[0] != 0x2F:
                raise CatalogImageError("catalog.image_corrupt", "Invalid WebP VP8L bitstream.")
            bits = struct.unpack("<I", payload[1:5])[0]
            width = (bits & 0x3FFF) + 1
            height = ((bits >> 14) & 0x3FFF) + 1
            dim_found = True
        elif fourcc == b"VP8X" and len(payload) >= 10:
            w_m1 = int.from_bytes(payload[4:7], "little")
            h_m1 = int.from_bytes(payload[7:10], "little")
            width = w_m1 + 1
            height = h_m1 + 1
            dim_found = True
            # Clear EXIF (bit 3) and XMP (bit 2) metadata flags in VP8X
            cleaned_payload = bytes([payload[0] & ~0x0C]) + payload[1:]
            raw_chunk = fourcc + struct.pack("<I", chunk_size) + cleaned_payload
            if chunk_size % 2:
                raw_chunk += b"\x00"

        if fourcc not in {b"EXIF", b"XMP "}:
            kept_chunks.append(raw_chunk)

        pos += 8 + padded_size

    if not dim_found:
        raise CatalogImageError("catalog.image_corrupt", "WebP dimensions could not be decoded.")

    _check_pixel_bounds(width, height)
    body = b"WEBP" + b"".join(kept_chunks)
    sanitized = b"RIFF" + struct.pack("<I", len(body)) + body
    return width, height, sanitized


def _process_and_strip_raster(raw_bytes: bytes, ext: str) -> tuple[int, int, bytes, bytes]:
    """Decode raster image, validate pixels, strip EXIF, and produce display + thumb bytes."""
    norm_ext = "jpg" if ext == "jpeg" else ext
    if norm_ext == "png":
        width, height, sanitized = _inspect_and_strip_png(raw_bytes)
    elif norm_ext == "jpg":
        width, height, sanitized = _inspect_and_strip_jpeg(raw_bytes)
    elif norm_ext == "webp":
        width, height, sanitized = _inspect_and_strip_webp(raw_bytes)
    else:
        raise CatalogImageError("catalog.image_invalid_type", "Unsupported image format.")

    if Image is not None:  # pragma: no cover - enhanced decode & thumbnailing when Pillow present
        try:
            with Image.open(io.BytesIO(raw_bytes)) as probe_img:
                probe_img.verify()
            with Image.open(io.BytesIO(raw_bytes)) as img:
                transposed = ImageOps.exif_transpose(img)
                fmt = "JPEG" if norm_ext == "jpg" else norm_ext.upper()
                if fmt == "JPEG" and transposed.mode not in ("RGB", "L"):
                    transposed = transposed.convert("RGB")
                display_copy = transposed.copy()
                display_copy.thumbnail((1600, 1600))
                out_display = io.BytesIO()
                display_copy.save(out_display, format=fmt)
                thumb_copy = transposed.copy()
                thumb_copy.thumbnail((480, 480))
                out_thumb = io.BytesIO()
                thumb_copy.save(out_thumb, format=fmt)
                return width, height, out_display.getvalue(), out_thumb.getvalue()
        except CatalogImageError:
            raise
        except Exception as exc:
            raise CatalogImageError(
                "catalog.image_corrupt",
                "Image file failed raster decoding verification.",
            ) from exc

    return width, height, sanitized, sanitized


def get_catalog_display_dir(bucket: str) -> Path:
    """Resolve verified display directory for 'services' or 'portfolio' catalog images."""
    if bucket not in _ALLOWED_CATALOG_BUCKETS:
        raise ValueError(f"Unsupported catalog media bucket '{bucket}'.")
    upload_root = Path(current_app.config["UPLOAD_FOLDER"]).resolve()
    display_dir = (upload_root / "catalog_display" / bucket).resolve()
    if not display_dir.is_relative_to(upload_root):
        raise ValueError("Resolved display directory escapes UPLOAD_FOLDER.")
    return display_dir


def resolve_catalog_storage_paths(image_path: str | None) -> tuple[Path, Path, Path] | None:
    """Resolve display, thumbnail, and private original paths for a canonical `catalog/...` key."""
    if not image_path or not isinstance(image_path, str):
        return None
    cleaned = image_path.strip().replace("\\", "/")
    if not cleaned.startswith("catalog/") or ".." in cleaned:
        return None
    parts = cleaned.split("/")
    if len(parts) != 3:
        return None
    _, bucket, filename = parts
    if bucket not in _ALLOWED_CATALOG_BUCKETS:
        return None
    if not _CANONICAL_CATALOG_FILENAME_RE.match(filename):
        return None

    upload_root = Path(current_app.config["UPLOAD_FOLDER"]).resolve()
    display_path = (upload_root / "catalog_display" / bucket / filename).resolve()
    stem, ext = os.path.splitext(filename)
    thumb_filename = f"{stem}_thumb{ext}"
    thumb_path = (upload_root / "catalog_display" / bucket / thumb_filename).resolve()
    orig_path = (upload_root / "catalog_originals" / bucket / filename).resolve()

    if not (
        display_path.is_relative_to(upload_root)
        and thumb_path.is_relative_to(upload_root)
        and orig_path.is_relative_to(upload_root)
    ):
        return None
    return display_path, thumb_path, orig_path


def save_validated_catalog_image(
    file_obj: FileStorage, *, bucket: str, allow_ico: bool = False
) -> SavedCatalogImage:
    """Validate an uploaded image and persist original + EXIF-stripped display/thumb copies."""
    if bucket not in _ALLOWED_CATALOG_BUCKETS:
        raise ValueError(f"Invalid catalog image bucket '{bucket}'.")

    raw_name = (file_obj.filename or "").strip() if file_obj else ""
    safe_orig, norm_ext = _validate_catalog_filename(raw_name, allow_ico=allow_ico)

    declared_mime = (getattr(file_obj, "mimetype", None) or "").split(";", 1)[0].strip().lower()
    if declared_mime and declared_mime not in _ALLOWED_DECLARED_MIMES.get(norm_ext, frozenset()):
        raise CatalogImageError(
            "catalog.image_invalid_mime",
            f"Declared MIME type '{declared_mime}' does not match '{norm_ext}' image format.",
        )

    max_bytes = int(current_app.config.get("CATALOG_IMAGE_MAX_BYTES", 5 * 1024 * 1024))
    stream = file_obj.stream
    stream.seek(0, os.SEEK_END)
    size = stream.tell()
    stream.seek(0)

    if size <= 0:
        raise CatalogImageError("catalog.image_empty", "Uploaded image cannot be empty.")
    if size > max_bytes:
        raise CatalogImageError(
            "catalog.image_too_large",
            f"Image exceeds the maximum allowed size of {max_bytes // (1024 * 1024)} MB.",
        )

    raw_bytes = stream.read(max_bytes + 1)
    if len(raw_bytes) > max_bytes:
        raise CatalogImageError(
            "catalog.image_too_large",
            "Image exceeds the maximum allowed file size.",
        )

    if norm_ext == "ico":
        width, height, display_bytes = _inspect_ico_image(raw_bytes)
        thumb_bytes = display_bytes
    else:
        if not _validate_magic_signature(norm_ext, raw_bytes[:64]):
            raise CatalogImageError(
                "catalog.image_bad_signature",
                "This image's contents do not match its file extension. Upload the original JPG, PNG or WebP image; renaming another format (such as HEIC) to .jpg does not convert it.",
            )
        width, height, display_bytes, thumb_bytes = _process_and_strip_raster(
            raw_bytes, norm_ext
        )

    token = uuid.uuid4().hex
    stored_filename = f"{token}.{norm_ext}"
    thumb_filename = f"{token}_thumb.{norm_ext}"

    mime_map = {
        "jpg": "image/jpeg",
        "png": "image/png",
        "webp": "image/webp",
        "ico": "image/x-icon",
    }

    from app.services.cloudinary_storage import (
        CloudinaryStorageError,
        cloudinary_enabled,
        upload_image_to_cloudinary,
    )

    if cloudinary_enabled():
        with tempfile.TemporaryDirectory(prefix="sg_cld_img_") as tmp_dir:
            tmp_display = Path(tmp_dir) / stored_filename
            tmp_display.write_bytes(display_bytes)
            try:
                cld_res = upload_image_to_cloudinary(
                    tmp_display,
                    bucket=bucket,
                    public_id_stem=token,
                )
            except CloudinaryStorageError as exc:
                raise CatalogImageError("catalog.image_upload_failed", str(exc)) from exc

        upload_root = Path(current_app.config["UPLOAD_FOLDER"]).resolve()
        placeholder_orig = upload_root / "catalog_originals" / bucket / stored_filename
        placeholder_display = upload_root / "catalog_display" / bucket / stored_filename
        placeholder_thumb = upload_root / "catalog_display" / bucket / thumb_filename
        return SavedCatalogImage(
            image_path=f"catalog/{bucket}/{stored_filename}",
            original_filename=safe_orig,
            stored_filename=stored_filename,
            display_abs_path=placeholder_display,
            thumb_abs_path=placeholder_thumb,
            original_abs_path=placeholder_orig,
            width=cld_res.width or width,
            height=cld_res.height or height,
            file_size_bytes=cld_res.bytes_size or len(display_bytes),
            mime_type=mime_map[norm_ext],
            sha256_checksum=hashlib.sha256(display_bytes).hexdigest(),
            cloudinary_url=cld_res.secure_url,
            cloudinary_public_id=cld_res.public_id,
        )

    upload_root = Path(current_app.config["UPLOAD_FOLDER"]).resolve()
    orig_dir = (upload_root / "catalog_originals" / bucket).resolve()
    display_dir = (upload_root / "catalog_display" / bucket).resolve()
    orig_dir.mkdir(parents=True, exist_ok=True)
    display_dir.mkdir(parents=True, exist_ok=True)

    orig_abs = (orig_dir / stored_filename).resolve()
    display_abs = (display_dir / stored_filename).resolve()
    thumb_abs = (display_dir / thumb_filename).resolve()

    if not (
        orig_abs.is_relative_to(orig_dir)
        and display_abs.is_relative_to(display_dir)
        and thumb_abs.is_relative_to(display_dir)
    ):
        raise CatalogImageError(
            "catalog.image_invalid_name",
            "Resolved destination escapes target directory.",
        )

    written: list[Path] = []
    try:
        orig_abs.write_bytes(raw_bytes)
        written.append(orig_abs)
        display_abs.write_bytes(display_bytes)
        written.append(display_abs)
        thumb_abs.write_bytes(thumb_bytes)
        written.append(thumb_abs)
    except OSError:
        for path in written:
            try:
                if path.is_file():
                    path.unlink()
            except OSError:
                pass
        raise

    from app.services.object_storage import object_storage_enabled, upload_file_to_storage

    if object_storage_enabled():
        upload_file_to_storage(
            display_abs, f"catalog/{bucket}/{stored_filename}", mime_map[norm_ext]
        )
        upload_file_to_storage(
            thumb_abs, f"catalog/{bucket}/{thumb_abs.name}", mime_map[norm_ext]
        )

    return SavedCatalogImage(
        image_path=f"catalog/{bucket}/{stored_filename}",
        original_filename=safe_orig,
        stored_filename=stored_filename,
        display_abs_path=display_abs,
        thumb_abs_path=thumb_abs,
        original_abs_path=orig_abs,
        width=width,
        height=height,
        file_size_bytes=len(display_bytes),
        mime_type=mime_map[norm_ext],
        sha256_checksum=hashlib.sha256(display_bytes).hexdigest(),
    )


def cleanup_catalog_images(saved_images: Iterable[SavedCatalogImage]) -> None:
    """Remove persisted files for rolled-back or failed database transactions."""
    from app.services.cloudinary_storage import delete_from_cloudinary
    from app.services.object_storage import delete_key_from_storage, object_storage_enabled

    for item in saved_images:
        if item.cloudinary_public_id:
            delete_from_cloudinary(item.cloudinary_public_id, resource_type="image")
        if object_storage_enabled():
            delete_key_from_storage(item.image_path)
            delete_key_from_storage(
                f"{item.image_path.rsplit('/', 1)[0]}/{item.thumb_abs_path.name}"
            )
        for candidate in (
            item.display_abs_path,
            item.thumb_abs_path,
            item.original_abs_path,
        ):
            try:
                if candidate.is_file():
                    candidate.unlink()
            except OSError:
                current_app.logger.warning(
                    "Could not remove rolled-back catalog image file %s.",
                    candidate.name,
                )


def delete_catalog_image_if_unreferenced(
    image_path: str | None, *, cloudinary_public_id: str | None = None
) -> bool:
    """Delete display, thumb, original, and Cloudinary assets ONLY if no DB record still references `image_path`."""
    if not image_path and not cloudinary_public_id:
        return False

    total_refs = 0
    if image_path:
        svc_refs = (
            db.session.query(Service.id)
            .filter(Service.image_path == image_path)
            .count()
        )
        media_refs = (
            db.session.query(PortfolioMedia.id)
            .filter(PortfolioMedia.image_path == image_path)
            .count()
        )
        asset_refs = (
            db.session.query(MediaAsset.id)
            .filter(MediaAsset.asset_key == image_path, MediaAsset.deleted_at.is_(None))
            .count()
        )
        setting_refs = (
            db.session.query(SiteSetting.id)
            .filter(
                (SiteSetting.value_en == image_path) | (SiteSetting.value_mr == image_path)
            )
            .count()
        )
        total_refs = svc_refs + media_refs + asset_refs + setting_refs
    if total_refs > 0:
        return False

    deleted_any = False
    if cloudinary_public_id:
        from app.services.cloudinary_storage import delete_from_cloudinary

        deleted_any = delete_from_cloudinary(
            cloudinary_public_id, resource_type="image"
        ) or deleted_any

    resolved = resolve_catalog_storage_paths(image_path) if image_path else None
    if resolved is None:
        return deleted_any

    from app.services.object_storage import delete_key_from_storage, object_storage_enabled

    if object_storage_enabled() and image_path:
        delete_key_from_storage(image_path)
        thumb_name = resolved[1].name
        bucket_prefix = image_path.rsplit("/", 1)[0]
        delete_key_from_storage(f"{bucket_prefix}/{thumb_name}")
        deleted_any = True
    for target in resolved:
        try:
            if target.is_file():
                target.unlink()
                deleted_any = True
        except OSError:
            current_app.logger.warning(
                "Could not unlink obsolete catalog image file %s.", target.name
            )
    return deleted_any


def safe_read_mime_for_catalog_filename(filename: str) -> str | None:
    """Return canonical safe Content-Type if `filename` matches strict catalog naming rules."""
    if not _CANONICAL_CATALOG_FILENAME_RE.match(filename):
        return None
    ext = filename.rsplit(".", 1)[1].lower()
    return {
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "png": "image/png",
        "webp": "image/webp",
        "ico": "image/x-icon",
    }.get(ext)


@dataclass(frozen=True)
class SavedShowcaseVideo:
    """Metadata returned when an admin showcase video passes streaming validation."""

    video_media_path: str  # "catalog/portfolio_videos/<uuid>.<ext>"
    original_filename: str
    stored_filename: str
    absolute_path: Path
    mime_type: str
    file_size_bytes: int
    sha256_checksum: str
    cloudinary_url: str | None = None
    cloudinary_public_id: str | None = None


def _validate_video_magic_signature(ext: str, header: bytes) -> bool:
    """Inspect container header bytes to confirm MP4/MOV/WebM binary structure."""
    if not header or len(header) < 12:
        return False

    stripped = header.lstrip()
    for bad in _DISALLOWED_VIDEO_MAGIC:
        if header.startswith(bad) or stripped.startswith(bad):
            return False

    if ext == "mp4":
        return header[4:8] == b"ftyp" and header[8:12] not in (b"\x00\x00\x00\x00", b"qt  ")

    if ext == "mov":
        return header[4:8] in (b"ftyp", b"moov", b"mdat", b"wide", b"free", b"skip")

    if ext == "webm":
        return header[:4] == b"\x1a\x45\xdf\xa3"

    return False


def _check_declared_video_mime(file_obj: FileStorage, ext: str) -> None:
    """Reject explicitly hazardous declared Content-Types for video uploads."""
    declared = (file_obj.mimetype or "").split(";")[0].strip().lower()
    if declared in _DISALLOWED_VIDEO_DECLARED_MIMES:
        raise UploadValidationError(
            "upload.error_invalid_type",
            f"Uploaded MIME type '{declared}' is not allowed.",
        )
    if declared.startswith("text/html") or "svg" in declared or "script" in declared:
        raise UploadValidationError(
            "upload.error_invalid_type",
            "Active or scriptable MIME types are not permitted.",
        )
    if declared in {"text/plain", "text/csv"}:
        raise UploadValidationError(
            "upload.error_invalid_type",
            f"Uploaded MIME type '{declared}' does not match .{ext}.",
        )


def get_showcase_video_dir() -> Path:
    """Return resolved showcase video display directory inside `UPLOAD_FOLDER`."""
    upload_root = Path(current_app.config["UPLOAD_FOLDER"]).resolve()
    video_dir = (upload_root / "catalog_display" / "portfolio_videos").resolve()
    if not video_dir.is_relative_to(upload_root):
        raise ValueError("Resolved showcase video directory escapes UPLOAD_FOLDER.")
    return video_dir


def save_validated_showcase_video(file_obj: FileStorage) -> SavedShowcaseVideo:
    """Validate and stream an admin showcase video to `catalog_display/portfolio_videos/`."""
    raw_name = (file_obj.filename or "").strip() if file_obj else ""
    safe_orig, ext = _validate_raw_filename(raw_name, allowed_override=_SHOWCASE_VIDEO_EXTS)
    _check_declared_video_mime(file_obj, ext)

    max_bytes = int(
        current_app.config.get("SHOWCASE_VIDEO_MAX_BYTES", 150 * 1024 * 1024)
    )
    stream = file_obj.stream
    try:
        stream.seek(0)
    except Exception:
        pass

    first_chunk = stream.read(_SHOWCASE_VIDEO_CHUNK_SIZE)
    if not first_chunk:
        raise UploadValidationError("upload.error_empty", "Uploaded file is empty.")
    if len(first_chunk) > max_bytes:
        raise UploadValidationError(
            "upload.error_too_large",
            f"File exceeds the maximum allowed size of {max_bytes // (1024 * 1024) or 1} MiB.",
        )
    if not _validate_video_magic_signature(ext, first_chunk[:512]):
        raise UploadValidationError(
            "upload.error_invalid_type",
            f"Uploaded file content does not match a valid .{ext.upper()} signature.",
        )

    video_dir = get_showcase_video_dir()
    video_dir.mkdir(parents=True, exist_ok=True)
    stored_name = f"{uuid.uuid4().hex}.{ext}"
    abs_path = (video_dir / stored_name).resolve()
    if not abs_path.is_relative_to(video_dir):
        raise ValueError("Resolved file path escapes target directory.")

    hasher = hashlib.sha256()
    total_bytes = 0
    try:
        with open(abs_path, "wb") as out_fh:
            out_fh.write(first_chunk)
            hasher.update(first_chunk)
            total_bytes += len(first_chunk)
            while True:
                chunk = stream.read(_SHOWCASE_VIDEO_CHUNK_SIZE)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > max_bytes:
                    raise UploadValidationError(
                        "upload.error_too_large",
                        f"File exceeds the maximum allowed size of {max_bytes // (1024 * 1024) or 1} MiB.",
                    )
                out_fh.write(chunk)
                hasher.update(chunk)
    except Exception:
        try:
            if abs_path.is_file():
                abs_path.unlink()
        except OSError:
            pass
        raise

    mime_type = _SHOWCASE_VIDEO_MIME_BY_EXT.get(ext, "application/octet-stream")
    from app.services.cloudinary_storage import (
        CloudinaryStorageError,
        cloudinary_enabled,
        upload_video_to_cloudinary,
    )

    if cloudinary_enabled():
        try:
            cld_res = upload_video_to_cloudinary(
                abs_path,
                public_id_stem=Path(stored_name).stem,
            )
        except CloudinaryStorageError as exc:
            try:
                if abs_path.is_file():
                    abs_path.unlink()
            except OSError:
                pass
            raise UploadValidationError("upload.error_storage_failed", str(exc)) from exc
        return SavedShowcaseVideo(
            video_media_path=f"catalog/portfolio_videos/{stored_name}",
            original_filename=safe_orig,
            stored_filename=stored_name,
            absolute_path=abs_path,
            mime_type=mime_type,
            file_size_bytes=cld_res.bytes_size or total_bytes,
            sha256_checksum=hasher.hexdigest(),
            cloudinary_url=cld_res.secure_url,
            cloudinary_public_id=cld_res.public_id,
        )

    from app.services.object_storage import object_storage_enabled, upload_file_to_storage

    if object_storage_enabled():
        upload_file_to_storage(
            abs_path, f"catalog/portfolio_videos/{stored_name}", mime_type
        )

    return SavedShowcaseVideo(
        video_media_path=f"catalog/portfolio_videos/{stored_name}",
        original_filename=safe_orig,
        stored_filename=stored_name,
        absolute_path=abs_path,
        mime_type=mime_type,
        file_size_bytes=total_bytes,
        sha256_checksum=hasher.hexdigest(),
    )


def remove_local_video_if_cloud_backed(saved_video: SavedShowcaseVideo | None) -> None:
    """Remove temporary local video copy after Cloudinary upload (and optional thumbnail extraction)."""
    if saved_video is None or not saved_video.cloudinary_public_id:
        return
    try:
        if saved_video.absolute_path.is_file():
            saved_video.absolute_path.unlink()
    except OSError:
        current_app.logger.warning(
            "Could not remove temporary local video file %s after Cloudinary upload.",
            saved_video.absolute_path.name,
        )


def resolve_showcase_video_path(video_media_path: str | None) -> Path | None:
    """Resolve canonical `catalog/portfolio_videos/<uuid>.<ext>` path safely."""
    if not video_media_path or not isinstance(video_media_path, str):
        return None
    cleaned = video_media_path.strip().replace("\\", "/")
    if not _CANONICAL_SHOWCASE_VIDEO_PATH_RE.match(cleaned):
        return None
    filename = cleaned.rsplit("/", 1)[1]
    video_dir = get_showcase_video_dir()
    candidate = (video_dir / filename).resolve()
    if not candidate.is_relative_to(video_dir):
        return None
    return candidate


def safe_read_mime_for_showcase_video(filename: str) -> str | None:
    """Return safe video Content-Type only when filename matches canonical regex."""
    if not _CANONICAL_SHOWCASE_VIDEO_FILE_RE.match(filename):
        return None
    ext = filename.rsplit(".", 1)[1].lower()
    return _SHOWCASE_VIDEO_MIME_BY_EXT.get(ext)


def delete_showcase_video_if_unreferenced(
    video_media_path: str | None, *, cloudinary_public_id: str | None = None
) -> bool:
    """Delete an obsolete showcase video only when no active portfolio project references it."""
    if not video_media_path and not cloudinary_public_id:
        return False
    if video_media_path:
        in_use = (
            db.session.query(PortfolioProject.id)
            .filter(PortfolioProject.video_media_path == video_media_path)
            .first()
        )
        if in_use is not None:
            return False
    deleted_any = False
    if cloudinary_public_id:
        from app.services.cloudinary_storage import delete_from_cloudinary

        deleted_any = delete_from_cloudinary(
            cloudinary_public_id, resource_type="video"
        ) or deleted_any
    target = resolve_showcase_video_path(video_media_path) if video_media_path else None
    if target is None:
        return deleted_any
    from app.services.object_storage import delete_key_from_storage, object_storage_enabled

    if object_storage_enabled() and video_media_path:
        deleted_any = delete_key_from_storage(video_media_path) or deleted_any
    try:
        if target.is_file():
            target.unlink()
            return True
    except OSError:
        current_app.logger.warning(
            "Could not unlink obsolete showcase video %s.", target.name
        )
    return deleted_any
