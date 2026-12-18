"""Application Status on Jobs.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-18 18:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("jobs", sa.Column("application_status", sa.String(length=20), nullable=True))
    op.create_check_constraint(
        "ck_jobs_application_status",
        "jobs",
        "application_status IN "
        "('saved', 'applied', 'interviewing', 'offer', 'rejected', 'dismissed')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_jobs_application_status", "jobs")
    op.drop_column("jobs", "application_status")
