"""Flask CLI commands for database initialization, RBAC seeding, admin setup, and backup."""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

import click
from flask_migrate import upgrade as alembic_upgrade
from sqlalchemy import text

from app.extensions import db
from app.services.backup_service import create_sqlite_backup
from app.services.seed_service import (
    create_superadmin,
    seed_portfolio_catalog,
    seed_rbac,
)

if TYPE_CHECKING:
    from flask import Flask


def register_cli_commands(app: Flask) -> None:
    """Register operational CLI commands on the Flask application."""

    @app.cli.command("init-db")
    def init_db_command() -> None:
        """Safely initialize storage directories and apply pending migrations."""
        Path(app.instance_path).mkdir(parents=True, exist_ok=True)
        Path(app.config["UPLOAD_FOLDER"]).mkdir(parents=True, exist_ok=True)

        versions_dir = Path(app.root_path).parent / "migrations" / "versions"
        has_migrations = versions_dir.is_dir() and any(versions_dir.glob("*.py"))

        if has_migrations:
            alembic_upgrade()
            click.echo("Database migrations applied safely.")
        else:
            db.session.execute(text("SELECT 1"))
            click.echo("Database connection verified; no pending migrations.")

    @app.cli.command("db-status")
    def db_status_command() -> None:
        """Inspect database connectivity, engine type, and active SQLite pragmas."""
        from urllib.parse import urlsplit

        db.session.execute(text("SELECT 1"))
        uri = str(app.config.get("SQLALCHEMY_DATABASE_URI") or "")
        if uri.startswith("sqlite:"):
            fk_enabled = db.session.execute(text("PRAGMA foreign_keys;")).scalar()
            journal = db.session.execute(text("PRAGMA journal_mode;")).scalar()
            click.echo(
                f"SQLite status: connected (foreign_keys={fk_enabled}, journal_mode={journal})"
            )
        else:
            parsed = urlsplit(uri)
            dialect = parsed.scheme
            host = parsed.hostname or "unknown"
            dbname = (parsed.path or "").lstrip("/") or "unknown"
            ssl_mode = "sslmode=require" if "sslmode=require" in uri else "default"
            version = db.session.execute(text("SELECT version();")).scalar()
            click.echo(
                f"Database status: connected (dialect={dialect}, host={host}, db={dbname}, ssl={ssl_mode})"
            )
            if version:
                click.echo(f"Server: {str(version).splitlines()[0]}")

    @app.cli.command("seed-rbac")
    def seed_rbac_command() -> None:
        """Idempotently populate initial RBAC roles, permissions, and links."""
        counts = seed_rbac()
        click.echo(
            "RBAC seed complete: "
            f"roles_created={counts['roles_created']}, "
            f"permissions_created={counts['permissions_created']}, "
            f"links_created={counts['links_created']}"
        )

    @app.cli.command("create-superadmin")
    @click.option("--username", prompt=True, help="Unique lowercase admin username.")
    @click.option("--email", prompt=True, help="Unique admin email address.")
    @click.option("--full-name", prompt=True, help="Full display name of the admin.")
    def create_superadmin_command(
        username: str, email: str, full_name: str
    ) -> None:
        """Securely create a Super Admin user without hardcoded credentials."""
        password = os.environ.get("SAMARTH_SUPERADMIN_PASSWORD")
        if not password:
            password = click.prompt(
                "Password (min 12 chars)", hide_input=True, confirmation_prompt=True
            )

        try:
            admin = create_superadmin(
                username=username,
                email=email,
                full_name=full_name,
                password=password,
            )
        except ValueError as exc:
            raise click.ClickException(str(exc)) from exc

        click.echo(f"Super Admin '{admin.username}' created successfully (id={admin.id}).")

    @app.cli.command("backup-db")
    @click.option(
        "--output-dir",
        default=None,
        help="Optional backup target directory (defaults to instance/backups).",
    )
    def backup_db_command(output_dir: str | None) -> None:
        """Create and verify a timestamped online SQLite backup."""
        try:
            result = create_sqlite_backup(backup_dir=output_dir)
        except (ValueError, FileNotFoundError, RuntimeError) as exc:
            raise click.ClickException(str(exc)) from exc

        click.echo(
            f"Verified backup created: {result['path']} "
            f"({result['size_bytes']} bytes, integrity={result['integrity']})"
        )

    @app.cli.command("seed-portfolio")
    def seed_portfolio_command() -> None:
        """Idempotently populate core services, portfolio categories, and verified phone."""
        counts = seed_portfolio_catalog()
        click.echo(
            "Portfolio seed complete: "
            f"service_categories={counts['service_categories_created']}, "
            f"services={counts['services_created']}, "
            f"portfolio_categories={counts['portfolio_categories_created']}, "
            f"settings_updated={counts['settings_created']}"
        )

    @app.cli.command("generate-video-thumbnails")
    @click.option(
        "--force",
        is_flag=True,
        default=False,
        help="Regenerate thumbnails even for videos that already have a cover image.",
    )
    def generate_video_thumbnails_command(force: bool) -> None:
        """Extract representative preview frames for uploaded portfolio videos."""
        from app.extensions import db_transaction
        from app.models.portfolio import PortfolioMedia, PortfolioProject
        from app.services.media_service import resolve_showcase_video_path
        from app.services.public_cache import invalidate_public_cache
        from app.services.video_thumbnail_service import (
            extract_video_frames_batch,
            save_video_thumbnail_from_bytes,
        )

        projects = (
            db.session.query(PortfolioProject)
            .filter(
                PortfolioProject.deleted_at.is_(None),
                PortfolioProject.video_media_path.isnot(None),
            )
            .order_by(PortfolioProject.id.asc())
            .all()
        )
        targets: list[tuple[PortfolioProject, Path]] = []
        skipped = 0
        missing = 0
        for proj in projects:
            if proj.media_items and not force:
                skipped += 1
                continue
            vpath = resolve_showcase_video_path(proj.video_media_path)
            if vpath is None or not vpath.is_file():
                missing += 1
                continue
            targets.append((proj, vpath))

        if not targets:
            click.echo(
                f"No video thumbnails to generate (skipped={skipped}, missing={missing})."
            )
            return

        click.echo(f"Extracting frames for {len(targets)} video(s)...")
        frames_by_path = extract_video_frames_batch([vpath for _p, vpath in targets])
        created = 0
        failed = 0

        for proj, vpath in targets:
            raw = frames_by_path.get(vpath)
            if not raw:
                failed += 1
                click.echo(f"  [WARN] Could not extract frame for {proj.slug} ({vpath.name})")
                continue
            saved = save_video_thumbnail_from_bytes(raw, source_name=f"{proj.slug}-preview.jpg")
            if saved is None:
                failed += 1
                continue
            tr_en = proj.get_translation("en", fallback="__none__")
            tr_mr = proj.get_translation("mr", fallback="__none__")
            with db_transaction():
                if force and proj.media_items:
                    db.session.query(PortfolioMedia).filter(
                        PortfolioMedia.project_id == proj.id,
                        PortfolioMedia.is_cover.is_(True),
                    ).update({"is_cover": False})
                db.session.add(
                    PortfolioMedia(
                        project_id=proj.id,
                        image_path=saved.image_path,
                        alt_text_en=(tr_en.title[:255] if tr_en else proj.slug),
                        alt_text_mr=(tr_mr.title[:255] if tr_mr else None),
                        width=saved.width,
                        height=saved.height,
                        display_order=0,
                        is_cover=True,
                    )
                )
            created += 1
            click.echo(f"  [OK] {proj.slug} -> {saved.image_path} ({saved.width}x{saved.height})")

        invalidate_public_cache()
        click.echo(
            f"Done: created={created}, skipped={skipped}, missing={missing}, failed={failed}."
        )

    @app.cli.command("migrate-media-to-cloudinary")
    @click.option(
        "--dry-run",
        is_flag=True,
        default=False,
        help="Report what would be migrated without uploading or modifying the database.",
    )
    def migrate_media_to_cloudinary_command(dry_run: bool) -> None:
        """Safely upload existing local images and videos to Cloudinary without deleting originals."""
        from app.extensions import db_transaction
        from app.models.content import MediaAsset
        from app.models.portfolio import PortfolioMedia, PortfolioProject
        from app.models.service import Service
        from app.services.cloudinary_storage import (
            CloudinaryStorageError,
            cloudinary_enabled,
            upload_image_to_cloudinary,
            upload_video_to_cloudinary,
        )
        from app.services.media_service import (
            resolve_catalog_storage_paths,
            resolve_showcase_video_path,
        )
        from app.services.public_cache import invalidate_public_cache

        if not dry_run and not cloudinary_enabled():
            raise click.ClickException(
                "Cloudinary credentials are not configured. Set CLOUDINARY_CLOUD_NAME, "
                "CLOUDINARY_API_KEY, and CLOUDINARY_API_SECRET first."
            )

        migrated = 0
        skipped = 0
        missing = 0
        failed = 0

        def _migrate_image_row(record, image_key: str | None, bucket: str, label: str) -> None:
            nonlocal migrated, skipped, missing, failed
            if not image_key or getattr(record, "cloudinary_url", None):
                skipped += 1
                return
            resolved = resolve_catalog_storage_paths(image_key)
            if resolved is None:
                skipped += 1
                return
            display_path, _thumb_path, _orig_path = resolved
            if not display_path.is_file():
                missing += 1
                click.echo(f"  [MISSING] {label}: {image_key}")
                return
            if dry_run:
                click.echo(f"  [DRY-RUN] Would upload {label}: {display_path.name}")
                migrated += 1
                return
            try:
                res = upload_image_to_cloudinary(
                    display_path,
                    bucket=bucket,
                    public_id_stem=display_path.stem,
                )
                with db_transaction():
                    record.cloudinary_url = res.secure_url
                    record.cloudinary_public_id = res.public_id
                migrated += 1
                click.echo(f"  [OK] {label} -> {res.public_id}")
            except CloudinaryStorageError as exc:
                failed += 1
                click.echo(f"  [FAIL] {label}: {exc}")

        for pm in db.session.query(PortfolioMedia).order_by(PortfolioMedia.id.asc()).all():
            bucket = pm.image_path.split("/")[1] if "/" in pm.image_path else "portfolio"
            _migrate_image_row(pm, pm.image_path, bucket, f"PortfolioMedia#{pm.id}")

        for svc in db.session.query(Service).order_by(Service.id.asc()).all():
            if not svc.image_path:
                skipped += 1
                continue
            bucket = svc.image_path.split("/")[1] if "/" in svc.image_path else "services"
            _migrate_image_row(svc, svc.image_path, bucket, f"Service#{svc.id}")

        for asset in db.session.query(MediaAsset).filter(MediaAsset.deleted_at.is_(None)).order_by(MediaAsset.id.asc()).all():
            _migrate_image_row(asset, asset.asset_key, asset.bucket or "cms", f"MediaAsset#{asset.id}")

        for proj in db.session.query(PortfolioProject).filter(PortfolioProject.video_media_path.isnot(None)).order_by(PortfolioProject.id.asc()).all():
            if proj.video_cloudinary_url:
                skipped += 1
                continue
            vpath = resolve_showcase_video_path(proj.video_media_path)
            if vpath is None or not vpath.is_file():
                missing += 1
                click.echo(f"  [MISSING] PortfolioProject#{proj.id} video: {proj.video_media_path}")
                continue
            if dry_run:
                click.echo(f"  [DRY-RUN] Would upload PortfolioProject#{proj.id} video: {vpath.name}")
                migrated += 1
                continue
            try:
                res = upload_video_to_cloudinary(vpath, public_id_stem=vpath.stem)
                with db_transaction():
                    proj.video_cloudinary_url = res.secure_url
                    proj.video_cloudinary_public_id = res.public_id
                migrated += 1
                click.echo(f"  [OK] PortfolioProject#{proj.id} video -> {res.public_id}")
            except CloudinaryStorageError as exc:
                failed += 1
                click.echo(f"  [FAIL] PortfolioProject#{proj.id} video: {exc}")

        if not dry_run:
            invalidate_public_cache()
        click.echo(
            f"Migration summary ({'dry-run' if dry_run else 'live'}): "
            f"migrated={migrated}, skipped={skipped}, missing={missing}, failed={failed}."
        )
