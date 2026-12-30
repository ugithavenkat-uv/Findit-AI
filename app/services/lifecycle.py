"""Report status transitions with mandatory history (BR-08, SRS §6)."""

from __future__ import annotations

from typing import Optional

from app.extensions import db
from app.models import REPORT_STATUSES, StatusHistory


class InvalidStatusTransition(ValueError):
    """Raised when a status is not part of the SRS lifecycle."""


def change_report_status(
    report,
    new_status: str,
    actor_id: Optional[int] = None,
    reason: Optional[str] = None,
) -> bool:
    """Update report.status and append a StatusHistory entry (caller commits)."""
    if new_status not in REPORT_STATUSES:
        raise InvalidStatusTransition(f"Unknown report status: {new_status}")
    if report.status == new_status:
        return False
    old = report.status
    report.status = new_status
    db.session.add(
        StatusHistory(
            report_id=report.id,
            old_status=old,
            new_status=new_status,
            actor_id=actor_id,
            reason=reason,
        )
    )
    return True
