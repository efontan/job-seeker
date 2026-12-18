"""Collection core: Companies, Sources, Jobs, Listings, Collection Runs, events outbox.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-18 06:24:35.803113
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE companies (
            id serial PRIMARY KEY,
            name varchar(300) NOT NULL,
            normalized_name varchar(300) NOT NULL UNIQUE,
            created_at timestamptz NOT NULL DEFAULT now()
        );

        CREATE TABLE sources (
            id serial PRIMARY KEY,
            kind varchar(50) NOT NULL,  -- which adapter fetches it, see job_seeker.sources
            name varchar(200) NOT NULL UNIQUE,
            config jsonb NOT NULL DEFAULT '{}',
            enabled boolean NOT NULL DEFAULT true,
            created_at timestamptz NOT NULL DEFAULT now()
        );

        CREATE TABLE jobs (
            id serial PRIMARY KEY,
            identity_hash varchar(64) NOT NULL UNIQUE,
            company_id integer NOT NULL REFERENCES companies (id),
            title varchar(500) NOT NULL,
            location varchar(500) NOT NULL,
            description text NOT NULL,
            posted_at timestamptz,
            first_seen_at timestamptz NOT NULL,
            last_seen_at timestamptz NOT NULL,
            closed_at timestamptz,
            is_manual boolean NOT NULL DEFAULT false
        );

        CREATE TABLE listings (
            id serial PRIMARY KEY,
            job_id integer NOT NULL REFERENCES jobs (id),
            source_id integer NOT NULL REFERENCES sources (id),
            external_id varchar(500) NOT NULL,
            url varchar(2000) NOT NULL,
            raw jsonb NOT NULL,
            first_seen_at timestamptz NOT NULL,
            last_seen_at timestamptz NOT NULL,
            gone_at timestamptz,  -- set when a complete fetch of its Source lacks it
            UNIQUE (source_id, external_id)
        );
        CREATE INDEX ix_listings_job_id ON listings (job_id);

        CREATE TABLE collection_runs (
            id serial PRIMARY KEY,
            trigger varchar(20) NOT NULL,  -- schedule | manual
            status varchar(20) NOT NULL,  -- requested, running, then succeeded | partial | failed
            requested_at timestamptz NOT NULL DEFAULT now(),
            started_at timestamptz,
            finished_at timestamptz,
            stats jsonb NOT NULL DEFAULT '{}'
        );

        -- Outbox of domain events. Only job_seeker.events touches this table.
        CREATE TABLE events (
            id bigserial PRIMARY KEY,
            type varchar(100) NOT NULL,
            payload jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        );

        -- The v1 Aggregators. Each adapter has sensible defaults, so config starts empty.
        INSERT INTO sources (kind, name) VALUES
            ('getonboard', 'Get on Board'),
            ('himalayas', 'Himalayas'),
            ('jobicy', 'Jobicy');
    """)


def downgrade() -> None:
    op.execute("""
        DROP TABLE listings, jobs, sources, events, companies, collection_runs;
    """)
