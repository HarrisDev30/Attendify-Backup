"""add_user_is_active_and_token_version

Revision ID: k9e0f1g2h3i4
Revises: j8d9e0f1g2h3
Create Date: 2026-12-16 04:41:00.000000

"""
from alembic import op
import sqlalchemy as sa

revision = "k9e0f1g2h3i4"
down_revision = "j8d9e0f1g2h3"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    columns = [c["name"] for c in inspector.get_columns("users")]
    if "is_active" not in columns:
        op.add_column(
            "users",
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        )
    if "token_version" not in columns:
        op.add_column(
            "users",
            sa.Column("token_version", sa.Integer(), nullable=False, server_default="1"),
        )


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    columns = [c["name"] for c in inspector.get_columns("users")]
    if "token_version" in columns:
        op.drop_column("users", "token_version")
    if "is_active" in columns:
        op.drop_column("users", "is_active")
