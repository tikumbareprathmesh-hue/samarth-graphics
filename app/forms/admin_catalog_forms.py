"""WTForms definitions for Phase 07 Services, Portfolio & Media administration."""

from __future__ import annotations

from flask_wtf import FlaskForm
from flask_wtf.file import FileField, MultipleFileField
from wtforms import (
    BooleanField,
    DateField,
    IntegerField,
    SelectField,
    StringField,
    TextAreaField,
)
from wtforms.validators import DataRequired, Length, NumberRange, Optional


class CategoryForm(FlaskForm):
    """Shared Add/Edit form for Service Categories and Portfolio Categories."""

    name_en = StringField(
        "English Category Name",
        validators=[
            DataRequired(message="English category name is required."),
            Length(max=120, message="English name cannot exceed 120 characters."),
        ],
    )
    name_mr = StringField(
        "Marathi Category Name",
        validators=[
            Optional(),
            Length(max=120, message="Marathi name cannot exceed 120 characters."),
        ],
    )
    description_en = TextAreaField(
        "English Description",
        validators=[Optional(), Length(max=2000)],
    )
    description_mr = TextAreaField(
        "Marathi Description",
        validators=[Optional(), Length(max=2000)],
    )
    slug = StringField(
        "URL Slug",
        validators=[
            Optional(),
            Length(max=140, message="Slug cannot exceed 140 characters."),
        ],
    )
    display_order = IntegerField(
        "Display Order",
        default=0,
        validators=[
            Optional(),
            NumberRange(min=0, max=99999, message="Display order must be 0 or greater."),
        ],
    )
    is_active = BooleanField("Active (visible on public filters)", default=True)
    service_domain = SelectField(
        "Service Category Group",
        choices=[
            ("banner", "Digital Banner Design"),
            ("bailgada_video", "Video Creation & Editing"),
            ("general", "Custom Graphic Design"),
        ],
        default="banner",
        validators=[Optional()],
    )
    parent_category_id = SelectField(
        "Parent Category (Optional Subcategory)",
        coerce=int,
        default=0,
        choices=[(0, "— Top-level Category —")],
        validate_choice=False,
        validators=[Optional()],
    )


class ServiceForm(FlaskForm):
    """Bilingual Add/Edit form for Services with cover image and pricing."""

    category_id = SelectField(
        "Category",
        coerce=int,
        validators=[DataRequired(message="Please select a service category.")],
    )
    slug = StringField(
        "URL Slug",
        validators=[Optional(), Length(max=140)],
    )
    service_domain = SelectField(
        "Creative Discipline",
        choices=[
            ("banner", "Digital Banner Design"),
            ("bailgada_video", "Video Creation & Editing"),
            ("general", "Custom Graphic Design"),
        ],
        default="banner",
        validators=[Optional()],
    )
    pricing_mode = SelectField(
        "Pricing Presentation",
        choices=[
            ("custom", "Direct Discussion / Custom Scope"),
            ("starting_from", "Starting From"),
            ("fixed", "Digital Package"),
            ("quotation_based", "On Enquiry"),
        ],
        default="custom",
        validators=[Optional()],
    )
    estimated_turnaround = StringField(
        "Estimated Completion / Turnaround (Optional)",
        validators=[Optional(), Length(max=120)],
    )
    starting_price = StringField(
        "Optional Starting Price (INR)",
        validators=[Optional(), Length(max=20)],
    )
    display_order = IntegerField(
        "Display Order",
        default=0,
        validators=[
            Optional(),
            NumberRange(min=0, max=99999, message="Display order must be 0 or greater."),
        ],
    )
    is_active = BooleanField("Active (visible in public catalog)", default=True)
    is_featured = BooleanField("Featured on Homepage", default=False)

    cover_image = FileField("Service Cover Image (JPG, PNG, or WebP)", validators=[Optional()])
    remove_cover_image = BooleanField("Remove existing cover image", default=False)
    image_alt_en = StringField(
        "Cover Image Alt Text (English)",
        validators=[Optional(), Length(max=255)],
    )
    image_alt_mr = StringField(
        "Cover Image Alt Text (Marathi)",
        validators=[Optional(), Length(max=255)],
    )

    title_en = StringField(
        "English Title",
        validators=[
            DataRequired(message="English service title is required."),
            Length(max=180),
        ],
    )
    short_description_en = TextAreaField(
        "English Short Description",
        validators=[Optional(), Length(max=320)],
    )
    description_en = TextAreaField(
        "English Full Description",
        validators=[DataRequired(message="English full description is required.")],
    )
    seo_title_en = StringField(
        "English SEO Title",
        validators=[Optional(), Length(max=180)],
    )
    seo_description_en = TextAreaField(
        "English SEO Description",
        validators=[Optional(), Length(max=320)],
    )

    title_mr = StringField(
        "Marathi Title",
        validators=[Optional(), Length(max=180)],
    )
    short_description_mr = TextAreaField(
        "Marathi Short Description",
        validators=[Optional(), Length(max=320)],
    )
    description_mr = TextAreaField(
        "Marathi Full Description",
        validators=[Optional()],
    )
    seo_title_mr = StringField(
        "Marathi SEO Title",
        validators=[Optional(), Length(max=180)],
    )
    seo_description_mr = TextAreaField(
        "Marathi SEO Description",
        validators=[Optional(), Length(max=320)],
    )


class PortfolioProjectForm(FlaskForm):
    """Bilingual Add/Edit form for Portfolio Projects with publishing and SEO controls."""

    category_id = SelectField(
        "Portfolio Category",
        coerce=int,
        validators=[DataRequired(message="Please select a portfolio category.")],
    )
    service_id = SelectField(
        "Related Service (Optional)",
        coerce=int,
        default=0,
        validators=[Optional()],
    )
    slug = StringField(
        "URL Slug",
        validators=[Optional(), Length(max=140)],
    )
    portfolio_domain = SelectField(
        "Work Category / Type",
        choices=[
            ("banner", "Banner Designs"),
            ("general", "Graphic Designs"),
            ("bailgada_video", "Video Creations / Bailgada Videos"),
        ],
        default="banner",
        validators=[Optional()],
    )
    dimensions_label = StringField(
        "Digital Format / Aspect Ratio (Optional, e.g. 1080x1080 or 9:16 Reel)",
        validators=[Optional(), Length(max=80)],
    )
    tags = StringField(
        "Tags (comma separated)",
        validators=[Optional(), Length(max=500)],
    )
    event_name = StringField(
        "Event / Race Name (Optional)",
        validators=[Optional(), Length(max=160)],
    )
    event_location = StringField(
        "Event Location (Optional)",
        validators=[Optional(), Length(max=160)],
    )
    client_name = StringField(
        "Client / Commission Reference (Optional)",
        validators=[Optional(), Length(max=140)],
    )
    completion_date = DateField(
        "Completion Date (Optional)",
        format="%Y-%m-%d",
        validators=[Optional()],
    )
    display_order = IntegerField(
        "Display Order",
        default=0,
        validators=[
            Optional(),
            NumberRange(min=0, max=99999, message="Display order must be 0 or greater."),
        ],
    )
    is_published = BooleanField("Published (visible on public portfolio)", default=False)
    is_featured = BooleanField("Featured on Homepage", default=False)
    client_showcase_consent = BooleanField(
        "Client Showcase Permission Confirmed (recommended before publishing client projects)",
        default=False,
    )
    video_file = FileField(
        "Showcase Video Upload (Optional, MP4/WebM/MOV)",
        validators=[Optional()],
    )
    remove_video = BooleanField("Remove uploaded showcase video", default=False)
    external_embed_url = StringField(
        "External Video URL (Optional HTTPS YouTube / Vimeo)",
        validators=[Optional(), Length(max=500)],
    )
    initial_images = MultipleFileField(
        "Initial Gallery Images (Optional, JPG/PNG/WebP)", validators=[Optional()]
    )

    title_en = StringField(
        "English Title",
        validators=[
            DataRequired(message="English project title is required."),
            Length(max=180),
        ],
    )
    short_description_en = TextAreaField(
        "English Short Description",
        validators=[Optional(), Length(max=320)],
    )
    description_en = TextAreaField(
        "English Full Description",
        validators=[Optional()],
    )
    seo_title_en = StringField(
        "English SEO Title",
        validators=[Optional(), Length(max=180)],
    )
    seo_description_en = TextAreaField(
        "English Meta Description",
        validators=[Optional(), Length(max=320)],
    )

    title_mr = StringField(
        "Marathi Title",
        validators=[Optional(), Length(max=180)],
    )
    short_description_mr = TextAreaField(
        "Marathi Short Description",
        validators=[Optional(), Length(max=320)],
    )
    description_mr = TextAreaField(
        "Marathi Full Description",
        validators=[Optional()],
    )
    seo_title_mr = StringField(
        "Marathi SEO Title",
        validators=[Optional(), Length(max=180)],
    )
    seo_description_mr = TextAreaField(
        "Marathi Meta Description",
        validators=[Optional(), Length(max=320)],
    )


class PortfolioMediaUploadForm(FlaskForm):
    """Batch image upload form for portfolio project galleries."""

    images = MultipleFileField("Select Images (JPG, PNG, WebP)")
    alt_text_en = StringField(
        "Default English Alt Text",
        validators=[Optional(), Length(max=255)],
    )
    alt_text_mr = StringField(
        "Default Marathi Alt Text",
        validators=[Optional(), Length(max=255)],
    )
    make_first_cover = BooleanField("Set first uploaded image as cover", default=False)


class PortfolioMediaUpdateForm(FlaskForm):
    """Per-item metadata update and optional file replacement form."""

    replacement_image = FileField("Replace Image (JPG, PNG, WebP)", validators=[Optional()])
    alt_text_en = StringField(
        "English Alt Text",
        validators=[Optional(), Length(max=255)],
    )
    alt_text_mr = StringField(
        "Marathi Alt Text",
        validators=[Optional(), Length(max=255)],
    )
    display_order = IntegerField(
        "Order",
        default=0,
        validators=[
            Optional(),
            NumberRange(min=0, max=99999, message="Display order must be 0 or greater."),
        ],
    )
    is_cover = BooleanField("Cover Image", default=False)


class AdminActionForm(FlaskForm):
    """CSRF-only POST form for toggle, delete, reorder, and cover-promotion actions."""

    pass
