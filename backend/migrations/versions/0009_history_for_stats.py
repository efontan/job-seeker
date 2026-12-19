"""History of assessments and Application Statuses, and more about each Model Call.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-19 20:00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        -- Every Triage ever made. `triages` has the latest of each Job.
        CREATE TABLE triage_history (
            id bigserial PRIMARY KEY,
            job_id integer NOT NULL REFERENCES jobs (id),
            profile_version_id integer NOT NULL REFERENCES profile_versions (id),
            model varchar(200) NOT NULL,
            profession real NOT NULL,
            eligibility real NOT NULL,
            company_origin real NOT NULL,
            match real NOT NULL,
            created_at timestamptz NOT NULL
        );
        INSERT INTO triage_history (job_id, profile_version_id, model, profession, eligibility,
                                    company_origin, match, created_at)
        SELECT job_id, profile_version_id, model, profession, eligibility,
               company_origin, match, created_at
        FROM triages ORDER BY created_at, job_id;

        -- Every Evaluation ever made. `evaluations` has the latest of each Job.
        CREATE TABLE evaluation_history (
            id bigserial PRIMARY KEY,
            job_id integer NOT NULL REFERENCES jobs (id),
            profile_version_id integer NOT NULL REFERENCES profile_versions (id),
            model varchar(200) NOT NULL,
            eligible boolean NOT NULL,
            origin_unknown boolean NOT NULL,
            match_score smallint NOT NULL,
            rationale text NOT NULL,
            facts jsonb NOT NULL,
            created_at timestamptz NOT NULL
        );
        INSERT INTO evaluation_history (job_id, profile_version_id, model, eligible,
                                        origin_unknown, match_score, rationale, facts, created_at)
        SELECT job_id, profile_version_id, model, eligible,
               origin_unknown, match_score, rationale, facts, created_at
        FROM evaluations ORDER BY created_at, job_id;

        CREATE TABLE application_status_changes (
            id bigserial PRIMARY KEY,
            job_id integer NOT NULL REFERENCES jobs (id),
            status varchar(20),  -- null when it was cleared
            changed_at timestamptz DEFAULT now()  -- null when unknown: before this table existed
        );
        INSERT INTO application_status_changes (job_id, status, changed_at)
        SELECT id, application_status, NULL FROM jobs
        WHERE application_status IS NOT NULL ORDER BY id;

        ALTER TABLE model_calls
            ADD COLUMN job_id integer REFERENCES jobs (id),  -- null when not about a stored Job
            ADD COLUMN cached_tokens integer,  -- part of input_tokens
            ADD COLUMN reasoning_tokens integer,  -- part of output_tokens
            -- False while cost_usd is only the most the call could cost.
            ADD COLUMN cost_confirmed boolean NOT NULL DEFAULT false;
        -- Answered calls have tokens. The few whose answer had no cost cannot be told apart.
        UPDATE model_calls SET cost_confirmed = true WHERE input_tokens IS NOT NULL;
    """)


def downgrade() -> None:
    op.execute("""
        ALTER TABLE model_calls
            DROP COLUMN job_id,
            DROP COLUMN cached_tokens,
            DROP COLUMN reasoning_tokens,
            DROP COLUMN cost_confirmed;
        DROP TABLE application_status_changes, evaluation_history, triage_history;
    """)
