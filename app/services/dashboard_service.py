"""Server-side dashboard aggregation, analytics charts, and recent activity queries."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from sqlalchemy import func, or_
from sqlalchemy.orm import joinedload

from app.extensions import db
from app.models import utc_now
from app.models.activity import ActivityLog
from app.models.admin import Admin
from app.models.customer import Customer
from app.models.enquiry import ENQUIRY_STATUSES, Enquiry
from app.models.portfolio import PortfolioLike, PortfolioProject
from app.models.service import Service, ServiceCategory

_PENDING_ENQUIRY_STATUSES = (
    "New",
    "Contacted",
    "Quotation Sent",
    "Approved",
    "In Progress",
)
_MAX_CUSTOM_DAYS = 366


@dataclass(frozen=True)
class DateRangeFilter:
    """Validated UTC date window for dashboard analytics."""

    preset: str
    start_date: date
    end_date: date
    warning: str | None = None

    @property
    def start_dt_utc(self) -> datetime:
        return datetime.combine(self.start_date, time.min, tzinfo=timezone.utc)

    @property
    def end_exclusive_dt_utc(self) -> datetime:
        return datetime.combine(
            self.end_date + timedelta(days=1), time.min, tzinfo=timezone.utc
        )


def parse_dashboard_date_range(
    preset: str | None = None,
    start_str: str | None = None,
    end_str: str | None = None,
) -> DateRangeFilter:
    """Parse and bound preset or custom date filters cleanly."""
    today = utc_now().date()
    normalized = (preset or "30d").strip().lower()

    preset_days = {"7d": 7, "30d": 30, "90d": 90}
    if normalized in preset_days:
        days = preset_days[normalized]
        return DateRangeFilter(
            preset=normalized,
            start_date=today - timedelta(days=days - 1),
            end_date=today,
        )

    if normalized == "custom":
        try:
            if not start_str or not end_str:
                raise ValueError("Start and end dates are required.")
            start_d = date.fromisoformat(start_str.strip())
            end_d = date.fromisoformat(end_str.strip())
            if start_d > end_d:
                raise ValueError("Start date cannot be after end date.")
            if (end_d - start_d).days > _MAX_CUSTOM_DAYS:
                raise ValueError(
                    f"Custom range cannot exceed {_MAX_CUSTOM_DAYS} days."
                )
            return DateRangeFilter(
                preset="custom",
                start_date=start_d,
                end_date=end_d,
            )
        except ValueError as exc:
            return DateRangeFilter(
                preset="30d",
                start_date=today - timedelta(days=29),
                end_date=today,
                warning=str(exc),
            )

    return DateRangeFilter(
        preset="30d",
        start_date=today - timedelta(days=29),
        end_date=today,
        warning="Unsupported date range preset; defaulted to Last 30 Days.",
    )


def get_dashboard_summary(admin: Admin) -> dict[str, Any]:
    """Compute real-data summary metrics respecting viewer RBAC permissions."""
    can_enquiries = admin.has_permission("enquiries.view")
    can_customers = admin.has_permission("customers.view")

    total_services = (
        db.session.query(func.count(Service.id))
        .filter(Service.deleted_at.is_(None))
        .scalar()
        or 0
    )
    active_services = (
        db.session.query(func.count(Service.id))
        .filter(Service.deleted_at.is_(None), Service.is_active.is_(True))
        .scalar()
        or 0
    )
    published_projects = (
        db.session.query(func.count(PortfolioProject.id))
        .filter(
            PortfolioProject.deleted_at.is_(None),
            PortfolioProject.is_published.is_(True),
        )
        .scalar()
        or 0
    )
    published_videos = (
        db.session.query(func.count(PortfolioProject.id))
        .filter(
            PortfolioProject.deleted_at.is_(None),
            PortfolioProject.is_published.is_(True),
            or_(
                PortfolioProject.video_media_path.isnot(None),
                PortfolioProject.external_embed_url.isnot(None),
            ),
        )
        .scalar()
        or 0
    )
    total_posts = (
        db.session.query(func.count(PortfolioProject.id))
        .filter(PortfolioProject.deleted_at.is_(None))
        .scalar()
        or 0
    )
    draft_posts = (
        db.session.query(func.count(PortfolioProject.id))
        .filter(
            PortfolioProject.deleted_at.is_(None),
            PortfolioProject.is_published.is_(False),
        )
        .scalar()
        or 0
    )
    total_likes = db.session.query(func.count(PortfolioLike.id)).scalar() or 0
    banner_designs = (
        db.session.query(func.count(PortfolioProject.id))
        .filter(
            PortfolioProject.deleted_at.is_(None),
            PortfolioProject.portfolio_domain == "banner",
        )
        .scalar()
        or 0
    )
    total_videos = (
        db.session.query(func.count(PortfolioProject.id))
        .filter(
            PortfolioProject.deleted_at.is_(None),
            or_(
                PortfolioProject.video_media_path.isnot(None),
                PortfolioProject.external_embed_url.isnot(None),
            ),
        )
        .scalar()
        or 0
    )

    summary: dict[str, Any] = {
        "total_services": int(total_services),
        "active_services": int(active_services),
        "published_projects": int(published_projects),
        "published_videos": int(published_videos),
        "total_posts": int(total_posts),
        "draft_posts": int(draft_posts),
        "total_likes": int(total_likes),
        "banner_designs": int(banner_designs),
        "total_videos": int(total_videos),
        "can_posts": admin.has_permission("portfolio.view"),
        "can_enquiries": can_enquiries,
        "can_customers": can_customers,
        "total_enquiries": None,
        "new_enquiries": None,
        "pending_enquiries": None,
        "customers_registered": None,
    }

    if can_enquiries:
        summary["total_enquiries"] = int(
            db.session.query(func.count(Enquiry.id))
            .filter(Enquiry.deleted_at.is_(None))
            .scalar()
            or 0
        )
        summary["new_enquiries"] = int(
            db.session.query(func.count(Enquiry.id))
            .filter(Enquiry.deleted_at.is_(None), Enquiry.status == "New")
            .scalar()
            or 0
        )
        summary["pending_enquiries"] = int(
            db.session.query(func.count(Enquiry.id))
            .filter(
                Enquiry.deleted_at.is_(None),
                Enquiry.status.in_(_PENDING_ENQUIRY_STATUSES),
            )
            .scalar()
            or 0
        )

    if can_customers:
        summary["customers_registered"] = int(
            db.session.query(func.count(Customer.id))
            .filter(Customer.deleted_at.is_(None))
            .scalar()
            or 0
        )

    return summary


def _build_bar_series(
    points: list[tuple[str, int]],
    *,
    width: int = 560,
    height: int = 180,
) -> dict[str, Any]:
    """Compute crisp responsive SVG bar geometry and accessible data points."""
    max_val = max((val for _label, val in points), default=0)
    total_val = sum(val for _label, val in points)
    count = max(1, len(points))

    plot_left = 12
    plot_right = width - 12
    plot_top = 18
    plot_bottom = height - 28
    plot_height = plot_bottom - plot_top
    slot_width = (plot_right - plot_left) / count
    bar_width = max(4.0, min(32.0, slot_width * 0.64))

    bars: list[dict[str, Any]] = []
    for idx, (label, val) in enumerate(points):
        ratio = (val / max_val) if max_val > 0 else 0.0
        bar_h = round(ratio * plot_height, 2) if val > 0 else 0.0
        x = round(plot_left + (idx * slot_width) + ((slot_width - bar_width) / 2), 2)
        y = round(plot_bottom - bar_h, 2)
        bars.append(
            {
                "label": label,
                "count": int(val),
                "x": x,
                "y": y,
                "width": round(bar_width, 2),
                "height": bar_h,
            }
        )

    return {
        "viewbox": f"0 0 {width} {height}",
        "baseline_y": plot_bottom,
        "max_value": int(max_val),
        "total": int(total_val),
        "has_data": total_val > 0,
        "bars": bars,
        "start_label": points[0][0] if points else "",
        "end_label": points[-1][0] if points else "",
    }


def _month_back(year: int, month: int, delta: int) -> tuple[int, int]:
    idx = (year * 12 + (month - 1)) - delta
    return idx // 12, (idx % 12) + 1


def get_dashboard_analytics(
    admin: Admin, date_filter: DateRangeFilter
) -> dict[str, Any]:
    """Aggregate real-data charts for enquiries and services."""
    can_enquiries = admin.has_permission("enquiries.view")
    can_services = admin.has_permission("services.view") or admin.has_permission("dashboard.view")

    analytics: dict[str, Any] = {
        "enquiries_over_time": None,
        "enquiry_status_distribution": None,
        "monthly_enquiry_trends": None,
        "service_category_distribution": None,
    }

    start_dt = date_filter.start_dt_utc
    end_dt = date_filter.end_exclusive_dt_utc
    num_days = (date_filter.end_date - date_filter.start_date).days + 1

    if can_enquiries:
        # 1. Enquiries over time (grouped by day in range)
        day_rows = (
            db.session.query(
                func.date(Enquiry.created_at).label("day_key"),
                func.count(Enquiry.id),
            )
            .filter(
                Enquiry.deleted_at.is_(None),
                Enquiry.created_at >= start_dt,
                Enquiry.created_at < end_dt,
            )
            .group_by("day_key")
            .all()
        )
        day_map = {str(row[0]): int(row[1]) for row in day_rows}
        daily_points = [
            (
                (date_filter.start_date + timedelta(days=offset)).isoformat(),
                day_map.get(
                    (date_filter.start_date + timedelta(days=offset)).isoformat(), 0
                ),
            )
            for offset in range(num_days)
        ]
        analytics["enquiries_over_time"] = _build_bar_series(daily_points)

        # 2. Enquiry status distribution (filtered by range)
        status_rows = (
            db.session.query(Enquiry.status, func.count(Enquiry.id))
            .filter(
                Enquiry.deleted_at.is_(None),
                Enquiry.created_at >= start_dt,
                Enquiry.created_at < end_dt,
            )
            .group_by(Enquiry.status)
            .all()
        )
        status_map = {row[0]: int(row[1]) for row in status_rows}
        status_total = sum(status_map.values())
        analytics["enquiry_status_distribution"] = {
            "total": status_total,
            "has_data": status_total > 0,
            "entries": [
                {
                    "status": st,
                    "count": status_map.get(st, 0),
                    "percent": round((status_map.get(st, 0) / status_total) * 100, 1)
                    if status_total > 0
                    else 0.0,
                }
                for st in ENQUIRY_STATUSES
            ],
        }

        # 3. Monthly enquiry trends (last 6 calendar months up to end_date)
        six_months_ago_year, six_months_ago_month = _month_back(
            date_filter.end_date.year, date_filter.end_date.month, 5
        )
        month_start_dt = datetime(
            six_months_ago_year, six_months_ago_month, 1, tzinfo=timezone.utc
        )
        dialect_name = db.session.get_bind().dialect.name
        ym_expr = (
            func.to_char(Enquiry.created_at, "YYYY-MM")
            if dialect_name == "postgresql"
            else func.strftime("%Y-%m", Enquiry.created_at)
        )
        month_rows = (
            db.session.query(
                ym_expr.label("ym"),
                func.count(Enquiry.id),
            )
            .filter(
                Enquiry.deleted_at.is_(None),
                Enquiry.created_at >= month_start_dt,
                Enquiry.created_at < end_dt,
            )
            .group_by(ym_expr)
            .all()
        )
        month_map = {str(row[0]): int(row[1]) for row in month_rows}
        month_points = []
        for delta in range(5, -1, -1):
            y, m = _month_back(date_filter.end_date.year, date_filter.end_date.month, delta)
            ym = f"{y:04d}-{m:02d}"
            month_points.append((ym, month_map.get(ym, 0)))
        analytics["monthly_enquiry_trends"] = _build_bar_series(month_points)

    if can_services:
        cat_rows = (
            db.session.query(ServiceCategory.name_en, func.count(Service.id))
            .join(Service, Service.category_id == ServiceCategory.id)
            .filter(
                ServiceCategory.deleted_at.is_(None),
                Service.deleted_at.is_(None),
                Service.is_active.is_(True),
            )
            .group_by(ServiceCategory.id, ServiceCategory.name_en)
            .order_by(func.count(Service.id).desc(), ServiceCategory.name_en.asc())
            .all()
        )
        cat_total = sum(int(row[1]) for row in cat_rows)
        analytics["service_category_distribution"] = {
            "total": cat_total,
            "has_data": cat_total > 0,
            "entries": [
                {
                    "category": str(row[0]),
                    "count": int(row[1]),
                    "percent": round((int(row[1]) / cat_total) * 100, 1)
                    if cat_total > 0
                    else 0.0,
                }
                for row in cat_rows
            ],
        }

    return analytics


def get_recent_dashboard_activity(admin: Admin) -> dict[str, Any]:
    """Load bounded recent enquiries and audit logs strictly filtered by RBAC permissions."""
    can_enquiries = admin.has_permission("enquiries.view")
    can_customers = admin.has_permission("customers.view")
    can_activity = admin.has_permission("activity.view")

    recent_enquiries: list[dict[str, Any]] = []
    if can_enquiries:
        rows = (
            db.session.query(Enquiry)
            .options(
                joinedload(Enquiry.service).selectinload(Service.translations),
                joinedload(Enquiry.customer),
            )
            .filter(Enquiry.deleted_at.is_(None))
            .order_by(Enquiry.created_at.desc(), Enquiry.id.desc())
            .limit(8)
            .all()
        )
        for enq in rows:
            service_label = None
            if enq.service is not None:
                tr = enq.service.get_translation("en", fallback="en")
                service_label = tr.title if tr else enq.service.slug

            recent_enquiries.append(
                {
                    "reference_number": enq.reference_number,
                    "created_at": enq.created_at,
                    "service_name": service_label or "General",
                    "status": enq.status,
                    # Expose customer full name ONLY when viewer holds customers.view;
                    # never expose customer email, phone, files, or message content here.
                    "customer_name": enq.customer.full_name
                    if (can_customers and enq.customer is not None)
                    else None,
                }
            )

    recent_logs: list[dict[str, Any]] = []
    if can_activity:
        log_rows = (
            db.session.query(ActivityLog)
            .options(joinedload(ActivityLog.admin))
            .order_by(ActivityLog.created_at.desc(), ActivityLog.id.desc())
            .limit(10)
            .all()
        )
        for log in log_rows:
            recent_logs.append(
                {
                    "created_at": log.created_at,
                    "actor": log.admin.username if log.admin else "system",
                    "action": log.action,
                    "entity_type": log.entity_type,
                    "description": log.description,
                }
            )

    return {
        "can_enquiries": can_enquiries,
        "can_customers": can_customers,
        "can_activity": can_activity,
        "recent_enquiries": recent_enquiries,
        "recent_logs": recent_logs,
    }


def get_dashboard_operational_queue(admin: Admin) -> dict[str, Any]:
    """Assemble assigned active enquiries summary for the owner/studio dashboard."""
    can_enquiries = admin.has_permission("enquiries.view")

    my_enquiries: list[Enquiry] = []
    my_enquiries_count = 0
    if can_enquiries:
        my_q = (
            db.session.query(Enquiry)
            .filter(
                Enquiry.deleted_at.is_(None),
                Enquiry.assigned_admin_id == admin.id,
                Enquiry.status.in_(_PENDING_ENQUIRY_STATUSES),
            )
            .order_by(Enquiry.updated_at.desc(), Enquiry.id.desc())
        )
        my_enquiries_count = int(my_q.count())
        my_enquiries = my_q.limit(5).all()

    return {
        "can_enquiries": can_enquiries,
        "my_assigned_enquiries_count": my_enquiries_count,
        "my_assigned_enquiries": my_enquiries,
    }
