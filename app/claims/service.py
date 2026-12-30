"""Ownership claim business rules, private evidence storage and admin review."""

from __future__ import annotations

import logging
import secrets

from flask import current_app

from app.claims.forms import question_for_category
from app.extensions import db
from app.matching import service as matching_service
from app.models import (
    ACTIVE_CLAIM_STATUSES,
    OPEN_REPORT_STATUSES,
    Claim,
    ClaimEvidence,
    Report,
    User,
    utcnow,
)
from app.notifications.service import absolute_link, notify, notify_admins
from app.services.audit import record_audit
from app.services.lifecycle import change_report_status
from app.services.uploads import UploadValidationError, save_claim_proof

logger = logging.getLogger(__name__)


class ClaimError(ValueError):
    """User-facing claim error."""


class ClaimConflict(ClaimError):
    """Another administrator already decided this claim."""


def generate_claim_reference() -> str:
    while True:
        ref = f"CLM-{utcnow().year}-{secrets.token_hex(3).upper()}"
        if not Claim.query.filter_by(reference=ref).first():
            return ref


def eligible_found_reports():
    """Found items open for claims."""
    return (
        Report.query.filter(
            Report.type == "found",
            Report.status.in_(("Found", "Matched", "Claim Pending")),
            Report.is_withdrawn.is_(False),
            Report.archived_at.is_(None),
            Report.expires_at > utcnow(),
        )
        .order_by(Report.created_at.desc())
        .all()
    )


def create_claim(
    claimant: User,
    found_report: Report,
    data: dict,
    proof_file=None,
    *,
    lost_report_id: int | None = None,
) -> Claim:
    """Submit a claim with private verification answers (FR-33..37)."""
    if found_report.type != "found":
        raise ClaimError("Claims can only be submitted for found items.")
    if found_report.user_id == claimant.id:
        raise ClaimError("You cannot claim an item from your own found report.")
    if not found_report.claimable:
        raise ClaimError("This item is not available for claims.")
    if not data.get("declaration"):
        raise ClaimError("You must confirm the ownership declaration.")
    answer = (data.get("answer") or "").strip()
    if len(answer) < 5:
        raise ClaimError("Please give a detailed private answer (at least 5 characters).")
    existing = Claim.query.filter(
        Claim.found_report_id == found_report.id,
        Claim.claimant_id == claimant.id,
        Claim.status.in_(ACTIVE_CLAIM_STATUSES),
    ).first()
    if existing:
        raise ClaimError("You already have an active claim on this item.")
    if Claim.query.filter_by(found_report_id=found_report.id, status="Approved").first():
        raise ClaimError("Ownership of this item has already been verified.")
    linked_lost = None
    if lost_report_id:
        linked_lost = db.session.get(Report, int(lost_report_id))
        if not linked_lost or linked_lost.type != "lost" or linked_lost.user_id != claimant.id:
            lost_report_id = None

    proof_path = None
    if proof_file and proof_file.filename:
        try:
            stored = save_claim_proof(proof_file)
            proof_path = stored.relative_path
        except UploadValidationError as exc:
            raise ClaimError(str(exc)) from exc

    claim = Claim(
        reference=generate_claim_reference(),
        found_report_id=found_report.id,
        claimant_id=claimant.id,
        lost_report_id=lost_report_id,
        status="Pending",
        declaration=True,
    )
    db.session.add(claim)
    db.session.flush()
    question = (data.get("question") or "").strip()[:1000] or question_for_category(found_report.category.name)
    db.session.add(
        ClaimEvidence(claim_id=claim.id, question=question, answer=answer, file_path=proof_path)
    )
    change_report_status(found_report, "Claim Pending", actor_id=claimant.id, reason="Ownership claim submitted")
    notify_admins(
        "claim",
        f"New claim {claim.reference} for {found_report.reference}",
        "A student submitted an ownership claim requiring administrator review.",
        link=absolute_link("admin.claim_detail", claim_id=claim.id),
    )
    db.session.commit()
    return claim


def withdraw_claim(claim: Claim, user: User) -> None:
    if claim.claimant_id != user.id or claim.status not in ACTIVE_CLAIM_STATUSES:
        raise ClaimError("This claim cannot be withdrawn.")
    claim.status = "Withdrawn"
    found = db.session.get(Report, claim.found_report_id)
    matching_service.recompute_open_status([found])
    db.session.commit()


def review_claim(claim: Claim, admin: User, decision: str, reason: str | None, expected_status: str | None = None) -> None:
    """Approve, reject or request more information in one transaction (FR-38..41, BR-04)."""
    if claim.status not in ACTIVE_CLAIM_STATUSES:
        raise ClaimConflict("This claim has already been decided.")
    if expected_status and claim.status != expected_status:
        raise ClaimConflict("Another administrator has updated this claim. Reload to see the latest decision.")
    if decision not in ("Approve", "Reject", "Info Requested"):
        raise ClaimError("Unknown claim decision.")
    clean_reason = (reason or "").strip()
    if decision == "Reject" and len(clean_reason) < 3:
        raise ClaimError("A rejection reason is required.")
    if decision == "Info Requested" and len(clean_reason) < 3:
        raise ClaimError("Please state what additional information is needed.")

    found = db.session.get(Report, claim.found_report_id)
    claimant = db.session.get(User, claim.claimant_id)
    claim.reviewed_by = admin.id
    claim.reviewed_at = utcnow()
    claim.decision_reason = clean_reason or None

    if decision == "Approve":
        other_approved = Claim.query.filter(
            Claim.found_report_id == found.id, Claim.status == "Approved", Claim.id != claim.id
        ).first()
        if other_approved:
            raise ClaimError("Another claim has already been approved for this found item.")
        claim.status = "Approved"
        change_report_status(found, "Verified", actor_id=admin.id, reason=f"Claim {claim.reference} approved")
        if claim.lost_report_id:
            linked = db.session.get(Report, claim.lost_report_id)
            if linked and linked.status in OPEN_REPORT_STATUSES:
                change_report_status(linked, "Verified", actor_id=admin.id, reason="Linked found item verified")
        # Close competing open claims with a recorded reason (SRS §6.3).
        for other in Claim.query.filter(
            Claim.found_report_id == found.id,
            Claim.status.in_(ACTIVE_CLAIM_STATUSES),
            Claim.id != claim.id,
        ).all():
            other.status = "Closed"
            other.decision_reason = "Another claim was approved for this item"
            other.reviewed_by = admin.id
            other.reviewed_at = utcnow()
            notify(
                db.session.get(User, other.claimant_id),
                "claim_decision",
                f"Claim {other.reference} closed",
                "Another ownership claim was approved for this found item by an administrator.",
                link=absolute_link("claims.my_claims"),
            )
        # Issue a signed single-use handover QR token (Phase 9).
        from app.claims.handover_service import issue_handover

        issue_handover(claim, admin)
        notify(
            claimant,
            "claim_decision",
            f"Claim {claim.reference} approved",
            "Your ownership claim was approved. Show your handover QR code to an administrator to collect the item.",
            link=absolute_link("claims.detail", claim_id=claim.id),
        )
        notify(
            found.owner,
            "handover",
            f"Found item {found.reference} verified",
            "An administrator approved an ownership claim. The item will be handed over after QR verification.",
            link=absolute_link("reports.item_detail", report_id=found.id),
        )
    elif decision == "Reject":
        claim.status = "Rejected"
        matching_service.recompute_open_status([found])
        notify(
            claimant,
            "claim_decision",
            f"Claim {claim.reference} rejected",
            f"Reason: {clean_reason}",
            link=absolute_link("claims.detail", claim_id=claim.id),
        )
    else:
        claim.status = "Info Requested"
        notify(
            claimant,
            "claim_decision",
            f"More information requested for {claim.reference}",
            clean_reason,
            link=absolute_link("claims.detail", claim_id=claim.id),
        )

    record_audit(
        f"claim_{decision.lower().replace(' ', '_')}",
        "claim",
        claim.id,
        details=f"claim={claim.reference}; report={found.reference}; reason={clean_reason[:300] or 'none'}",
        admin_id=admin.id,
    )
    db.session.commit()
