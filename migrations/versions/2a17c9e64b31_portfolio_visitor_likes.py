"""Add portfolio post metadata and anonymous visitor likes.

Revision ID: 2a17c9e64b31
Revises: e4f8a2c91b03
Create Date: 2026-12-11 22:20:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "2a17c9e64b31"
down_revision = "e4f8a2c91b03"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "portfolio_projects",
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column("portfolio_projects", sa.Column("tags", sa.Text(), nullable=True))
    op.create_index(
        "ix_portfolio_projects_published_at",
        "portfolio_projects",
        ["published_at"],
    )
    op.execute(
        "UPDATE portfolio_projects SET published_at = updated_at "
        "WHERE is_published = TRUE AND published_at IS NULL"
    )
    op.create_table(
        "portfolio_likes",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("visitor_identifier", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id"], ["portfolio_projects.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "project_id",
            "visitor_identifier",
            name="uq_portfolio_likes_project_visitor",
        ),
    )
    op.create_index(
        "ix_portfolio_likes_project_id", "portfolio_likes", ["project_id"]
    )
    op.create_index(
        "ix_portfolio_likes_created_at", "portfolio_likes", ["created_at"]
    )


def downgrade():
    op.drop_index("ix_portfolio_likes_created_at", table_name="portfolio_likes")
    op.drop_index("ix_portfolio_likes_project_id", table_name="portfolio_likes")
    op.drop_table("portfolio_likes")
    op.drop_index("ix_portfolio_projects_published_at", table_name="portfolio_projects")
    op.drop_column("portfolio_projects", "tags")
    op.drop_column("portfolio_projects", "published_at")
