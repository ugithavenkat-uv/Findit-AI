"""Genuine AI indexing, weighted scoring, eligibility, notifications and dismissals.

SRS §7: MobileNetV2 1280-D + all-MiniLM-L6-v2 384-D embeddings, cosine
similarity, configurable weighted score, top 5, version-checked vectors.
"""

from __future__ import annotations

import logging
from datetime import timedelta

from flask import current_app

from app.ai.scoring import category_similarity, cosine_similarity, location_similarity, weighted_score
from app.extensions import db
from app.models import (
    ACTIVE_CLAIM_STATUSES,
    OPEN_REPORT_STATUSES,
    Embedding,
    Match,
    MatchDismissal,
    Report,
    StatusHistory,
    utcnow,
)
from app.notifications.service import absolute_link, notify
from app.services.lifecycle import change_report_status
from app.services.uploads import resolve_stored_file

logger = logging.getLogger(__name__)


class MatchingUnavailable(RuntimeError):
    """Raised when AI models are unavailable; reports remain saved for retry."""


def _engine():
    return current_app.extensions["ai_engine"]


def _vector(report: Report, kind: str, version: str) -> bytes | None:
    row = Embedding.query.filter_by(report_id=report.id, kind=kind, model_version=version).first()
    return row.vector if row else None


def _upsert_embedding(report: Report, kind: str, version: str, vector) -> None:
    row = Embedding.query.filter_by(report_id=report.id, kind=kind, model_version=version).first()
    if row is None:
        row = Embedding(report_id=report.id, kind=kind, model_version=version)
        db.session.add(row)
    row.vector = vector.astype("float32").tobytes()


def invalidate_stale_embeddings(report: Report, engine) -> None:
    """Remove embeddings produced by older model versions (SRS §7.4)."""
    for row in list(report.embeddings):
        expected = engine.image_version if row.kind == "image" else engine.text_version
        if row.model_version != expected:
            db.session.delete(row)


def generate_embeddings(report: Report, engine=None) -> bool:
    """Create and store image + text embeddings. Returns True when both are ready."""
    engine = engine or _engine()
    if not engine.matching_ready:
        raise MatchingUnavailable(engine.load_error or "AI models are not loaded")
    invalidate_stale_embeddings(report, engine)
    db.session.flush()

    text_vec = engine.embed_text(report.title, report.description)
    _upsert_embedding(report, "text", engine.text_version, text_vec)

    image_vec = None
    if report.images:
        image = report.images[0]
        path = resolve_stored_file(image.file_path)
        if path is None:
            raise MatchingUnavailable("Stored report image could not be read")
        image_vec = engine.embed_image(path)
        _upsert_embedding(report, "image", engine.image_version, image_vec)

    report.ai_status = "ready"
    report.ai_error = None
    db.session.flush()
    return True


def eligible_candidates(source: Report) -> list[Report]:
    """Opposite-type, open, non-withdrawn, non-expired reports with date tolerance."""
    opposite = "found" if source.type == "lost" else "lost"
    query = Report.query.filter(
        Report.type == opposite,
        Report.status.in_(OPEN_REPORT_STATUSES),
        Report.is_withdrawn.is_(False),
        Report.archived_at.is_(None),
        Report.expires_at > utcnow(),
        Report.id != source.id,
    )
    if source.type == "lost":
        # Found date should not precede the lost date by more than one day.
        query = query.filter(Report.event_date >= source.event_date - timedelta(days=current_app.config["MATCH_DATE_TOLERANCE_DAYS"]))
    else:
        query = query.filter(Report.event_date <= source.event_date + timedelta(days=current_app.config["MATCH_DATE_TOLERANCE_DAYS"]))
    return query.all()


def score_pair(lost: Report, found: Report, engine=None) -> dict | None:
    """Compute the weighted score for one lost/found pair, or None if vectors are missing."""
    engine = engine or _engine()
    lt = _vector(lost, "text", engine.text_version)
    ft = _vector(found, "text", engine.text_version)
    li = _vector(lost, "image", engine.image_version)
    fi = _vector(found, "image", engine.image_version)
    if lt is None or ft is None:
        return None
    image_sim = cosine_similarity(li, fi) if (li is not None and fi is not None) else None
    text_sim = cosine_similarity(lt, ft)
    cat_sim = category_similarity(lost.category.name, found.category.name)
    loc_sim = location_similarity(lost.location.name, found.location.name)
    score = weighted_score(
        image_sim=image_sim,
        text_sim=text_sim,
        category_sim=cat_sim,
        location_sim=loc_sim,
        weights=engine.weights,
    )
    return {
        "score": score,
        "image_score": image_sim,
        "text_score": text_sim,
        "category_score": cat_sim,
        "location_score": loc_sim,
        "model_version": f"{engine.image_version}|{engine.text_version}",
    }


def _upsert_match(lost: Report, found: Report, result: dict) -> Match | None:
    threshold = float(current_app.config["MATCH_THRESHOLD"])
    existing = Match.query.filter_by(lost_report_id=lost.id, found_report_id=found.id).first()
    if result["score"] < threshold:
        if existing:
            db.session.delete(existing)
        return None
    if existing is None:
        existing = Match(lost_report_id=lost.id, found_report_id=found.id)
        db.session.add(existing)
    for key in ("score", "image_score", "text_score", "category_score", "location_score", "model_version"):
        setattr(existing, key, result[key])
    return existing


def recompute_open_status(reports: list[Report]) -> None:
    """Apply SRS §6.3 transitions between Lost/Found and Matched."""
    for report in reports:
        if report.status not in OPEN_REPORT_STATUSES or report.is_withdrawn or report.expires_at <= utcnow():
            continue
        active_claim = any(c.status in ACTIVE_CLAIM_STATUSES for c in report.claims)
        if active_claim:
            change_report_status(report, "Claim Pending", reason="An ownership claim is awaiting review")
            continue
        has_match = any(
            m.score >= float(current_app.config["MATCH_THRESHOLD"])
            and (m.lost_report if m.lost_report_id == report.id else m.found_report).is_open
            for m in (report.matches_as_lost if report.type == "lost" else report.matches_as_found)
        )
        base_status = "Lost" if report.type == "lost" else "Found"
        change_report_status(report, "Matched" if has_match else base_status, reason="Updated from AI matching results")


def process_report(report: Report, *, notify_matches: bool = True) -> list[Match]:
    """Generate embeddings, score eligible opposite-type reports, save matches and notify.

    Raises MatchingUnavailable on AI failure so the caller can keep the report
    saved with ai_status='failed' (FR-32).
    """
    engine = _engine()
    generate_embeddings(report, engine)
    created: list[Match] = []
    affected = [report]

    for candidate in eligible_candidates(report):
        # Ensure every eligible candidate is indexed with the current model versions.
        if (
            _vector(candidate, "text", engine.text_version) is None
            or (candidate.images and _vector(candidate, "image", engine.image_version) is None)
        ):
            try:
                generate_embeddings(candidate, engine)
            except Exception as exc:
                logger.warning("Could not index candidate report %s: %s", candidate.reference, exc)
                continue
        lost, found = (report, candidate) if report.type == "lost" else (candidate, report)
        result = score_pair(lost, found, engine)
        if result is None:
            continue
        match = _upsert_match(lost, found, result)
        if match:
            created.append(match)
            affected.extend([lost, found])

    recompute_open_status(list({r.id: r for r in affected}.values()))
    db.session.flush()

    if notify_matches and report.type == "found":
        # FR-30 / Appendix A: notify owners of matching lost reports.
        for match in created:
            owner = match.lost_report.owner
            link = absolute_link("matching.index")
            notify(
                owner,
                "match",
                f"New AI match for {match.lost_report.reference} ({match.score:.0%})",
                "A newly reported found item may match your lost report. "
                "This is only a suggestion, not proof of ownership. Review it in AI Matches.",
                link=link,
            )
    elif notify_matches and report.type == "lost":
        for match in created:
            link = absolute_link("matching.index")
            notify(
                report.owner,
                "match",
                f"New AI match for {report.reference} ({match.score:.0%})",
                "A found item may match your lost report. "
                "This is only a suggestion, not proof of ownership. Review it in AI Matches.",
                link=link,
            )
    return created


def visible_matches(user, report: Report, limit: int | None = None) -> list[Match]:
    """Top qualifying matches for a report owner, excluding dismissed pairs (FR-28, FR-31)."""
    if report.type not in ("lost", "found"):
        return []
    limit = limit or int(current_app.config["MAX_MATCHES_DISPLAY"])
    query = Match.query.filter(
        db.or_(Match.lost_report_id == report.id, Match.found_report_id == report.id),
        Match.score >= float(current_app.config["MATCH_THRESHOLD"]),
    ).order_by(Match.score.desc(), Match.created_at.desc())
    results = []
    for match in query:
        other = match.found_report if match.lost_report_id == report.id else match.lost_report
        if not other.is_open:
            continue
        if match.dismissed_by(user.id):
            continue
        results.append(match)
        if len(results) >= limit:
            break
    return results


def all_visible_matches_for_user(user, limit_per_report: int | None = None) -> list[tuple[Report, list[Match]]]:
    """Grouped matches for all open reports owned by a student."""
    reports = (
        Report.query.filter_by(user_id=user.id, is_withdrawn=False)
        .filter(Report.status.in_(OPEN_REPORT_STATUSES))
        .order_by(Report.created_at.desc())
        .all()
    )
    return [(r, visible_matches(user, r, limit_per_report)) for r in reports if visible_matches(user, r, limit_per_report)]


def dismiss_match(match: Match, user) -> None:
    """Per-user 'Not my item' dismissal (FR-31, §7.2)."""
    if not MatchDismissal.query.filter_by(match_id=match.id, user_id=user.id).first():
        db.session.add(MatchDismissal(match_id=match.id, user_id=user.id))
        db.session.commit()


def find_duplicate_candidates(title: str, description: str, report_type: str, exclude_id: int | None = None) -> list[tuple[Report, float]]:
    """Text-embedding similarity against existing reports of the same type (FR-19, FR-56)."""
    engine = _engine()
    if not engine.text_ready:
        return []
    query_vec = engine.embed_text(title, description)
    rows = (
        Report.query.filter(Report.type == report_type, Report.status.in_(OPEN_REPORT_STATUSES))
        .filter(Report.is_withdrawn.is_(False))
        .all()
    )
    threshold = float(current_app.config["DUPLICATE_THRESHOLD"])
    duplicates: list[tuple[Report, float]] = []
    for report in rows:
        if report.id == exclude_id:
            continue
        vec = _vector(report, "text", engine.text_version)
        if vec is None:
            continue
        sim = cosine_similarity(query_vec, vec)
        if sim >= threshold:
            duplicates.append((report, sim))
    return sorted(duplicates, key=lambda item: item[1], reverse=True)


def admin_duplicate_pairs() -> list[tuple[Report, Report, float]]:
    """List same-type open report pairs with near-identical text (FR-56)."""
    engine = _engine()
    if not engine.text_ready:
        return []
    threshold = float(current_app.config["DUPLICATE_THRESHOLD"])
    reports = Report.query.filter(Report.status.in_(OPEN_REPORT_STATUSES), Report.is_withdrawn.is_(False)).all()
    vectors = {}
    for report in reports:
        vec = _vector(report, "text", engine.text_version)
        if vec:
            vectors[report.id] = vec
    pairs = []
    for i, a in enumerate(reports):
        if a.id not in vectors:
            continue
        for b in reports[i + 1 :]:
            if a.type != b.type or b.id not in vectors:
                continue
            sim = cosine_similarity(vectors[a.id], vectors[b.id])
            if sim >= threshold:
                pairs.append((a, b, sim))
    return sorted(pairs, key=lambda item: item[2], reverse=True)[:50]
