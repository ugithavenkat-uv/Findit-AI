"""Administrative forms with server-side validation and audit-required reasons."""

from flask_wtf import FlaskForm
from wtforms import BooleanField, HiddenField, SelectField, StringField, SubmitField, TextAreaField
from wtforms.validators import DataRequired, Length, Optional

from app.models import REPORT_STATUSES


class StatusCorrectionForm(FlaskForm):
    new_status = SelectField("Correct status", choices=[(s, s) for s in REPORT_STATUSES])
    reason = TextAreaField("Reason (required)", validators=[DataRequired(), Length(min=3, max=500)])
    submit = SubmitField("Apply status correction")


class TogglePhotoForm(FlaskForm):
    photo_hidden = HiddenField()
    submit = SubmitField("Update photo visibility")


class LookupForm(FlaskForm):
    name = StringField("Name", validators=[DataRequired(), Length(min=2, max=100)])
    submit = SubmitField("Save")


class StudentLookupForm(FlaskForm):
    q = StringField("Find student", validators=[Optional(), Length(max=120)])
    submit = SubmitField("Search")


class ReportFilterForm(FlaskForm):
    q = StringField("Reference or title", validators=[Optional(), Length(max=160)])
    status = SelectField("Status", choices=[("", "Any status")] + [(s, s) for s in REPORT_STATUSES])
    type = SelectField("Type", choices=[("", "All types"), ("lost", "Lost"), ("found", "Found")])
    submit = SubmitField("Filter")


class ReissueHandoverForm(FlaskForm):
    submit = SubmitField("Reissue QR code")


class ArchiveForm(FlaskForm):
    submit = SubmitField("Archive eligible closed reports")
