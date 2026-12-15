"""Verifies upsert_repository is idempotent (re-ingesting the same repo
updates rather than duplicates), and that a failed ingestion is recorded
in ingestion_jobs rather than silently disappearing.

Requires a real, migrated Postgres — same as test_repository_model.py.
"""

import uuid

import pytest
from sqlalchemy import func, select

from app.db.session import async_session_factory
from app.ingestion import pipeline as pipeline_module
from app.ingestion.extractor import ExtractedFile
from app.ingestion.pipeline import ingest_repository, upsert_files, upsert_repository
from app.models import FileChunk, IngestionJob, RepoFile, Repository


@pytest.mark.asyncio
async def test_upsert_repository_is_idempotent() -> None:
    github_id = uuid.uuid4().int % 1_000_000_000
    full_name = f"test-org/idempotent-{uuid.uuid4().hex[:8]}"
    raw = {
        "id": github_id,
        "full_name": full_name,
        "owner": {"login": "test-org"},
        "name": full_name.split("/")[1],
        "description": "before update",
        "stargazers_count": 10,
    }

    async with async_session_factory() as session:
        try:
            first = await upsert_repository(session, raw)
            assert first.stars == 10
            assert first.description == "before update"

            raw["stargazers_count"] = 999
            raw["description"] = "after update"
            second = await upsert_repository(session, raw)

            assert second.id == first.id  # same row, not a new one
            assert second.stars == 999
            assert second.description == "after update"

            count = (
                await session.execute(
                    select(func.count(Repository.id)).where(Repository.github_id == github_id)
                )
            ).scalar_one()
            assert count == 1
        finally:
            await session.execute(
                Repository.__table__.delete().where(Repository.github_id == github_id)
            )
            await session.commit()


@pytest.mark.asyncio
async def test_failed_ingestion_is_recorded_in_ingestion_jobs() -> None:
    target = f"test-org/broken-{uuid.uuid4().hex[:8]}"
    broken_raw = {"full_name": target}  # missing "id", "owner" — fails before any DB write

    async with async_session_factory() as session:
        try:
            with pytest.raises(KeyError):
                await ingest_repository(session, broken_raw)

            job = (
                await session.execute(
                    select(IngestionJob).where(IngestionJob.target == target)
                )
            ).scalar_one()
            assert job.status == "failed"
            assert job.last_error is not None
        finally:
            await session.execute(
                IngestionJob.__table__.delete().where(IngestionJob.target == target)
            )
            await session.commit()


@pytest.mark.asyncio
async def test_file_refresh_removes_deleted_files_and_stale_chunks(monkeypatch) -> None:
    raw = {
        "id": uuid.uuid4().int % 1_000_000_000,
        "full_name": f"test-org/refresh-{uuid.uuid4().hex[:8]}",
        "owner": {"login": "test-org"},
        "name": "refresh-test",
    }

    async def extract_latest_files(**_kwargs) -> list[ExtractedFile]:
        return [
            ExtractedFile(
                path="changed.py",
                extension=".py",
                size_bytes=12,
                content="print('new')",
                content_hash="new-hash",
                is_readme=False,
                detected_lang="Python",
            ),
            ExtractedFile(
                path="added.py",
                extension=".py",
                size_bytes=12,
                content="print('added')",
                content_hash="added-hash",
                is_readme=False,
                detected_lang="Python",
            ),
        ]

    monkeypatch.setattr(pipeline_module, "clone_and_extract", extract_latest_files)
    async with async_session_factory() as session:
        repository = await upsert_repository(session, raw)
        changed_file = RepoFile(
            repository_id=repository.id,
            path="changed.py",
            extension=".py",
            size_bytes=12,
            content="print('old')",
            content_hash="old-hash",
        )
        deleted_file = RepoFile(
            repository_id=repository.id,
            path="deleted.py",
            extension=".py",
            size_bytes=12,
            content="print('deleted')",
            content_hash="deleted-hash",
        )
        session.add_all([changed_file, deleted_file])
        await session.flush()
        session.add(
            FileChunk(
                repo_file_id=changed_file.id,
                repository_id=repository.id,
                chunk_index=0,
                content="print('old')",
                token_count=3,
                embedding=[0.0] * 1024,
            )
        )
        await session.commit()

        try:
            await upsert_files(session, repository)
            paths = set(
                (
                    await session.execute(
                        select(RepoFile.path).where(RepoFile.repository_id == repository.id)
                    )
                ).scalars()
            )
            chunk_count = await session.scalar(
                select(func.count(FileChunk.id)).where(
                    FileChunk.repository_id == repository.id
                )
            )
            assert paths == {"changed.py", "added.py"}
            assert chunk_count == 0
        finally:
            await session.delete(repository)
            await session.commit()
