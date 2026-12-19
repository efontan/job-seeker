"""Match Notifications, their threshold, and the day the Spend Cap was last reached.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-19 12:00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        -- One row per Job that reached the threshold, so none is notified twice.
        CREATE TABLE match_notifications (
            job_id integer PRIMARY KEY REFERENCES jobs (id),
            queued_at timestamptz NOT NULL DEFAULT now(),
            retry_at timestamptz NOT NULL DEFAULT 'epoch',  -- after Telegram rejected it
            sent_at timestamptz  -- null while it waits
        );

        ALTER TABLE settings
            ADD COLUMN notification_threshold smallint NOT NULL DEFAULT 70
                CONSTRAINT ck_settings_notification_threshold
                CHECK (notification_threshold BETWEEN 0 AND 100),
            -- The last day that model work paused at the current cap, so it is told once.
            ADD COLUMN spend_cap_reached_on date;
    """)


def downgrade() -> None:
    op.execute("""
        ALTER TABLE settings
            DROP COLUMN notification_threshold,
            DROP COLUMN spend_cap_reached_on;
        DROP TABLE match_notifications;
    """)
