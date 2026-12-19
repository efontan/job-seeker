"""What is assessed without being asked for: a daily limit and a minimum seniority. The
Profile's work intensity becomes work-life balance.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-19 03:00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        CREATE TYPE seniority AS ENUM ('junior', 'semi_senior', 'senior', 'lead');

        -- The highest level the Job may be at, or null when that is not certain.
        ALTER TABLE listings ADD COLUMN seniority seniority;

        ALTER TABLE settings
            ADD COLUMN daily_evaluation_limit integer NOT NULL DEFAULT 1000,
            ADD COLUMN min_seniority seniority DEFAULT 'senior';  -- null: no minimum

        -- automatic: only Jobs worth assessing without being asked, within the daily limit.
        -- older: the same, but however long ago they were posted.
        -- requested: the owner asked for this very Job, so no filter or limit applies.
        ALTER TABLE pending_assessments
            ADD COLUMN scope varchar(20) NOT NULL DEFAULT 'automatic',
            ADD CONSTRAINT ck_pending_assessments_scope
                CHECK (scope IN ('automatic', 'older', 'requested'));

        UPDATE profile_versions
        SET data = data - 'work_intensity_tolerance' || jsonb_build_object(
            'min_work_life_balance',
            CASE data ->> 'work_intensity_tolerance'
                WHEN 'low' THEN 'high' WHEN 'moderate' THEN 'moderate'
                WHEN 'high' THEN 'low' WHEN 'grind' THEN 'poor' END)
        WHERE data ? 'work_intensity_tolerance';
    """)


def downgrade() -> None:
    op.execute("""
        UPDATE profile_versions
        SET data = data - 'min_work_life_balance' || jsonb_build_object(
            'work_intensity_tolerance',
            CASE data ->> 'min_work_life_balance'
                WHEN 'high' THEN 'low' WHEN 'moderate' THEN 'moderate'
                WHEN 'low' THEN 'high' WHEN 'poor' THEN 'grind' END)
        WHERE data ? 'min_work_life_balance';

        ALTER TABLE pending_assessments DROP COLUMN scope;
        ALTER TABLE settings DROP COLUMN daily_evaluation_limit, DROP COLUMN min_seniority;
        ALTER TABLE listings DROP COLUMN seniority;
        DROP TYPE seniority;
    """)
