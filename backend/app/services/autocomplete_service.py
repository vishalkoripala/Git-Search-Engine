"""Typeahead suggestions, accelerated by the trigram GIN index on
repositories.name (added in migration 0001). Combines prefix matching —
the common case, someone typing the start of a name — with pg_trgm's `%`
similarity operator as a typo-tolerant fallback, so "djago" still has a
shot at surfacing "django".
"""

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Repository

SUGGESTIONS_LIMIT_MAX = 20


async def suggest_repositories(
    session: AsyncSession, prefix: str, limit: int = 10
) -> list[Repository]:
    if not prefix or not prefix.strip():
        return []

    limit = min(max(limit, 1), SUGGESTIONS_LIMIT_MAX)
    similarity = func.similarity(Repository.name, prefix)

    stmt = (
        select(Repository, similarity.label("sim"))
        .where(
            Repository.name.ilike(f"{prefix}%")
            | (similarity > 0.4),
            Repository.is_archived.is_(False),
        )
        .order_by(similarity.desc(), Repository.stars.desc())
        .limit(limit)
    )

    rows = (await session.execute(stmt)).all()
    return [repo for repo, _ in rows]
