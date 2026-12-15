"""add_allowed_domains_to_institutions

Revision ID: j8d9e0f1g2h3
Revises: 4fe5f422b46b
Create Date: 2026-12-16 01:26:00.000000

"""
from alembic import op
import sqlalchemy as sa

revision = "j8d9e0f1g2h3"
down_revision = "4fe5f422b46b"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    columns = [c["name"] for c in inspector.get_columns("institutions")]
    if "allowed_domains" not in columns:
        op.add_column(
            "institutions",
            sa.Column("allowed_domains", sa.Text(), nullable=True),
        )


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    columns = [c["name"] for c in inspector.get_columns("institutions")]
    if "allowed_domains" in columns:
        op.drop_column("institutions", "allowed_domains")
