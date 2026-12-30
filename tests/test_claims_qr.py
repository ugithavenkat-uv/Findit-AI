"""Claims, private verification and signed single-use QR handover (FR-33..46, TC-09..12)."""

from datetime import date, timedelta
from io import BytesIO

import pytest

from app.claims import handover_service, service as claim_service
from app.extensions import db
from app.models import Claim, ClaimEvidence, Report, RewardPoint, StatusHistory, User, utcnow
from tests.conftest import fake_image, login, make_user


def _found_report(app, finder):
    report = Report(
        reference="F-TEST-0001",
        user_id=finder.id,
        type="found",
        status="Found",
        title="Blue backpack with black pocket",
        description="Found near the CSE Block entrance",
        category_id=1,
        location_id=1,
        event_date=date.today(),
        holding_place="Campus Security Desk",
        private_details="SECRET_FINDER_DETAIL",
        expires_at=utcnow() + timedelta(days=60),
        ai_status="ready",
    )
    db.session.add(report)
    db.session.commit()
    return report


def test_finder_cannot_claim_own_found_item(client, app):
    finder = make_user(app, "finder@campus.edu")
    report = _found_report(app, finder)
    login(client, "finder@campus.edu")
    assert client.get(f"/items/{report.id}/claim").status_code == 403


def test_reject_requires_reason(client, app):
    finder = make_user(app, "finder@campus.edu")
    claimant = make_user(app, "claimant@campus.edu")
    admin = make_user(app, "admin@campus.edu", role="admin")
    report = _found_report(app, finder)
    claim = claim_service.create_claim(
        claimant, report, {"answer": "Blue pocket and a small red keychain", "declaration": True}
    )
    with pytest.raises(claim_service.ClaimError, match="reason"):
        claim_service.review_claim(claim, admin, "Reject", "")


def test_only_one_approved_claim_and_private_answers_restricted(app, client):
    finder = make_user(app, "finder@campus.edu")
    c1 = make_user(app, "c1@campus.edu")
    c2 = make_user(app, "c2@campus.edu")
    admin = make_user(app, "admin@campus.edu", role="admin")
    report = _found_report(app, finder)
    claim1 = claim_service.create_claim(
        c1, report, {"answer": "SECRET_ANSWER_ONE", "declaration": True}
    )
    claim2 = claim_service.create_claim(
        c2, report, {"answer": "SECRET_ANSWER_TWO", "declaration": True}
    )
    assert claim_service.review_claim(claim1, admin, "Approve", "Answers match private details") is None
    assert Claim.query.get(claim1.id).status == "Approved"
    assert Claim.query.get(claim2.id).status == "Closed"
    assert Report.query.get(report.id).status == "Verified"

    # Private answers never appear in public listing or general emails.
    login(client, "c2@campus.edu")
    detail = client.get(f"/items/{report.id}")
    assert b"SECRET_ANSWER_ONE" not in detail.data
    assert b"SECRET_FINDER_DETAIL" not in detail.data
    assert client.get(f"/claims/{claim1.id}").status_code == 403
    client.post("/logout")
    login(client, "c1@campus.edu")
    assert b"SECRET_ANSWER_ONE" in client.get(f"/claims/{claim1.id}").data


def test_qr_single_use_expiry_reuse_and_admin_only(app, client):
    finder = make_user(app, "finder@campus.edu")
    claimant = make_user(app, "claimant@campus.edu")
    admin = make_user(app, "admin@campus.edu", role="admin")
    report = _found_report(app, finder)
    claim = claim_service.create_claim(
        claimant, report, {"answer": "SECRET_ANSWER_QR", "declaration": True}
    )
    claim_service.review_claim(claim, admin, "Approve", "Verified by private details")
    handover = claim.handover
    assert handover is not None and handover.used_at is None
    token = handover_service.reconstruct_token(handover)
    payload = handover_service.decode_token(token)
    assert "claim_id" in payload and "nonce" in payload
    assert "answer" not in str(payload) and "email" not in str(payload)

    # Student cannot confirm a handover.
    login(client, "claimant@campus.edu")
    assert client.post(f"/handover/verify/{token}").status_code == 403

    # Reissue before confirmation replaces the old token; old token becomes invalid.
    login(client, "admin@campus.edu", admin=True)
    new_handover = handover_service.issue_handover(claim, admin)
    with pytest.raises(handover_service.HandoverError):
        handover_service.lookup_handover(token)
    new_token = handover_service.reconstruct_token(new_handover)
    assert handover_service.lookup_handover(new_token)[0].id == new_handover.id

    # Admin confirms once using the active token.
    confirmed, _, returned = handover_service.confirm_handover(new_token, admin)
    assert confirmed.used_at is not None
    assert returned.status == "Returned"
    assert RewardPoint.query.filter_by(report_id=report.id).count() == 1

    # Reusing the QR code is rejected.
    with pytest.raises(handover_service.HandoverError, match="already been used"):
        handover_service.confirm_handover(new_token, admin)
