"""WTForms definitions for Samarth Graphics administration authentication and profile."""

from __future__ import annotations

from flask_wtf import FlaskForm
from wtforms import HiddenField, PasswordField, StringField
from wtforms.validators import DataRequired, EqualTo, Length, Optional


class AdminLoginForm(FlaskForm):
    """Administrator sign-in form supporting username or email login."""

    identifier = StringField(
        "Username or Email",
        validators=[
            DataRequired(message="Please enter your username or email."),
            Length(min=2, max=120, message="Enter a valid username or email address."),
        ],
    )
    password = PasswordField(
        "Password",
        validators=[
            DataRequired(message="Please enter your password."),
            Length(min=1, max=256),
        ],
    )
    next_url = HiddenField(
        "Next URL",
        validators=[Optional(), Length(max=255)],
    )


class AdminProfileForm(FlaskForm):
    """Restricted profile update form (safe display fields only)."""

    full_name = StringField(
        "Full Name",
        validators=[
            DataRequired(message="Full name is required."),
            Length(min=2, max=120, message="Full name must be between 2 and 120 characters."),
        ],
    )


class AdminPasswordForm(FlaskForm):
    """Administrator password change form with current-password check."""

    current_password = PasswordField(
        "Current Password",
        validators=[
            DataRequired(message="Current password is required."),
            Length(min=1, max=256),
        ],
    )
    new_password = PasswordField(
        "New Password",
        validators=[
            DataRequired(message="New password is required."),
            Length(
                min=12,
                max=256,
                message="New password must be at least 12 characters long.",
            ),
        ],
    )
    confirm_password = PasswordField(
        "Confirm New Password",
        validators=[
            DataRequired(message="Please confirm your new password."),
            EqualTo(
                "new_password",
                message="New password and confirmation do not match.",
            ),
        ],
    )


class AdminLogoutForm(FlaskForm):
    """CSRF-protected POST form for signing out of the admin session."""

    pass
