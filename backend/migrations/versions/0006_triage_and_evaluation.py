"""Triages, Evaluations, the queue of Jobs waiting for them, and event consumers.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-18 23:30:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        -- How far each consumer has read the events table.
        CREATE TABLE event_consumers (
            name varchar(100) PRIMARY KEY,
            position bigint NOT NULL DEFAULT 0  -- id of the last event handled
        );

        -- Jobs waiting for a model. A row stays until its work is done, whatever fails.
        CREATE TABLE pending_assessments (
            job_id integer PRIMARY KEY REFERENCES jobs (id),
            step varchar(20) NOT NULL,
            -- Identifies the request: a newer one for the same Job replaces it.
            requested_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            attempts integer NOT NULL DEFAULT 0,
            not_before timestamptz NOT NULL DEFAULT 'epoch',
            error text,  -- of the last attempt
            CONSTRAINT ck_pending_assessments_step CHECK (step IN ('triage', 'evaluation'))
        );

        -- The latest Triage of each Job: probabilities from 0 to 1.
        CREATE TABLE triages (
            job_id integer PRIMARY KEY REFERENCES jobs (id),
            profile_version_id integer NOT NULL REFERENCES profile_versions (id),
            model varchar(200) NOT NULL,
            engineering real NOT NULL,
            eligibility real NOT NULL,
            company_origin real NOT NULL,
            match real NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        );

        -- The latest Evaluation of each Job.
        CREATE TABLE evaluations (
            job_id integer PRIMARY KEY REFERENCES jobs (id),
            profile_version_id integer NOT NULL REFERENCES profile_versions (id),
            model varchar(200) NOT NULL,
            eligible boolean NOT NULL,
            origin_unknown boolean NOT NULL,
            match_score smallint NOT NULL CHECK (match_score BETWEEN 0 AND 100),
            rationale text NOT NULL,
            facts jsonb NOT NULL,  -- job_seeker.assessment.models.JobFacts
            created_at timestamptz NOT NULL DEFAULT now()
        );

        ALTER TABLE settings
            -- OpenRouter id of the decision model Triage uses.
            ADD COLUMN triage_model varchar(200) NOT NULL DEFAULT 'typesafe/jev-1.16',
            -- Triage rejects a Job with any probability below its minimum.
            ADD COLUMN triage_min_engineering real NOT NULL DEFAULT 0.15,
            ADD COLUMN triage_min_eligibility real NOT NULL DEFAULT 0.2,
            ADD COLUMN triage_min_company_origin real NOT NULL DEFAULT 0.1,
            ADD COLUMN triage_min_match real NOT NULL DEFAULT 0.05,
            -- A Job passes with every probability at or above this; between is borderline.
            ADD COLUMN triage_pass real NOT NULL DEFAULT 0.6;

        -- The outcome follows the current thresholds, so changing them needs no model.
        CREATE VIEW triage_outcomes AS
            SELECT t.*,
                   CASE
                       WHEN t.engineering < s.triage_min_engineering
                         OR t.eligibility < s.triage_min_eligibility
                         OR t.company_origin < s.triage_min_company_origin
                         OR t.match < s.triage_min_match THEN 'rejected'
                       WHEN least(t.engineering, t.eligibility, t.company_origin, t.match)
                            < s.triage_pass THEN 'borderline'
                       ELSE 'passed'
                   END AS outcome
            FROM triages t CROSS JOIN settings s;
    """)


def downgrade() -> None:
    op.execute("""
        DROP VIEW triage_outcomes;
        ALTER TABLE settings
            DROP COLUMN triage_model,
            DROP COLUMN triage_min_engineering,
            DROP COLUMN triage_min_eligibility,
            DROP COLUMN triage_min_company_origin,
            DROP COLUMN triage_min_match,
            DROP COLUMN triage_pass;
        DROP TABLE evaluations, triages, pending_assessments, event_consumers;
    """)
