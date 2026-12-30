"""Thin administrator routes (all protected by admin_required)."""

from __future__ import annotations

from flask import abort, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user

from app.admin import bp
from app.admin import service as admin_service
from app.admin.forms import (
    ArchiveForm,
    LookupForm,
    ReportFilterForm,
    StatusCorrectionForm,
    StudentLookupForm,
    TogglePhotoForm,
)
from app.auth import service as auth_service
from app.auth.forms import LoginForm
from app.claims import service as claim_service
from app.claims.forms import ReviewClaimForm
from app.extensions import db
from app.matching import service as matching_service
from app.models import (
    AuditLog,
    Category,
    Claim,
    Handover,
    Location,
    Match,
    Report,
    RewardPoint,
    StatusHistory,
    User,
)
from app.utils.decorators import admin_required


@bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated and current_user.is_admin:
        return redirect(url_for("admin.dashboard"))
    form = LoginForm()
    if form.validate_on_submit():
        try:
            admin = auth_service.authenticate(form.email.data, form.password.data, "admin")
            login_user(admin)
            flash("Administrator signed in.", "success")
            nxt = request.args.get("next")
            return redirect(nxt if nxt and nxt.startswith("/") and not nxt.startswith("//") else url_for("admin.dashboard"))
        except auth_service.AuthError as exc:
            flash(str(exc), "danger")
    return render_template("admin/login.html", form=form)


@bp.get("/")
@admin_required
def dashboard():
    metrics = admin_service.dashboard_metrics()
    return render_template("admin/dashboard.html", **metrics)


@bp.get("/students")
@admin_required
def students():
    form = StudentLookupForm(formdata=request.args)
    query = User.query.filter_by(role="student")
    if form.q.data and form.q.data.strip():
        term = f"%{form.q.data.strip()}%"
        query = query.filter(db.or_(User.name.ilike(term), User.email.ilike(term), User.student_id.ilike(term)))
    return render_template("admin/students.html", form=form, students=query.order_by(User.created_at.desc()).all())


@bp.post("/students/<int:user_id>/active")
@admin_required
def toggle_student(user_id: int):
    student = db.session.get(User, user_id) or abort(404)
    if student.is_admin:
        abort(403)
    try:
        admin_service.set_student_active(student, not student.is_active, current_user)
        flash(f"Account {'reactivated' if student.is_active else 'deactivated'}.", "success")
    except admin_service.AdminActionError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("admin.students"))


@bp.get("/reports")
@admin_required
def reports():
    form = ReportFilterForm(formdata=request.args)
    query = Report.query
    if form.q.data and form.q.data.strip():
        term = f"%{form.q.data.strip()}%"
        query = query.filter(db.or_(Report.title.ilike(term), Report.reference.ilike(term)))
    if form.status.data:
        query = query.filter(Report.status == form.status.data)
    if form.type.data:
        query = query.filter(Report.type == form.type.data)
    return render_template("admin/reports.html", form=form, reports=query.order_by(Report.created_at.desc()).limit(200).all())


@bp.route("/reports/<int:report_id>", methods=["GET", "POST"])
@admin_required
def report_detail(report_id: int):
    report = db.session.get(Report, report_id) or abort(404)
    status_form = StatusCorrectionForm()
    photo_form = TogglePhotoForm()
    if request.method == "POST":
        if "status_submit" in request.form and status_form.validate_on_submit():
            try:
                admin_service.correct_status(report, status_form.new_status.data, status_form.reason.data, current_user)
                flash("Status corrected and recorded in the audit log.", "success")
            except admin_service.AdminActionError as exc:
                flash(str(exc), "danger")
            return redirect(url_for("admin.report_detail", report_id=report.id))
        if "photo_submit" in request.form and photo_form.validate_on_submit():
            admin_service.toggle_photo_hidden(report, photo_form.photo_hidden.data == "1", current_user)
            flash("Photo visibility updated and audited.", "success")
            return redirect(url_for("admin.report_detail", report_id=report.id))
    history = StatusHistory.query.filter_by(report_id=report.id).order_by(StatusHistory.created_at.desc()).all()
    return render_template(
        "admin/report_detail.html",
        report=report,
        status_form=status_form,
        photo_form=photo_form,
        history=history,
        claims=Claim.query.filter(db.or_(Claim.found_report_id == report.id, Claim.lost_report_id == report.id)).all(),
    )


@bp.get("/claims")
@admin_required
def claims():
    status = request.args.get("status", "Pending")
    query = Claim.query
    if status == "Active":
        query = query.filter(Claim.status.in_(("Pending", "Info Requested")))
    elif status:
        query = query.filter(Claim.status == status)
    return render_template("admin/claims.html", claims=query.order_by(Claim.created_at.desc()).all(), status=status)


@bp.route("/claims/<int:claim_id>", methods=["GET", "POST"])
@admin_required
def claim_detail(claim_id: int):
    claim = db.session.get(Claim, claim_id) or abort(404)
    form = ReviewClaimForm(expected_status=claim.status)
    evidence = claim.evidence
    proof = claim.evidence[0] if claim.evidence else None
    if form.validate_on_submit() and "decision_submit" in request.form:
        try:
            claim_service.review_claim(claim, current_user, form.decision.data, form.reason.data, form.expected_status.data)
            flash("Claim decision recorded.", "success")
            return redirect(url_for("admin.claim_detail", claim_id=claim.id))
        except claim_service.ClaimError as exc:
            flash(str(exc), "danger")
    return render_template("admin/claim_detail.html", claim=claim, form=form, evidence=evidence, proof=proof, handover=claim.handover)


@bp.route("/lookups", methods=["GET", "POST"])
@admin_required
def lookups():
    cat_form = LookupForm(prefix="cat")
    loc_form = LookupForm(prefix="loc")
    if request.method == "POST":
        which = request.form.get("lookup_type")
        form = cat_form if which == "category" else loc_form
        model = Category if which == "category" else Location
        if form.validate_on_submit():
            try:
                admin_service.save_lookup(model, form.name.data, current_user)
                flash(f"{which.capitalize()} added.", "success")
            except admin_service.AdminActionError as exc:
                flash(str(exc), "danger")
            return redirect(url_for("admin.lookups"))
    return render_template(
        "admin/lookups.html",
        cat_form=cat_form,
        loc_form=loc_form,
        categories=Category.query.order_by(Category.name).all(),
        locations=Location.query.order_by(Location.name).all(),
    )


@bp.post("/lookups/<kind>/<int:item_id>")
@admin_required
def update_lookup(kind: str, item_id: int):
    model = Category if kind == "category" else Location
    if kind not in ("category", "location"):
        abort(404)
    name = request.form.get("name", "").strip()
    active_raw = request.form.get("is_active")
    active = None if active_raw is None else active_raw in ("1", "true", "on")
    try:
        admin_service.save_lookup(model, name, current_user, lookup_id=item_id, active=active)
        flash("Lookup updated.", "success")
    except admin_service.AdminActionError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("admin.lookups"))


@bp.get("/matches")
@admin_required
def matches():
    threshold = float(current_app.config["MATCH_THRESHOLD"])
    match_rows = Match.query.filter(Match.score >= threshold).order_by(Match.score.desc()).limit(200).all()
    duplicates = matching_service.admin_duplicate_pairs()
    return render_template("admin/matches.html", matches=match_rows, duplicates=duplicates, threshold=threshold)


@bp.get("/recovered")
@admin_required
def recovered():
    items = Report.query.filter_by(status="Returned").order_by(Report.updated_at.desc()).all()
    handovers = Handover.query.filter(Handover.used_at.isnot(None)).order_by(Handover.used_at.desc()).limit(100).all()
    rewards = RewardPoint.query.order_by(RewardPoint.created_at.desc()).limit(100).all()
    return render_template("admin/recovered.html", items=items, handovers=handovers, rewards=rewards)


@bp.get("/analytics")
@admin_required
def analytics():
    chart_data = {
        "category": admin_service.category_stats(),
        "location": admin_service.location_stats(),
        "monthly": admin_service.monthly_stats(),
        "recovery": admin_service.recovery_stats(),
    }
    return render_template("admin/analytics.html", chart_data=chart_data, metrics=admin_service.dashboard_metrics())


@bp.get("/audit")
@admin_required
def audit():
    logs = AuditLog.query.order_by(AuditLog.created_at.desc()).limit(300).all()
    return render_template("admin/audit.html", logs=logs)


@bp.route("/archive", methods=["GET", "POST"])
@admin_required
def archive():
    form = ArchiveForm()
    if form.validate_on_submit():
        count = admin_service.archive_closed_reports(current_user)
        flash(f"Archived {count} closed/returned report(s); history preserved.", "success")
        return redirect(url_for("admin.archive"))
    archived = Report.query.filter(Report.archived_at.isnot(None)).order_by(Report.archived_at.desc()).limit(100).all()
    return render_template("admin/archive.html", form=form, archived=archived)
