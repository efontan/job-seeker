"""Application Status on Jobs.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-18 18:00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE jobs
            ADD COLUMN application_status varchar(20),
            ADD CONSTRAINT ck_jobs_application_status CHECK (
                application_status IN
                ('saved', 'applied', 'interviewing', 'offer', 'rejected', 'dismissed')
            );
    """)


def downgrade() -> None:
    op.execute("""
        ALTER TABLE jobs DROP COLUMN application_status;
    """)
