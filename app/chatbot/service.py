"""Guided natural-language search over PUBLIC report data only (FR-61..63).

The chatbot is strictly read-only: it cannot reveal private identifying details,
claim answers/proof or user contact details, and it can never approve claims.
"""

from __future__ import annotations

import re

from flask import current_app, url_for

from app.ai.scoring import cosine_similarity
from app.extensions import db
from app.matching.service import _vector
from app.models import OPEN_REPORT_STATUSES, Category, Location, Report, utcnow

STOPWORDS = frozenset(
    "a an the is are was were i my me lost found looking for search find item please can you "
    "help me some something anywhere campus near at in on of to with and or it this that".split()
)
FORBIDDEN_PATTERNS = re.compile(
    r"\b(approve|reject|claim decision|private details|verification answer|password|"
    r"student id|email address|proof file|personal information|who found|owner name)\b",
    re.IGNORECASE,
)
BROAD_TERMS = frozenset("lost found item items something help search campus".split())


def parse_query(text: str, categories: list[Category], locations: list[Location]) -> dict:
    lowered = (text or "").lower()
    report_type = None
    if re.search(r"\blost\b|\bmissing\b", lowered):
        report_type = "lost"
    elif re.search(r"\bfound\b", lowered):
        report_type = "found"
    matched_categories = [c.name for c in categories if c.name.lower() in lowered]
    matched_locations = [l.name for l in locations if l.name.lower() in lowered]
    tokens = [t for t in re.findall(r"[a-z0-9]+", lowered) if len(t) > 2 and t not in STOPWORDS]
    return {
        "report_type": report_type,
        "categories": matched_categories,
        "locations": matched_locations,
        "tokens": tokens,
    }


def _public_dict(report: Report, score: float | None = None) -> dict:
    """Whitelist of public fields only — never serialise private_details or owner data."""
    item = {
        "id": report.id,
        "reference": report.reference,
        "title": report.title,
        "type": report.type,
        "status": report.status,
        "category": report.category.name,
        "location": report.location.name,
        "date": report.event_date.strftime("%d %b %Y"),
        "description": report.description[:280],
        "detail_url": f"/items/{report.id}",
        "claim_url": f"/items/{report.id}/claim" if report.claimable else None,
    }
    try:
        item["detail_url"] = url_for("reports.item_detail", report_id=report.id)
        if item["claim_url"]:
            item["claim_url"] = url_for("claims.new_claim", report_id=report.id)
    except RuntimeError:
        pass  # Service called outside a request context.
    if score is not None:
        item["score"] = round(float(score), 3)
    return item


def search_public(text: str) -> dict:
    """Return {'reply': str, 'items': [public item dicts]}."""
    query = (text or "").strip()
    if not query:
        return {"reply": "Tell me what you lost or found, or mention a category or campus location.", "items": []}
    if FORBIDDEN_PATTERNS.search(query):
        return {
            "reply": (
                "I can only help search public lost and found reports. I never reveal private details, "
                "claim answers or personal information, and only an administrator can decide ownership."
            ),
            "items": [],
        }

    categories = Category.query.filter_by(is_active=True).all()
    locations = Location.query.filter_by(is_active=True).all()
    parsed = parse_query(query, categories, locations)
    meaningful = [t for t in parsed["tokens"] if t not in BROAD_TERMS]
    if not meaningful and not parsed["categories"] and not parsed["locations"]:
        return {
            "reply": "Could you narrow that down? Please mention a category (e.g. Electronics, Keys) or a campus location (e.g. Library, Canteen).",
            "items": [],
        }

    q = Report.query.filter(
        Report.status.in_(OPEN_REPORT_STATUSES),
        Report.is_withdrawn.is_(False),
        Report.archived_at.is_(None),
        Report.expires_at > utcnow(),
    )
    if parsed["report_type"]:
        q = q.filter(Report.type == parsed["report_type"])
    if parsed["categories"]:
        q = q.filter(Report.category_id.in_([c.id for c in categories if c.name in parsed["categories"]]))
    if parsed["locations"]:
        q = q.filter(Report.location_id.in_([l.id for l in locations if l.name in parsed["locations"]]))
    candidates = q.order_by(Report.created_at.desc()).limit(300).all()
    if not candidates:
        return {"reply": "No open public reports match that description right now.", "items": []}

    # Genuine semantic ranking with the already-loaded Sentence Transformer.
    engine = current_app.extensions["ai_engine"]
    scored = []
    if engine.text_ready:
        try:
            query_vector = engine.embed_text(query, "")
            for report in candidates:
                vec = _vector(report, "text", engine.text_version)
                sem = cosine_similarity(query_vector, vec) if vec else 0.0
                text = f"{report.title} {report.description}".lower()
                lexical = sum(1 for token in meaningful if token in text) / max(len(meaningful), 1)
                bonus = 0.05 if report.category.name in parsed["categories"] else 0.0
                bonus += 0.05 if report.location.name in parsed["locations"] else 0.0
                scored.append((0.7 * sem + 0.3 * lexical + bonus, report))
        except Exception:
            scored = [(0.0, r) for r in candidates]
    else:
        scored = [
            (sum(1 for token in meaningful if token in f"{r.title} {r.description}".lower()), r)
            for r in candidates
        ]
    scored.sort(key=lambda pair: pair[0], reverse=True)
    top = [(score, r) for score, r in scored[:5] if score > 0]
    items = [_public_dict(report, score) for score, report in top]
    if not items:
        return {"reply": "I couldn't find a confident public match. Try a category or campus location.", "items": []}
    reply = f"I found {len(items)} public report{'s' if len(items) != 1 else ''} that may be relevant (AI suggestions only, not proof of ownership):"
    return {"reply": reply, "items": items}
