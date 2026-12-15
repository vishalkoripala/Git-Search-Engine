"""Backfills embeddings for repo_files that don't have chunks yet.

Runs per repository, the same granularity as ingestion itself, so it
parallelizes the same way across Celery workers rather than processing
one file at a time in a single process.
"""

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.embeddings.chunker import chunk_text
from app.embeddings.client import EmbeddingClient
from app.models import FileChunk, RepoFile


async def backfill_repository_embeddings(session: AsyncSession, repository_id: int) -> int:
    """Chunks and embeds every file in this repository that doesn't
    already have chunks. Returns the number of chunks created/updated."""
    already_chunked_stmt = (
        select(FileChunk.repo_file_id).where(FileChunk.repository_id == repository_id).distinct()
    )
    already_chunked = {row[0] for row in (await session.execute(already_chunked_stmt)).all()}

    files_stmt = select(RepoFile).where(RepoFile.repository_id == repository_id)
    files = (await session.execute(files_stmt)).scalars().all()
    pending = [f for f in files if f.id not in already_chunked]

    if not pending:
        return 0

    all_chunks = [(file, chunk) for file in pending for chunk in chunk_text(file.content)]
    if not all_chunks:
        return 0

    client = EmbeddingClient()
    try:
        texts = [chunk.content for _, chunk in all_chunks]
        embeddings = await client.embed_documents(texts)
    finally:
        await client.aclose()

    for (file, chunk), embedding in zip(all_chunks, embeddings, strict=True):
        values = {
            "repo_file_id": file.id,
            "repository_id": repository_id,
            "chunk_index": chunk.index,
            "content": chunk.content,
            "token_count": len(chunk.content) // 4,
            "embedding": embedding,
        }
        stmt = (
            pg_insert(FileChunk)
            .values(**values)
            .on_conflict_do_update(index_elements=["repo_file_id", "chunk_index"], set_=values)
        )
        await session.execute(stmt)

    await session.commit()
    return len(all_chunks)
