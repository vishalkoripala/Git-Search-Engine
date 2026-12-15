"""Add ingestion_jobs table

Revision ID: 0002
Revises: 0001
Create Date: 2026-09-15

"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE ingestion_jobs (
            id              BIGSERIAL PRIMARY KEY,
            job_type        TEXT NOT NULL,
            target          TEXT NOT NULL,
            status          TEXT NOT NULL DEFAULT 'pending',
            attempt_count   INTEGER NOT NULL DEFAULT 0,
            last_error      TEXT,
            started_at      TIMESTAMPTZ,
            completed_at    TIMESTAMPTZ,
            created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (job_type, target)
        )
    """)
    op.execute("CREATE INDEX idx_ingestion_jobs_status ON ingestion_jobs (status, job_type)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS ingestion_jobs")
