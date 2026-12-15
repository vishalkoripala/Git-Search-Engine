"""Vector retrieval over indexed repository file chunks."""

from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.embeddings.client import EmbeddingClient
from app.models import FileChunk, RepoFile, Repository
from app.services.search_service import SearchFilters, _apply_filters


async def search_file_chunks(
    session: AsyncSession,
    query: str,
    filters: SearchFilters,
    limit: int = 20,
) -> list[tuple[Repository, str, str, float]]:
    client = EmbeddingClient()
    try:
        query_embedding = await client.embed_query(query)
    finally:
        await client.aclose()

    distance = FileChunk.embedding.cosine_distance(query_embedding)
    repository_filter: Select = _apply_filters(select(Repository.id), filters)
    repository_ids = repository_filter.subquery()
    ranked_chunks = (
        select(
            FileChunk.repository_id.label("repository_id"),
            RepoFile.path.label("file_path"),
            FileChunk.content.label("content"),
            distance.label("distance"),
            func.row_number()
            .over(partition_by=FileChunk.repository_id, order_by=distance)
            .label("match_rank"),
        )
        .join(RepoFile, RepoFile.id == FileChunk.repo_file_id)
        .where(
            FileChunk.embedding.is_not(None),
            FileChunk.repository_id.in_(select(repository_ids.c.id)),
        )
        .subquery()
    )
    stmt = (
        select(
            Repository,
            ranked_chunks.c.file_path,
            ranked_chunks.c.content,
            ranked_chunks.c.distance,
        )
        .join(ranked_chunks, ranked_chunks.c.repository_id == Repository.id)
        .where(ranked_chunks.c.match_rank == 1)
        .order_by(ranked_chunks.c.distance, Repository.id)
        .limit(limit)
    )
    rows = (await session.execute(stmt)).all()
    return [
        (repository, file_path, content, 1.0 - float(distance_value))
        for repository, file_path, content, distance_value in rows
    ]
