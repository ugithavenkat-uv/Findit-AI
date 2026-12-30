"""Thin routes for landing, student dashboard, reporting, search and item details."""

from __future__ import annotations

from flask import abort, flash, redirect, render_template, request, send_file, session, url_for
from flask_login import current_user, login_required
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.models import Report, StatusHistory
from app.reports import bp
from app.reports import service as report_service
from app.reports.forms import (
    DuplicateConfirmForm,
    EditReportForm,
    FoundReportForm,
    LostReportForm,
    SearchForm,
    WithdrawForm,
)
from app.services.uploads import resolve_stored_file


def _student_only():
    if not current_user.is_authenticated:
        return redirect(url_for("auth.login", next=request.path))
    if current_user.is_admin:
        abort(403)
    return None


@bp.get("/")
def index():
    stats = report_service.public_home_stats()
    return render_template("landing.html", stats=stats)


@bp.get("/privacy")
def privacy():
    return render_template("privacy.html")


@bp.get("/dashboard")
@login_required
def dashboard():
    guard = _student_only()
    if guard:
        return guard
    data = report_service.student_dashboard(current_user)
    return render_template("reports/dashboard.html", **data)


def _handle_new_report(report_type: str, form_class, template: str):
    guard = _student_only()
    if guard:
        return guard
    form = form_class()
    if form.validate_on_submit():
        data = {
            "type": report_type,
            "title": form.title.data,
            "category_id": form.category_id.data,
            "location_id": form.location_id.data,
            "description": form.description.data,
            "event_date": form.event_date.data,
            "holding_place": form.holding_place.data if hasattr(form, "holding_place") else None,
            "private_details": form.private_details.data,
        }
        try:
            report, _duplicates = report_service.create_report(
                current_user,
                data,
                photo_storage=form.photo.data,
                form_token=form.form_token.data,
                duplicate_confirmed=form.confirm_duplicate.data == "1",
                pending_upload_token=request.form.get("pending_upload_token"),
            )
            flash(f"{report.type.capitalize()} report submitted. Reference: {report.reference}", "success")
            if report.ai_status == "failed":
                flash("Your report was saved. AI matching is temporarily unavailable and will be retried automatically.", "warning")
            return redirect(url_for("reports.report_confirmation", report_id=report.id))
        except report_service.DuplicateWarning as warning:
            session["pending_report_data"] = data
            session["pending_report_token"] = form.form_token.data
            session["pending_report_upload"] = warning.upload_token
            session["pending_report_duplicates"] = [r.id for r in warning.duplicates]
            return redirect(url_for("reports.duplicate_confirm"))
        except report_service.ReportError as exc:
            flash(str(exc), "danger")
    elif form.form_token.data and not report_service.is_form_token_used(form.form_token.data) and request.method == "POST":
        # Preserve the idempotency token when the user corrects validation errors.
        pass
    else:
        form.form_token.data = report_service.new_form_token()
    return render_template(template, form=form, report_type=report_type)


@bp.route("/reports/duplicate-confirm", methods=["GET", "POST"])
@login_required
def duplicate_confirm():
    guard = _student_only()
    if guard:
        return guard
    data = session.get("pending_report_data")
    if not data:
        flash("There is no pending report to confirm.", "info")
        return redirect(url_for("reports.dashboard"))
    duplicates = [db.session.get(Report, rid) for rid in session.get("pending_report_duplicates", [])]
    duplicates = [r for r in duplicates if r]
    form = DuplicateConfirmForm()
    if form.validate_on_submit():
        try:
            report, _ = report_service.create_report(
                current_user,
                data,
                photo_storage=None,
                form_token=session.get("pending_report_token"),
                duplicate_confirmed=True,
                pending_upload_token=session.get("pending_report_upload"),
            )
            for key in ("pending_report_data", "pending_report_token", "pending_report_upload", "pending_report_duplicates"):
                session.pop(key, None)
            flash(f"Report submitted. Reference: {report.reference}", "success")
            if report.ai_status == "failed":
                flash("Your report was saved. AI matching will be retried automatically.", "warning")
            return redirect(url_for("reports.report_confirmation", report_id=report.id))
        except report_service.ReportError as exc:
            flash(str(exc), "danger")
    return render_template(
        "reports/duplicate_confirm.html",
        form=form,
        report_type=data["type"],
        duplicates=duplicates,
        upload_token=session.get("pending_report_upload"),
    )


@bp.route("/reports/lost/new", methods=["GET", "POST"])
@login_required
def new_lost():
    return _handle_new_report("lost", LostReportForm, "reports/new_item.html")


@bp.route("/reports/found/new", methods=["GET", "POST"])
@login_required
def new_found():
    return _handle_new_report("found", FoundReportForm, "reports/new_item.html")


@bp.get("/reports/<int:report_id>/confirmation")
@login_required
def report_confirmation(report_id: int):
    report = db.session.get(Report, report_id) or abort(404)
    if report.user_id != current_user.id and not current_user.is_admin:
        abort(403)
    from app.matching import service as matching_service

    matches = matching_service.visible_matches(current_user, report) if report.user_id == current_user.id else []
    return render_template("reports/confirmation.html", report=report, matches=matches)


@bp.get("/items")
@login_required
def items():
    form = SearchForm(formdata=request.args)
    pagination = report_service.search_reports(
        form.data,
        page=request.args.get("page", 1, type=int) or 1,
        per_page=12,
    )
    query_params = {k: v for k, v in request.args.items() if k != "page"}
    return render_template("reports/items.html", form=form, pagination=pagination, query_params=query_params)


@bp.get("/items/<int:report_id>")
@login_required
def item_detail(report_id: int):
    report = db.session.get(Report, report_id) or abort(404)
    is_privileged = current_user.is_admin or report.user_id == current_user.id
    # Private identifying details are restricted to the reporter and administrators.
    private_details = report.private_details if is_privileged else None
    holding_place = report.holding_place if is_privileged else None
    from app.matching import service as matching_service

    matches = matching_service.visible_matches(current_user, report) if is_privileged else []
    return render_template(
        "reports/item_detail.html",
        report=report,
        private_details=private_details,
        holding_place=holding_place,
        matches=matches,
        withdraw_form=WithdrawForm(),
        can_edit=report_service.can_edit_report(report) and is_privileged,
    )


@bp.route("/items/<int:report_id>/edit", methods=["GET", "POST"])
@login_required
def edit_item(report_id: int):
    report = db.session.get(Report, report_id) or abort(404)
    if report.user_id != current_user.id or not report_service.can_edit_report(report):
        abort(403)
    form = EditReportForm(obj=report)
    if form.validate_on_submit():
        try:
            report_service.edit_report(
                report,
                {
                    "title": form.title.data,
                    "category_id": form.category_id.data,
                    "location_id": form.location_id.data,
                    "description": form.description.data,
                    "event_date": form.event_date.data,
                    "holding_place": form.holding_place.data,
                    "private_details": form.private_details.data,
                },
                photo_storage=form.photo.data,
                actor_id=current_user.id,
            )
            flash("Report updated.", "success")
            return redirect(url_for("reports.item_detail", report_id=report.id))
        except report_service.ReportError as exc:
            flash(str(exc), "danger")
    return render_template("reports/edit_item.html", form=form, report=report)


@bp.post("/items/<int:report_id>/withdraw")
@login_required
def withdraw_item(report_id: int):
    report = db.session.get(Report, report_id) or abort(404)
    if report.user_id != current_user.id:
        abort(403)
    form = WithdrawForm()
    if form.validate_on_submit():
        try:
            report_service.withdraw_report(report, form.reason.data, actor_id=current_user.id)
            flash("Report withdrawn and closed. Its history has been preserved.", "info")
            return redirect(url_for("reports.dashboard"))
        except report_service.ReportError as exc:
            flash(str(exc), "danger")
    flash("Please provide a reason for withdrawal.", "danger")
    return redirect(url_for("reports.item_detail", report_id=report.id))


@bp.get("/reports/<int:report_id>/photo")
@login_required
def report_photo(report_id: int):
    """Serve report images only when the viewer is authorised (FR-24, NFR-12)."""
    report = db.session.get(Report, report_id) or abort(404)
    privileged = current_user.is_admin or report.user_id == current_user.id
    image = next((img for img in report.images if img.is_public), None)
    if image is None:
        if not privileged or not report.images:
            abort(404)
        image = report.images[0]
    path = resolve_stored_file(image.file_path, public_only=not privileged)
    if path is None:
        abort(404)
    response = send_file(path, mimetype=image.mime_type, conditional=True)
    if not image.is_public:
        response.headers["Cache-Control"] = "private, no-store"
    return response


@bp.get("/reports/<int:report_id>/history")
@login_required
def report_history(report_id: int):
    report = db.session.get(Report, report_id) or abort(404)
    if not current_user.is_admin and report.user_id != current_user.id:
        abort(403)
    history = StatusHistory.query.filter_by(report_id=report.id).order_by(StatusHistory.created_at.asc()).all()
    return render_template("reports/history.html", report=report, history=history)
