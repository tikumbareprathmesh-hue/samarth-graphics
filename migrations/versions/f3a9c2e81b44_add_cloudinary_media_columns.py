"""Add nullable Cloudinary URL and public_id columns for persistent media storage.

Revision ID: f3a9c2e81b44
Revises: 2a17c9e64b31
Create Date: 2026-12-25 20:55:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "f3a9c2e81b44"
down_revision = "2a17c9e64b31"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("portfolio_projects", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("video_cloudinary_url", sa.String(length=500), nullable=True)
        )
        batch_op.add_column(
            sa.Column("video_cloudinary_public_id", sa.String(length=255), nullable=True)
        )

    with op.batch_alter_table("portfolio_media", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("cloudinary_url", sa.String(length=500), nullable=True)
        )
        batch_op.add_column(
            sa.Column("cloudinary_public_id", sa.String(length=255), nullable=True)
        )

    with op.batch_alter_table("services", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("cloudinary_url", sa.String(length=500), nullable=True)
        )
        batch_op.add_column(
            sa.Column("cloudinary_public_id", sa.String(length=255), nullable=True)
        )

    with op.batch_alter_table("media_assets", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("cloudinary_url", sa.String(length=500), nullable=True)
        )
        batch_op.add_column(
            sa.Column("cloudinary_public_id", sa.String(length=255), nullable=True)
        )


def downgrade():
    with op.batch_alter_table("media_assets", schema=None) as batch_op:
        batch_op.drop_column("cloudinary_public_id")
        batch_op.drop_column("cloudinary_url")

    with op.batch_alter_table("services", schema=None) as batch_op:
        batch_op.drop_column("cloudinary_public_id")
        batch_op.drop_column("cloudinary_url")

    with op.batch_alter_table("portfolio_media", schema=None) as batch_op:
        batch_op.drop_column("cloudinary_public_id")
        batch_op.drop_column("cloudinary_url")

    with op.batch_alter_table("portfolio_projects", schema=None) as batch_op:
        batch_op.drop_column("video_cloudinary_public_id")
        batch_op.drop_column("video_cloudinary_url")
