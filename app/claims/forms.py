"""Claim submission and administrative review forms."""

from flask_wtf import FlaskForm
from flask_wtf.file import FileAllowed, FileField, FileSize
from wtforms import BooleanField, HiddenField, SelectField, StringField, SubmitField, TextAreaField
from wtforms.validators import DataRequired, Length, Optional

VERIFICATION_QUESTIONS = {
    "Electronics": "What is on the lock screen, or what mark is on the case?",
    "ID and Documents": "What name and document number appear on the item?",
    "Wallets and Bags": "What items are inside?",
    "Keys": "How many keys are there and what is attached?",
    "Books and Stationery": "What name or note is written inside?",
    "Clothing": "Describe a mark, label or damage not visible in the listing.",
    "Accessories": "Describe a mark, label or damage not visible in the listing.",
    "Other": "Describe a unique feature not shown in the public listing.",
}


def question_for_category(category_name: str) -> str:
    return VERIFICATION_QUESTIONS.get(category_name, VERIFICATION_QUESTIONS["Other"])


class ClaimForm(FlaskForm):
    question = HiddenField()
    answer = TextAreaField("Private verification answer", validators=[DataRequired(), Length(min=5, max=2000)])
    proof = FileField(
        "Ownership proof (optional)",
        validators=[
            FileAllowed(["jpg", "jpeg", "png", "webp", "pdf"], "Upload an image or PDF."),
            FileSize(max_size=5 * 1024 * 1024, message="Proof files must be 5 MB or smaller."),
        ],
    )
    declaration = BooleanField(
        "I declare that this item belongs to me and the details above are accurate.",
        validators=[DataRequired(message="You must confirm the ownership declaration.")],
    )
    submit = SubmitField("Submit ownership claim")


class ReviewClaimForm(FlaskForm):
    decision = SelectField(
        "Decision",
        choices=[
            ("", "Choose a decision"),
            ("Approve", "Approve claim"),
            ("Reject", "Reject claim"),
            ("Info Requested", "Request more information"),
        ],
    )
    reason = TextAreaField("Reason (required for rejection and status corrections)", validators=[Optional(), Length(max=1000)])
    expected_status = HiddenField()
    submit = SubmitField("Record decision")


class WithdrawClaimForm(FlaskForm):
    submit = SubmitField("Withdraw my claim")
