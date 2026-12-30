"""Normalized SQLite data model for FindIt AI (SRS section 8).

All timestamps are stored as naive UTC datetimes so SQLite comparisons and
Python datetime objects behave consistently on Windows and Linux.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from flask_login import UserMixin
from sqlalchemy import CheckConstraint, Index, LargeBinary, event, text

from app.extensions import db


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


REPORT_STATUSES = (
    "Lost",
    "Found",
    "Matched",
    "Claim Pending",
    "Verified",
    "Returned",
    "Closed",
)
OPEN_REPORT_STATUSES = ("Lost", "Found", "Matched")
CLAIM_STATUSES = ("Pending", "Info Requested", "Approved", "Rejected", "Withdrawn", "Closed")
ACTIVE_CLAIM_STATUSES = ("Pending", "Info Requested")
REPORT_TYPES = ("lost", "found")


class TimestampMixin:
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)


class User(UserMixin, TimestampMixin, db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(255), nullable=False, unique=True, index=True)
    student_id = db.Column(db.String(50), unique=True, nullable=True)
    department = db.Column(db.String(120), nullable=True)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False, default="student")
    is_active = db.Column(db.Boolean, nullable=False, default=True)

    # Brute-force protection (FR-06) and time-limited password reset (FR-07).
    failed_logins = db.Column(db.Integer, nullable=False, default=0)
    locked_until = db.Column(db.DateTime, nullable=True)
    reset_token_hash = db.Column(db.String(64), nullable=True)
    reset_token_expires = db.Column(db.DateTime, nullable=True)

    __table_args__ = (CheckConstraint("role IN ('student', 'admin')", name="ck_users_role"),)

    reports = db.relationship("Report", back_populates="owner", lazy="dynamic")
    claims = db.relationship("Claim", back_populates="claimant", foreign_keys="Claim.claimant_id", lazy="dynamic")
    notifications = db.relationship("Notification", back_populates="user", lazy="dynamic")

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


class Category(TimestampMixin, db.Model):
    __tablename__ = "categories"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False, unique=True)
    is_active = db.Column(db.Boolean, nullable=False, default=True)


class Location(TimestampMixin, db.Model):
    __tablename__ = "locations"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False, unique=True)
    is_active = db.Column(db.Boolean, nullable=False, default=True)


class Report(TimestampMixin, db.Model):
    __tablename__ = "reports"

    id = db.Column(db.Integer, primary_key=True)
    reference = db.Column(db.String(32), nullable=False, unique=True, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    type = db.Column(db.String(10), nullable=False)
    status = db.Column(db.String(20), nullable=False)
    title = db.Column(db.String(160), nullable=False)
    description = db.Column(db.Text, nullable=False)
    category_id = db.Column(db.Integer, db.ForeignKey("categories.id", ondelete="RESTRICT"), nullable=False)
    location_id = db.Column(db.Integer, db.ForeignKey("locations.id", ondelete="RESTRICT"), nullable=False)
    event_date = db.Column(db.Date, nullable=False)
    holding_place = db.Column(db.String(200), nullable=True)
    private_details = db.Column(db.Text, nullable=True)
    photo_hidden = db.Column(db.Boolean, nullable=False, default=False)
    is_withdrawn = db.Column(db.Boolean, nullable=False, default=False)
    withdrawal_reason = db.Column(db.Text, nullable=True)
    expires_at = db.Column(db.DateTime, nullable=False)
    archived_at = db.Column(db.DateTime, nullable=True)
    ai_status = db.Column(db.String(20), nullable=False, default="pending")
    ai_error = db.Column(db.Text, nullable=True)
    ai_attempts = db.Column(db.Integer, nullable=False, default=0)
    duplicate_of_id = db.Column(db.Integer, db.ForeignKey("reports.id", ondelete="SET NULL"), nullable=True)
    expiry_reminded_at = db.Column(db.DateTime, nullable=True)

    __table_args__ = (
        CheckConstraint("type IN ('lost', 'found')", name="ck_reports_type"),
        CheckConstraint(
            "status IN ('Lost', 'Found', 'Matched', 'Claim Pending', 'Verified', 'Returned', 'Closed')",
            name="ck_reports_status",
        ),
        CheckConstraint("ai_status IN ('pending', 'ready', 'failed')", name="ck_reports_ai_status"),
    )

    owner = db.relationship("User", back_populates="reports")
    category = db.relationship("Category")
    location = db.relationship("Location")
    images = db.relationship("ReportImage", back_populates="report", cascade="all, delete-orphan")
    embeddings = db.relationship("Embedding", back_populates="report", cascade="all, delete-orphan")
    matches_as_lost = db.relationship(
        "Match", back_populates="lost_report", foreign_keys="Match.lost_report_id", cascade="all, delete-orphan"
    )
    matches_as_found = db.relationship(
        "Match", back_populates="found_report", foreign_keys="Match.found_report_id", cascade="all, delete-orphan"
    )
    claims = db.relationship("Claim", back_populates="found_report", foreign_keys="Claim.found_report_id")
    status_history = db.relationship("StatusHistory", back_populates="report", cascade="all, delete-orphan")

    @property
    def public_image(self) -> Optional["ReportImage"]:
        """Only non-sensitive, admin-approved public images are ever shown publicly."""
        if self.photo_hidden:
            return None
        for image in self.images:
            if image.is_public:
                return image
        return None

    @property
    def is_open(self) -> bool:
        return self.status in OPEN_REPORT_STATUSES and not self.is_withdrawn and self.archived_at is None

    @property
    def claimable(self) -> bool:
        """Found items eligible for ownership claims (UC-06: Found, Matched, Claim Pending)."""
        return (
            self.type == "found"
            and self.status in ("Found", "Matched", "Claim Pending")
            and not self.is_withdrawn
            and self.archived_at is None
            and not self.is_expired
        )

    @property
    def is_expired(self) -> bool:
        return self.expires_at is not None and self.expires_at <= utcnow()


class ReportImage(TimestampMixin, db.Model):
    __tablename__ = "report_images"

    id = db.Column(db.Integer, primary_key=True)
    report_id = db.Column(db.Integer, db.ForeignKey("reports.id", ondelete="CASCADE"), nullable=False)
    file_path = db.Column(db.String(255), nullable=False)  # relative to UPLOAD_ROOT
    original_name = db.Column(db.String(255), nullable=False)
    mime_type = db.Column(db.String(80), nullable=False)
    is_public = db.Column(db.Boolean, nullable=False, default=True)

    report = db.relationship("Report", back_populates="images")


class Embedding(TimestampMixin, db.Model):
    __tablename__ = "embeddings"

    id = db.Column(db.Integer, primary_key=True)
    report_id = db.Column(db.Integer, db.ForeignKey("reports.id", ondelete="CASCADE"), nullable=False)
    kind = db.Column(db.String(10), nullable=False)  # 'image' or 'text'
    model_version = db.Column(db.String(120), nullable=False)
    vector = db.Column(LargeBinary, nullable=False)  # float32 little-endian bytes

    __table_args__ = (
        db.UniqueConstraint("report_id", "kind", "model_version", name="uq_embedding_model"),
        CheckConstraint("kind IN ('image', 'text')", name="ck_embedding_kind"),
    )

    report = db.relationship("Report", back_populates="embeddings")


class Match(TimestampMixin, db.Model):
    __tablename__ = "matches"

    id = db.Column(db.Integer, primary_key=True)
    lost_report_id = db.Column(db.Integer, db.ForeignKey("reports.id", ondelete="CASCADE"), nullable=False)
    found_report_id = db.Column(db.Integer, db.ForeignKey("reports.id", ondelete="CASCADE"), nullable=False)
    score = db.Column(db.Float, nullable=False)
    image_score = db.Column(db.Float, nullable=True)
    text_score = db.Column(db.Float, nullable=False)
    category_score = db.Column(db.Float, nullable=False)
    location_score = db.Column(db.Float, nullable=False)
    model_version = db.Column(db.String(120), nullable=False)
    is_dismissed = db.Column(db.Boolean, nullable=False, default=False)

    __table_args__ = (
        db.UniqueConstraint("lost_report_id", "found_report_id", name="uq_match_pair"),
        CheckConstraint("score >= 0 AND score <= 1", name="ck_match_score"),
    )

    lost_report = db.relationship("Report", back_populates="matches_as_lost", foreign_keys=[lost_report_id])
    found_report = db.relationship("Report", back_populates="matches_as_found", foreign_keys=[found_report_id])
    dismissals = db.relationship("MatchDismissal", back_populates="match", cascade="all, delete-orphan")

    def dismissed_by(self, user_id: int) -> bool:
        return self.is_dismissed or any(d.user_id == user_id for d in self.dismissals)


class MatchDismissal(TimestampMixin, db.Model):
    """Per-user dismissal so 'Not my item' only hides a pair from that student (FR-31)."""

    __tablename__ = "match_dismissals"

    id = db.Column(db.Integer, primary_key=True)
    match_id = db.Column(db.Integer, db.ForeignKey("matches.id", ondelete="CASCADE"), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False)

    __table_args__ = (db.UniqueConstraint("match_id", "user_id", name="uq_match_dismissal"),)

    match = db.relationship("Match", back_populates="dismissals")
    user = db.relationship("User")


class Claim(TimestampMixin, db.Model):
    __tablename__ = "claims"

    id = db.Column(db.Integer, primary_key=True)
    reference = db.Column(db.String(32), nullable=False, unique=True, index=True)
    found_report_id = db.Column(db.Integer, db.ForeignKey("reports.id", ondelete="RESTRICT"), nullable=False)
    claimant_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    lost_report_id = db.Column(db.Integer, db.ForeignKey("reports.id", ondelete="SET NULL"), nullable=True)
    status = db.Column(db.String(20), nullable=False, default="Pending")
    declaration = db.Column(db.Boolean, nullable=False, default=False)
    decision_reason = db.Column(db.Text, nullable=True)
    reviewed_by = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reviewed_at = db.Column(db.DateTime, nullable=True)

    __table_args__ = (
        CheckConstraint(
            "status IN ('Pending', 'Info Requested', 'Approved', 'Rejected', 'Withdrawn', 'Closed')",
            name="ck_claims_status",
        ),
        # Database-level enforcement of BR-04: only one approved claim per found report.
        Index(
            "uq_one_approved_claim_per_found",
            "found_report_id",
            unique=True,
            sqlite_where=text("status = 'Approved'"),
            postgresql_where=text("status = 'Approved'"),
        ),
    )

    claimant = db.relationship("User", back_populates="claims", foreign_keys=[claimant_id])
    found_report = db.relationship("Report", back_populates="claims", foreign_keys=[found_report_id])
    lost_report = db.relationship("Report", foreign_keys=[lost_report_id])
    reviewer = db.relationship("User", foreign_keys=[reviewed_by])
    evidence = db.relationship("ClaimEvidence", back_populates="claim", cascade="all, delete-orphan")
    handover = db.relationship("Handover", back_populates="claim", uselist=False, cascade="all, delete-orphan")


class ClaimEvidence(TimestampMixin, db.Model):
    __tablename__ = "claim_evidence"

    id = db.Column(db.Integer, primary_key=True)
    claim_id = db.Column(db.Integer, db.ForeignKey("claims.id", ondelete="CASCADE"), nullable=False)
    question = db.Column(db.Text, nullable=False)
    answer = db.Column(db.Text, nullable=False)
    file_path = db.Column(db.String(255), nullable=True)  # private upload path

    claim = db.relationship("Claim", back_populates="evidence")


class Handover(TimestampMixin, db.Model):
    """One active signed single-use QR token per approved claim (SRS §4.6)."""

    __tablename__ = "handovers"

    id = db.Column(db.Integer, primary_key=True)
    claim_id = db.Column(db.Integer, db.ForeignKey("claims.id", ondelete="CASCADE"), nullable=False, unique=True)
    token_hash = db.Column(db.String(64), nullable=False, unique=True, index=True)
    nonce = db.Column(db.String(64), nullable=False)
    expires_at = db.Column(db.DateTime, nullable=False)
    issued_by = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    used_at = db.Column(db.DateTime, nullable=True)
    confirmed_by = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reissue_reason = db.Column(db.Text, nullable=True)

    claim = db.relationship("Claim", back_populates="handover")
    issuer = db.relationship("User", foreign_keys=[issued_by])
    confirmer = db.relationship("User", foreign_keys=[confirmed_by])


class Notification(TimestampMixin, db.Model):
    __tablename__ = "notifications"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    event_type = db.Column(db.String(40), nullable=False)
    title = db.Column(db.String(160), nullable=False)
    message = db.Column(db.Text, nullable=False)
    link = db.Column(db.String(255), nullable=True)
    is_read = db.Column(db.Boolean, nullable=False, default=False)
    email_status = db.Column(db.String(20), nullable=True)  # sent, skipped, failed

    user = db.relationship("User", back_populates="notifications")


class StatusHistory(db.Model):
    __tablename__ = "status_history"

    id = db.Column(db.Integer, primary_key=True)
    report_id = db.Column(db.Integer, db.ForeignKey("reports.id", ondelete="CASCADE"), nullable=False)
    old_status = db.Column(db.String(20), nullable=True)
    new_status = db.Column(db.String(20), nullable=False)
    actor_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reason = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    report = db.relationship("Report", back_populates="status_history")
    actor = db.relationship("User")


class AuditLog(db.Model):
    """Append-only administrative change log (FR-59)."""

    __tablename__ = "audit_logs"

    id = db.Column(db.Integer, primary_key=True)
    admin_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    action = db.Column(db.String(100), nullable=False)
    target_type = db.Column(db.String(50), nullable=False)
    target_id = db.Column(db.Integer, nullable=True)
    details = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    admin = db.relationship("User")


@event.listens_for(AuditLog.__table__, "after_create")
def _install_audit_append_only_triggers(target, connection, **_kwargs):
    """Mirror the migration triggers so SQLite databases built by create_all() are also append-only."""
    connection.execute(
        text("CREATE TRIGGER IF NOT EXISTS trg_audit_no_update BEFORE UPDATE ON audit_logs "
             "BEGIN SELECT RAISE(ABORT, 'audit_logs is append-only'); END;")
    )
    connection.execute(
        text("CREATE TRIGGER IF NOT EXISTS trg_audit_no_delete BEFORE DELETE ON audit_logs "
             "BEGIN SELECT RAISE(ABORT, 'audit_logs is append-only'); END;")
    )


class RewardPoint(TimestampMixin, db.Model):
    """Optional non-monetary finder points, awarded once per returned item (FR-64/65)."""

    __tablename__ = "reward_points"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    report_id = db.Column(db.Integer, db.ForeignKey("reports.id", ondelete="CASCADE"), nullable=False, unique=True)
    points = db.Column(db.Integer, nullable=False)

    user = db.relationship("User")
    report = db.relationship("Report")
