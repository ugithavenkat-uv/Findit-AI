"""Admin dashboard metrics, Chart.js aggregates and audited management actions."""

from __future__ import annotations

from datetime import datetime, timedelta

from flask import current_app

from app.extensions import db
from app.models import (
    ACTIVE_CLAIM_STATUSES,
    OPEN_REPORT_STATUSES,
    AuditLog,
    Category,
    Claim,
    Location,
    Match,
    Notification,
    Report,
    StatusHistory,
    User,
    utcnow,
)
from app.notifications.service import absolute_link, notify
from app.services.audit import record_audit
from app.services.lifecycle import change_report_status


class AdminActionError(ValueError):
    """User-facing admin error."""


def dashboard_metrics() -> dict:
    """Every figure is computed from the database (FR-52, no hardcoded stats)."""
    total_lost = Report.query.filter_by(type="lost").count()
    total_found = Report.query.filter_by(type="found").count()
    total_matched = Match.query.filter(
        Match.score >= float(current_app.config["MATCH_THRESHOLD"])
    ).count()
    pending_claims = Claim.query.filter(Claim.status.in_(ACTIVE_CLAIM_STATUSES)).count()
    returned = Report.query.filter_by(status="Returned").count()
    total_reports = Report.query.count()
    recovery_rate = round((returned / total_reports) * 100, 1) if total_reports else 0.0
    return {
        "total_lost": total_lost,
        "total_found": total_found,
        "total_matched": total_matched,
        "pending_claims": pending_claims,
        "returned_items": returned,
        "total_reports": total_reports,
        "active_students": User.query.filter_by(role="student", is_active=True).count(),
        "recovery_rate": recovery_rate,
        "recent_claims": Claim.query.order_by(Claim.created_at.desc()).limit(6).all(),
        "recent_reports": Report.query.order_by(Report.created_at.desc()).limit(6).all(),
    }


def category_stats() -> list[dict]:
    rows = (
        db.session.query(Category.name, db.func.count(Report.id))
        .outerjoin(Report, Report.category_id == Category.id)
        .group_by(Category.id)
        .order_by(Category.name)
        .all()
    )
    return [{"label": name, "value": int(count)} for name, count in rows]


def location_stats() -> list[dict]:
    rows = (
        db.session.query(Location.name, db.func.count(Report.id))
        .outerjoin(Report, Report.location_id == Location.id)
        .group_by(Location.id)
        .order_by(Location.name)
        .all()
    )
    return [{"label": name, "value": int(count)} for name, count in rows]


def monthly_stats() -> list[dict]:
    """Last 12 months of report counts based on created_at (SQLite strftime)."""
    rows = (
        db.session.query(
            db.func.strftime("%Y-%m", Report.created_at).label("month"),
            db.func.count(Report.id).label("total"),
            db.func.sum(db.case((Report.type == "lost", 1), else_=0)).label("lost"),
            db.func.sum(db.case((Report.type == "found", 1), else_=0)).label("found"),
            db.func.sum(db.case((Report.status == "Returned", 1), else_=0)).label("returned"),
        )
        .group_by("month")
        .order_by("month")
        .all()
    )
    return [
        {
            "month": r.month,
            "total": int(r.total or 0),
            "lost": int(r.lost or 0),
            "found": int(r.found or 0),
            "returned": int(r.returned or 0),
        }
        for r in rows[-12:]
    ]


def recovery_stats() -> dict:
    returned = Report.query.filter_by(status="Returned").count()
    closed = Report.query.filter_by(status="Closed").count()
    active = Report.query.filter(Report.status.in_(OPEN_REPORT_STATUSES)).count()
    verified = Report.query.filter_by(status="Verified").count()
    return {
        "labels": ["Returned", "Verified (awaiting handover)", "Active", "Closed"],
        "values": [returned, verified, active, closed],
    }


def set_student_active(student: User, active: bool, admin: User) -> None:
    if student.is_admin:
        raise AdminActionError("Administrator accounts cannot be deactivated here.")
    student.is_active = active
    record_audit(
        "student_activated" if active else "student_deactivated",
        "user",
        student.id,
        details=f"student={student.email}",
        admin_id=admin.id,
    )
    if not active:
        notify(student, "security", "Account deactivated", "Your FindIt AI account was deactivated by an administrator.", email=False)
    db.session.commit()


def toggle_photo_hidden(report: Report, hidden: bool, admin: User) -> None:
    report.photo_hidden = hidden
    for image in report.images:
        image.is_public = not hidden
    record_audit(
        "photo_hidden" if hidden else "photo_unhidden",
        "report",
        report.id,
        details=f"report={report.reference}",
        admin_id=admin.id,
    )
    db.session.commit()


def correct_status(report: Report, new_status: str, reason: str, admin: User) -> None:
    """Manual status correction/reopening always requires a recorded reason (FR-58, BR-06)."""
    if not reason or len(reason.strip()) < 3:
        raise AdminActionError("A reason of at least 3 characters is required for status correction.")
    old = report.status
    if new_status == "Returned" and old != "Returned":
        confirmed = any(
            claim.handover and claim.handover.used_at is not None
            for claim in report.claims
        )
        if not confirmed:
            # BR-05: only a confirmed QR handover marks an item Returned.
            raise AdminActionError("An item can only be marked Returned after a confirmed QR handover.")
    if old != new_status:
        change_report_status(report, new_status, actor_id=admin.id, reason=reason.strip())
    record_audit(
        "status_corrected",
        "report",
        report.id,
        details=f"report={report.reference}; from={old}; to={new_status}; reason={reason.strip()[:300]}",
        admin_id=admin.id,
    )
    notify(
        report.owner,
        "status",
        f"Status updated for {report.reference}",
        f"An administrator changed the status from {old} to {new_status}. Reason: {reason.strip()[:200]}",
        link=absolute_link("reports.item_detail", report_id=report.id),
        email=False,
    )
    db.session.commit()


def save_lookup(model, name: str, admin: User, *, lookup_id: int | None = None, active: bool | None = None) -> None:
    """Add, rename or deactivate a category or location with an audit entry."""
    clean = name.strip()
    if lookup_id:
        item = db.session.get(model, lookup_id) or raise_lookup_missing()
        old_name = item.name
        if clean and clean != old_name:
            if model.query.filter_by(name=clean).first():
                raise AdminActionError(f"{clean} already exists.")
            item.name = clean
            action = "lookup_renamed"
        else:
            action = "lookup_toggled" if active is not None else None
        if active is not None:
            item.is_active = active
        if action:
            record_audit(
                action,
                model.__tablename__,
                item.id,
                details=f"from={old_name}; to={item.name}; active={item.is_active}",
                admin_id=admin.id,
            )
    else:
        if model.query.filter_by(name=clean).first():
            raise AdminActionError(f"{clean} already exists.")
        item = model(name=clean, is_active=True)
        db.session.add(item)
        db.session.flush()
        record_audit("lookup_created", model.__tablename__, item.id, details=f"name={clean}", admin_id=admin.id)
    db.session.commit()


def raise_lookup_missing():
    raise AdminActionError("Requested category or location does not exist.")


def archive_closed_reports(admin: User) -> int:
    """Archive closed reports without deleting their history (FR-60, BR-07)."""
    cutoff = utcnow() - timedelta(days=int(current_app.config["ARCHIVE_AFTER_DAYS"]))
    candidates = Report.query.filter(
        Report.archived_at.is_(None),
        db.or_(
            Report.status == "Closed",
            db.and_(Report.status == "Returned", Report.updated_at <= cutoff),
        ),
    ).all()
    for report in candidates:
        report.archived_at = utcnow()
        record_audit("report_archived", "report", report.id, details=f"report={report.reference}", admin_id=admin.id)
    db.session.commit()
    return len(candidates)
