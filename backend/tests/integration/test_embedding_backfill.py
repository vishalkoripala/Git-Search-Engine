"""Integration test for the embedding backfill pipeline's DB-write logic
— mocks EmbeddingClient so no real Voyage API call happens, focusing on
verifying the chunking-to-storage path and its idempotency.
"""

import uuid

import pytest
from sqlalchemy import select

from app.db.session import async_session_factory
from app.embeddings import backfill as backfill_module
from app.embeddings.backfill import backfill_repository_embeddings
from app.models import FileChunk, RepoFile, Repository


class _FakeEmbeddingClient:
    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [[float(len(t))] * 1024 for t in texts]

    async def aclose(self) -> None:
        pass


@pytest.mark.asyncio
async def test_backfill_creates_chunks_with_embeddings(monkeypatch) -> None:
    monkeypatch.setattr(backfill_module, "EmbeddingClient", lambda: _FakeEmbeddingClient())

    async with async_session_factory() as session:
        repo = Repository(
            github_id=uuid.uuid4().int % 1_000_000_000,
            full_name=f"test-org/backfill-{uuid.uuid4().hex[:8]}",
            owner="test-org",
            name="backfill-test",
        )
        session.add(repo)
        await session.commit()
        await session.refresh(repo)

        file = RepoFile(
            repository_id=repo.id,
            path="README.md",
            extension=".md",
            size_bytes=50,
            content="A short readme with just enough text to chunk.",
            content_hash="d" * 64,
        )
        session.add(file)
        await session.commit()
        await session.refresh(file)
        repo_id = repo.id
        file_id = file.id

        try:
            created = await backfill_repository_embeddings(session, repo_id)
            assert created >= 1

            chunks = (
                (
                    await session.execute(
                        select(FileChunk).where(FileChunk.repo_file_id == file.id)
                    )
                )
                .scalars()
                .all()
            )
            assert len(chunks) == created
            assert all(c.embedding is not None for c in chunks)

            # re-running finds nothing new to backfill — already chunked
            second_run = await backfill_repository_embeddings(session, repo_id)
            assert second_run == 0
        finally:
            await session.rollback()
            await session.execute(
                FileChunk.__table__.delete().where(FileChunk.repo_file_id == file_id)
            )
            await session.execute(RepoFile.__table__.delete().where(RepoFile.id == file_id))
            await session.execute(Repository.__table__.delete().where(Repository.id == repo_id))
            await session.commit()
