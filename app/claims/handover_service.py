"""Signed, single-use QR code issuance and administrator handover verification (FR-42..46)."""

from __future__ import annotations

import hashlib
import io
import secrets
from datetime import timedelta

import qrcode
from flask import current_app
from itsdangerous import BadSignature, SignatureExpired, URLSafeSerializer

from app.extensions import db
from app.models import Claim, Handover, Report, RewardPoint, User, utcnow
from app.notifications.service import absolute_link, notify
from app.services.audit import record_audit
from app.services.lifecycle import change_report_status


class HandoverError(ValueError):
    """Raised for invalid, expired, reused or unauthorised QR tokens."""


def _serializer() -> URLSafeSerializer:
    return URLSafeSerializer(str(current_app.config["QR_SIGNING_KEY"]), salt="findit-handover")


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def handover_url(token: str) -> str:
    base = current_app.config.get("APP_BASE_URL", "").rstrip("/")
    path = f"/handover/verify/{token}"
    return (base + path) if base else path


def qr_png_bytes(token: str) -> bytes:
    """Generate a QR PNG encoding only the signed verification link (no PII)."""
    qr = qrcode.QRCode(version=None, error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=8, border=2)
    qr.add_data(handover_url(token))
    qr.make(fit=True)
    image = qr.make_image(fill_color="#1e3a8a", back_color="white")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def issue_handover(claim: Claim, admin) -> Handover:
    """Issue a fresh signed token; reissuing replaces the previous token for this claim."""
    expiry = utcnow() + timedelta(hours=int(current_app.config["HANDOVER_TOKEN_HOURS"]))
    nonce = secrets.token_urlsafe(18)
    payload = {
        "claim_id": claim.id,
        "nonce": nonce,
        "exp": int(expiry.timestamp()),  # informational only; DB expiry is authoritative
        "v": 1,
    }
    token = _serializer().dumps(payload)
    existing = Handover.query.filter_by(claim_id=claim.id).first()
    if existing:
        # Reissued tokens replace the earlier token (SRS §8.2).
        db.session.delete(existing)
        db.session.flush()
        record_audit("handover_reissued", "claim", claim.id, admin_id=admin.id)
    handover = Handover(
        claim_id=claim.id,
        token_hash=_token_hash(token),
        nonce=nonce,
        expires_at=expiry,
        issued_by=admin.id if admin else None,
    )
    db.session.add(handover)
    db.session.commit()
    return handover


def reconstruct_token(handover: Handover) -> str:
    """Rebuild the signed token from its non-sensitive nonce for authorised QR display."""
    payload = {
        "claim_id": handover.claim_id,
        "nonce": handover.nonce,
        "exp": int(handover.expires_at.timestamp()),
        "v": 1,
    }
    token = _serializer().dumps(payload)
    if _token_hash(token) != handover.token_hash:
        raise HandoverError("Handover token integrity check failed.")
    return token


def qr_for_handover(handover: Handover) -> bytes:
    return qr_png_bytes(reconstruct_token(handover))


def decode_token(token: str) -> dict:
    try:
        payload = _serializer().loads(token, max_age=int(current_app.config["HANDOVER_TOKEN_HOURS"]) * 3600)
    except SignatureExpired as exc:
        raise HandoverError("This handover QR code has expired. Ask an administrator to issue a new one.") from exc
    except BadSignature as exc:
        raise HandoverError("This handover QR code is invalid.") from exc
    if not isinstance(payload, dict) or "claim_id" not in payload or "nonce" not in payload:
        raise HandoverError("This handover QR code is invalid.")
    return payload


def lookup_handover(token: str) -> tuple[Handover, Claim, Report]:
    """Check signature, DB hash, expiry, single-use status and claim state (read-only)."""
    payload = decode_token(token)
    handover = Handover.query.filter_by(token_hash=_token_hash(token)).first()
    if handover is None:
        raise HandoverError("This QR code is no longer active. Ask an administrator to reissue it.")
    if handover.claim_id != payload["claim_id"]:
        raise HandoverError("This handover QR code is invalid.")
    claim = db.session.get(Claim, handover.claim_id)
    if claim is None or claim.status != "Approved":
        raise HandoverError("This claim is not approved for handover.")
    found = db.session.get(Report, claim.found_report_id)
    if handover.used_at is not None or found.status == "Returned":
        raise HandoverError("This QR code has already been used.")
    if handover.expires_at <= utcnow():
        raise HandoverError("This handover QR code has expired. Ask an administrator to issue a new one.")
    return handover, claim, found


def confirm_handover(token: str, admin) -> tuple[Handover, Claim, Report]:
    """Atomically confirm handover, mark items Returned and award finder points once."""
    handover, claim, found = lookup_handover(token)
    now = utcnow()
    handover.used_at = now
    handover.confirmed_by = admin.id
    change_report_status(found, "Returned", actor_id=admin.id, reason="QR handover confirmed by administrator")
    if claim.lost_report_id:
        linked = db.session.get(Report, claim.lost_report_id)
        if linked and linked.status in ("Verified", "Lost", "Found", "Matched", "Claim Pending"):
            change_report_status(linked, "Returned", actor_id=admin.id, reason="Linked found item handed over")

    # Optional reward points for helpful finders, exactly once per returned item (FR-64/65).
    if not RewardPoint.query.filter_by(report_id=found.id).first():
        db.session.add(
            RewardPoint(
                user_id=found.user_id,
                report_id=found.id,
                points=int(current_app.config["REWARD_POINTS_PER_RETURN"]),
            )
        )

    notify(
        db.session.get(User, claim.claimant_id),
        "handover",
        f"Handover completed for {found.reference}",
        "An administrator confirmed the handover. Thank you for using FindIt AI.",
        link=absolute_link("claims.detail", claim_id=claim.id),
        email=False,
    )
    notify(
        found.owner,
        "handover",
        f"Found item {found.reference} returned",
        "The verified owner has collected the item and the case status is now Returned.",
        link=absolute_link("reports.item_detail", report_id=found.id),
        email=False,
    )
    record_audit(
        "handover_confirmed",
        "claim",
        claim.id,
        details=f"claim={claim.reference}; report={found.reference}",
        admin_id=admin.id,
    )
    db.session.commit()
    return handover, claim, found
