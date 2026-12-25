"""Optional S3-compatible object storage backend (Neon Object Storage).

Automatically activates when AWS_ENDPOINT_URL_S3, AWS_ACCESS_KEY_ID, and
AWS_SECRET_ACCESS_KEY are present in the environment. Uses path-style addressing
and SigV4 signing as required by Neon Object Storage.
"""

from __future__ import annotations

import logging
import os
import threading
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

_CLIENT_LOCK = threading.Lock()
_CACHED_CLIENT: Any = None
_CACHED_SIGNATURE: tuple[str, str, str, str] | None = None


def _get_storage_config() -> tuple[str, str, str, str, str] | None:
    endpoint = (os.environ.get("AWS_ENDPOINT_URL_S3") or "").strip()
    access_key = (os.environ.get("AWS_ACCESS_KEY_ID") or "").strip()
    secret_key = (os.environ.get("AWS_SECRET_ACCESS_KEY") or "").strip()
    region = (os.environ.get("AWS_REGION") or "ap-southeast-1").strip()
    bucket = (os.environ.get("NEON_STORAGE_BUCKET") or "uploads").strip()
    if not (endpoint and access_key and secret_key and bucket):
        return None
    return endpoint, access_key, secret_key, region, bucket


def object_storage_enabled() -> bool:
    """Return True when S3-compatible object storage credentials are configured."""
    return _get_storage_config() is not None


def object_storage_origin() -> str | None:
    """Return the HTTPS origin (scheme://host) of the configured S3 endpoint for CSP."""
    cfg = _get_storage_config()
    if cfg is None:
        return None
    parsed = urlsplit(cfg[0])
    if parsed.scheme and parsed.netloc:
        return f"{parsed.scheme}://{parsed.netloc}"
    return None


def _get_client_and_bucket() -> tuple[Any, str] | None:
    global _CACHED_CLIENT, _CACHED_SIGNATURE
    cfg = _get_storage_config()
    if cfg is None:
        return None
    endpoint, access_key, secret_key, region, bucket = cfg
    sig = (endpoint, access_key, secret_key, region)

    with _CLIENT_LOCK:
        if _CACHED_CLIENT is not None and _CACHED_SIGNATURE == sig:
            return _CACHED_CLIENT, bucket
        try:
            import boto3  # type: ignore[import-not-found]
            from botocore.config import Config  # type: ignore[import-not-found]
        except ImportError:
            logger.warning("boto3 is not installed; Neon Object Storage is disabled.")
            return None

        client = boto3.client(
            "s3",
            endpoint_url=endpoint,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            region_name=region,
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
            ),
        )
        _CACHED_CLIENT = client
        _CACHED_SIGNATURE = sig
        return client, bucket


def upload_file_to_storage(local_path: Path, key: str, content_type: str) -> bool:
    """Upload a local file to Neon Object Storage under `key`."""
    pair = _get_client_and_bucket()
    if pair is None or not local_path.is_file():
        return False
    client, bucket = pair
    clean_key = key.strip().lstrip("/")
    client.upload_file(
        str(local_path),
        bucket,
        clean_key,
        ExtraArgs={
            "ContentType": content_type,
            "CacheControl": "public, max-age=86400",
        },
    )
    return True


def delete_key_from_storage(key: str) -> bool:
    """Delete an object key from Neon Object Storage if configured."""
    pair = _get_client_and_bucket()
    if pair is None:
        return False
    client, bucket = pair
    clean_key = key.strip().lstrip("/")
    try:
        client.delete_object(Bucket=bucket, Key=clean_key)
        return True
    except Exception:
        logger.warning("Could not delete object storage key %s.", clean_key, exc_info=True)
        return False


def generate_presigned_get_url(key: str, *, expires_in: int = 3600) -> str | None:
    """Return a temporary presigned GET URL for an object key."""
    pair = _get_client_and_bucket()
    if pair is None:
        return None
    client, bucket = pair
    clean_key = key.strip().lstrip("/")
    try:
        return client.generate_presigned_url(
            "get_object",
            Params={"Bucket": bucket, "Key": clean_key},
            ExpiresIn=expires_in,
        )
    except Exception:
        logger.warning("Could not presign object storage key %s.", clean_key, exc_info=True)
        return None
