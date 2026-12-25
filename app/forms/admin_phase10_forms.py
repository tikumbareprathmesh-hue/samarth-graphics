"""WTForms definitions for Phase 10 Business Settings, Brand Assets, CMS, Media & SEO."""

from __future__ import annotations

from flask_wtf import FlaskForm
from flask_wtf.file import FileField
from wtforms import (
    BooleanField,
    IntegerField,
    SelectField,
    StringField,
    TextAreaField,
)
from wtforms.validators import DataRequired, Length, NumberRange, Optional


class BusinessSettingsForm(FlaskForm):
    """Comprehensive bilingual studio & owner profile, contact, address, hours, social & footer form."""

    # General & Owner Identity
    business_name_en = StringField("Business Display Name (English)", validators=[Optional(), Length(max=160)])
    business_name_mr = StringField("Business Display Name (Marathi)", validators=[Optional(), Length(max=160)])
    registered_business_name_en = StringField("Registered Business Name (English)", validators=[Optional(), Length(max=180)])
    registered_business_name_mr = StringField("Registered Business Name (Marathi)", validators=[Optional(), Length(max=180)])
    owner_name_en = StringField("Owner / Founder Name (English)", validators=[Optional(), Length(max=120)])
    owner_name_mr = StringField("Owner / Founder Name (Marathi)", validators=[Optional(), Length(max=120)])
    experience_years_en = StringField("Experience Label (English, Optional e.g. 8+ Years)", validators=[Optional(), Length(max=80)])
    experience_years_mr = StringField("Experience Label (Marathi, Optional e.g. ८+ वर्षे अनुभव)", validators=[Optional(), Length(max=80)])
    business_tagline_en = StringField("Business Tagline (English)", validators=[Optional(), Length(max=180)])
    business_tagline_mr = StringField("Business Tagline (Marathi)", validators=[Optional(), Length(max=180)])
    short_description_en = TextAreaField("Short Business Description (English)", validators=[Optional(), Length(max=600)])
    short_description_mr = TextAreaField("Short Business Description (Marathi)", validators=[Optional(), Length(max=600)])

    # Contact
    contact_phone = StringField("Primary Phone Number", validators=[Optional(), Length(max=24)])
    secondary_phone = StringField("Secondary Phone Number", validators=[Optional(), Length(max=24)])
    whatsapp_number = StringField("WhatsApp Number", validators=[Optional(), Length(max=24)])
    contact_email = StringField("Primary Email Address", validators=[Optional(), Length(max=254)])
    secondary_email = StringField("Secondary Email Address", validators=[Optional(), Length(max=254)])

    # Address
    business_address_en = TextAreaField("Street Address (English)", validators=[Optional(), Length(max=500)])
    business_address_mr = TextAreaField("Street Address (Marathi)", validators=[Optional(), Length(max=500)])
    city_en = StringField("City (English)", validators=[Optional(), Length(max=100)])
    city_mr = StringField("City (Marathi)", validators=[Optional(), Length(max=100)])
    state_en = StringField("State (English)", validators=[Optional(), Length(max=100)])
    state_mr = StringField("State (Marathi)", validators=[Optional(), Length(max=100)])
    pin_code = StringField("PIN Code", validators=[Optional(), Length(max=12)])
    country_en = StringField("Country (English)", validators=[Optional(), Length(max=80)])
    country_mr = StringField("Country (Marathi)", validators=[Optional(), Length(max=80)])
    map_link = StringField("Google Maps / Location URL", validators=[Optional(), Length(max=500)])

    # Operating Hours
    business_hours_display = SelectField(
        "Business Hours Display Preference",
        choices=[("show", "Show Configured Hours Publicly"), ("hide", "Hide Business Hours Publicly")],
        default="show",
        validators=[DataRequired()],
    )
    working_days_en = StringField("Working Days (English)", validators=[Optional(), Length(max=120)])
    working_days_mr = StringField("Working Days (Marathi)", validators=[Optional(), Length(max=120)])
    opening_time = StringField("Opening Time", validators=[Optional(), Length(max=40)])
    closing_time = StringField("Closing Time", validators=[Optional(), Length(max=40)])
    holiday_info_en = StringField("Holiday Information (English)", validators=[Optional(), Length(max=160)])
    holiday_info_mr = StringField("Holiday Information (Marathi)", validators=[Optional(), Length(max=160)])
    business_hours_en = StringField("Formatted Hours Override (English, Optional)", validators=[Optional(), Length(max=200)])
    business_hours_mr = StringField("Formatted Hours Override (Marathi, Optional)", validators=[Optional(), Length(max=200)])

    # Social Media
    social_instagram = StringField("Instagram URL", validators=[Optional(), Length(max=500)])
    social_facebook = StringField("Facebook URL", validators=[Optional(), Length(max=500)])
    social_linkedin = StringField("LinkedIn URL", validators=[Optional(), Length(max=500)])
    social_youtube = StringField("YouTube URL", validators=[Optional(), Length(max=500)])
    social_other_label_en = StringField("Other Social Label (English)", validators=[Optional(), Length(max=60)])
    social_other_label_mr = StringField("Other Social Label (Marathi)", validators=[Optional(), Length(max=60)])
    social_other_url = StringField("Other Social URL", validators=[Optional(), Length(max=500)])

    # Footer Configuration
    footer_description_en = TextAreaField("Footer Studio Description (English)", validators=[Optional(), Length(max=500)])
    footer_description_mr = TextAreaField("Footer Studio Description (Marathi)", validators=[Optional(), Length(max=500)])
    footer_show_contact = BooleanField("Display Contact Details in Footer", default=True)
    footer_show_address = BooleanField("Display Address in Footer", default=True)
    footer_show_socials = BooleanField("Display Social Links in Footer", default=True)
    footer_quick_links = TextAreaField("Custom Footer Quick Links (One per line: Label EN | Label MR | /path/)", validators=[Optional(), Length(max=3000)])
    footer_copyright_en = StringField("Copyright Line (English)", validators=[Optional(), Length(max=180)])
    footer_copyright_mr = StringField("Copyright Line (Marathi)", validators=[Optional(), Length(max=180)])
    footer_cta_label_en = StringField("Optional Footer CTA Label (English)", validators=[Optional(), Length(max=80)])
    footer_cta_label_mr = StringField("Optional Footer CTA Label (Marathi)", validators=[Optional(), Length(max=80)])
    footer_cta_url = StringField("Optional Footer CTA Relative Path", validators=[Optional(), Length(max=200)])


class BrandAssetsForm(FlaskForm):
    """Assign existing Media Library assets or upload fresh logos/favicon/OG images."""

    logo_asset_key = SelectField("Primary Logo (Light Backgrounds)", validators=[Optional()])
    logo_file = FileField("Upload New Primary Logo (PNG, JPG, WebP)", validators=[Optional()])

    logo_dark_asset_key = SelectField("Alternate Logo (Dark Backgrounds)", validators=[Optional()])
    logo_dark_file = FileField("Upload New Dark-Background Logo (PNG, JPG, WebP)", validators=[Optional()])

    favicon_asset_key = SelectField("Site Favicon", validators=[Optional()])
    favicon_file = FileField("Upload New Favicon (PNG, ICO, WebP)", validators=[Optional()])

    og_image_asset_key = SelectField("Default Social Share (OG) Image", validators=[Optional()])
    og_image_file = FileField("Upload New Default OG Image (PNG, JPG, WebP)", validators=[Optional()])

    owner_photo_asset_key = SelectField("Owner / Studio Photograph (About Section)", validators=[Optional()])
    owner_photo_file = FileField("Upload New Owner / Studio Photograph (PNG, JPG, WebP)", validators=[Optional()])


class CmsBlockForm(FlaskForm):
    """Create or edit bilingual CMS page section with safe structured fields & draft/publish."""

    page_key = SelectField("Target Page", validators=[DataRequired()])
    section_key = StringField("Section Key (e.g. hero, intro, mission, section_1)", validators=[DataRequired(), Length(max=100)])
    display_order = IntegerField("Display Order", default=0, validators=[Optional(), NumberRange(min=0, max=99999)])
    is_active = BooleanField("Section Enabled (renders when Published)", default=True)
    media_asset_id = SelectField("Optional Media Library Image", coerce=int, validators=[Optional()])

    eyebrow_en = StringField("Eyebrow / Kicker (English, Optional)", validators=[Optional(), Length(max=120)])
    title_en = StringField("Heading (English)", validators=[Optional(), Length(max=255)])
    body_en = TextAreaField("Body Copy (English)", validators=[Optional(), Length(max=10000)])
    primary_cta_label_en = StringField("Primary Action Label (English, Optional)", validators=[Optional(), Length(max=80)])
    primary_cta_url_en = StringField("Primary Action Path (e.g. /en/portfolio/)", validators=[Optional(), Length(max=200)])
    secondary_cta_label_en = StringField("Secondary Action Label (English, Optional)", validators=[Optional(), Length(max=80)])
    secondary_cta_url_en = StringField("Secondary Action Path (e.g. /en/contact/)", validators=[Optional(), Length(max=200)])

    eyebrow_mr = StringField("Eyebrow / Kicker (Marathi, Optional)", validators=[Optional(), Length(max=120)])
    title_mr = StringField("Heading (Marathi)", validators=[Optional(), Length(max=255)])
    body_mr = TextAreaField("Body Copy (Marathi)", validators=[Optional(), Length(max=10000)])
    primary_cta_label_mr = StringField("Primary Action Label (Marathi, Optional)", validators=[Optional(), Length(max=80)])
    primary_cta_url_mr = StringField("Primary Action Path (e.g. /mr/portfolio/)", validators=[Optional(), Length(max=200)])
    secondary_cta_label_mr = StringField("Secondary Action Label (Marathi, Optional)", validators=[Optional(), Length(max=80)])
    secondary_cta_url_mr = StringField("Secondary Action Path (e.g. /mr/contact/)", validators=[Optional(), Length(max=200)])


class MediaUploadForm(FlaskForm):
    """Upload validated brand or CMS image into Media Library."""

    category = SelectField(
        "Asset Category",
        choices=[
            ("cms", "General / CMS Section Image"),
            ("banner", "Homepage / Page Banner"),
            ("brand", "Brand Identity Image"),
            ("logo", "Logo Asset"),
            ("favicon", "Favicon (PNG, ICO, WebP)"),
            ("seo", "Social Share / OG Image"),
        ],
        default="cms",
        validators=[DataRequired()],
    )
    image_file = FileField("Image File", validators=[DataRequired(message="Select an image file.")])
    alt_text_en = StringField("Alt Text (English)", validators=[Optional(), Length(max=255)])
    alt_text_mr = StringField("Alt Text (Marathi)", validators=[Optional(), Length(max=255)])
    caption_en = StringField("Caption (English, Optional)", validators=[Optional(), Length(max=400)])
    caption_mr = StringField("Caption (Marathi, Optional)", validators=[Optional(), Length(max=400)])
    is_decorative = BooleanField("Decorative image only (suppress alt text)", default=False)


class MediaMetadataForm(FlaskForm):
    """Edit MediaAsset metadata and accessibility labels."""

    category = SelectField(
        "Asset Category",
        choices=[
            ("cms", "General / CMS Section Image"),
            ("banner", "Homepage / Page Banner"),
            ("brand", "Brand Identity Image"),
            ("logo", "Logo Asset"),
            ("favicon", "Favicon"),
            ("seo", "Social Share / OG Image"),
            ("general", "General Archive"),
        ],
        validators=[DataRequired()],
    )
    alt_text_en = StringField("Alt Text (English)", validators=[Optional(), Length(max=255)])
    alt_text_mr = StringField("Alt Text (Marathi)", validators=[Optional(), Length(max=255)])
    caption_en = StringField("Caption (English, Optional)", validators=[Optional(), Length(max=400)])
    caption_mr = StringField("Caption (Marathi, Optional)", validators=[Optional(), Length(max=400)])
    is_decorative = BooleanField("Decorative image only (suppress alt text)", default=False)


class MediaReplaceForm(FlaskForm):
    """Replace an existing MediaAsset binary safely."""

    replacement_file = FileField("Replacement Image File", validators=[DataRequired(message="Choose a replacement file.")])


class PageSeoPairForm(FlaskForm):
    """Bilingual English + Marathi per-page SEO, Open Graph & robots metadata form."""

    en_seo_title = StringField("SEO Title (English)", validators=[Optional(), Length(max=160)])
    en_meta_description = TextAreaField("Meta Description (English)", validators=[Optional(), Length(max=320)])
    en_canonical_url = StringField("Canonical URL Override (English, Optional)", validators=[Optional(), Length(max=500)])
    en_og_title = StringField("Open Graph Title (English, Optional)", validators=[Optional(), Length(max=160)])
    en_og_description = TextAreaField("Open Graph Description (English, Optional)", validators=[Optional(), Length(max=320)])
    en_og_image_asset_id = SelectField("Open Graph Image (English)", coerce=int, validators=[Optional()])
    en_robots_directive = SelectField(
        "Robots Directive (English)",
        choices=[
            ("index, follow", "Index, Follow (Default)"),
            ("noindex, follow", "NoIndex, Follow (Exclude from Sitemap)"),
            ("index, nofollow", "Index, NoFollow"),
            ("noindex, nofollow", "NoIndex, NoFollow (Exclude from Sitemap)"),
        ],
        default="index, follow",
        validators=[DataRequired()],
    )

    mr_seo_title = StringField("SEO Title (Marathi)", validators=[Optional(), Length(max=160)])
    mr_meta_description = TextAreaField("Meta Description (Marathi)", validators=[Optional(), Length(max=320)])
    mr_canonical_url = StringField("Canonical URL Override (Marathi, Optional)", validators=[Optional(), Length(max=500)])
    mr_og_title = StringField("Open Graph Title (Marathi, Optional)", validators=[Optional(), Length(max=160)])
    mr_og_description = TextAreaField("Open Graph Description (Marathi, Optional)", validators=[Optional(), Length(max=320)])
    mr_og_image_asset_id = SelectField("Open Graph Image (Marathi)", coerce=int, validators=[Optional()])
    mr_robots_directive = SelectField(
        "Robots Directive (Marathi)",
        choices=[
            ("index, follow", "Index, Follow (Default)"),
            ("noindex, follow", "NoIndex, Follow (Exclude from Sitemap)"),
            ("index, nofollow", "Index, NoFollow"),
            ("noindex, nofollow", "NoIndex, NoFollow (Exclude from Sitemap)"),
        ],
        default="index, follow",
        validators=[DataRequired()],
    )
