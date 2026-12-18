"""Settings the owner changes from the dashboard.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-18 20:00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        -- What the owner changes from the dashboard: always a single row.
        CREATE TABLE settings (
            id integer PRIMARY KEY CONSTRAINT ck_settings_single_row CHECK (id = 1),
            collection_time time NOT NULL
        );
        INSERT INTO settings (id, collection_time) VALUES (1, '09:00');
    """)


def downgrade() -> None:
    op.execute("""
        DROP TABLE settings;
    """)
