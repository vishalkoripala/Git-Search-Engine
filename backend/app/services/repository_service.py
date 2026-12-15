"""Repository detail lookups and paginated file listings — simpler reads
than the ranked search in search_service.py, but still keyset-paginated
rather than offset-based, for the same scale-independence reasons.
"""

from dataclasses import dataclass

from sqlalchemy import func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.pagination import decode_cursor, encode_keyset_cursor
from app.models import RepoFile, Repository

FILES_PAGE_SIZE_DEFAULT = 50
FILES_PAGE_SIZE_MAX = 200


@dataclass
class RepositoryDetail:
    repository: Repository
    readme_content: str | None
    file_count: int


async def get_repository_detail(
    session: AsyncSession, repository_id: int
) -> RepositoryDetail | None:
    repository = await session.get(Repository, repository_id)
    if repository is None:
        return None

    readme_stmt = (
        select(RepoFile.content)
        .where(RepoFile.repository_id == repository_id, RepoFile.is_readme.is_(True))
        .limit(1)
    )
    readme_content = (await session.execute(readme_stmt)).scalar_one_or_none()

    count_stmt = select(func.count(RepoFile.id)).where(RepoFile.repository_id == repository_id)
    file_count = (await session.execute(count_stmt)).scalar_one()

    return RepositoryDetail(
        repository=repository, readme_content=readme_content, file_count=file_count
    )


async def list_repository_files(
    session: AsyncSession,
    repository_id: int,
    *,
    extension: str | None = None,
    cursor: str | None = None,
    page_size: int = FILES_PAGE_SIZE_DEFAULT,
) -> tuple[list[RepoFile], str | None]:
    """Alphabetical by path — a simple, deterministic keyset sort, no
    relevance concept needed here."""
    page_size = min(max(page_size, 1), FILES_PAGE_SIZE_MAX)
    decoded = decode_cursor(cursor) if cursor else None

    stmt = select(RepoFile).where(RepoFile.repository_id == repository_id)
    if extension:
        stmt = stmt.where(RepoFile.extension == extension)

    stmt = stmt.order_by(RepoFile.path.asc(), RepoFile.id.asc())

    if decoded is not None:
        stmt = stmt.where(
            tuple_(RepoFile.path, RepoFile.id) > tuple_(decoded.sort_key, decoded.id)
        )

    stmt = stmt.limit(page_size + 1)

    files = list((await session.execute(stmt)).scalars().all())
    has_more = len(files) > page_size
    page_files = files[:page_size]

    next_cursor = None
    if has_more and page_files:
        last = page_files[-1]
        next_cursor = encode_keyset_cursor(sort="path", sort_key=last.path, id=last.id)

    return page_files, next_cursor


async def get_file_detail(
    session: AsyncSession, repository_id: int, file_id: int
) -> RepoFile | None:
    file = await session.get(RepoFile, file_id)
    if file is None or file.repository_id != repository_id:
        return None
    return file
