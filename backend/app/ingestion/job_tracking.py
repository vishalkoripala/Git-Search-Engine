"""Tracks ingestion job status per (job_type, target).

Keying the upsert on (job_type, target) is what makes re-queuing safe: a
retry of an already-completed repo just updates its existing row (and
bumps attempt_count) instead of creating duplicate history, and a batch's
progress can always be read straight out of SQL —
`SELECT status, count(*) FROM ingestion_jobs GROUP BY status`.
"""

from datetime import UTC, datetime

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import IngestionJob

JOB_TYPE_INGEST_REPOSITORY = "ingest_repository"


async def mark_job_pending(session: AsyncSession, job_type: str, target: str) -> None:
    stmt = (
        pg_insert(IngestionJob)
        .values(job_type=job_type, target=target, status="pending")
        .on_conflict_do_update(
            index_elements=["job_type", "target"],
            set_={
                "status": "pending",
                "last_error": None,
                "started_at": None,
                "completed_at": None,
            },
        )
    )
    await session.execute(stmt)
    await session.commit()


async def mark_job_running(session: AsyncSession, job_type: str, target: str) -> None:
    stmt = (
        pg_insert(IngestionJob)
        .values(job_type=job_type, target=target, status="running", started_at=datetime.now(UTC))
        .on_conflict_do_update(
            index_elements=["job_type", "target"],
            set_={
                "status": "running",
                "started_at": datetime.now(UTC),
                "attempt_count": IngestionJob.attempt_count + 1,
            },
        )
    )
    await session.execute(stmt)
    await session.commit()


async def mark_job_completed(session: AsyncSession, job_type: str, target: str) -> None:
    stmt = (
        pg_insert(IngestionJob)
        .values(
            job_type=job_type, target=target, status="completed", completed_at=datetime.now(UTC)
        )
        .on_conflict_do_update(
            index_elements=["job_type", "target"],
            set_={"status": "completed", "completed_at": datetime.now(UTC)},
        )
    )
    await session.execute(stmt)
    await session.commit()


async def mark_job_failed(session: AsyncSession, job_type: str, target: str, error: str) -> None:
    stmt = (
        pg_insert(IngestionJob)
        .values(job_type=job_type, target=target, status="failed", last_error=error[:2000])
        .on_conflict_do_update(
            index_elements=["job_type", "target"],
            set_={"status": "failed", "last_error": error[:2000]},
        )
    )
    await session.execute(stmt)
    await session.commit()
