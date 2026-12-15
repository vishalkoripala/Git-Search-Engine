"""Search, typeahead, and facet-count endpoints."""

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.pagination import InvalidCursorError
from app.db.session import get_db
from app.ingestion.github_client import GitHubClient, GitHubRateLimitError
from app.models import FileChunk, Repository
from app.schemas.search import (
    AutocompleteResponse,
    AutocompleteSuggestion,
    FacetsResponse,
    FacetValue,
    RepositoryOut,
    SearchCapabilities,
    SearchResponse,
    SemanticSearchHit,
    SemanticSearchResponse,
)
from app.services.autocomplete_service import suggest_repositories
from app.services.facets_service import get_facets
from app.services.github_search_service import (
    build_github_query,
    decode_github_search_page,
    encode_github_search_cursor,
    github_search_cursor_key,
)
from app.services.search_service import SearchFilters, search_repositories
from app.services.semantic_search_service import search_file_chunks

router = APIRouter(tags=["search"])


@router.get("/capabilities")
async def search_capabilities(session: AsyncSession = Depends(get_db)) -> SearchCapabilities:
    settings = get_settings()
    embedded_chunks = await session.scalar(
        select(func.count(FileChunk.id)).where(FileChunk.embedding.is_not(None))
    )
    configured = bool(settings.voyage_api_key)
    ready = configured and bool(embedded_chunks)
    message = None
    if not configured:
        message = "Configure VOYAGE_API_KEY to generate and search code embeddings."
    elif not embedded_chunks:
        message = "Import repositories to create file embeddings before semantic search."
    return SearchCapabilities(
        semantic_configured=configured,
        embedded_chunks=embedded_chunks or 0,
        semantic_ready=ready,
        message=message,
    )


@router.get(
    "/semantic-search",
    responses={
        422: {"description": "Search query is invalid"},
        502: {"description": "Embedding provider is unavailable"},
        503: {"description": "Semantic search is not configured or indexed"},
    },
)
async def semantic_search(
    q: str = Query(..., min_length=2, max_length=500),
    language: str | None = None,
    min_stars: int | None = Query(default=None, ge=0),
    max_stars: int | None = Query(default=None, ge=0),
    license: str | None = None,
    topic: str | None = None,
    include_archived: bool = False,
    limit: int = Query(default=20, ge=1, le=50),
    session: AsyncSession = Depends(get_db),
) -> SemanticSearchResponse:
    settings = get_settings()
    if not settings.voyage_api_key:
        raise HTTPException(
            status_code=503,
            detail=(
                "Semantic search requires VOYAGE_API_KEY; configure it and import repositories "
                "again."
            ),
        )
    has_embeddings = await session.scalar(
        select(func.count(FileChunk.id)).where(FileChunk.embedding.is_not(None))
    )
    if not has_embeddings:
        raise HTTPException(
            status_code=503,
            detail=(
                "No file embeddings are indexed yet; import a repository after configuring "
                "VOYAGE_API_KEY."
            ),
        )
    filters = _build_filters(language, min_stars, max_stars, license, topic, include_archived)
    try:
        matches = await search_file_chunks(session, q, filters, limit=limit)
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(
            status_code=502, detail="The embedding provider could not process the query"
        ) from exc
    return SemanticSearchResponse(
        items=[
            SemanticSearchHit(
                **RepositoryOut.model_validate(repository).model_dump(),
                file_path=file_path,
                excerpt=content[:500],
                similarity=similarity,
            )
            for repository, file_path, content, similarity in matches
        ]
    )


def _build_filters(
    language: str | None,
    min_stars: int | None,
    max_stars: int | None,
    license: str | None,
    topic: str | None,
    include_archived: bool,
) -> SearchFilters:
    return SearchFilters(
        language=language,
        min_stars=min_stars,
        max_stars=max_stars,
        license_spdx=license,
        topic=topic,
        include_archived=include_archived,
    )


@router.get("/search", responses={400: {"description": "Invalid pagination cursor"}})
async def search(
    q: str | None = Query(default=None, description="Search text"),
    sort: str = Query(default="relevance", pattern="^(relevance|stars|recency)$"),
    language: str | None = None,
    min_stars: int | None = Query(default=None, ge=0),
    max_stars: int | None = Query(default=None, ge=0),
    license: str | None = None,
    topic: str | None = None,
    include_archived: bool = False,
    cursor: str | None = None,
    page_size: int = Query(default=20, ge=1, le=100),
    session: AsyncSession = Depends(get_db),
) -> SearchResponse:
    filters = _build_filters(language, min_stars, max_stars, license, topic, include_archived)

    try:
        page = await search_repositories(
            session, query=q, sort=sort, filters=filters, cursor=cursor, page_size=page_size
        )
    except InvalidCursorError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return SearchResponse(
        items=[RepositoryOut.model_validate(repo) for repo in page.items],
        next_cursor=page.next_cursor,
    )


@router.get(
    "/github-search",
    responses={
        400: {"description": "Invalid pagination cursor"},
        422: {"description": "GitHub rejected the search query"},
        429: {"description": "GitHub Search API rate limit reached"},
        502: {"description": "GitHub is unavailable"},
    },
)
async def github_search(
    q: str | None = Query(default=None, max_length=200),
    sort: str = Query(default="relevance", pattern="^(relevance|stars|recency)$"),
    language: str | None = Query(default=None, max_length=100),
    min_stars: int | None = Query(default=None, ge=0),
    max_stars: int | None = Query(default=None, ge=0),
    license: str | None = Query(default=None, max_length=80),
    topic: str | None = Query(default=None, max_length=100),
    include_archived: bool = False,
    cursor: str | None = None,
    page_size: int = Query(default=20, ge=1, le=100),
    session: AsyncSession = Depends(get_db),
) -> SearchResponse:
    if min_stars is not None and max_stars is not None and min_stars > max_stars:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="min_stars must not exceed max_stars",
        )

    github_query = build_github_query(
        q,
        language=language,
        min_stars=min_stars,
        max_stars=max_stars,
        license_spdx=license,
        topic=topic,
        include_archived=include_archived,
    )
    cursor_key = github_search_cursor_key(github_query, sort, page_size)
    try:
        page_number = decode_github_search_page(cursor, cursor_key, page_size)
    except InvalidCursorError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    client = GitHubClient()
    try:
        repositories, total_count = await client.search_repositories_page(
            github_query,
            page=page_number,
            per_page=page_size,
            sort={"stars": "stars", "recency": "updated"}.get(sort),
            raise_on_rate_limit=True,
        )
    except GitHubRateLimitError as exc:
        raise HTTPException(
            status_code=429,
            detail=f"GitHub search rate limit reached; retry in {exc.retry_after} seconds",
            headers={"Retry-After": str(exc.retry_after)},
        ) from exc
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 422:
            raise HTTPException(
                status_code=422, detail="GitHub rejected the search query"
            ) from exc
        raise HTTPException(status_code=502, detail="GitHub search is unavailable") from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail="Could not connect to GitHub") from exc
    finally:
        await client.aclose()

    local_repositories = (
        await session.execute(
            select(Repository).where(
                Repository.github_id.in_([repository["id"] for repository in repositories])
            )
        )
    ).scalars().all()
    local_by_github_id = {repository.github_id: repository for repository in local_repositories}

    items = []
    for repository in repositories:
        local = local_by_github_id.get(repository["id"])
        license_data = repository.get("license") or {}
        items.append(
            RepositoryOut(
                id=local.id if local else repository["id"],
                full_name=repository["full_name"],
                description=repository.get("description"),
                primary_language=repository.get("language"),
                topics=repository.get("topics") or [],
                license_spdx=license_data.get("spdx_id"),
                stars=repository.get("stargazers_count", 0),
                forks=repository.get("forks_count", 0),
                is_archived=repository.get("archived", False),
                repo_pushed_at=repository.get("pushed_at"),
                is_indexed=local is not None,
            )
        )

    next_page = page_number + 1
    return SearchResponse(
        items=items,
        total_count=total_count,
        source="github",
        next_cursor=encode_github_search_cursor(
            cursor_key,
            next_page,
            page_size,
            has_more=next_page
            <= (min(total_count, 1000) + page_size - 1) // page_size,
        ),
    )


@router.get(
    "/autocomplete",
    responses={422: {"description": "Autocomplete query is invalid"}},
)
async def autocomplete(
    q: str = Query(..., min_length=1, max_length=100, description="Partial repository name"),
    limit: int = Query(default=10, ge=1, le=20),
    session: AsyncSession = Depends(get_db),
) -> AutocompleteResponse:
    repos = await suggest_repositories(session, q, limit=limit)
    return AutocompleteResponse(
        suggestions=[AutocompleteSuggestion.model_validate(r) for r in repos]
    )


@router.get(
    "/facets",
    responses={422: {"description": "Facet query is invalid"}},
)
async def facets(
    q: str | None = None,
    language: str | None = None,
    min_stars: int | None = Query(default=None, ge=0),
    max_stars: int | None = Query(default=None, ge=0),
    license: str | None = None,
    topic: str | None = None,
    include_archived: bool = False,
    session: AsyncSession = Depends(get_db),
) -> FacetsResponse:
    filters = _build_filters(language, min_stars, max_stars, license, topic, include_archived)
    result = await get_facets(session, q, filters)
    return FacetsResponse(
        language=[FacetValue(**v) for v in result["language"]],
        license=[FacetValue(**v) for v in result["license"]],
    )
