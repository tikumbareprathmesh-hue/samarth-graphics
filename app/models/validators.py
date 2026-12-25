"""Reusable backend validation and normalization helpers for domain models."""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

SUPPORTED_LANGUAGES: tuple[str, ...] = ("en", "mr")

_EMAIL_RE = re.compile(
    r"^[a-zA-Z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+$"
)
_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,63}$")
_PHONE_ALLOWED_RE = re.compile(r"^\+?[0-9\s\-()]{7,20}$")
_MONEY_QUANT = Decimal("0.01")


def require_non_empty(value: str | None, field_name: str, max_length: int | None = None) -> str:
    """Validate required non-empty text after stripping surrounding whitespace."""
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a text string.")
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_name} is required.")
    if max_length is not None and len(cleaned) > max_length:
        raise ValueError(f"{field_name} cannot exceed {max_length} characters.")
    return cleaned


def validate_username(username: str | None) -> str:
    """Normalize and validate an admin username."""
    cleaned = require_non_empty(username, "Username", max_length=64).lower()
    if not _USERNAME_RE.match(cleaned):
        raise ValueError(
            "Username must be 3-64 lowercase characters (letters, digits, '.', '_', '-')."
        )
    return cleaned


def validate_email(email: str | None, *, required: bool = True) -> str | None:
    """Normalize and validate an email address."""
    if email is None or not str(email).strip():
        if required:
            raise ValueError("Email address is required.")
        return None

    cleaned = str(email).strip().lower()
    if len(cleaned) > 254 or ".." in cleaned or not _EMAIL_RE.match(cleaned):
        raise ValueError("Invalid email address format.")
    return cleaned


def normalize_phone(phone: str | None, *, required: bool = True) -> str | None:
    """Normalize and validate phone numbers without assuming global uniqueness."""
    if phone is None or not str(phone).strip():
        if required:
            raise ValueError("Phone number is required.")
        return None

    raw = str(phone).strip()
    if not _PHONE_ALLOWED_RE.match(raw):
        raise ValueError("Invalid phone number format.")

    has_plus = raw.startswith("+")
    digits = re.sub(r"\D", "", raw)
    if digits.startswith("00") and not has_plus and len(digits) > 10:
        digits = digits[2:]
        has_plus = True

    if len(digits) < 7 or len(digits) > 15:
        raise ValueError("Phone number must contain between 7 and 15 digits.")

    return f"+{digits}" if has_plus else digits


def validate_slug(slug: str | None, field_name: str = "Slug") -> str:
    """Normalize and validate URL-safe lowercase ASCII slugs."""
    cleaned = require_non_empty(slug, field_name, max_length=140).lower()
    if not _SLUG_RE.match(cleaned):
        raise ValueError(
            f"{field_name} must contain only lowercase letters, numbers, and single hyphens."
        )
    return cleaned


def validate_language_code(language_code: str | None) -> str:
    """Validate supported bilingual locale codes ('en' or 'mr')."""
    cleaned = require_non_empty(language_code, "Language code", max_length=5).lower()
    if cleaned not in SUPPORTED_LANGUAGES:
        raise ValueError("Language code must be either 'en' or 'mr'.")
    return cleaned


def validate_decimal_money(
    value: Any,
    field_name: str = "Amount",
    *,
    allow_null: bool = False,
    allow_zero: bool = True,
) -> Decimal | None:
    """Parse and validate a non-negative 2-decimal monetary amount."""
    if value is None or (isinstance(value, str) and not value.strip()):
        if allow_null:
            return None
        raise ValueError(f"{field_name} is required.")

    if isinstance(value, bool):
        raise ValueError(f"{field_name} cannot be a boolean.")

    try:
        dec = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"{field_name} must be a valid decimal number.") from exc

    if not dec.is_finite():
        raise ValueError(f"{field_name} must be a finite number.")

    quantized = dec.quantize(_MONEY_QUANT, rounding=ROUND_HALF_UP)
    if quantized < Decimal("0.00") or (not allow_zero and quantized == Decimal("0.00")):
        raise ValueError(f"{field_name} must be greater than zero." if not allow_zero else f"{field_name} cannot be negative.")

    if quantized > Decimal("9999999999.99"):
        raise ValueError(f"{field_name} exceeds maximum permitted monetary precision.")
    return quantized


def validate_quantity(
    value: Any,
    field_name: str = "Quantity",
    *,
    allow_decimal: bool = True,
    allow_null: bool = False,
) -> Decimal | int | None:
    """Validate positive quantity values."""
    if value is None or (isinstance(value, str) and not value.strip()):
        if allow_null:
            return None
        raise ValueError(f"{field_name} is required.")

    if isinstance(value, bool):
        raise ValueError(f"{field_name} cannot be a boolean.")

    if not allow_decimal:
        try:
            int_val = int(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{field_name} must be a whole integer.") from exc
        if isinstance(value, float) and not value.is_integer():
            raise ValueError(f"{field_name} must be a whole integer.")
        if int_val <= 0:
            raise ValueError(f"{field_name} must be greater than zero.")
        return int_val

    try:
        dec = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"{field_name} must be a valid number.") from exc

    if not dec.is_finite() or dec <= Decimal("0"):
        raise ValueError(f"{field_name} must be greater than zero.")

    return dec.quantize(_MONEY_QUANT, rounding=ROUND_HALF_UP)
