"""Forms for lost/found reporting, editing and search."""

from __future__ import annotations

from datetime import date

from flask_wtf import FlaskForm
from flask_wtf.file import FileAllowed, FileField, FileSize
from wtforms import DateField, HiddenField, SelectField, StringField, SubmitField, TextAreaField
from wtforms.validators import DataRequired, Length, NumberRange, Optional, ValidationError

from app.models import Category, Location, REPORT_STATUSES


def _id_coerce(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _lookup_choices(model):
    return [(item.id, item.name) for item in model.query.filter_by(is_active=True).order_by(model.name).all()]


class BaseReportForm(FlaskForm):
    title = StringField("Item name", validators=[DataRequired(), Length(min=3, max=160)])
    category_id = SelectField("Category", validators=[NumberRange(min=1, message="Please choose a category.")], coerce=_id_coerce)
    location_id = SelectField("Campus location", validators=[NumberRange(min=1, message="Please choose a location.")], coerce=_id_coerce)
    description = TextAreaField("Public description", validators=[DataRequired(), Length(min=10, max=2000)])
    event_date = DateField("Date", format="%Y-%m-%d", validators=[DataRequired()])
    photo = FileField(
        "Item photo",
        validators=[
            FileAllowed(["jpg", "jpeg", "png", "webp"], "Only JPEG, PNG and WebP images are accepted."),
            FileSize(max_size=5 * 1024 * 1024, message="The image must be 5 MB or smaller."),
        ],
    )
    private_details = TextAreaField(
        "Private identifying details",
        validators=[Optional(), Length(max=2000)],
        description="Never shown publicly. Only you and administrators can see this.",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.category_id.choices = [(0, "Choose a category")] + _lookup_choices(Category)
        self.location_id.choices = [(0, "Choose a location")] + _lookup_choices(Location)

    def validate_event_date(self, field):
        if field.data and field.data > date.today():
            raise ValidationError("The date cannot be in the future.")
        if field.data and field.data < date.today().replace(year=date.today().year - 1):
            raise ValidationError("Please enter a date within the last year.")


class LostReportForm(BaseReportForm):
    form_token = HiddenField()
    confirm_duplicate = HiddenField()
    submit = SubmitField("Submit lost report")


class FoundReportForm(BaseReportForm):
    holding_place = StringField("Current holding location", validators=[DataRequired(), Length(min=2, max=200)])
    form_token = HiddenField()
    confirm_duplicate = HiddenField()
    submit = SubmitField("Submit found report")

    def validate_photo(self, field):
        if not field.data or not field.data.filename:
            raise ValidationError("A photo is required for a found item.")


class DuplicateConfirmForm(FlaskForm):
    confirm = SubmitField("Yes, submit anyway")


class EditReportForm(BaseReportForm):
    holding_place = StringField("Current holding location", validators=[Optional(), Length(max=200)])
    submit = SubmitField("Save changes")


class WithdrawForm(FlaskForm):
    reason = StringField("Reason for withdrawal", validators=[DataRequired(), Length(min=3, max=300)])
    submit = SubmitField("Withdraw report")


class SearchForm(FlaskForm):
    q = StringField("Search keywords", validators=[Optional(), Length(max=160)])
    type = SelectField("Type", choices=[("", "All types"), ("lost", "Lost"), ("found", "Found")])
    category_id = SelectField("Category", coerce=_id_coerce)
    location_id = SelectField("Location", coerce=_id_coerce)
    date_from = DateField("From", format="%Y-%m-%d", validators=[Optional()])
    date_to = DateField("To", format="%Y-%m-%d", validators=[Optional()])
    status = SelectField("Status", choices=[("", "Any status")] + [(s, s) for s in REPORT_STATUSES])
    sort = SelectField("Sort", choices=[("newest", "Newest first"), ("oldest", "Oldest first")])
    submit = SubmitField("Apply filters")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.category_id.choices = [(0, "All categories")] + _lookup_choices(Category)
        self.location_id.choices = [(0, "All locations")] + _lookup_choices(Location)

    def validate_date_to(self, field):
        if self.date_from.data and field.data and field.data < self.date_from.data:
            raise ValidationError("The end date must not be before the start date.")
