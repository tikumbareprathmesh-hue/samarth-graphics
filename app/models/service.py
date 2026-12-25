"""Service catalog, categories, and bilingual translation models."""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.extensions import db
from app.models import SoftDeleteMixin, TimestampMixin
from app.models.validators import (
    require_non_empty,
    validate_decimal_money,
    validate_language_code,
    validate_slug,
)

if TYPE_CHECKING:
    from app.models.enquiry import Enquiry
    from app.models.portfolio import PortfolioProject

SERVICE_DOMAINS: tuple[str, ...] = ("general", "banner", "bailgada_video")
PRICING_MODES: tuple[str, ...] = ("fixed", "starting_from", "quotation_based", "custom")


class ServiceCategory(TimestampMixin, SoftDeleteMixin, db.Model):
    """Grouping category for services offered by Samarth Graphics."""

    __tablename__ = "service_categories"
    __table_args__ = (
        CheckConstraint(
            "service_domain IN ('general', 'banner', 'bailgada_video')",
            name="valid_service_category_domain",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(
        String(140), unique=True, nullable=False, index=True
    )
    service_domain: Mapped[str] = mapped_column(
        String(30), default="general", server_default="general", nullable=False, index=True
    )
    parent_category_id: Mapped[int | None] = mapped_column(
        ForeignKey("service_categories.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    name_en: Mapped[str] = mapped_column(String(120), nullable=False)
    name_mr: Mapped[str | None] = mapped_column(String(120), nullable=True)
    description_en: Mapped[str | None] = mapped_column(Text, nullable=True)
    description_mr: Mapped[str | None] = mapped_column(Text, nullable=True)
    display_order: Mapped[int] = mapped_column(
        Integer, default=0, nullable=False, index=True
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, nullable=False, index=True
    )

    parent_category: Mapped[ServiceCategory | None] = relationship(
        "ServiceCategory",
        remote_side=[id],
        back_populates="subcategories",
    )
    subcategories: Mapped[list[ServiceCategory]] = relationship(
        "ServiceCategory",
        back_populates="parent_category",
    )
    services: Mapped[list[Service]] = relationship(
        "Service",
        back_populates="category",
        passive_deletes=True,
    )

    @validates("service_domain")
    def _validate_category_domain(self, _key: str, value: str) -> str:
        cleaned = require_non_empty(value or "general", "Service domain", max_length=30).lower()
        if cleaned not in SERVICE_DOMAINS:
            raise ValueError(f"Service domain must be one of: {', '.join(SERVICE_DOMAINS)}.")
        return cleaned

    @validates("slug")
    def _validate_slug(self, _key: str, value: str) -> str:
        return validate_slug(value, "Service category slug")

    @validates("name_en")
    def _validate_name_en(self, _key: str, value: str) -> str:
        return require_non_empty(value, "English category name", max_length=120)

    def get_localized_name(self, locale: str = "en") -> str:
        """Return category name for requested locale with English fallback."""
        if locale == "mr" and self.name_mr and self.name_mr.strip():
            return self.name_mr
        return self.name_en

    def __repr__(self) -> str:
        return f"<ServiceCategory id={self.id} slug={self.slug!r}>"


class Service(TimestampMixin, SoftDeleteMixin, db.Model):
    """Core service offering record with category link and display controls."""

    __tablename__ = "services"
    __table_args__ = (
        CheckConstraint(
            "starting_price IS NULL OR starting_price >= 0",
            name="starting_price_non_negative",
        ),
        CheckConstraint("display_order >= 0", name="display_order_non_negative"),
        CheckConstraint(
            "service_domain IN ('general', 'banner', 'bailgada_video')",
            name="valid_service_domain",
        ),
        CheckConstraint(
            "pricing_mode IN ('fixed', 'starting_from', 'quotation_based', 'custom')",
            name="valid_service_pricing_mode",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    category_id: Mapped[int] = mapped_column(
        ForeignKey("service_categories.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    slug: Mapped[str] = mapped_column(
        String(140), unique=True, nullable=False, index=True
    )
    service_domain: Mapped[str] = mapped_column(
        String(30), default="general", server_default="general", nullable=False, index=True
    )
    pricing_mode: Mapped[str] = mapped_column(
        String(30), default="quotation_based", server_default="quotation_based", nullable=False
    )
    estimated_turnaround: Mapped[str | None] = mapped_column(String(120), nullable=True)
    image_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    cloudinary_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    cloudinary_public_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    image_alt_en: Mapped[str | None] = mapped_column(String(255), nullable=True)
    image_alt_mr: Mapped[str | None] = mapped_column(String(255), nullable=True)
    starting_price: Mapped[Decimal | None] = mapped_column(
        Numeric(12, 2), nullable=True
    )
    display_order: Mapped[int] = mapped_column(
        Integer, default=0, nullable=False, index=True
    )
    is_featured: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False, index=True
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, nullable=False, index=True
    )

    category: Mapped[ServiceCategory] = relationship(
        "ServiceCategory",
        back_populates="services",
    )
    translations: Mapped[list[ServiceTranslation]] = relationship(
        "ServiceTranslation",
        back_populates="service",
        cascade="all, delete-orphan",
    )
    portfolio_projects: Mapped[list[PortfolioProject]] = relationship(
        "PortfolioProject",
        back_populates="service",
    )
    enquiries: Mapped[list[Enquiry]] = relationship(
        "Enquiry",
        back_populates="service",
    )

    @validates("service_domain")
    def _validate_service_domain(self, _key: str, value: str) -> str:
        cleaned = require_non_empty(value or "general", "Service domain", max_length=30).lower()
        if cleaned not in SERVICE_DOMAINS:
            raise ValueError(f"Service domain must be one of: {', '.join(SERVICE_DOMAINS)}.")
        return cleaned

    @validates("pricing_mode")
    def _validate_pricing_mode(self, _key: str, value: str) -> str:
        cleaned = require_non_empty(value or "quotation_based", "Pricing mode", max_length=30).lower()
        if cleaned not in PRICING_MODES:
            raise ValueError(f"Pricing mode must be one of: {', '.join(PRICING_MODES)}.")
        return cleaned

    @validates("slug")
    def _validate_slug(self, _key: str, value: str) -> str:
        return validate_slug(value, "Service slug")

    @validates("starting_price")
    def _validate_starting_price(self, _key: str, value) -> Decimal | None:
        return validate_decimal_money(value, "Starting price", allow_null=True)

    @validates("display_order")
    def _validate_display_order(self, _key: str, value: int) -> int:
        if value is None or int(value) < 0:
            raise ValueError("Display order cannot be negative.")
        return int(value)

    def get_translation(
        self, language_code: str = "en", fallback: str = "en"
    ) -> ServiceTranslation | None:
        """Resolve translation matching requested locale, falling back cleanly."""
        by_lang = {tr.language_code: tr for tr in self.translations}
        if language_code in by_lang:
            return by_lang[language_code]
        return by_lang.get(fallback)

    def get_localized_image_alt(self, locale: str = "en") -> str:
        """Return localized cover image alt text with English/title fallback."""
        if locale == "mr" and self.image_alt_mr and self.image_alt_mr.strip():
            return self.image_alt_mr
        if self.image_alt_en and self.image_alt_en.strip():
            return self.image_alt_en
        tr = self.get_translation(locale, fallback="en")
        return tr.title if tr else self.slug.replace("-", " ").title()

    def __repr__(self) -> str:
        return f"<Service id={self.id} slug={self.slug!r} active={self.is_active}>"


class ServiceTranslation(TimestampMixin, db.Model):
    """Localized service titles, descriptions, and SEO metadata (EN/MR)."""

    __tablename__ = "service_translations"
    __table_args__ = (
        UniqueConstraint(
            "service_id",
            "language_code",
            name="uq_service_translations_service_language",
        ),
        CheckConstraint(
            "language_code IN ('en', 'mr')",
            name="valid_language_code",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    service_id: Mapped[int] = mapped_column(
        ForeignKey("services.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    language_code: Mapped[str] = mapped_column(String(5), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(180), nullable=False)
    short_description: Mapped[str | None] = mapped_column(String(320), nullable=True)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    seo_title: Mapped[str | None] = mapped_column(String(180), nullable=True)
    seo_description: Mapped[str | None] = mapped_column(String(320), nullable=True)

    service: Mapped[Service] = relationship(
        "Service",
        back_populates="translations",
    )

    @validates("language_code")
    def _validate_language_code(self, _key: str, value: str) -> str:
        return validate_language_code(value)

    @validates("title")
    def _validate_title(self, _key: str, value: str) -> str:
        return require_non_empty(value, "Service title", max_length=180)

    @validates("description")
    def _validate_description(self, _key: str, value: str) -> str:
        return require_non_empty(value, "Service description")

    def __repr__(self) -> str:
        return (
            f"<ServiceTranslation service_id={self.service_id} "
            f"lang={self.language_code!r}>"
        )
