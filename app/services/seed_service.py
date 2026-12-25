"""Idempotent RBAC seeding and secure Super Admin provisioning."""

from __future__ import annotations

from app.extensions import db, db_transaction
from app.models.activity import ActivityLog
from app.models.admin import Admin
from app.models.rbac import Permission, Role

INITIAL_PERMISSIONS: tuple[tuple[str, str, str, str], ...] = (
    ("dashboard.view", "dashboard", "View Dashboard", "Access admin dashboard and allowed metrics."),
    ("admins.view", "admins", "View Admins", "View administrator accounts."),
    ("admins.manage", "admins", "Manage Admins", "Create, update, and deactivate admins."),
    ("roles.view", "rbac", "View Roles", "View roles and permissions."),
    ("roles.manage", "rbac", "Manage Roles", "Assign roles and manage permissions."),
    ("services.view", "services", "View Services", "View services and categories."),
    ("services.manage", "services", "Manage Services", "Create, edit, and archive services."),
    ("portfolio.view", "portfolio", "View Portfolio", "View portfolio projects and media."),
    ("portfolio.manage", "portfolio", "Manage Portfolio", "Create, edit, and publish projects and videos."),
    ("customers.view", "customers", "View Customers", "View customer enquiry contacts."),
    ("customers.manage", "customers", "Manage Customers", "Create and update customer contact records."),
    ("enquiries.view", "enquiries", "View Enquiries", "View customer enquiries and files."),
    ("enquiries.manage", "enquiries", "Manage Enquiries", "Update enquiry statuses and notes."),
    ("enquiries.files.view", "enquiries", "View Enquiry Attachments", "Download private files uploaded alongside customer enquiries."),
    ("content.view", "content", "View Website Content", "View CMS blocks and translations."),
    ("content.manage", "content", "Manage Website Content", "Edit CMS blocks and translations."),
    ("cms.view", "content", "View CMS Sections", "View modular website CMS blocks and revisions."),
    ("cms.create", "content", "Create CMS Sections", "Create new website CMS sections as drafts."),
    ("cms.edit", "content", "Edit CMS Sections", "Modify CMS translations and structured block fields."),
    ("cms.publish", "content", "Publish CMS Content", "Approve and publish CMS content to live pages."),
    ("cms.unpublish", "content", "Unpublish CMS Content", "Withdraw published CMS blocks safely."),
    ("media.view", "media", "View Media Library", "Browse uploaded brand and CMS media assets."),
    ("media.upload", "media", "Upload Media Assets", "Upload verified brand, logo, favicon, and CMS assets."),
    ("media.edit", "media", "Edit Media Metadata", "Edit alt text, captions, and replace media assets."),
    ("media.delete", "media", "Delete Unused Media", "Delete unreferenced media assets safely."),
    ("seo.view", "seo", "View SEO Settings", "Inspect per-page SEO, Open Graph, and canonical metadata."),
    ("seo.manage", "seo", "Manage SEO Settings", "Update per-page SEO, Open Graph, and sitemap metadata."),
    ("settings.view", "settings", "View Settings", "View business site settings."),
    ("settings.manage", "settings", "Manage Settings", "Modify business site settings."),
    ("settings.business.view", "settings", "View Business Settings", "View business identity, contact, hours, and details."),
    ("settings.business.edit", "settings", "Edit Business Settings", "Update business profile, contact, hours, and social URLs."),
    ("settings.brand.manage", "settings", "Manage Brand Assets", "Configure business logos, favicons, and owner profile photo."),
    ("activity.view", "activity", "View Activity Logs", "Inspect admin activity audit trail."),
    ("backups.manage", "backups", "Manage Backups", "Create and verify database backups."),
)

INITIAL_ROLES: tuple[tuple[str, str, str, tuple[str, ...] | None], ...] = (
    (
        "super-admin",
        "Super Admin",
        "Full unrestricted system administration access.",
        None,  # None => grants every defined permission
    ),
    (
        "admin",
        "Admin",
        "Portfolio, service catalog, enquiry, and website management access.",
        (
            "dashboard.view",
            "admins.view",
            "roles.view",
            "services.view",
            "services.manage",
            "portfolio.view",
            "portfolio.manage",
            "customers.view",
            "customers.manage",
            "enquiries.view",
            "enquiries.manage",
            "enquiries.files.view",
            "content.view",
            "content.manage",
            "cms.view",
            "cms.create",
            "cms.edit",
            "cms.publish",
            "cms.unpublish",
            "media.view",
            "media.upload",
            "media.edit",
            "media.delete",
            "seo.view",
            "seo.manage",
            "settings.view",
            "settings.manage",
            "settings.business.view",
            "settings.business.edit",
            "settings.brand.manage",
            "activity.view",
            "backups.manage",
        ),
    ),
    (
        "content-manager",
        "Content Manager",
        "Manages services, portfolio showcase, videos, and bilingual website content.",
        (
            "dashboard.view",
            "services.view",
            "services.manage",
            "portfolio.view",
            "portfolio.manage",
            "content.view",
            "content.manage",
            "cms.view",
            "cms.create",
            "cms.edit",
            "cms.publish",
            "cms.unpublish",
            "media.view",
            "media.upload",
            "media.edit",
            "media.delete",
            "seo.view",
            "seo.manage",
            "settings.view",
            "settings.business.view",
        ),
    ),
)


_DEPRECATED_PERMISSION_CODES: frozenset[str] = frozenset(
    {
        "quotations.view",
        "quotations.create",
        "quotations.edit",
        "quotations.manage_status",
        "quotations.download",
        "quotations.revise",
        "quotations.configure_tax",
        "quotations.manage",
        "reports.view",
        "analytics.view",
        "analytics.enquiries.view",
        "analytics.quotations.view",
        "analytics.customers.view",
        "analytics.services.view",
        "analytics.activity.view",
        "analytics.export",
        "notifications.view",
        "notifications.manage",
        "followups.view",
        "followups.manage",
        "automation.manage",
        "communications.view",
        "communications.manage",
        "communications.settings.manage",
        "communications.analytics.view",
        "orders.view",
        "orders.create",
        "orders.manage",
        "orders.assign",
        "orders.update_status",
        "orders.upload_preview",
        "orders.upload_final",
        "orders.deliver",
        "orders.manage_payments",
        "orders.analytics.view",
        "orders.portfolio.showcase",
    }
)


def seed_rbac() -> dict[str, int]:
    """Idempotently create default RBAC roles, permissions, and mappings.

    Preserves existing custom role assignments and skips duplicates safely.
    """
    counts = {
        "permissions_created": 0,
        "roles_created": 0,
        "links_created": 0,
    }

    with db_transaction() as session:
        existing_perms = {
            perm.code: perm for perm in session.query(Permission).all()
        }
        for code, module, name, description in INITIAL_PERMISSIONS:
            if code not in existing_perms:
                perm = Permission(
                    code=code,
                    module=module,
                    name=name,
                    description=description,
                )
                session.add(perm)
                existing_perms[code] = perm
                counts["permissions_created"] += 1

        session.flush()

        obsolete_perms = [
            perm
            for code, perm in list(existing_perms.items())
            if code in _DEPRECATED_PERMISSION_CODES
        ]
        for perm in obsolete_perms:
            session.delete(perm)
            existing_perms.pop(perm.code, None)

        if obsolete_perms:
            session.flush()

        existing_roles = {role.slug: role for role in session.query(Role).all()}
        for slug, name, description, perm_codes in INITIAL_ROLES:
            role = existing_roles.get(slug)
            if role is None:
                role = Role(
                    slug=slug,
                    name=name,
                    description=description,
                    is_system=True,
                )
                session.add(role)
                existing_roles[slug] = role
                counts["roles_created"] += 1

            target_codes = (
                list(existing_perms.keys()) if perm_codes is None else list(perm_codes)
            )
            current_codes = {perm.code for perm in role.permissions}
            for code in target_codes:
                if code not in current_codes and code in existing_perms:
                    role.permissions.append(existing_perms[code])
                    counts["links_created"] += 1

        session.add(
            ActivityLog.record(
                action="seed",
                entity_type="rbac",
                description="Executed idempotent RBAC seed.",
                details=counts,
            )
        )

    return counts


def create_superadmin(
    *,
    username: str,
    email: str,
    full_name: str,
    password: str,
) -> Admin:
    """Create a Super Admin account safely without hardcoded default credentials."""
    normalized_username = (username or "").strip().lower()
    normalized_email = (email or "").strip().lower()

    if db.session.query(Admin).filter_by(username=normalized_username).first():
        raise ValueError(f"Admin with username '{normalized_username}' already exists.")
    if db.session.query(Admin).filter_by(email=normalized_email).first():
        raise ValueError(f"Admin with email '{normalized_email}' already exists.")

    super_role = db.session.query(Role).filter_by(slug="super-admin").first()
    if super_role is None:
        seed_rbac()
        super_role = db.session.query(Role).filter_by(slug="super-admin").first()

    assert super_role is not None

    with db_transaction() as session:
        admin = Admin(
            username=normalized_username,
            email=normalized_email,
            full_name=full_name,
            is_active=True,
            is_superadmin=True,
        )
        admin.set_password(password)
        admin.roles.append(super_role)
        session.add(admin)
        session.flush()

        session.add(
            ActivityLog.record(
                action="create",
                entity_type="admin",
                entity_id=admin.id,
                description=f"Provisioned Super Admin account '{admin.username}'.",
                details={"username": admin.username, "role": "super-admin"},
            )
        )

    return admin


def seed_portfolio_catalog() -> dict[str, int]:
    """Idempotently create the 8 portfolio categories, 10 confirmed services, and verified logo phone."""
    from app.models.content import SiteSetting
    from app.models.portfolio import PortfolioCategory
    from app.models.service import Service, ServiceCategory, ServiceTranslation

    counts = {
        "service_categories_created": 0,
        "services_created": 0,
        "portfolio_categories_created": 0,
        "settings_created": 0,
    }

    service_cats = (
        ("digital-banner-design", "banner", "Digital Banner Design", "डिजिटल बॅनर डिझाइन", 1),
        ("video-creation-editing", "bailgada_video", "Video Creation & Editing", "व्हिडिओ निर्मिती आणि एडिटिंग", 2),
        ("custom-graphic-design", "general", "Custom Graphic Design", "कस्टम ग्राफिक डिझाइन", 3),
    )

    services_spec = (
        (
            "festival-banners",
            "digital-banner-design",
            "banner",
            1,
            True,
            "Festival Banners",
            "Vibrant digital festival greetings and celebration banners crafted for WhatsApp and social media, delivered as high-resolution digital image files.",
            "सण आणि उत्सव बॅनर्स",
            "सण-उत्सवाच्या शुभेच्छांसाठी सोशल मीडिया व WhatsApp वर शेअर करण्यासाठी आकर्षक डिजिटल बॅनर्स (फक्त डिजिटल फाइल्स).",
        ),
        (
            "event-banners",
            "digital-banner-design",
            "banner",
            2,
            True,
            "Event Banners",
            "Custom digital banners for public programs, cultural gatherings, competitions, and special announcements — delivered online.",
            "कार्यक्रम बॅनर्स",
            "सार्वजनिक कार्यक्रम, सांस्कृतिक सोहळे आणि स्पर्धांसाठी आकर्षक डिजिटल बॅनर डिझाइन्स — थेट ऑनलाइन फाइल डिलिव्हरी.",
        ),
        (
            "birthday-wedding-banners",
            "digital-banner-design",
            "banner",
            3,
            True,
            "Birthday & Wedding Banners",
            "Personalized digital birthday wishes, wedding invitations, and milestone banners delivered directly as shareable digital images.",
            "वाढदिवस आणि लग्न बॅनर्स",
            "वाढदिवसाच्या शुभेच्छा, लग्ननिमंत्रण व खास सोहळ्यांसाठी वैयक्तिक डिजिटल बॅनर डिझाइन्स.",
        ),
        (
            "political-promotional-banners",
            "digital-banner-design",
            "banner",
            4,
            True,
            "Political & Business Banners",
            "Impactful political campaign banners and business promotional creatives crafted for social feeds and digital circulation.",
            "राजकीय व व्यवसाय जाहिरात बॅनर्स",
            "राजकीय प्रचार, सामाजिक उपक्रम आणि व्यावसायिक जाहिरातींसाठी प्रभावी डिजिटल बॅनर्स.",
        ),
        (
            "social-media-creatives",
            "digital-banner-design",
            "banner",
            5,
            True,
            "Social Media Creatives",
            "Scroll-stopping Instagram, Facebook, and WhatsApp status posters designed exclusively for digital branding.",
            "सोशल मीडिया क्रिएटिव्ह्ज",
            "Instagram, Facebook आणि WhatsApp स्टेटससाठी आकर्षक डिजिटल पोस्ट्स व क्रिएटिव्ह्ज.",
        ),
        (
            "custom-graphic-design",
            "custom-graphic-design",
            "general",
            6,
            False,
            "Custom Graphic Design Services",
            "Original digital logos, invitation graphics, brand visuals, and custom graphic design files tailored to your idea.",
            "कस्टम ग्राफिक डिझाइन सेवा",
            "लोगो, डिजिटल निमंत्रण पत्रिका आणि व्यवसायासाठी कस्टम डिजिटल ग्राफिक डिझाइन्स.",
        ),
        (
            "bailgada-competition-videos",
            "video-creation-editing",
            "bailgada_video",
            7,
            True,
            "Bailgada Competition Videos",
            "High-energy Bailgada Sharyat race edits, dynamic Marathi titles, beat sync, and highlight reels delivered digitally online.",
            "बैलगाडा शर्यत व्हिडिओ निर्मिती",
            "बैलगाडा शर्यतीचे दमदार व्हिडिओ एडिटिंग, थरारक मोशन टायटल्स आणि हायलाइट रील्स डिजिटल फाइल स्वरूपात.",
        ),
        (
            "promotional-event-videos",
            "video-creation-editing",
            "bailgada_video",
            8,
            True,
            "Promotional Videos, Reels & Custom Editing",
            "Engaging business promos, event highlight videos, social media reels, and custom video editing delivered as digital video files.",
            "प्रमोशनल व्हिडिओ, रील्स आणि कस्टम एडिटिंग",
            "व्यवसाय जाहिरात व्हिडिओ, कार्यक्रमांचे व्हिडिओ, सोशल मीडिया रील्स आणि कस्टम व्हिडिओ एडिटिंग सेवा.",
        ),
    )

    portfolio_cats = (
        ("banner-designs", "banner", "Banner Designs", "बॅनर डिझाइन्स", 1),
        ("graphic-designs", "general", "Graphic Designs", "ग्राफिक डिझाइन्स", 2),
        ("video-creations", "bailgada_video", "Video Creations", "व्हिडिओ निर्मिती", 3),
        ("bailgada-videos", "bailgada_video", "Bailgada Videos", "बैलगाडा व्हिडिओ", 4),
    )

    with db_transaction() as session:
        existing_scats = {
            c.slug: c for c in session.query(ServiceCategory).filter(ServiceCategory.deleted_at.is_(None)).all()
        }
        for slug, domain, name_en, name_mr, order in service_cats:
            if slug not in existing_scats:
                cat = ServiceCategory(
                    slug=slug,
                    service_domain=domain,
                    name_en=name_en,
                    name_mr=name_mr,
                    display_order=order,
                    is_active=True,
                )
                session.add(cat)
                session.flush()
                existing_scats[slug] = cat
                counts["service_categories_created"] += 1

        existing_svcs = {
            s.slug: s for s in session.query(Service).filter(Service.deleted_at.is_(None)).all()
        }
        for slug, cat_slug, domain, order, featured, t_en, d_en, t_mr, d_mr in services_spec:
            if slug not in existing_svcs:
                cat = existing_scats[cat_slug]
                svc = Service(
                    category_id=cat.id,
                    slug=slug,
                    service_domain=domain,
                    pricing_mode="custom",
                    starting_price=None,
                    estimated_turnaround=None,
                    display_order=order,
                    is_featured=featured,
                    is_active=True,
                )
                session.add(svc)
                session.flush()
                session.add(
                    ServiceTranslation(
                        service_id=svc.id,
                        language_code="en",
                        title=t_en,
                        short_description=d_en,
                        description=d_en,
                    )
                )
                session.add(
                    ServiceTranslation(
                        service_id=svc.id,
                        language_code="mr",
                        title=t_mr,
                        short_description=d_mr,
                        description=d_mr,
                    )
                )
                counts["services_created"] += 1

        existing_pcats = {
            c.slug: c for c in session.query(PortfolioCategory).filter(PortfolioCategory.deleted_at.is_(None)).all()
        }
        for slug, _domain, name_en, name_mr, order in portfolio_cats:
            if slug not in existing_pcats:
                pcat = PortfolioCategory(
                    slug=slug,
                    name_en=name_en,
                    name_mr=name_mr,
                    display_order=order,
                    is_active=True,
                )
                session.add(pcat)
                counts["portfolio_categories_created"] += 1

        verified_settings = {
            "business_name": ("string", True, "Samarth Graphics", "समर्थ ग्राफिक्स"),
            "business_tagline": ("string", True, "Your Vision, Our Creativity.", "कला आमची, ओळख तुमची!"),
            "short_description": (
                "text",
                True,
                "We create impactful digital banners and engaging videos that bring your ideas to life — delivered online as digital files.",
                "तुमच्या कल्पनांना देतो आकर्षक डिजिटल रूप! दर्जेदार बॅनर डिझाइन आणि व्हिडिओ निर्मितीसाठी संपर्क साधा.",
            ),
            # Phone number visible directly on official brand artwork app/static/images/samarth.jpg (8329298812)
            "contact_phone": ("string", True, "+91 8329298812", "+91 8329298812"),
            "whatsapp_number": ("string", True, "918329298812", "918329298812"),
        }
        existing_settings = {
            s.setting_key: s for s in session.query(SiteSetting).all()
        }
        for key, (vtype, is_pub, val_en, val_mr) in verified_settings.items():
            if key not in existing_settings:
                session.add(
                    SiteSetting(
                        setting_key=key,
                        setting_group="business" if key != "contact_phone" and key != "whatsapp_number" else "contact",
                        value_type=vtype,
                        is_public=is_pub,
                        value_en=val_en,
                        value_mr=val_mr,
                    )
                )
                counts["settings_created"] += 1

    return counts


def seed_demo_portfolio() -> dict[str, int]:
    """Idempotently populate demo showcase posts backed by bundled static artwork.

    Only inserts demo projects when the portfolio table has no active published
    projects yet, so real admin-created posts are never overwritten or cluttered.
    """
    from app.models import utc_now
    from app.models.portfolio import (
        PortfolioCategory,
        PortfolioMedia,
        PortfolioProject,
        PortfolioTranslation,
    )

    counts = {"projects_created": 0}

    with db_transaction() as session:
        existing_published = (
            session.query(PortfolioProject)
            .filter(
                PortfolioProject.deleted_at.is_(None),
                PortfolioProject.is_published.is_(True),
            )
            .count()
        )
        if existing_published > 0:
            return counts

        categories = {
            cat.slug: cat
            for cat in session.query(PortfolioCategory)
            .filter(PortfolioCategory.deleted_at.is_(None))
            .all()
        }
        banner_cat = categories.get("banner-designs")
        graphic_cat = categories.get("graphic-designs") or banner_cat
        if banner_cat is None:
            return counts

        demo_items = (
            (
                "bailgada-sharyat-poster",
                banner_cat,
                "banner",
                "static/images/bail-hero.jpg",
                True,
                1,
                "Bailgada Sharyat Championship Poster",
                "High-energy digital poster crafted for Bailgada Sharyat promotions and social feeds.",
                "बैलगाडा शर्यत चॅम्पियनशिप पोस्टर",
                "बैलगाडा शर्यतीच्या प्रचारासाठी आणि सोशल मीडियासाठी तयार केलेले दमदार डिजिटल पोस्टर.",
            ),
            (
                "bailgada-race-highlight-banner",
                banner_cat,
                "banner",
                "static/images/bailgada.jpg",
                True,
                2,
                "Bailgada Sharyat Digital Banner",
                "Bold Marathi typography and action visuals designed for WhatsApp and Instagram sharing.",
                "बैलगाडा शर्यत डिजिटल बॅनर",
                "WhatsApp आणि Instagram साठी आकर्षक मराठी टायपोग्राफीसह तयार केलेले शर्यत बॅनर.",
            ),
            (
                "khandoba-devotional-banner",
                banner_cat,
                "banner",
                "static/images/khandoba.jpg",
                True,
                3,
                "Shri Khandoba Devotional Banner",
                "Festive devotional digital artwork created for temple events and social media wishes.",
                "श्री खंडोबा देवस्थान डिजिटल बॅनर",
                "उत्सव व देवस्थान कार्यक्रमांसाठी आणि सोशल मीडिया शुभेच्छांसाठी आकर्षक डिजिटल डिझाइन.",
            ),
            (
                "tuljabhavani-festival-poster",
                graphic_cat,
                "general",
                "static/images/tuljabhavani.jpg",
                True,
                4,
                "Shri Tuljabhavani Festive Artwork",
                "Vibrant devotional graphic design tailored for Navratri and cultural celebrations.",
                "श्री तुळजाभवानी उत्सव ग्राफिक डिझाइन",
                "नवरात्र आणि सांस्कृतिक उत्सवांसाठी तयार केलेली आकर्षक व दर्जेदार डिजिटल कलाकृती.",
            ),
            (
                "swami-samarth-digital-design",
                graphic_cat,
                "general",
                "static/images/swami_samarth.png",
                False,
                5,
                "Shri Swami Samarth Digital Graphic",
                "Serene devotional digital portrait graphic formatted for mobile status and social posts.",
                "श्री स्वामी समर्थ डिजिटल ग्राफिक",
                "मोबाईल स्टेटस आणि सोशल मीडिया पोस्टसाठी तयार केलेले भक्तीमय डिजिटल ग्राफिक.",
            ),
            (
                "samarth-graphics-brand-showcase",
                graphic_cat,
                "general",
                "static/images/samarth.jpg",
                False,
                6,
                "Samarth Graphics Brand Poster",
                "Official creative studio brand poster showcasing our digital banner and video services.",
                "समर्थ ग्राफिक्स ब्रँड पोस्टर",
                "आमच्या डिजिटल बॅनर आणि व्हिडिओ सेवांची ओळख करून देणारे अधिकृत ब्रँड पोस्टर.",
            ),
        )

        now = utc_now()
        for (
            slug,
            category,
            domain,
            image_path,
            is_featured,
            order,
            title_en,
            desc_en,
            title_mr,
            desc_mr,
        ) in demo_items:
            if session.query(PortfolioProject).filter_by(slug=slug).first():
                continue
            project = PortfolioProject(
                category_id=category.id,
                slug=slug,
                portfolio_domain=domain,
                is_featured=is_featured,
                is_published=True,
                published_at=now,
                display_order=order,
            )
            session.add(project)
            session.flush()
            session.add(
                PortfolioTranslation(
                    project_id=project.id,
                    language_code="en",
                    title=title_en,
                    short_description=desc_en,
                    description=desc_en,
                )
            )
            session.add(
                PortfolioTranslation(
                    project_id=project.id,
                    language_code="mr",
                    title=title_mr,
                    short_description=desc_mr,
                    description=desc_mr,
                )
            )
            session.add(
                PortfolioMedia(
                    project_id=project.id,
                    image_path=image_path,
                    alt_text_en=title_en,
                    alt_text_mr=title_mr,
                    display_order=1,
                    is_cover=True,
                )
            )
            counts["projects_created"] += 1

    return counts
