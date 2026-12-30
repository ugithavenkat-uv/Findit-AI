"""Thin authentication routes."""

from flask import flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user

from app.auth import bp
from app.auth import service as auth_service
from app.auth.forms import LoginForm, ProfileForm, RegistrationForm, ResetPasswordForm, ResetRequestForm
from app.extensions import db
from app.models import User


def _safe_next(value: str | None, default: str) -> str:
    """Block open redirects by allowing only local relative paths."""
    if value and value.startswith("/") and not value.startswith("//"):
        return value
    return default


def _landing_for(user) -> str:
    return url_for("admin.dashboard") if user.is_admin else url_for("reports.dashboard")


@bp.get("/register")
def register():
    if current_user.is_authenticated:
        return redirect(_landing_for(current_user))
    form = RegistrationForm()
    return render_template("auth/register.html", form=form)


@bp.post("/register")
def register_post():
    if current_user.is_authenticated:
        return redirect(_landing_for(current_user))
    form = RegistrationForm()
    if form.validate_on_submit():
        try:
            user = auth_service.register_student(
                {
                    "name": form.name.data,
                    "email": form.email.data,
                    "student_id": form.student_id.data,
                    "department": form.department.data,
                    "password": form.password.data,
                }
            )
            flash("Account created. Sign in to start reporting items.", "success")
            return redirect(url_for("auth.login"))
        except auth_service.AuthError as exc:
            flash(str(exc), "danger")
    return render_template("auth/register.html", form=form), 400


@bp.get("/login")
def login():
    if current_user.is_authenticated:
        return redirect(_landing_for(current_user))
    return render_template("auth/login.html", form=LoginForm())


@bp.post("/login")
def login_post():
    if current_user.is_authenticated:
        return redirect(_landing_for(current_user))
    form = LoginForm()
    if form.validate_on_submit():
        try:
            user = auth_service.authenticate(form.email.data, form.password.data, "student")
            login_user(user)
            flash(f"Welcome back, {user.name}!", "success")
            return redirect(_safe_next(request.args.get("next"), _landing_for(user)))
        except auth_service.AuthError as exc:
            flash(str(exc), "danger")
    return render_template("auth/login.html", form=form), 401


@bp.post("/logout")
@login_required
def logout():
    logout_user()
    flash("You have been signed out.", "info")
    return redirect(url_for("reports.index"))


@bp.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    form = ProfileForm(obj=current_user)
    if form.validate_on_submit():
        try:
            auth_service.update_profile(current_user, form.data)
            flash("Profile updated.", "success")
            return redirect(url_for("auth.profile"))
        except auth_service.AuthError as exc:
            flash(str(exc), "danger")
    return render_template("auth/profile.html", form=form)


@bp.route("/reset-password", methods=["GET", "POST"])
def reset_request():
    if current_user.is_authenticated:
        return redirect(_landing_for(current_user))
    form = ResetRequestForm()
    if form.validate_on_submit():
        user = User.query.filter_by(email=form.email.data.strip().lower()).first()
        if user and user.is_active:
            auth_service.create_reset_token(user)
        # Always show the same message so account existence is not disclosed.
        flash("If an account exists for that email, a reset link has been sent.", "info")
        return redirect(url_for("auth.reset_request"))
    return render_template("auth/reset_request.html", form=form)


@bp.route("/reset-password/<token>", methods=["GET", "POST"])
def reset_password(token: str):
    if current_user.is_authenticated:
        return redirect(_landing_for(current_user))
    if not auth_service.verify_reset_token(token):
        flash("This password reset link is invalid or has expired.", "danger")
        return redirect(url_for("auth.reset_request"))
    form = ResetPasswordForm()
    if form.validate_on_submit():
        try:
            auth_service.complete_password_reset(token, form.password.data)
            flash("Password reset successfully. You can now sign in.", "success")
            return redirect(url_for("auth.login"))
        except auth_service.AuthError as exc:
            flash(str(exc), "danger")
    return render_template("auth/reset_password.html", form=form, token=token)
