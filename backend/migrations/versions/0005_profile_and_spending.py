"""Profile Versions, Model Calls, and the settings for the Agent and its spending.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-18 21:00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        -- A saved snapshot of the Profile; the latest one is the current Profile.
        CREATE TABLE profile_versions (
            id serial PRIMARY KEY,
            data jsonb NOT NULL,  -- job_seeker.profile.Profile
            created_at timestamptz NOT NULL DEFAULT now()
        );

        -- One call to a model. Only job_seeker.spending writes this table.
        CREATE TABLE model_calls (
            id bigserial PRIMARY KEY,
            operation varchar(50) NOT NULL,  -- e.g. draft_profile
            model varchar(200) NOT NULL,
            -- Null until the model answers.
            input_tokens integer,
            output_tokens integer,
            -- The most it could cost, until the real cost is known.
            cost_usd numeric(14, 8) NOT NULL,
            created_at timestamptz NOT NULL
        );
        CREATE INDEX ix_model_calls_created_at ON model_calls (created_at);

        ALTER TABLE settings
            ADD COLUMN daily_spend_cap_usd numeric(8, 2) NOT NULL DEFAULT 1.00,
            -- OpenRouter model id the Agent uses.
            ADD COLUMN agent_model varchar(200) NOT NULL DEFAULT 'deepseek/deepseek-v4.1-flash';
    """)


def downgrade() -> None:
    op.execute("""
        ALTER TABLE settings DROP COLUMN daily_spend_cap_usd, DROP COLUMN agent_model;
        DROP TABLE model_calls;
        DROP TABLE profile_versions;
    """)
