"""Natural-language public report search chatbot."""

from flask import Blueprint

bp = Blueprint("chatbot", __name__, url_prefix="/chatbot")
