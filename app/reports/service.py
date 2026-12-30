"""Report creation, editing, withdrawal, search and dashboard aggregates."""

from __future__ import annotations

import hashlib
import logging
import secrets
from datetime import timedelta
from pathlib import Path

from flask import current_app, session

from app.extensions import db
from app.matching import service as matching_service
from app.models import (
    ACTIVE_CLAIM_STATUSES,
    OPEN_REPORT_STATUSES,
    Category,
    Claim,
    Location,
    Match,
    Report,
    ReportImage,
    RewardPoint,
    StatusHistory,
    User,
    utcnow,
)
from app.services.lifecycle import change_report_status
from app.services.uploads import UploadValidationError, save_item_image

logger = logging.getLogger(__name__)


class ReportError(ValueError):
    """User-facing reporting error."""


class DuplicateSubmissionError(ReportError):
    """Raised when the same form token is submitted twice (FR-16)."""


def new_form_token() -> str:
    return secrets.token_hex(16)


def is_form_token_used(token: str) -> bool:
    if not token or len(token) < 16:
        return True
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    return digest in set(session.get("used_form_tokens", []))


def consume_form_token(token: str) -> bool:
    """Single-use idempotency token stored in the signed server session."""
    if is_form_token_used(token):
        return False
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    used = set(session.get("used_form_tokens", []))
    used.add(digest)
    # Keep the list bounded to the latest 30 submissions.
    session["used_form_tokens"] = list(used)[-30:]
    return True


def store_pending_upload(file_storage) -> str:
    """Hold an upload between duplicate warning and student confirmation."""
    token = secrets.token_hex(16)
    folder = Path(current_app.config["TEMP_UPLOAD_DIR"])
    folder.mkdir(parents=True, exist_ok=True)
    data = file_storage.read(current_app.config["MAX_IMAGE_BYTES"] + 1)
    (folder / f"{token}.bin").write_bytes(data)
    return token


def load_pending_upload(token: str):
    from werkzeug.datastructures import FileStorage
    from io import BytesIO

    if not token or len(token) != 32 or not all(c in "0123456789abcdef" for c in token):
        return None
    path = Path(current_app.config["TEMP_UPLOAD_DIR"]) / f"{token}.bin"
    if not path.is_file():
        return None
    return FileStorage(stream=BytesIO(path.read_bytes()), filename=f"pending{token[:6]}.jpg")


def delete_pending_upload(token: str) -> None:
    if token and len(token) == 32 and all(c in "0123456789abcdef" for c in token):
        path = Path(current_app.config["TEMP_UPLOAD_DIR"]) / f"{token}.bin"
        path.unlink(missing_ok=True)


def generate_reference(report_type: str) -> str:
    prefix = "L" if report_type == "lost" else "F"
    year = utcnow().year
    while True:
        ref = f"{prefix}-{year}-{secrets.token_hex(3).upper()}"
        if not Report.query.filter_by(reference=ref).first():
            return ref


def _validate_lookups(category_id: int, location_id: int) -> tuple[Category, Location]:
    category = db.session.get(Category, category_id)
    location = db.session.get(Location, location_id)
    if not category or not category.is_active:
        raise ReportError("Please choose an active category.")
    if not location or not location.is_active:
        raise ReportError("Please choose an active campus location.")
    return category, location


def create_report(
    user: User,
    data: dict,
    photo_storage=None,
    *,
    form_token: str | None = None,
    duplicate_confirmed: bool = False,
    pending_upload_token: str | None = None,
) -> tuple[Report, list[Report]]:
    """Create a report, save it even if AI fails, and return (report, duplicates)."""
    if form_token and is_form_token_used(form_token):
        raise DuplicateSubmissionError("This form has already been submitted.")

    report_type = data["type"]
    category, location = _validate_lookups(int(data["category_id"]), int(data["location_id"]))
    if report_type == "found":
        if not (data.get("holding_place") or "").strip():
            raise ReportError("A current holding location is required for a found item.")
        if photo_storage is None and pending_upload_token:
            photo_storage = load_pending_upload(pending_upload_token)

    duplicates: list[Report] = []
    if not duplicate_confirmed:
        duplicates = [
            dup for dup, _ in matching_service.find_duplicate_candidates(
                data["title"], data["description"], report_type
            )
        ]
        if duplicates:
            # Preserve the upload for the confirmation step (FR-19).
            upload_token = store_pending_upload(photo_storage) if photo_storage else None
            raise DuplicateWarning(duplicates, upload_token)

    if form_token and not consume_form_token(form_token):
        raise DuplicateSubmissionError("This form has already been submitted.")

    if photo_storage and photo_storage.filename:
        try:
            stored = save_item_image(
                photo_storage,
                is_public=category.name not in current_app.config["SENSITIVE_CATEGORIES"],
            )
        except UploadValidationError as exc:
            raise ReportError(str(exc)) from exc
    else:
        stored = None

    report = Report(
        reference=generate_reference(report_type),
        user_id=user.id,
        type=report_type,
        status="Lost" if report_type == "lost" else "Found",
        title=data["title"].strip(),
        description=data["description"].strip(),
        category_id=category.id,
        location_id=location.id,
        event_date=data["event_date"],
        holding_place=(data.get("holding_place") or "").strip() or None,
        private_details=(data.get("private_details") or "").strip() or None,
        photo_hidden=category.name in current_app.config["SENSITIVE_CATEGORIES"],
        expires_at=utcnow() + timedelta(days=int(current_app.config["REPORT_EXPIRY_DAYS"])),
        ai_status="pending",
    )
    db.session.add(report)
    db.session.flush()

    if stored:
        db.session.add(
            ReportImage(
                report_id=report.id,
                file_path=stored.relative_path,
                original_name=stored.original_name,
                mime_type=stored.mime_type,
                is_public=stored.is_public,
            )
        )
    if duplicates:
        report.duplicate_of_id = duplicates[0].id
    db.session.add(StatusHistory(report_id=report.id, old_status=None, new_status=report.status, actor_id=user.id))
    db.session.commit()
    delete_pending_upload(pending_upload_token or "")

    # FR-32: AI failure must never prevent saving the report; retry via scheduled task.
    try:
        matching_service.process_report(report)
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        report = db.session.get(Report, report.id)
        report.ai_status = "failed"
        report.ai_error = f"{type(exc).__name__}: {exc}"[:500]
        report.ai_attempts = (report.ai_attempts or 0) + 1
        db.session.commit()
        logger.warning("AI processing deferred for report %s: %s", report.reference, exc)

    return report, duplicates


class DuplicateWarning(ReportError):
    """Raised when a new report closely resembles an existing same-type report."""

    def __init__(self, duplicates: list[Report], upload_token: str | None):
        super().__init__("A similar report already exists.")
        self.duplicates = duplicates
        self.upload_token = upload_token


def can_edit_report(report: Report) -> bool:
    """FR-18: no active claim may exist on a found report while editing/withdrawing."""
    if report.status in ("Verified", "Returned", "Closed"):
        return False
    return not Claim.query.filter(
        Claim.found_report_id == report.id,
        Claim.status.in_(ACTIVE_CLAIM_STATUSES),
    ).first()


def edit_report(report: Report, data: dict, photo_storage=None, actor_id: int | None = None) -> None:
    """Edit report content and regenerate embeddings when content changes (FR-25)."""
    category, location = _validate_lookups(int(data["category_id"]), int(data["location_id"]))
    changed = False
    for field in ("title", "description", "private_details", "holding_place"):
        new_value = (data.get(field) or "").strip() or None
        if getattr(report, field) != new_value:
            setattr(report, field, new_value)
            changed = True
    if report.category_id != category.id or report.location_id != location.id or report.event_date != data["event_date"]:
        report.category_id = category.id
        report.location_id = location.id
        report.event_date = data["event_date"]
        changed = True
    report.photo_hidden = category.name in current_app.config["SENSITIVE_CATEGORIES"]

    if photo_storage and photo_storage.filename:
        try:
            stored = save_item_image(photo_storage, is_public=not report.photo_hidden)
        except UploadValidationError as exc:
            raise ReportError(str(exc)) from exc
        db.session.add(
            ReportImage(
                report_id=report.id,
                file_path=stored.relative_path,
                original_name=stored.original_name,
                mime_type=stored.mime_type,
                is_public=stored.is_public,
            )
        )
        changed = True

    if changed:
        report.ai_status = "pending"
        db.session.commit()
        try:
            matching_service.process_report(report, notify_matches=False)
            db.session.commit()
        except Exception as exc:
            db.session.rollback()
            fresh = db.session.get(Report, report.id)
            fresh.ai_status = "failed"
            fresh.ai_error = f"{type(exc).__name__}: {exc}"[:500]
            fresh.ai_attempts += 1
            db.session.commit()
            logger.warning("AI re-index deferred for report %s: %s", fresh.reference, exc)


def withdraw_report(report: Report, reason: str, actor_id: int | None = None) -> None:
    """Withdrawal closes the report without deleting history (BR-07, FR-18)."""
    if not can_edit_report(report):
        raise ReportError("This report cannot be withdrawn while a claim is active or after closure.")
    report.is_withdrawn = True
    report.withdrawal_reason = reason.strip()
    change_report_status(report, "Closed", actor_id=actor_id, reason=f"Withdrawn: {reason.strip()}")
    db.session.commit()


def search_reports(filters: dict, page: int = 1, per_page: int = 12):
    """Combined keyword, type, category, location, date, status filter + sort + pagination."""
    query = Report.query
    keyword = (filters.get("q") or "").strip()
    if keyword:
        like = f"%{keyword}%"
        query = query.filter(db.or_(Report.title.ilike(like), Report.description.ilike(like), Report.reference.ilike(like)))
    if filters.get("type"):
        query = query.filter(Report.type == filters["type"])
    if filters.get("category_id"):
        query = query.filter(Report.category_id == int(filters["category_id"]))
    if filters.get("location_id"):
        query = query.filter(Report.location_id == int(filters["location_id"]))
    if filters.get("date_from"):
        query = query.filter(Report.event_date >= filters["date_from"])
    if filters.get("date_to"):
        query = query.filter(Report.event_date <= filters["date_to"])
    if filters.get("status"):
        query = query.filter(Report.status == filters["status"])
    order = Report.created_at.asc() if filters.get("sort") == "oldest" else Report.created_at.desc()
    return query.order_by(order, Report.id.desc()).paginate(page=page, per_page=per_page, error_out=False)


def student_dashboard(user: User) -> dict:
    """All dashboard values come from real database queries (SRS §11)."""
    my_reports = Report.query.filter_by(user_id=user.id).all()
    lost = [r for r in my_reports if r.type == "lost"]
    found = [r for r in my_reports if r.type == "found"]
    matches = []
    for report in my_reports:
        if report.is_open:
            matches.extend(matching_service.visible_matches(user, report))
    matches.sort(key=lambda m: m.score, reverse=True)
    claims = Claim.query.filter_by(claimant_id=user.id).order_by(Claim.created_at.desc()).all()
    pending_claims = [c for c in claims if c.status in ACTIVE_CLAIM_STATUSES]
    returned = [r for r in my_reports if r.status == "Returned"]
    points = db.session.query(db.func.coalesce(db.func.sum(RewardPoint.points), 0)).filter(
        RewardPoint.user_id == user.id
    ).scalar()
    return {
        "my_reports": my_reports,
        "lost_reports": lost,
        "found_reports": found,
        "matches": matches[:5],
        "match_count": len(matches),
        "top_score": matches[0].score if matches else None,
        "claims": claims,
        "pending_claims": pending_claims,
        "returned_count": len(returned),
        "reward_points": int(points or 0),
    }


def public_home_stats() -> dict:
    """Real database totals for the public landing strip (never hardcoded)."""
    returned = Report.query.filter_by(status="Returned").count()
    total = Report.query.count()
    recovery_rate = round((returned / total) * 100, 1) if total else 0.0
    return {
        "total_reports": total,
        "returned_items": returned,
        "active_matches": Match.query.filter(Match.score >= float(current_app.config["MATCH_THRESHOLD"])).count(),
        "recovery_rate": recovery_rate,
    }
