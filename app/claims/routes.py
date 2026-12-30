"""Thin routes for submitting claims, reviewing status and QR handover."""

from __future__ import annotations

from flask import Response, abort, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from flask_wtf import FlaskForm

from app.claims import bp
from app.claims import service as claim_service
from app.claims import handover_service
from app.claims.forms import ClaimForm, ReviewClaimForm, WithdrawClaimForm, question_for_category
from app.extensions import db
from app.models import Claim, ClaimEvidence, Report, utcnow
from app.services.uploads import resolve_stored_file
from app.utils.decorators import admin_required, student_required


class ConfirmHandoverForm(FlaskForm):
    pass


@bp.route("/items/<int:report_id>/claim", methods=["GET", "POST"])
@student_required
def new_claim(report_id: int):
    report = db.session.get(Report, report_id) or abort(404)
    if not report.claimable:
        flash("This item is not available for claims.", "warning")
        return redirect(url_for("reports.item_detail", report_id=report.id))
    if report.user_id == current_user.id:
        abort(403, description="You cannot claim an item from your own found report.")
    existing = Claim.query.filter(
        Claim.found_report_id == report.id,
        Claim.claimant_id == current_user.id,
        Claim.status.in_(("Pending", "Info Requested", "Approved")),
    ).first()
    if existing:
        flash("You already have a claim on this item. Track it below.", "info")
        return redirect(url_for("claims.detail", claim_id=existing.id))

    question = question_for_category(report.category.name)
    form = ClaimForm(question=question)
    if form.validate_on_submit():
        try:
            claim = claim_service.create_claim(
                current_user,
                report,
                {
                    "question": question,
                    "answer": form.answer.data,
                    "declaration": form.declaration.data,
                },
                proof_file=form.proof.data,
                lost_report_id=request.args.get("lost_report_id", type=int),
            )
            flash(f"Claim {claim.reference} submitted. An administrator will review it.", "success")
            return redirect(url_for("claims.detail", claim_id=claim.id))
        except claim_service.ClaimError as exc:
            flash(str(exc), "danger")
    return render_template("claims/new_claim.html", form=form, report=report, question=question)


@bp.get("/claims")
@student_required
def my_claims():
    claims = Claim.query.filter_by(claimant_id=current_user.id).order_by(Claim.created_at.desc()).all()
    return render_template("claims/my_claims.html", claims=claims, form=WithdrawClaimForm())


@bp.get("/claims/<int:claim_id>")
@login_required
def detail(claim_id: int):
    claim = db.session.get(Claim, claim_id) or abort(404)
    if not current_user.is_admin and claim.claimant_id != current_user.id:
        abort(403)
    evidence = ClaimEvidence.query.filter_by(claim_id=claim.id).all()
    handover = claim.handover
    qr_data = None
    handover_link = None
    if handover and handover.used_at is None and claim.status == "Approved" and handover.expires_at > utcnow():
        token = handover_service.reconstruct_token(handover)
        qr_data = handover_service.qr_png_bytes(token)
        handover_link = handover_service.handover_url(token)
    return render_template(
        "claims/detail.html",
        claim=claim,
        evidence=evidence,
        found=claim.found_report,
        handover=handover,
        qr_data=qr_data,
        handover_url=handover_link,
        withdraw_form=WithdrawClaimForm(),
    )


@bp.post("/claims/<int:claim_id>/withdraw")
@student_required
def withdraw(claim_id: int):
    claim = db.session.get(Claim, claim_id) or abort(404)
    if claim.claimant_id != current_user.id:
        abort(403)
    form = WithdrawClaimForm()
    if form.validate_on_submit():
        try:
            claim_service.withdraw_claim(claim, current_user)
            flash("Claim withdrawn.", "info")
        except claim_service.ClaimError as exc:
            flash(str(exc), "danger")
    return redirect(url_for("claims.my_claims"))


@bp.get("/claims/<int:claim_id>/proof/<int:evidence_id>")
@login_required
def proof_file(claim_id: int, evidence_id: int):
    """Serve ownership proof only to the claimant or an administrator (FR-35, NFR-12)."""
    claim = db.session.get(Claim, claim_id) or abort(404)
    if not current_user.is_admin and claim.claimant_id != current_user.id:
        abort(403)
    evidence = ClaimEvidence.query.filter_by(id=evidence_id, claim_id=claim.id).first_or_404()
    if not evidence.file_path:
        abort(404)
    path = resolve_stored_file(evidence.file_path, public_only=False)
    if path is None:
        abort(404)
    response = send_file(path, mimetype="application/octet-stream", conditional=True)
    response.headers["Cache-Control"] = "private, no-store"
    return response


@bp.get("/handover/qr/<int:claim_id>.png")
@login_required
def qr_image(claim_id: int):
    claim = db.session.get(Claim, claim_id) or abort(404)
    if not current_user.is_admin and claim.claimant_id != current_user.id:
        abort(403)
    if not claim.handover or claim.handover.used_at or claim.handover.expires_at <= utcnow():
        abort(404)
    return Response(
        handover_service.qr_for_handover(claim.handover),
        mimetype="image/png",
        headers={"Cache-Control": "private, no-store"},
    )


@bp.get("/handover/verify/<token>")
@admin_required
def verify_handover(token: str):
    form = ConfirmHandoverForm()
    try:
        handover, claim, found = handover_service.lookup_handover(token)
        return render_template("claims/verify_handover.html", token=token, handover=handover, claim=claim, found=found, form=form, error=None)
    except handover_service.HandoverError as exc:
        return render_template("claims/verify_handover.html", token=token, error=str(exc), form=form), 400


@bp.post("/handover/verify/<token>")
@admin_required
def confirm_handover(token: str):
    form = ConfirmHandoverForm()
    if not form.validate_on_submit():
        abort(400)
    try:
        handover, claim, found = handover_service.confirm_handover(token, current_user)
        flash(f"Handover confirmed for {found.reference}. Status is now Returned.", "success")
        return redirect(url_for("admin.recovered"))
    except handover_service.HandoverError as exc:
        flash(str(exc), "danger")
        return render_template("claims/verify_handover.html", token=token, error=str(exc), form=form), 400


@bp.post("/handover/<int:claim_id>/reissue")
@admin_required
def reissue_handover(claim_id: int):
    claim = db.session.get(Claim, claim_id) or abort(404)
    if claim.status != "Approved":
        flash("Only approved claims can have a handover QR code.", "warning")
        return redirect(url_for("admin.claim_detail", claim_id=claim.id))
    handover_service.issue_handover(claim, current_user)
    flash("A new handover QR code was issued. The previous code is now invalid.", "success")
    return redirect(url_for("admin.claim_detail", claim_id=claim.id))
