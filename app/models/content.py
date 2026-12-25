"""Website CMS content blocks, revisions, media assets, SEO settings, and site settings."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.extensions import db
from app.models import SoftDeleteMixin, TimestampMixin, utc_now
from app.models.validators import require_non_empty, validate_language_code

if TYPE_CHECKING:
    from app.models.admin import Admin

CONTENT_TYPES: tuple[str, ...] = ("text", "richtext", "image", "url", "json")
SETTING_TYPES: tuple[str, ...] = ("string", "text", "bool", "int", "json", "url", "image")
CMS_PUBLISH_STATUSES: tuple[str, ...] = ("draft", "published")
MEDIA_ASSET_CATEGORIES: tuple[str, ...] = (
    "brand",
    "logo",
    "favicon",
    "cms",
    "seo",
    "banner",
    "general",
)
SEO_PAGE_KEYS: tuple[str, ...] = (
    "home",
    "services",
    "portfolio",
    "about",
    "contact",
    "quote",
    "privacy",
    "terms",
)


class MediaAsset(TimestampMixin, SoftDeleteMixin, db.Model):
    """Centralized media library record backed by verified UUID storage files."""

    __tablename__ = "media_assets"
    __table_args__ = (
        CheckConstraint(
            "category IN ('brand', 'logo', 'favicon', 'cms', 'seo', 'banner', 'general')",
            name="valid_media_category",
        ),
        CheckConstraint("file_size_bytes > 0", name="media_size_positive"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    asset_key: Mapped[str] = mapped_column(
        String(255), unique=True, nullable=False, index=True
    )
    cloudinary_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    cloudinary_public_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    category: Mapped[str] = mapped_column(
        String(30), default="cms", nullable=False, index=True
    )
    bucket: Mapped[str] = mapped_column(
        String(30), default="cms", nullable=False, index=True
    )
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    stored_filename: Mapped[str] = mapped_column(String(120), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(80), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sha256_checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    alt_text_en: Mapped[str | None] = mapped_column(String(255), nullable=True)
    alt_text_mr: Mapped[str | None] = mapped_column(String(255), nullable=True)
    caption_en: Mapped[str | None] = mapped_column(String(400), nullable=True)
    caption_mr: Mapped[str | None] = mapped_column(String(400), nullable=True)
    is_decorative: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("0"), nullable=False
    )
    uploaded_by_admin_id: Mapped[int | None] = mapped_column(
        ForeignKey("admins.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    uploaded_by_admin: Mapped[Admin | None] = relationship("Admin")

    @validates("category")
    def _validate_category(self, _key: str, value: str) -> str:
        cleaned = require_non_empty(value, "Asset category", max_length=30).lower()
        if cleaned not in MEDIA_ASSET_CATEGORIES:
            raise ValueError(
                f"Asset category must be one of: {', '.join(MEDIA_ASSET_CATEGORIES)}."
            )
        return cleaned

    def get_alt_text(self, locale: str = "en") -> str:
        """Return accessibility alt text respecting decorative mark and locale fallback."""
        if self.is_decorative:
            return ""
        if locale == "mr" and self.alt_text_mr and self.alt_text_mr.strip():
            return self.alt_text_mr.strip()
        if self.alt_text_en and self.alt_text_en.strip():
            return self.alt_text_en.strip()
        if self.alt_text_mr and self.alt_text_mr.strip():
            return self.alt_text_mr.strip()
        return ""

    def __repr__(self) -> str:
        return f"<MediaAsset id={self.id} key={self.asset_key!r} cat={self.category!r}>"


class WebsiteContent(TimestampMixin, db.Model):
    """Modular page section content entry with draft/published staging & revisions."""

    __tablename__ = "website_content"
    __table_args__ = (
        UniqueConstraint(
            "page_key",
            "section_key",
            name="uq_website_content_page_section",
        ),
        CheckConstraint(
            "content_type IN ('text', 'richtext', 'image', 'url', 'json')",
            name="valid_content_type",
        ),
        CheckConstraint(
            "publish_status IN ('draft', 'published')",
            name="valid_publish_status",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    page_key: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    section_key: Mapped[str] = mapped_column(String(100), nullable=False)
    content_type: Mapped[str] = mapped_column(
        String(30), default="text", nullable=False
    )
    display_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    publish_status: Mapped[str] = mapped_column(
        String(20), default="published", server_default="published", nullable=False, index=True
    )
    has_draft_changes: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("0"), nullable=False
    )
    draft_payload_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    published_by_admin_id: Mapped[int | None] = mapped_column(
        ForeignKey("admins.id", ondelete="SET NULL"),
        nullable=True,
    )
    updated_by_admin_id: Mapped[int | None] = mapped_column(
        ForeignKey("admins.id", ondelete="SET NULL"),
        nullable=True,
    )
    media_asset_id: Mapped[int | None] = mapped_column(
        ForeignKey("media_assets.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    translations: Mapped[list[ContentTranslation]] = relationship(
        "ContentTranslation",
        back_populates="content",
        cascade="all, delete-orphan",
    )
    media_asset: Mapped[MediaAsset | None] = relationship("MediaAsset")
    published_by_admin: Mapped[Admin | None] = relationship(
        "Admin",
        foreign_keys=[published_by_admin_id],
    )
    updated_by_admin: Mapped[Admin | None] = relationship(
        "Admin",
        foreign_keys=[updated_by_admin_id],
    )
    revisions: Mapped[list[WebsiteContentRevision]] = relationship(
        "WebsiteContentRevision",
        back_populates="content",
        cascade="all, delete-orphan",
        order_by="WebsiteContentRevision.revision_number.desc(), WebsiteContentRevision.id.desc()",
    )

    @validates("page_key")
    def _validate_page_key(self, _key: str, value: str) -> str:
        return require_non_empty(value, "Page key", max_length=60).lower()

    @validates("section_key")
    def _validate_section_key(self, _key: str, value: str) -> str:
        return require_non_empty(value, "Section key", max_length=100).lower()

    @validates("content_type")
    def _validate_content_type(self, _key: str, value: str) -> str:
        cleaned = require_non_empty(value, "Content type", max_length=30).lower()
        if cleaned not in CONTENT_TYPES:
            raise ValueError(
                f"Content type must be one of: {', '.join(CONTENT_TYPES)}."
            )
        return cleaned

    @validates("publish_status")
    def _validate_publish_status(self, _key: str, value: str) -> str:
        cleaned = require_non_empty(
            value or "published", "Publish status", max_length=20
        ).lower()
        if cleaned not in CMS_PUBLISH_STATUSES:
            raise ValueError(
                f"Publish status must be one of: {', '.join(CMS_PUBLISH_STATUSES)}."
            )
        return cleaned

    def get_translation(
        self, language_code: str = "en", fallback: str = "en"
    ) -> ContentTranslation | None:
        """Resolve localized content translation with fallback."""
        by_lang = {tr.language_code: tr for tr in self.translations}
        if language_code in by_lang:
            return by_lang[language_code]
        return by_lang.get(fallback)

    def __repr__(self) -> str:
        return (
            f"<WebsiteContent id={self.id} key={self.page_key}.{self.section_key!r} "
            f"status={self.publish_status!r}>"
        )


class ContentTranslation(TimestampMixin, db.Model):
    """Localized English or Marathi copy for a WebsiteContent entry."""

    __tablename__ = "content_translations"
    __table_args__ = (
        UniqueConstraint(
            "content_id",
            "language_code",
            name="uq_content_translations_content_language",
        ),
        CheckConstraint(
            "language_code IN ('en', 'mr')",
            name="valid_language_code",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    content_id: Mapped[int] = mapped_column(
        ForeignKey("website_content.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    language_code: Mapped[str] = mapped_column(String(5), nullable=False, index=True)
    title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    body: Mapped[str | None] = mapped_column(Text, nullable=True)
    meta_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    content: Mapped[WebsiteContent] = relationship(
        "WebsiteContent",
        back_populates="translations",
    )

    @validates("language_code")
    def _validate_language_code(self, _key: str, value: str) -> str:
        return validate_language_code(value)

    def __repr__(self) -> str:
        return (
            f"<ContentTranslation content_id={self.content_id} "
            f"lang={self.language_code!r}>"
        )


class WebsiteContentRevision(db.Model):
    """Historical snapshot trail for CMS drafts, publishes, unpublishes & restores."""

    __tablename__ = "website_content_revisions"
    __table_args__ = (
        CheckConstraint("revision_number >= 1", name="cms_revision_positive"),
        CheckConstraint(
            "publish_status IN ('draft', 'published')",
            name="valid_revision_publish_status",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    content_id: Mapped[int] = mapped_column(
        ForeignKey("website_content.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    revision_number: Mapped[int] = mapped_column(Integer, nullable=False)
    publish_status: Mapped[str] = mapped_column(String(20), nullable=False)
    action: Mapped[str] = mapped_column(String(30), nullable=False)
    snapshot_json: Mapped[str] = mapped_column(Text, nullable=False)
    change_summary: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_by_admin_id: Mapped[int | None] = mapped_column(
        ForeignKey("admins.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False, index=True
    )

    content: Mapped[WebsiteContent] = relationship(
        "WebsiteContent",
        back_populates="revisions",
    )
    created_by_admin: Mapped[Admin | None] = relationship("Admin")


class PageSeoSetting(TimestampMixin, db.Model):
    """Per-page bilingual SEO, canonical, Open Graph, and robots metadata."""

    __tablename__ = "page_seo_settings"
    __table_args__ = (
        UniqueConstraint(
            "page_key",
            "language_code",
            name="uq_page_seo_page_lang",
        ),
        CheckConstraint(
            "language_code IN ('en', 'mr')",
            name="valid_seo_language_code",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    page_key: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    language_code: Mapped[str] = mapped_column(String(5), nullable=False, index=True)
    seo_title: Mapped[str | None] = mapped_column(String(160), nullable=True)
    meta_description: Mapped[str | None] = mapped_column(String(320), nullable=True)
    canonical_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    og_title: Mapped[str | None] = mapped_column(String(160), nullable=True)
    og_description: Mapped[str | None] = mapped_column(String(320), nullable=True)
    og_image_asset_id: Mapped[int | None] = mapped_column(
        ForeignKey("media_assets.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    robots_directive: Mapped[str] = mapped_column(
        String(40), default="index, follow", server_default="index, follow", nullable=False
    )
    updated_by_admin_id: Mapped[int | None] = mapped_column(
        ForeignKey("admins.id", ondelete="SET NULL"),
        nullable=True,
    )

    og_image_asset: Mapped[MediaAsset | None] = relationship("MediaAsset")
    updated_by_admin: Mapped[Admin | None] = relationship("Admin")

    @validates("language_code")
    def _validate_language_code(self, _key: str, value: str) -> str:
        return validate_language_code(value)


class SiteSetting(TimestampMixin, db.Model):
    """Configurable business settings (contact info, WhatsApp, logo, SEO, footer)."""

    __tablename__ = "site_settings"
    __table_args__ = (
        CheckConstraint(
            "value_type IN ('string', 'text', 'bool', 'int', 'json', 'url', 'image')",
            name="valid_value_type",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    setting_key: Mapped[str] = mapped_column(
        String(100), unique=True, nullable=False, index=True
    )
    setting_group: Mapped[str] = mapped_column(
        String(60), default="general", nullable=False, index=True
    )
    value_type: Mapped[str] = mapped_column(
        String(20), default="string", nullable=False
    )
    value_en: Mapped[str | None] = mapped_column(Text, nullable=True)
    value_mr: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_public: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    updated_by_admin_id: Mapped[int | None] = mapped_column(
        ForeignKey("admins.id", ondelete="SET NULL"),
        nullable=True,
    )

    @validates("setting_key")
    def _validate_setting_key(self, _key: str, value: str) -> str:
        return require_non_empty(value, "Setting key", max_length=100).lower()

    @validates("setting_group")
    def _validate_setting_group(self, _key: str, value: str) -> str:
        return require_non_empty(value, "Setting group", max_length=60).lower()

    @validates("value_type")
    def _validate_value_type(self, _key: str, value: str) -> str:
        cleaned = require_non_empty(value, "Setting value type", max_length=20).lower()
        if cleaned not in SETTING_TYPES:
            raise ValueError(
                f"Setting value_type must be one of: {', '.join(SETTING_TYPES)}."
            )
        return cleaned

    def get_value(self, locale: str = "en") -> str | None:
        """Return localized setting value with English fallback."""
        if locale == "mr" and self.value_mr is not None and self.value_mr.strip():
            return self.value_mr
        return self.value_en

    def __repr__(self) -> str:
        return f"<SiteSetting key={self.setting_key!r} group={self.setting_group!r}>"
