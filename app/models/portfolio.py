"""Portfolio categories, projects, bilingual translations, and media models."""

from __future__ import annotations

from datetime import date, datetime
import re
from typing import TYPE_CHECKING
from urllib.parse import parse_qs, urlparse

PORTFOLIO_DOMAINS: tuple[str, ...] = ("general", "banner", "bailgada_video")
_ALLOWED_EMBED_URL_RE = re.compile(
    r"^https://(?:www\.youtube\.com/embed/|www\.youtube-nocookie\.com/embed/|player\.vimeo\.com/video/)[A-Za-z0-9_\-/?=&]+$"
)
_YOUTUBE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,20}$")
_VIMEO_ID_RE = re.compile(r"^[0-9]{5,15}$")


def normalize_video_embed_url(raw_url: str | None) -> str | None:
    """Normalize standard YouTube/Vimeo watch or share URLs into safe HTTPS embed URLs."""
    if raw_url is None or not raw_url.strip():
        return None
    cleaned = raw_url.strip()
    if len(cleaned) > 500:
        raise ValueError("External video URL must not exceed 500 characters.")

    parsed = urlparse(cleaned)
    if parsed.scheme != "https":
        raise ValueError("External video URL must use HTTPS (YouTube or Vimeo).")

    host = (parsed.hostname or "").lower()
    path_parts = [p for p in parsed.path.split("/") if p]

    if _ALLOWED_EMBED_URL_RE.match(cleaned):
        return cleaned

    if host in {"youtube.com", "www.youtube.com", "m.youtube.com", "youtube-nocookie.com", "www.youtube-nocookie.com"}:
        video_id = ""
        if path_parts and path_parts[0] == "watch":
            qs = parse_qs(parsed.query)
            video_id = (qs.get("v") or [""])[0].strip()
        elif len(path_parts) >= 2 and path_parts[0] in {"shorts", "embed", "live"}:
            video_id = path_parts[1].strip()
        if _YOUTUBE_ID_RE.match(video_id):
            return f"https://www.youtube-nocookie.com/embed/{video_id}"

    if host in {"youtu.be", "www.youtu.be"} and path_parts:
        video_id = path_parts[0].strip()
        if _YOUTUBE_ID_RE.match(video_id):
            return f"https://www.youtube-nocookie.com/embed/{video_id}"

    if host in {"vimeo.com", "www.vimeo.com", "player.vimeo.com"} and path_parts:
        video_id = path_parts[-1].strip()
        if _VIMEO_ID_RE.match(video_id):
            return f"https://player.vimeo.com/video/{video_id}"

    raise ValueError(
        "External video URL must be an HTTPS YouTube (watch, youtu.be, shorts, or embed) or Vimeo video URL."
    )

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.extensions import db
from app.models import SoftDeleteMixin, TimestampMixin, utc_now
from app.models.validators import (
    require_non_empty,
    validate_language_code,
    validate_slug,
)

if TYPE_CHECKING:
    from app.models.service import Service


class PortfolioCategory(TimestampMixin, SoftDeleteMixin, db.Model):
    """Portfolio filter category (e.g., Branding, Print, Packaging)."""

    __tablename__ = "portfolio_categories"

    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(
        String(140), unique=True, nullable=False, index=True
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

    projects: Mapped[list[PortfolioProject]] = relationship(
        "PortfolioProject",
        back_populates="category",
        passive_deletes=True,
    )

    @validates("slug")
    def _validate_slug(self, _key: str, value: str) -> str:
        return validate_slug(value, "Portfolio category slug")

    @validates("name_en")
    def _validate_name_en(self, _key: str, value: str) -> str:
        return require_non_empty(value, "English category name", max_length=120)

    def get_localized_name(self, locale: str = "en") -> str:
        """Return localized category label with English fallback."""
        if locale == "mr" and self.name_mr and self.name_mr.strip():
            return self.name_mr
        return self.name_en

    def __repr__(self) -> str:
        return f"<PortfolioCategory id={self.id} slug={self.slug!r}>"


class PortfolioProject(TimestampMixin, SoftDeleteMixin, db.Model):
    """Creative showcase project belonging to a portfolio category."""

    __tablename__ = "portfolio_projects"
    __table_args__ = (
        CheckConstraint("display_order >= 0", name="display_order_non_negative"),
        CheckConstraint(
            "portfolio_domain IN ('general', 'banner', 'bailgada_video')",
            name="valid_portfolio_domain",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    category_id: Mapped[int] = mapped_column(
        ForeignKey("portfolio_categories.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    service_id: Mapped[int | None] = mapped_column(
        ForeignKey("services.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    slug: Mapped[str] = mapped_column(
        String(140), unique=True, nullable=False, index=True
    )
    portfolio_domain: Mapped[str] = mapped_column(
        String(30), default="general", server_default="general", nullable=False, index=True
    )
    dimensions_label: Mapped[str | None] = mapped_column(String(80), nullable=True)
    tags: Mapped[str | None] = mapped_column(Text, nullable=True)
    event_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    event_location: Mapped[str | None] = mapped_column(String(160), nullable=True)
    video_media_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    video_cloudinary_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    video_cloudinary_public_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    external_embed_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    client_showcase_consent: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("0"), nullable=False
    )
    client_name: Mapped[str | None] = mapped_column(String(140), nullable=True)
    completion_date: Mapped[date | None] = mapped_column(
        Date, nullable=True, index=True
    )
    is_featured: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False, index=True
    )
    is_published: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False, index=True
    )
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    display_order: Mapped[int] = mapped_column(
        Integer, default=0, nullable=False, index=True
    )

    category: Mapped[PortfolioCategory] = relationship(
        "PortfolioCategory",
        back_populates="projects",
    )
    service: Mapped[Service | None] = relationship(
        "Service",
        back_populates="portfolio_projects",
    )
    translations: Mapped[list[PortfolioTranslation]] = relationship(
        "PortfolioTranslation",
        back_populates="project",
        cascade="all, delete-orphan",
    )
    media_items: Mapped[list[PortfolioMedia]] = relationship(
        "PortfolioMedia",
        back_populates="project",
        cascade="all, delete-orphan",
        order_by="PortfolioMedia.display_order, PortfolioMedia.id",
    )
    likes: Mapped[list[PortfolioLike]] = relationship(
        "PortfolioLike",
        back_populates="project",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    @validates("slug")
    def _validate_slug(self, _key: str, value: str) -> str:
        return validate_slug(value, "Portfolio project slug")

    @validates("display_order")
    def _validate_display_order(self, _key: str, value: int) -> int:
        if value is None or int(value) < 0:
            raise ValueError("Display order cannot be negative.")
        return int(value)

    @validates("portfolio_domain")
    def _validate_portfolio_domain(self, _key: str, value: str) -> str:
        cleaned = require_non_empty(value or "general", "Portfolio domain", max_length=30).lower()
        if cleaned not in PORTFOLIO_DOMAINS:
            raise ValueError(f"Portfolio domain must be one of: {', '.join(PORTFOLIO_DOMAINS)}.")
        return cleaned

    @validates("external_embed_url")
    def _validate_embed_url(self, _key: str, value: str | None) -> str | None:
        return normalize_video_embed_url(value)

    def get_translation(
        self, language_code: str = "en", fallback: str = "en"
    ) -> PortfolioTranslation | None:
        """Resolve translation matching requested locale with fallback."""
        by_lang = {tr.language_code: tr for tr in self.translations}
        if language_code in by_lang:
            return by_lang[language_code]
        return by_lang.get(fallback)

    @property
    def cover_media(self) -> PortfolioMedia | None:
        """Return designated cover image, or the first ordered image if unset."""
        for item in self.media_items:
            if item.is_cover:
                return item
        return self.media_items[0] if self.media_items else None

    def __repr__(self) -> str:
        return f"<PortfolioProject id={self.id} slug={self.slug!r}>"


class PortfolioTranslation(TimestampMixin, db.Model):
    """Localized project title, case-study description, and SEO fields."""

    __tablename__ = "portfolio_translations"
    __table_args__ = (
        UniqueConstraint(
            "project_id",
            "language_code",
            name="uq_portfolio_translations_project_language",
        ),
        CheckConstraint(
            "language_code IN ('en', 'mr')",
            name="valid_language_code",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("portfolio_projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    language_code: Mapped[str] = mapped_column(String(5), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(180), nullable=False)
    short_description: Mapped[str | None] = mapped_column(String(320), nullable=True)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    seo_title: Mapped[str | None] = mapped_column(String(180), nullable=True)
    seo_description: Mapped[str | None] = mapped_column(String(320), nullable=True)

    project: Mapped[PortfolioProject] = relationship(
        "PortfolioProject",
        back_populates="translations",
    )

    @validates("language_code")
    def _validate_language_code(self, _key: str, value: str) -> str:
        return validate_language_code(value)

    @validates("title")
    def _validate_title(self, _key: str, value: str) -> str:
        return require_non_empty(value, "Portfolio project title", max_length=180)

    @validates("description")
    def _validate_description(self, _key: str, value: str) -> str:
        return (value or "").strip()

    def __repr__(self) -> str:
        return (
            f"<PortfolioTranslation project_id={self.project_id} "
            f"lang={self.language_code!r}>"
        )


class PortfolioMedia(TimestampMixin, db.Model):
    """Ordered image asset linked to a portfolio project."""

    __tablename__ = "portfolio_media"
    __table_args__ = (
        CheckConstraint("display_order >= 0", name="display_order_non_negative"),
        CheckConstraint("width IS NULL OR width > 0", name="width_positive"),
        CheckConstraint("height IS NULL OR height > 0", name="height_positive"),
        Index(
            "uq_portfolio_media_single_cover",
            "project_id",
            unique=True,
            sqlite_where=text("is_cover = 1"),
            postgresql_where=text("is_cover = true"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("portfolio_projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    image_path: Mapped[str] = mapped_column(String(500), nullable=False)
    cloudinary_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    cloudinary_public_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    alt_text_en: Mapped[str | None] = mapped_column(String(255), nullable=True)
    alt_text_mr: Mapped[str | None] = mapped_column(String(255), nullable=True)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    display_order: Mapped[int] = mapped_column(
        Integer, default=0, nullable=False, index=True
    )
    is_cover: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    project: Mapped[PortfolioProject] = relationship(
        "PortfolioProject",
        back_populates="media_items",
    )

    @validates("image_path")
    def _validate_image_path(self, _key: str, value: str) -> str:
        return require_non_empty(value, "Image path", max_length=500)

    def get_alt_text(self, locale: str = "en") -> str:
        """Return localized alt text with safe fallback."""
        if locale == "mr" and self.alt_text_mr and self.alt_text_mr.strip():
            return self.alt_text_mr
        return self.alt_text_en or ""

    def __repr__(self) -> str:
        return (
            f"<PortfolioMedia id={self.id} project_id={self.project_id} "
            f"cover={self.is_cover}>"
        )


class PortfolioLike(TimestampMixin, db.Model):
    """A single anonymous visitor's like for a published portfolio project."""

    __tablename__ = "portfolio_likes"
    __table_args__ = (
        UniqueConstraint(
            "project_id",
            "visitor_identifier",
            name="uq_portfolio_likes_project_visitor",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("portfolio_projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    visitor_identifier: Mapped[str] = mapped_column(String(64), nullable=False)

    project: Mapped[PortfolioProject] = relationship(
        "PortfolioProject",
        back_populates="likes",
    )

    def __repr__(self) -> str:
        return f"<PortfolioLike project_id={self.project_id}>"
