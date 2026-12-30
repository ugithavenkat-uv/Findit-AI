"""Notification service: in-app messages plus best-effort email (FR-47..51).

Email failures are logged on the notification row and NEVER cancel the related
action. Private answers and proof file paths are never placed in notifications.
"""

from __future__ import annotations

import logging
from typing import Iterable

from flask import current_app, url_for
from flask_mail import Message

from app.extensions import db, mail
from app.models import Notification, User

logger = logging.getLogger(__name__)


def send_email(recipient: str, subject: str, body: str) -> tuple[bool, str]:
    """Return (success, status) where status is sent/skipped/failed."""
    if not current_app.config.get("NOTIFICATIONS_EMAIL_ENABLED", True):
        return False, "skipped"
    if not current_app.config.get("MAIL_SERVER"):
        return False, "skipped"
    try:
        msg = Message(
            subject=f"FindIt AI · {subject}",
            recipients=[recipient],
            body=body,
            sender=current_app.config.get("MAIL_DEFAULT_SENDER"),
        )
        mail.send(msg)
        return True, "sent"
    except Exception as exc:
        # Log only exception type/message, never credentials or private data (NFR-25).
        logger.warning("Email delivery failed (%s): %s", type(exc).__name__, exc)
        return False, "failed"


def notify(
    user: User,
    event_type: str,
    title: str,
    message: str,
    link: str | None = None,
    *,
    email: bool = True,
) -> Notification:
    """Create an in-app notification and attempt the matching email (caller commits)."""
    status = "skipped"
    if email:
        _, status = send_email(user.email, title, f"{message}\n\nOpen FindIt AI to view details.")
    note = Notification(
        user_id=user.id,
        event_type=event_type,
        title=title[:160],
        message=message,
        link=link,
        is_read=False,
        email_status=status,
    )
    db.session.add(note)
    return note


def notify_admins(event_type: str, title: str, message: str, link: str | None = None) -> list[Notification]:
    """Send an in-app notification to every active administrator (Appendix A)."""
    admins = User.query.filter_by(role="admin", is_active=True).all()
    return [
        notify(admin, event_type, title, message, link=link, email=False)
        for admin in admins
    ]


def absolute_link(endpoint: str, **values) -> str:
    try:
        return url_for(endpoint, **values)
    except Exception:
        return None
