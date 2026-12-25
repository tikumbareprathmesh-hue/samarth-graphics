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
    seed_demo_portfolio,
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
        """Inspect database connectivity and active SQLite pragmas."""
        db.session.execute(text("SELECT 1"))
        uri = app.config.get("SQLALCHEMY_DATABASE_URI", "")
        if uri.startswith("sqlite:"):
            fk_enabled = db.session.execute(text("PRAGMA foreign_keys;")).scalar()
            journal = db.session.execute(text("PRAGMA journal_mode;")).scalar()
            click.echo(
                f"SQLite status: connected (foreign_keys={fk_enabled}, journal_mode={journal})"
            )
        else:
            click.echo("Database status: connected")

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

    @app.cli.command("seed-demo")
    def seed_demo_command() -> None:
        """Idempotently populate demo showcase posts when portfolio is empty."""
        counts = seed_demo_portfolio()
        click.echo(
            f"Demo portfolio seed complete: projects_created={counts['projects_created']}"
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
