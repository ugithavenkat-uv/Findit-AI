"""Scheduled maintenance: expiry reminders, AI retries, archiving and backups.

Run via `flask --app run tasks` and schedule daily with Windows Task Scheduler.
"""

from __future__ import annotations

import logging
import shutil
import sqlite3
from datetime import timedelta
from pathlib import Path

from flask import current_app

from app.extensions import db
from app.matching import service as matching_service
from app.models import OPEN_REPORT_STATUSES, Report, utcnow
from app.notifications.service import absolute_link, notify
from app.services.lifecycle import change_report_status

logger = logging.getLogger(__name__)


def run_expiry_reminders() -> int:
    now = utcnow()
    window_end = now + timedelta(days=int(current_app.config["EXPIRY_REMINDER_DAYS"]))
    reports = Report.query.filter(
        Report.status.in_(OPEN_REPORT_STATUSES),
        Report.is_withdrawn.is_(False),
        Report.expires_at > now,
        Report.expires_at <= window_end,
        Report.expiry_reminded_at.is_(None),
    ).all()
    for report in reports:
        notify(
            report.owner,
            "expiry",
            f"Report {report.reference} expires soon",
            f"Your report for '{report.title}' expires on {report.expires_at.strftime('%d %b %Y')}. "
            "Update or withdraw it if it is no longer relevant.",
            link=absolute_link("reports.item_detail", report_id=report.id),
        )
        report.expiry_reminded_at = now
    if reports:
        db.session.commit()
    return len(reports)


def expire_reports() -> int:
    now = utcnow()
    reports = Report.query.filter(
        Report.status.in_(OPEN_REPORT_STATUSES),
        Report.is_withdrawn.is_(False),
        Report.expires_at <= now,
    ).all()
    for report in reports:
        change_report_status(report, "Closed", reason="Report expired automatically")
        notify(
            report.owner,
            "expiry",
            f"Report {report.reference} expired",
            f"Your report for '{report.title}' has expired and is now closed. Its history is preserved.",
            link=absolute_link("reports.item_detail", report_id=report.id),
            email=False,
        )
    if reports:
        db.session.commit()
    return len(reports)


def retry_failed_ai(max_attempts: int = 5) -> int:
    reports = Report.query.filter(
        Report.ai_status.in_(("pending", "failed")),
        Report.ai_attempts < max_attempts,
        Report.status.in_(OPEN_REPORT_STATUSES),
        Report.is_withdrawn.is_(False),
    ).all()
    recovered = 0
    for report in reports:
        try:
            matching_service.process_report(report, notify_matches=False)
            report.ai_attempts = 0
            db.session.commit()
            recovered += 1
        except Exception as exc:
            db.session.rollback()
            fresh = db.session.get(Report, report.id)
            fresh.ai_status = "failed"
            fresh.ai_error = f"{type(exc).__name__}: {exc}"[:500]
            fresh.ai_attempts = (fresh.ai_attempts or 0) + 1
            db.session.commit()
            logger.info("AI retry deferred for %s (attempt %s)", fresh.reference, fresh.ai_attempts)
    return recovered


def archive_closed() -> int:
    from app.admin.service import archive_closed_reports

    return archive_closed_reports(None)


def backup_database_and_uploads() -> str:
    """Consistent SQLite backup plus uploads copy into backups/<UTC timestamp>/."""
    stamp = utcnow().strftime("%Y%m%d_%H%M%S")
    target = Path(current_app.config["BACKUP_DIR"]) / stamp
    target.mkdir(parents=True, exist_ok=True)
    uri = current_app.config["SQLALCHEMY_DATABASE_URI"]
    db_path = Path(uri.replace("sqlite:///", ""))
    if db_path.exists():
        # sqlite3.backup gives a consistent snapshot even with concurrent readers.
        src = sqlite3.connect(str(db_path))
        dst = sqlite3.connect(str(target / "findit.db"))
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
    uploads = Path(current_app.config["UPLOAD_ROOT"])
    if uploads.exists():
        shutil.copytree(uploads, target / "uploads", dirs_exist_ok=True)
    return str(target)


def run_scheduled_tasks(job: str = "all") -> dict:
    summary = {}
    if job in ("all", "reminders"):
        summary["expiry_reminders_sent"] = run_expiry_reminders()
        summary["reports_expired"] = expire_reports()
    if job in ("all", "retry-ai"):
        summary["ai_retries_recovered"] = retry_failed_ai()
    if job in ("all", "archive"):
        summary["reports_archived"] = archive_closed()
    if job in ("all", "backup"):
        summary["backup_path"] = backup_database_and_uploads()
    return summary
