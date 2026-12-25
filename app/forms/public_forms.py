"""Public Contact and Project Enquiry forms with bilingual server validation."""

from __future__ import annotations

from datetime import datetime, timezone

from flask_wtf import FlaskForm
from wtforms import (
    BooleanField,
    DateField,
    HiddenField,
    IntegerField,
    SelectField,
    StringField,
    TextAreaField,
)
from wtforms.validators import DataRequired, Length, NumberRange, Optional, ValidationError

from app.models.validators import normalize_phone, validate_email
from app.services.i18n import translate


def _validate_optional_email(_form, field) -> None:
    if field.data and str(field.data).strip():
        try:
            validate_email(field.data, required=False)
        except ValueError as exc:
            raise ValidationError(translate("forms.error_invalid_email")) from exc


def _validate_required_email(_form, field) -> None:
    if not field.data or not str(field.data).strip():
        raise ValidationError(translate("forms.error_required"))
    try:
        validate_email(field.data, required=True)
    except ValueError as exc:
        raise ValidationError(translate("forms.error_invalid_email")) from exc


def _validate_required_phone(_form, field) -> None:
    if not field.data or not str(field.data).strip():
        raise ValidationError(translate("forms.error_required"))
    try:
        normalize_phone(field.data, required=True)
    except ValueError as exc:
        raise ValidationError(translate("forms.error_invalid_phone")) from exc


def _validate_future_or_today_date(_form, field) -> None:
    if field.data is not None:
        today_utc = datetime.now(timezone.utc).date()
        if field.data < today_utc:
            raise ValidationError(translate("forms.error_past_deadline"))


class _BasePublicEnquiryForm(FlaskForm):
    """Shared customer contact fields and anti-spam controls."""

    full_name = StringField(
        validators=[
            DataRequired(),
            Length(min=2, max=140),
        ]
    )
    phone = StringField(validators=[_validate_required_phone, Length(max=24)])
    contact_preference = SelectField(
        choices=[
            ("WhatsApp", "WhatsApp"),
            ("Phone", "Phone"),
            ("Email", "Email"),
            ("Any", "Any"),
        ],
        default="WhatsApp",
    )
    website_hp = StringField(validators=[Optional(), Length(max=100)])
    form_ts = HiddenField()

    def localize_labels_and_choices(self) -> None:
        """Populate localized labels and preference choices for the active language."""
        self.full_name.validators[0].message = translate("forms.error_required")
        self.contact_preference.choices = [
            ("WhatsApp", translate("forms.pref_whatsapp")),
            ("Phone", translate("forms.pref_phone")),
            ("Email", translate("forms.pref_email")),
            ("Any", translate("forms.pref_any")),
        ]


class ContactForm(_BasePublicEnquiryForm):
    """Public Contact Us enquiry form."""

    email = StringField(validators=[_validate_required_email, Length(max=254)])
    subject = StringField(validators=[DataRequired(), Length(min=2, max=200)])
    message = TextAreaField(validators=[DataRequired(), Length(min=5, max=4000)])

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.localize_labels_and_choices()
        self.subject.validators[0].message = translate("forms.error_required")
        self.message.validators[0].message = translate("forms.error_required")


class QuoteRequestForm(_BasePublicEnquiryForm):
    """Public Creative Project Enquiry form."""

    email = StringField(validators=[_validate_optional_email, Length(max=254)])
    service_slug = SelectField(choices=[], validators=[Optional()])
    subject = StringField(validators=[DataRequired(), Length(min=2, max=200)])
    description = TextAreaField(validators=[DataRequired(), Length(min=5, max=5000)])
    quantity = IntegerField(
        validators=[
            Optional(),
            NumberRange(min=1, max=10_000_000),
        ]
    )
    dimensions = StringField(validators=[Optional(), Length(max=120)])
    deadline = DateField(
        format="%Y-%m-%d",
        validators=[Optional(), _validate_future_or_today_date],
    )
    privacy_consent = BooleanField(validators=[DataRequired()])

    def __init__(self, *args, service_choices: list[dict[str, str]] | None = None, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.localize_labels_and_choices()
        self.subject.validators[0].message = translate("forms.error_required")
        self.description.validators[0].message = translate("forms.error_required")
        self.quantity.validators[1].message = translate("forms.error_invalid_quantity")
        self.privacy_consent.validators[0].message = translate("forms.error_consent")

        choices = [("", translate("forms.service_none"))]
        for svc in service_choices or ():
            choices.append((svc["slug"], svc["title"]))
        self.service_slug.choices = choices
