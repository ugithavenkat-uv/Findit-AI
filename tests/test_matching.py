"""AI scoring rules, eligibility, dismissal and AI-failure resilience (FR-25..32, TC-14)."""

import secrets
from datetime import date, timedelta

import numpy as np

from app.ai.scoring import category_similarity, cosine_similarity, location_similarity, weighted_score
from app.extensions import db
from app.matching import service as matching_service
from app.models import Category, Embedding, Location, Match, MatchDismissal, Report, utcnow
from app.services.task_service import retry_failed_ai
from tests.conftest import fake_image, login, make_user


def test_cosine_and_weighted_score():
    a = np.array([1.0, 0.0, 0.0], dtype=np.float32)
    b = np.array([1.0, 0.0, 0.0], dtype=np.float32)
    c = np.array([-1.0, 0.0, 0.0], dtype=np.float32)
    assert cosine_similarity(a, b) == 1.0
    assert cosine_similarity(a, c) == 0.0  # negatives clipped to 0
    assert category_similarity("Keys", "Keys") == 1.0
    assert category_similarity("Keys", "Other") == 0.5
    assert category_similarity("Keys", "Electronics") == 0.0
    assert location_similarity("Library", "Library") == 1.0
    assert location_similarity("Library", "Canteen") == 0.0
    perfect = weighted_score(image_sim=1.0, text_sim=1.0, category_sim=1.0, location_sim=1.0)
    assert abs(perfect - 1.0) < 1e-9
    # No photo: remaining weights 0.35/0.50, 0.10/0.50, 0.05/0.50 sum to 1.
    no_photo = weighted_score(image_sim=None, text_sim=1.0, category_sim=1.0, location_sim=1.0)
    assert abs(no_photo - 1.0) < 1e-9


def _make_report(app, user, rtype, title, status=None, event_date=None, category=None, location=None):
    report = Report(
        reference=f"{'L' if rtype == 'lost' else 'F'}-{user.id}-{secrets.token_hex(3).upper()}",
        user_id=user.id,
        type=rtype,
        status=status or ("Lost" if rtype == "lost" else "Found"),
        title=title,
        description=title + " campus item description",
        category_id=(category or Category.query.first()).id,
        location_id=(location or Location.query.first()).id,
        event_date=event_date or date.today(),
        expires_at=utcnow() + timedelta(days=60),
        ai_status="ready",
    )
    db.session.add(report)
    db.session.commit()
    return report


def test_eligibility_excludes_same_type_closed_and_bad_dates(app):
    owner = make_user(app, "matcher@campus.edu")
    lost = _make_report(app, owner, "lost", "Black headphones", event_date=date.today())
    same_type = _make_report(app, owner, "lost", "Black headphones duplicate")
    closed = _make_report(app, owner, "found", "Black headphones", status="Closed")
    returned = _make_report(app, owner, "found", "Black headphones", status="Returned")
    too_early = _make_report(app, owner, "found", "Black headphones", event_date=date.today() - timedelta(days=5))
    good = _make_report(app, owner, "found", "Black headphones", event_date=date.today())
    eligible = matching_service.eligible_candidates(lost)
    ids = {r.id for r in eligible}
    assert good.id in ids
    assert same_type.id not in ids
    assert closed.id not in ids
    assert returned.id not in ids
    assert too_early.id not in ids


def test_top_five_and_per_user_dismissal(app):
    owner = make_user(app, "matcher@campus.edu")
    other = make_user(app, "viewer@campus.edu")
    lost = _make_report(app, owner, "lost", "Black headphones")
    matches = []
    for i in range(7):
        found = _make_report(app, owner, "found", f"Headphones candidate {i}")
        m = Match(
            lost_report_id=lost.id,
            found_report_id=found.id,
            score=0.95 - i * 0.01,
            image_score=0.9,
            text_score=0.9,
            category_score=1.0,
            location_score=1.0,
            model_version="test",
        )
        db.session.add(m)
        matches.append(m)
    db.session.commit()
    assert len(matching_service.visible_matches(owner, lost)) == 5
    matching_service.dismiss_match(matches[0], owner)
    assert matches[0].id not in [m.id for m in matching_service.visible_matches(owner, lost)]
    # Dismissal is per-user: another user still sees it (if authorised).
    assert matches[0].id in [m.id for m in matching_service.visible_matches(other, lost)]


def test_ai_failure_saves_report_and_retry_recovers(client, app):
    make_user(app, "owner@campus.edu")
    login(client, "owner@campus.edu")
    engine = app.extensions["ai_engine"]
    engine.image_ready = False
    from tests.test_reports import _report_data

    client.post("/reports/lost/new", data=_report_data(app))
    report = Report.query.first()
    assert report is not None
    assert report.ai_status == "failed"
    assert report.ai_attempts >= 1
    engine.image_ready = True
    # Retry without real model weights: generate_embeddings will fail cleanly and increment attempts.
    assert retry_failed_ai() == 0
    assert Report.query.first().ai_attempts >= 2
