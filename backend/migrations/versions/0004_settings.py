"""Settings the owner changes from the dashboard.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-18 20:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "settings",
        sa.Column("id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("collection_time", sa.Time(), nullable=False),
        sa.CheckConstraint("id = 1", name="ck_settings_single_row"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.execute("INSERT INTO settings (id, collection_time) VALUES (1, '09:00')")


def downgrade() -> None:
    op.drop_table("settings")
