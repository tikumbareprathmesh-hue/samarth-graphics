"""SQLAlchemy model foundation, shared mixins, and domain model exports."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import DateTime
from sqlalchemy.orm import Mapped, mapped_column

from app.extensions import db


def utc_now() -> datetime:
    """Return a timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


class TimestampMixin:
    """Reusable UTC creation and update timestamps with indexed creation time."""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
        index=True,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
        nullable=False,
    )


class SoftDeleteMixin:
    """Soft-deletion marker preserving historical references across records."""

    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        index=True,
    )

    @property
    def is_deleted(self) -> bool:
        """Return True if the record has been soft-deleted."""
        return self.deleted_at is not None

    def soft_delete(self) -> None:
        """Mark the record as soft-deleted using current UTC time."""
        self.deleted_at = utc_now()

    def restore(self) -> None:
        """Clear soft-deletion marker to restore the record."""
        self.deleted_at = None


# Import domain models so Alembic and SQLAlchemy metadata register all tables.
from app.models.activity import ActivityLog  # noqa: E402
from app.models.admin import Admin  # noqa: E402
from app.models.content import (  # noqa: E402
    CMS_PUBLISH_STATUSES,
    CONTENT_TYPES,
    MEDIA_ASSET_CATEGORIES,
    SEO_PAGE_KEYS,
    SETTING_TYPES,
    ContentTranslation,
    MediaAsset,
    PageSeoSetting,
    SiteSetting,
    WebsiteContent,
    WebsiteContentRevision,
)
from app.models.customer import Customer  # noqa: E402
from app.models.enquiry import (  # noqa: E402
    CONTACT_PREFERENCES,
    ENQUIRY_STATUSES,
    ENQUIRY_TYPES,
    Enquiry,
    EnquiryFile,
    EnquiryNote,
    EnquiryStatusHistory,
)
from app.models.portfolio import (  # noqa: E402
    PORTFOLIO_DOMAINS,
    PortfolioCategory,
    PortfolioLike,
    PortfolioMedia,
    PortfolioProject,
    PortfolioTranslation,
)
from app.models.rbac import AdminRole, Permission, Role, RolePermission  # noqa: E402
from app.models.service import (  # noqa: E402
    PRICING_MODES,
    SERVICE_DOMAINS,
    Service,
    ServiceCategory,
    ServiceTranslation,
)

__all__ = [
    "db",
    "utc_now",
    "TimestampMixin",
    "SoftDeleteMixin",
    "Admin",
    "Role",
    "Permission",
    "AdminRole",
    "RolePermission",
    "ServiceCategory",
    "Service",
    "ServiceTranslation",
    "PortfolioCategory",
    "PortfolioLike",
    "PortfolioProject",
    "PortfolioTranslation",
    "PortfolioMedia",
    "Customer",
    "Enquiry",
    "EnquiryFile",
    "EnquiryNote",
    "EnquiryStatusHistory",
    "ENQUIRY_STATUSES",
    "ENQUIRY_TYPES",
    "CONTACT_PREFERENCES",
    "WebsiteContent",
    "ContentTranslation",
    "WebsiteContentRevision",
    "MediaAsset",
    "PageSeoSetting",
    "SiteSetting",
    "CMS_PUBLISH_STATUSES",
    "CONTENT_TYPES",
    "MEDIA_ASSET_CATEGORIES",
    "SEO_PAGE_KEYS",
    "SETTING_TYPES",
    "SERVICE_DOMAINS",
    "PRICING_MODES",
    "PORTFOLIO_DOMAINS",
    "ActivityLog",
]
