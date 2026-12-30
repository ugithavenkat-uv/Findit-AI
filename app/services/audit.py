"""Append-only audit logging for administrative changes (FR-59)."""

from __future__ import annotations

from typing import Optional

from flask_login import current_user

from app.extensions import db
from app.models import AuditLog


def record_audit(
    action: str,
    target_type: str,
    target_id: Optional[int] = None,
    details: Optional[str] = None,
    admin_id: Optional[int] = None,
) -> AuditLog:
    """Queue an audit entry in the caller's transaction; never log secrets or private answers."""
    if admin_id is None and current_user.is_authenticated and current_user.is_admin:
        admin_id = current_user.id
    entry = AuditLog(
        admin_id=admin_id,
        action=action[:100],
        target_type=target_type[:50],
        target_id=target_id,
        details=details,
    )
    db.session.add(entry)
    return entry
