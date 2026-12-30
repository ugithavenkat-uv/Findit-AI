"""Thin routes for reviewing AI matches and dismissing suggestions."""

from __future__ import annotations

from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from flask_wtf import FlaskForm

from app.extensions import db
from app.matching import bp
from app.matching import service as matching_service
from app.models import Match, Report


class DismissForm(FlaskForm):
    pass


@bp.get("/matches")
@login_required
def index():
    if current_user.is_admin:
        abort(403)
    grouped = matching_service.all_visible_matches_for_user(current_user)
    return render_template("matching/index.html", grouped=grouped, form=DismissForm())


@bp.get("/reports/<int:report_id>/matches")
@login_required
def for_report(report_id: int):
    report = db.session.get(Report, report_id) or abort(404)
    if report.user_id != current_user.id and not current_user.is_admin:
        abort(403)
    matches = matching_service.visible_matches(current_user, report)
    return render_template("matching/for_report.html", report=report, matches=matches, form=DismissForm())


@bp.post("/matches/<int:match_id>/dismiss")
@login_required
def dismiss(match_id: int):
    match = db.session.get(Match, match_id) or abort(404)
    if current_user.is_admin:
        abort(403)
    owner_ids = {match.lost_report.user_id, match.found_report.user_id}
    if current_user.id not in owner_ids:
        abort(403)
    form = DismissForm()
    if form.validate_on_submit():
        matching_service.dismiss_match(match, current_user)
        flash("Marked as 'Not my item'. This pair will not be suggested to you again.", "info")
    return redirect(request.referrer or url_for("matching.index"))
