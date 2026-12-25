"""phase_04_remove_orders_quotations_bloat

Revision ID: e4f8a2c91b03
Revises: d93c4a1b39ca
Create Date: 2026-12-11 13:55:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "e4f8a2c91b03"
down_revision = "d93c4a1b39ca"
branch_labels = None
depends_on = None

_OBSOLETE_TABLES: tuple[str, ...] = (
    # Phase 14 creative orders & digital delivery
    "creative_order_download_logs",
    "creative_order_access_tokens",
    "creative_order_payments",
    "creative_order_revisions",
    "creative_order_notes",
    "creative_order_files",
    "creative_order_status_history",
    "creative_orders",
    "creative_order_sequences",
    # Phase 13 customer portal, email templates & communication preferences
    "email_delivery_queue",
    "customer_email_logs",
    "quotation_decisions",
    "customer_portal_tokens",
    "customer_preference_logs",
    "customer_communication_preferences",
    "customer_email_templates",
    # Phase 12 follow-ups & notification center
    "follow_up_history",
    "follow_ups",
    "notifications",
    # Phase 09 quotation builder
    "quotation_status_history",
    "quotation_items",
    "quotations",
    "quotation_sequences",
)


def upgrade():
    bind = op.get_bind()
    existing = set(sa.inspect(bind).get_table_names())
    for table_name in _OBSOLETE_TABLES:
        if table_name in existing:
            if bind.dialect.name == "postgresql":
                op.execute(sa.text(f'DROP TABLE IF EXISTS "{table_name}" CASCADE'))
            else:
                op.drop_table(table_name)


def downgrade():
    raise NotImplementedError(
        "Phase 04 bloat table removal is irreversible via downgrade; "
        "restore from verified SQLite backup if legacy ERP tables are needed."
    )
