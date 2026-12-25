"""WTForms definitions for Phase 08 Enquiry CRM and Customer Directory."""

from __future__ import annotations

from flask_wtf import FlaskForm
from wtforms import SelectField, StringField, TextAreaField
from wtforms.validators import DataRequired, Length, Optional


class EnquiryStatusForm(FlaskForm):
    """Controlled lifecycle transition form on Enquiry Detail."""

    new_status = SelectField(
        "New Status",
        validators=[DataRequired(message="Select a target status.")],
    )
    remarks = TextAreaField(
        "Transition Remarks (Optional)",
        validators=[
            Optional(),
            Length(max=500, message="Remarks cannot exceed 500 characters."),
        ],
    )


class EnquiryAssignForm(FlaskForm):
    """Assign or unassign an active studio admin to handle an enquiry."""

    assigned_admin_id = SelectField(
        "Assigned Staff Member",
        coerce=int,
        validators=[Optional()],
    )


class EnquiryNoteForm(FlaskForm):
    """Strictly internal staff note creation/editing form."""

    note = TextAreaField(
        "Internal Staff Note",
        validators=[
            DataRequired(message="Internal note text cannot be empty."),
            Length(max=4000, message="Note cannot exceed 4000 characters."),
        ],
    )


class CustomerEditForm(FlaskForm):
    """Customer profile editing form preserving historical records."""

    full_name = StringField(
        "Full Name",
        validators=[
            DataRequired(message="Full name is required."),
            Length(max=140),
        ],
    )
    company_name = StringField(
        "Company / Organization (Optional)",
        validators=[Optional(), Length(max=160)],
    )
    phone = StringField(
        "Phone / WhatsApp Number",
        validators=[
            DataRequired(message="Phone number is required."),
            Length(max=24),
        ],
    )
    email = StringField(
        "Email Address (Optional)",
        validators=[Optional(), Length(max=254)],
    )
    preferred_language = SelectField(
        "Preferred Language",
        choices=[("en", "English"), ("mr", "Marathi (मराठी)")],
        validators=[DataRequired()],
    )
    notes = TextAreaField(
        "Internal Customer Notes (Optional)",
        validators=[Optional(), Length(max=4000)],
    )
