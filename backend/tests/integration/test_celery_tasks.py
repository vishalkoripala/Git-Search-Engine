"""Verifies the Celery task wrapper correctly ingests a repo and tracks it
in ingestion_jobs — run in eager mode (synchronous, in-process) so this
doesn't require a live Redis broker or a running worker.
"""

import uuid

import pytest
from sqlalchemy import select

from app.db.session import async_session_factory
from app.models import IngestionJob, Repository
from app.workers.celery_app import celery_app
from app.workers.tasks import ingest_repository_task


@pytest.mark.asyncio
async def test_ingest_repository_task_runs_eagerly_and_tracks_job(monkeypatch) -> None:
    async def fake_clone_and_extract(*args, **kwargs):
        return []

    monkeypatch.setattr("app.ingestion.pipeline.clone_and_extract", fake_clone_and_extract)
    celery_app.conf.task_always_eager = True
    github_id = uuid.uuid4().int % 1_000_000_000
    full_name = f"test-org/celery-{uuid.uuid4().hex[:8]}"
    raw = {
        "id": github_id,
        "full_name": full_name,
        "owner": {"login": "test-org"},
        "name": full_name.split("/")[1],
        "description": "a repo ingested via a Celery task",
        "stargazers_count": 3,
    }

    try:
        result = ingest_repository_task.delay(raw).get()
        assert result["full_name"] == full_name

        async with async_session_factory() as session:
            repo = (
                await session.execute(
                    select(Repository).where(Repository.github_id == github_id)
                )
            ).scalar_one()
            assert repo.description == "a repo ingested via a Celery task"

            job = (
                await session.execute(
                    select(IngestionJob).where(IngestionJob.target == full_name)
                )
            ).scalar_one()
            assert job.status == "completed"
            assert job.completed_at is not None
    finally:
        celery_app.conf.task_always_eager = False
        async with async_session_factory() as session:
            await session.execute(
                Repository.__table__.delete().where(Repository.github_id == github_id)
            )
            await session.execute(
                IngestionJob.__table__.delete().where(IngestionJob.target == full_name)
            )
            await session.commit()
