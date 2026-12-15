"""Facet counts for the search sidebar — the same query/filters as
/search, but counting by language and license instead of returning rows.

Each facet excludes its *own* filter when computing counts: selecting
language=Python shouldn't collapse the language facet down to just
"Python (450)" with nothing else to switch to. Every other active filter
still applies, so the language facet still respects license/stars/topic
filters — it just doesn't let language filter itself out of its own
count. This is standard faceted-search behavior, not an oversight.
"""

from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Repository
from app.services.search_service import SearchFilters

FACET_LIMIT = 15


def _base_filtered_stmt(query: str | None, filters: SearchFilters, exclude: str) -> Select:
    stmt = select(Repository)
    if not filters.include_archived:
        stmt = stmt.where(Repository.is_archived.is_(False))
    if filters.language and exclude != "language":
        stmt = stmt.where(Repository.primary_language == filters.language)
    if filters.min_stars is not None:
        stmt = stmt.where(Repository.stars >= filters.min_stars)
    if filters.max_stars is not None:
        stmt = stmt.where(Repository.stars <= filters.max_stars)
    if filters.license_spdx and exclude != "license":
        stmt = stmt.where(Repository.license_spdx == filters.license_spdx)
    if filters.topic:
        stmt = stmt.where(Repository.topics.any(filters.topic))
    if query:
        tsquery = func.websearch_to_tsquery("english", query)
        stmt = stmt.where(Repository.search_vector.op("@@")(tsquery))
    return stmt


async def get_facets(
    session: AsyncSession, query: str | None, filters: SearchFilters
) -> dict[str, list[dict]]:
    language_stmt = (
        _base_filtered_stmt(query, filters, exclude="language")
        .with_only_columns(Repository.primary_language, func.count().label("count"))
        .where(Repository.primary_language.is_not(None))
        .group_by(Repository.primary_language)
        .order_by(func.count().desc())
        .limit(FACET_LIMIT)
    )
    license_stmt = (
        _base_filtered_stmt(query, filters, exclude="license")
        .with_only_columns(Repository.license_spdx, func.count().label("count"))
        .where(Repository.license_spdx.is_not(None))
        .group_by(Repository.license_spdx)
        .order_by(func.count().desc())
        .limit(FACET_LIMIT)
    )

    language_rows = (await session.execute(language_stmt)).all()
    license_rows = (await session.execute(license_stmt)).all()

    return {
        "language": [{"value": lang, "count": count} for lang, count in language_rows],
        "license": [{"value": lic, "count": count} for lic, count in license_rows],
    }
