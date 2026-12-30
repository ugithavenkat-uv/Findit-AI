"""Authentication business logic: registration, login throttling, profile, reset."""

from __future__ import annotations

import hashlib
from datetime import timedelta

from flask import current_app
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from werkzeug.security import check_password_hash, generate_password_hash

from app.extensions import db
from app.models import User, utcnow
from app.notifications.service import notify, send_email


class AuthError(ValueError):
    """User-facing authentication error."""


def hash_password(password: str) -> str:
    """Strong salted slow password hash (scrypt, NFR-05)."""
    return generate_password_hash(password, method="scrypt")


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def register_student(data: dict) -> User:
    """Create a student account. Role is forced server-side (admin cannot self-register)."""
    email = data["email"].strip().lower()
    student_id = data["student_id"].strip().upper()
    if User.query.filter_by(email=email).first():
        raise AuthError("This email address is already registered.")
    if User.query.filter_by(student_id=student_id).first():
        raise AuthError("This student ID is already registered.")

    user = User(
        name=data["name"].strip(),
        email=email,
        student_id=student_id,
        department=data["department"].strip(),
        password_hash=hash_password(data["password"]),
        role="student",
        is_active=True,
    )
    db.session.add(user)
    db.session.commit()
    return user


GENERIC_LOGIN_ERROR = "Invalid email or password."


def authenticate(email: str, password: str, expected_role: str) -> User:
    """Verify credentials with brute-force lockout and generic errors (FR-04..06)."""
    normalized = (email or "").strip().lower()
    user = User.query.filter_by(email=normalized).first()
    now = utcnow()

    if user and user.locked_until and user.locked_until > now:
        raise AuthError("Too many failed attempts. Please try again later.")

    valid = bool(user and check_password_hash(user.password_hash, password or ""))
    if user and not valid:
        user.failed_logins = (user.failed_logins or 0) + 1
        if user.failed_logins >= current_app.config["MAX_FAILED_LOGINS"]:
            user.locked_until = now + timedelta(minutes=current_app.config["LOGIN_LOCKOUT_MINUTES"])
        db.session.commit()
    if not valid or not user.is_active or user.role != expected_role:
        # Same message for unknown email, wrong password, inactive or wrong portal.
        raise AuthError(GENERIC_LOGIN_ERROR)

    user.failed_logins = 0
    user.locked_until = None
    db.session.commit()
    return user


def update_profile(user: User, data: dict) -> None:
    user.name = data["name"].strip()
    if user.role == "student" and data.get("department"):
        user.department = data["department"].strip()
    current_password = data.get("current_password")
    new_password = data.get("new_password")
    if new_password:
        if not current_password or not check_password_hash(user.password_hash, current_password):
            raise AuthError("Enter your current password correctly to change your password.")
        user.password_hash = hash_password(new_password)
    db.session.commit()


def _reset_serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt="findit-password-reset")


def create_reset_token(user: User) -> str:
    """Create a 30-minute single-use password reset token and email the link (FR-07)."""
    token = _reset_serializer().dumps({"uid": user.id, "nonce": user.reset_token_hash or ""})
    user.reset_token_hash = _token_hash(token)
    user.reset_token_expires = utcnow() + timedelta(minutes=30)
    db.session.commit()
    link = current_app.config.get("APP_BASE_URL", "").rstrip("/") + (
        f"/reset-password/{token}" if current_app.config.get("APP_BASE_URL") else ""
    )
    if not link:
        # Fall back to a relative instruction; the caller can build an absolute URL.
        link = f"/reset-password/{token}"
    send_email(
        user.email,
        "Password reset link",
        f"Hello {user.name},\n\nUse this link within 30 minutes to reset your password: {link}\n\n"
        "If you did not request this, you can ignore this message.",
    )
    return token


def verify_reset_token(token: str) -> User | None:
    try:
        payload = _reset_serializer().loads(token, max_age=30 * 60)
        uid = int(payload["uid"])
    except (BadSignature, SignatureExpired, TypeError, ValueError, KeyError):
        return None
    user = db.session.get(User, uid)
    if not user or not user.reset_token_hash or user.reset_token_hash != _token_hash(token):
        return None
    if not user.reset_token_expires or user.reset_token_expires <= utcnow():
        return None
    return user


def complete_password_reset(token: str, new_password: str) -> None:
    user = verify_reset_token(token)
    if user is None:
        raise AuthError("This reset link is invalid or has expired.")
    user.password_hash = hash_password(new_password)
    user.reset_token_hash = None
    user.reset_token_expires = None
    user.failed_logins = 0
    user.locked_until = None
    db.session.commit()
    notify(user, "security", "Password updated", "Your FindIt AI password was changed successfully.", email=False)
    db.session.commit()
