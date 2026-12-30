"""Thin routes for in-app notifications."""

from __future__ import annotations

from flask import abort, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from flask_wtf import FlaskForm

from app.extensions import db
from app.models import Notification
from app.notifications import bp


class ReadForm(FlaskForm):
    pass


@bp.get("/notifications")
@login_required
def index():
    page = request.args.get("page", 1, type=int) or 1
    pagination = (
        Notification.query.filter_by(user_id=current_user.id)
        .order_by(Notification.created_at.desc())
        .paginate(page=page, per_page=20, error_out=False)
    )
    return render_template("notifications/index.html", pagination=pagination, form=ReadForm())


@bp.post("/notifications/<int:note_id>/read")
@login_required
def mark_read(note_id: int):
    note = db.session.get(Notification, note_id) or abort(404)
    if note.user_id != current_user.id:
        abort(403)
    form = ReadForm()
    if form.validate_on_submit():
        note.is_read = True
        db.session.commit()
    return redirect(url_for("notifications.index"))


@bp.post("/notifications/read-all")
@login_required
def mark_all_read():
    form = ReadForm()
    if form.validate_on_submit():
        Notification.query.filter_by(user_id=current_user.id, is_read=False).update({"is_read": True})
        db.session.commit()
    return redirect(url_for("notifications.index"))
