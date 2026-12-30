"""WTForms definitions for authentication and account management."""

from flask_wtf import FlaskForm
from wtforms import BooleanField, PasswordField, StringField, SubmitField
from wtforms.validators import DataRequired, Email, EqualTo, Length, Optional, ValidationError

from app.models import User


class RegistrationForm(FlaskForm):
    name = StringField("Full name", validators=[DataRequired(), Length(min=2, max=120)])
    email = StringField("Email address", validators=[DataRequired(), Email(), Length(max=255)])
    student_id = StringField("Student ID", validators=[DataRequired(), Length(min=3, max=50)])
    department = StringField("Department", validators=[DataRequired(), Length(min=2, max=120)])
    password = PasswordField("Password", validators=[DataRequired(), Length(min=10, max=128)])
    confirm_password = PasswordField(
        "Confirm password", validators=[DataRequired(), EqualTo("password", message="Passwords must match.")]
    )
    agree_privacy = BooleanField("I have read the privacy notice", validators=[DataRequired()])
    submit = SubmitField("Create student account")

    def validate_email(self, field):
        if User.query.filter_by(email=field.data.strip().lower()).first():
            raise ValidationError("This email address is already registered. Try signing in or resetting your password.")

    def validate_student_id(self, field):
        if User.query.filter_by(student_id=field.data.strip().upper()).first():
            raise ValidationError("This student ID is already registered.")


class LoginForm(FlaskForm):
    email = StringField("Email address", validators=[DataRequired(), Email()])
    password = PasswordField("Password", validators=[DataRequired()])
    submit = SubmitField("Sign in")


class ProfileForm(FlaskForm):
    name = StringField("Full name", validators=[DataRequired(), Length(min=2, max=120)])
    department = StringField("Department", validators=[Optional(), Length(max=120)])
    current_password = PasswordField("Current password (needed to change password)", validators=[Optional()])
    new_password = PasswordField("New password", validators=[Optional(), Length(min=10, max=128)])
    confirm_password = PasswordField(
        "Confirm new password", validators=[Optional(), EqualTo("new_password", message="Passwords must match.")]
    )
    submit = SubmitField("Save changes")


class ResetRequestForm(FlaskForm):
    email = StringField("Email address", validators=[DataRequired(), Email()])
    submit = SubmitField("Send reset link")


class ResetPasswordForm(FlaskForm):
    password = PasswordField("New password", validators=[DataRequired(), Length(min=10, max=128)])
    confirm_password = PasswordField(
        "Confirm new password", validators=[DataRequired(), EqualTo("password", message="Passwords must match.")]
    )
    submit = SubmitField("Reset password")
