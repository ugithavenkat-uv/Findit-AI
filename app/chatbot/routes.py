"""Thin chatbot routes (read-only public search)."""

from __future__ import annotations

from flask import abort, jsonify, render_template, request
from flask_wtf import FlaskForm

from app.chatbot import bp
from app.chatbot import service as chatbot_service
from app.utils.decorators import student_required


class ChatForm(FlaskForm):
    pass


@bp.route("", methods=["GET", "POST"])
@bp.route("/", methods=["GET", "POST"])
@student_required
def index():
    form = ChatForm()
    if request.method == "POST":
        if not form.validate_on_submit():
            abort(400)
        result = chatbot_service.search_public(request.form.get("message", ""))
        if request.headers.get("X-Requested-With") == "fetch" or request.is_json:
            return jsonify(result)
        return render_template("chatbot/index.html", form=form, result=result, query=request.form.get("message", ""))
    return render_template("chatbot/index.html", form=form, result=None)
