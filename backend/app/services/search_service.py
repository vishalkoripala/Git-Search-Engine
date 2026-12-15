"""Core search query construction: full-text matching, relevance ranking,
filters, and pagination — with two different pagination strategies
depending on sort mode.

Deterministic sorts (stars, recency) use classic keyset pagination
directly against Postgres, backed by real indexes — see _search_keyset.

Relevance mode doesn't have a stored, seekable rank column; the score is
computed per query. Rather than re-running that computation (and
re-scanning every matching row) on every single page request, the first
page computes a bounded candidate set (up to CANDIDATE_SET_SIZE rows,
ordered by score) once, caches it as a Redis sorted set, and every
subsequent page for that exact query+filters just slices into the
cache — see _search_relevance_cached. This is the same fundamental idea
production search engines use for deep pagination: match once, rank
once, cache the ranked order, then page through the cache instead of
recomputing it.

"Relevance" itself combines Postgres's text-match score (ts_rank_cd) with
a damped popularity signal (raw stars, log-scaled — the more
sophisticated recency-decayed popularity_score column isn't populated by
anything yet, so using it here would be a silent no-op). It isn't fused
with a semantic/vector score yet either — that arrives in Phase 6, once
there's a second retrieval channel to combine it with via Reciprocal Rank
Fusion.
"""

import hashlib
import json
from dataclasses import dataclass, field

from sqlalchemy import Select, and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import redis_client
from app.core.pagination import (
    InvalidCursorError,
    decode_cursor,
    encode_cache_cursor,
    encode_keyset_cursor,
)
from app.models import Repository

PAGE_SIZE_DEFAULT = 20
PAGE_SIZE_MAX = 100
VALID_SORTS = {"relevance", "stars", "recency"}
CANDIDATE_SET_SIZE = 500
RELEVANCE_CACHE_TTL_SECONDS = 300


@dataclass
class SearchFilters:
    language: str | None = None
    min_stars: int | None = None
    max_stars: int | None = None
    license_spdx: str | None = None
    topic: str | None = None
    include_archived: bool = False


@dataclass
class SearchPage:
    items: list[Repository] = field(default_factory=list)
    next_cursor: str | None = None


def _apply_filters(stmt: Select, filters: SearchFilters) -> Select:
    if not filters.include_archived:
        stmt = stmt.where(Repository.is_archived.is_(False))
    if filters.language:
        stmt = stmt.where(Repository.primary_language == filters.language)
    if filters.min_stars is not None:
        stmt = stmt.where(Repository.stars >= filters.min_stars)
    if filters.max_stars is not None:
        stmt = stmt.where(Repository.stars <= filters.max_stars)
    if filters.license_spdx:
        stmt = stmt.where(Repository.license_spdx == filters.license_spdx)
    if filters.topic:
        stmt = stmt.where(Repository.topics.any(filters.topic))
    return stmt


def _relevance_cache_key(query: str, filters: SearchFilters) -> str:
    payload = json.dumps(
        {
            "q": query,
            "language": filters.language,
            "min_stars": filters.min_stars,
            "max_stars": filters.max_stars,
            "license": filters.license_spdx,
            "topic": filters.topic,
            "include_archived": filters.include_archived,
        },
        sort_keys=True,
    )
    digest = hashlib.sha256(payload.encode()).hexdigest()[:16]
    return f"search:relevance:{digest}"


async def _build_relevance_cache(
    session: AsyncSession, query: str, filters: SearchFilters
) -> str:
    cache_key = _relevance_cache_key(query, filters)

    tsquery = func.websearch_to_tsquery("english", query)
    rank = func.ts_rank_cd(Repository.search_vector, tsquery, 32)
    popularity_boost = func.least(func.ln(Repository.stars + 1) * 0.05, 0.5)
    score_expr = rank + popularity_boost

    stmt = select(Repository.id, score_expr.label("score"))
    stmt = _apply_filters(stmt, filters)
    stmt = stmt.where(Repository.search_vector.op("@@")(tsquery))
    stmt = stmt.order_by(score_expr.desc()).limit(CANDIDATE_SET_SIZE)

    rows = (await session.execute(stmt)).all()
    if rows:
        await redis_client.zadd(cache_key, {str(repo_id): score for repo_id, score in rows})
        await redis_client.expire(cache_key, RELEVANCE_CACHE_TTL_SECONDS)

    return cache_key


async def _page_from_relevance_cache(
    session: AsyncSession, cache_key: str, offset: int, page_size: int
) -> tuple[list[Repository], bool]:
    id_strs = await redis_client.zrevrange(cache_key, offset, offset + page_size)
    has_more = len(id_strs) > page_size
    page_ids = [int(i) for i in id_strs[:page_size]]

    if not page_ids:
        return [], False

    rows = (
        (await session.execute(select(Repository).where(Repository.id.in_(page_ids))))
        .scalars()
        .all()
    )
    by_id = {repo.id: repo for repo in rows}
    # the cache may reference a row deleted since it was built — skip it
    ordered = [by_id[i] for i in page_ids if i in by_id]
    return ordered, has_more


async def _search_relevance_cached(
    session: AsyncSession, query: str, filters: SearchFilters, cursor: str | None, page_size: int
) -> SearchPage:
    if cursor:
        decoded = decode_cursor(cursor)
        expected_cache_key = _relevance_cache_key(query, filters)
        if (
            decoded.sort != "relevance"
            or decoded.cache_key != expected_cache_key
            or type(decoded.offset) is not int
            or decoded.offset < 0
        ):
            raise InvalidCursorError("Cursor was issued for a different sort mode")
        cache_key, offset = decoded.cache_key, decoded.offset
        if not await redis_client.exists(cache_key):
            # The cursor outlived the cache's TTL — rebuild transparently
            # rather than erroring on what looks like a dead link. A very
            # stale "page 5" link resets to page 1 of a freshly ranked
            # list rather than resuming mid-list; an accepted tradeoff of
            # not keeping cache entries around forever.
            cache_key = await _build_relevance_cache(session, query, filters)
            offset = 0
    else:
        cache_key = await _build_relevance_cache(session, query, filters)
        offset = 0

    items, has_more = await _page_from_relevance_cache(session, cache_key, offset, page_size)

    next_cursor = None
    if has_more:
        next_cursor = encode_cache_cursor(
            sort="relevance", cache_key=cache_key, offset=offset + page_size
        )

    return SearchPage(items=items, next_cursor=next_cursor)


async def _search_keyset(
    session: AsyncSession,
    query: str | None,
    sort: str,
    filters: SearchFilters,
    cursor: str | None,
    page_size: int,
) -> SearchPage:
    decoded = decode_cursor(cursor) if cursor else None
    if decoded is not None and decoded.sort != sort:
        raise InvalidCursorError("Cursor was issued for a different sort mode")
    if decoded is not None and (type(decoded.id) is not int or decoded.id < 1):
        raise InvalidCursorError("Malformed keyset cursor")

    tsquery = func.websearch_to_tsquery("english", query) if query else None
    sort_key = Repository.stars if sort == "stars" else Repository.repo_pushed_at
    if decoded is not None:
        valid_sort_key = (
            type(decoded.sort_key) is int
            if sort == "stars"
            else decoded.sort_key is None or hasattr(decoded.sort_key, "tzinfo")
        )
        if not valid_sort_key:
            raise InvalidCursorError("Malformed keyset cursor")

    stmt = select(Repository, sort_key.label("sort_key"))
    stmt = _apply_filters(stmt, filters)
    if tsquery is not None:
        stmt = stmt.where(Repository.search_vector.op("@@")(tsquery))
    stmt = stmt.order_by(sort_key.desc().nulls_last(), Repository.id.desc())

    if decoded is not None:
        if decoded.sort_key is None:
            stmt = stmt.where(sort_key.is_(None), Repository.id < decoded.id)
        else:
            stmt = stmt.where(
                or_(
                    sort_key < decoded.sort_key,
                    sort_key.is_(None),
                    and_(sort_key == decoded.sort_key, Repository.id < decoded.id),
                )
            )

    stmt = stmt.limit(page_size + 1)  # one extra, to know if there's a next page
    rows = (await session.execute(stmt)).all()
    has_more = len(rows) > page_size
    page_rows = rows[:page_size]

    next_cursor = None
    if has_more and page_rows:
        last_repo, last_sort_val = page_rows[-1]
        next_cursor = encode_keyset_cursor(sort=sort, sort_key=last_sort_val, id=last_repo.id)

    return SearchPage(items=[repo for repo, _ in page_rows], next_cursor=next_cursor)


async def search_repositories(
    session: AsyncSession,
    *,
    query: str | None,
    sort: str = "relevance",
    filters: SearchFilters | None = None,
    cursor: str | None = None,
    page_size: int = PAGE_SIZE_DEFAULT,
) -> SearchPage:
    if sort not in VALID_SORTS:
        sort = "relevance"
    filters = filters or SearchFilters()
    page_size = min(max(page_size, 1), PAGE_SIZE_MAX)

    if sort == "relevance" and not query:
        # "Relevance" is meaningless without search text — fall back to a
        # sensible default rather than erroring on an empty search box.
        sort = "stars"

    if sort == "relevance":
        return await _search_relevance_cached(session, query, filters, cursor, page_size)
    return await _search_keyset(session, query, sort, filters, cursor, page_size)
