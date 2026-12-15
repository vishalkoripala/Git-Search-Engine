"""Repository ingestion, detail, and file-listing endpoints."""

import re
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.admin_auth import require_admin_key
from app.core.config import get_settings
from app.db.session import get_db
from app.ingestion.discovery import discover_repositories
from app.ingestion.github_client import GitHubClient, GitHubRateLimitError
from app.ingestion.job_tracking import (
    JOB_TYPE_INGEST_REPOSITORY,
    mark_job_failed,
    mark_job_pending,
)
from app.models import FileChunk, IngestionJob, RepoFile, Repository
from app.schemas.repository import (
    IndexStatsOut,
    IngestionJobsOut,
    RepoFileDetailOut,
    RepoFilesPage,
    RepoFileSummaryOut,
    RepositoryDetailOut,
    RepositoryDiscoveryOut,
    RepositoryDiscoveryRequest,
    RepositoryImportRequest,
)
from app.schemas.search import RepositoryOut
from app.services.repository_service import (
    get_file_detail,
    get_repository_detail,
    list_repository_files,
)
from app.workers.tasks import ingest_repository_task

router = APIRouter(tags=["repositories"])

@router.get("/index-stats", dependencies=[Depends(require_admin_key)])
async def index_stats(session: AsyncSession = Depends(get_db)) -> IndexStatsOut:
    repositories = await session.scalar(select(func.count(Repository.id))) or 0
    files = await session.scalar(select(func.count(RepoFile.id))) or 0
    embedded_chunks = (
        await session.scalar(
            select(func.count(FileChunk.id)).where(FileChunk.embedding.is_not(None))
        )
        or 0
    )
    completed_imports = await session.scalar(
        select(func.count(IngestionJob.id)).where(
            IngestionJob.job_type == JOB_TYPE_INGEST_REPOSITORY,
            IngestionJob.status == "completed",
        )
    ) or 0
    active_imports = await session.scalar(
        select(func.count(IngestionJob.id)).where(
            IngestionJob.job_type == JOB_TYPE_INGEST_REPOSITORY,
            IngestionJob.status.in_(["pending", "running"]),
        )
    ) or 0
    return IndexStatsOut(
        repositories=repositories,
        files=files,
        embedded_chunks=embedded_chunks,
        completed_imports=completed_imports,
        active_imports=active_imports,
    )


def _normalize_github_repository(value: str) -> str:
    candidate = value.strip()
    if candidate.startswith(("https://", "http://")):
        parsed = urlsplit(candidate)
        if parsed.hostname not in {"github.com", "www.github.com"}:
            raise HTTPException(status_code=422, detail="Use a github.com repository URL")
        candidate = parsed.path.strip("/")
    candidate = candidate.removesuffix(".git").strip("/")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", candidate):
        raise HTTPException(
            status_code=422,
            detail="Enter a public GitHub repository as owner/name or a GitHub URL",
        )
    return candidate


@router.post(
    "/repositories/ingest",
    dependencies=[Depends(require_admin_key)],
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        401: {"description": "Admin key is missing or invalid"},
        404: {"description": "Public GitHub repository not found"},
        422: {"description": "Invalid repository name or URL"},
        429: {"description": "GitHub API rate limit reached"},
        502: {"description": "GitHub is unavailable"},
        503: {"description": "Ingestion queue is unavailable"},
    },
)
async def ingest_repository(
    request: RepositoryImportRequest,
    session: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    full_name = _normalize_github_repository(request.repository)
    client = GitHubClient()
    try:
        raw_repository = await client.get_repository(full_name)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            raise HTTPException(
                status_code=404, detail="Public GitHub repository not found"
            ) from exc
        if exc.response.status_code == 403:
            raise HTTPException(
                status_code=429,
                detail="GitHub rate limit reached; configure GITHUB_TOKEN and retry",
            ) from exc
        raise HTTPException(
            status_code=502, detail="GitHub could not return repository metadata"
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail="Could not connect to GitHub") from exc
    finally:
        await client.aclose()

    target = raw_repository["full_name"]
    await mark_job_pending(session, JOB_TYPE_INGEST_REPOSITORY, target)
    try:
        task = ingest_repository_task.delay(raw_repository)
    except Exception as exc:
        await mark_job_failed(session, JOB_TYPE_INGEST_REPOSITORY, target, str(exc))
        raise HTTPException(
            status_code=503,
            detail="Ingestion queue is unavailable; start the Celery worker and retry",
        ) from exc
    return {"repository": target, "status": "pending", "task_id": task.id}


@router.post(
    "/repositories/discover",
    dependencies=[Depends(require_admin_key)],
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        401: {"description": "Admin key is missing or invalid"},
        422: {"description": "GitHub query is invalid"},
        429: {"description": "GitHub API rate limit reached"},
        502: {"description": "GitHub is unavailable"},
        503: {"description": "Ingestion queue is unavailable"},
    },
)
async def discover_and_ingest_repositories(
    request: RepositoryDiscoveryRequest,
    session: AsyncSession = Depends(get_db),
) -> RepositoryDiscoveryOut:
    settings = get_settings()
    if not settings.github_token:
        raise HTTPException(
            status_code=503,
            detail=(
                "Configure GITHUB_TOKEN for repository discovery; direct public repository "
                "imports remain available."
            ),
        )
    client = GitHubClient()
    try:
        repositories = await discover_repositories(client, request.query, limit=request.limit)
    except GitHubRateLimitError as exc:
        raise HTTPException(
            status_code=429,
            detail=f"GitHub search rate limit reached; retry in {exc.retry_after} seconds",
            headers={"Retry-After": str(exc.retry_after)},
        ) from exc
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 403:
            raise HTTPException(status_code=429, detail="GitHub API rate limit reached") from exc
        raise HTTPException(
            status_code=502, detail="GitHub could not complete repository discovery"
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail="Could not connect to GitHub") from exc
    finally:
        await client.aclose()

    queued_targets: list[str] = []
    failed_targets: list[str] = []
    for repository in repositories:
        target = repository["full_name"]
        await mark_job_pending(session, JOB_TYPE_INGEST_REPOSITORY, target)
        try:
            ingest_repository_task.delay(repository)
            queued_targets.append(target)
        except Exception as exc:
            failed_targets.append(target)
            await mark_job_failed(session, JOB_TYPE_INGEST_REPOSITORY, target, str(exc))
    if failed_targets and not queued_targets:
        raise HTTPException(
            status_code=503,
            detail="Ingestion queue is unavailable; start the Celery worker and retry",
        )
    return RepositoryDiscoveryOut(
        discovered=len(repositories),
        queued=len(queued_targets),
        repositories=queued_targets,
    )


@router.get("/ingestion-jobs", dependencies=[Depends(require_admin_key)])
async def list_ingestion_jobs(
    target: str | None = None,
    limit: int = Query(default=20, ge=1, le=100),
    session: AsyncSession = Depends(get_db),
) -> IngestionJobsOut:
    stmt = (
        select(IngestionJob)
        .where(IngestionJob.job_type == JOB_TYPE_INGEST_REPOSITORY)
        .order_by(IngestionJob.created_at.desc())
        .limit(limit)
    )
    if target:
        stmt = stmt.where(IngestionJob.target == target)
    jobs = (await session.execute(stmt)).scalars().all()
    return IngestionJobsOut(items=jobs)


@router.get(
    "/repositories/{repository_id}",
    responses={404: {"description": "Repository not found"}},
)
async def get_repository(
    repository_id: int, session: AsyncSession = Depends(get_db)
) -> RepositoryDetailOut:
    detail = await get_repository_detail(session, repository_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="Repository not found")

    base_fields = RepositoryOut.model_validate(detail.repository).model_dump()
    return RepositoryDetailOut(
        **base_fields, readme_content=detail.readme_content, file_count=detail.file_count
    )


@router.get(
    "/repositories/{repository_id}/files",
    responses={404: {"description": "Repository not found"}},
)
async def get_repository_files(
    repository_id: int,
    extension: str | None = None,
    cursor: str | None = None,
    page_size: int = Query(default=50, ge=1, le=200),
    session: AsyncSession = Depends(get_db),
) -> RepoFilesPage:
    # 404 if the repo itself doesn't exist, rather than silently returning
    # an empty file list either way — those two situations mean different
    # things to a caller.
    if await session.get(Repository, repository_id) is None:
        raise HTTPException(status_code=404, detail="Repository not found")

    files, next_cursor = await list_repository_files(
        session, repository_id, extension=extension, cursor=cursor, page_size=page_size
    )
    return RepoFilesPage(
        items=[RepoFileSummaryOut.model_validate(f) for f in files], next_cursor=next_cursor
    )


@router.get(
    "/repositories/{repository_id}/files/{file_id}",
    responses={404: {"description": "File not found"}},
)
async def get_repository_file(
    repository_id: int, file_id: int, session: AsyncSession = Depends(get_db)
) -> RepoFileDetailOut:
    file = await get_file_detail(session, repository_id, file_id)
    if file is None:
        raise HTTPException(status_code=404, detail="File not found")
    return RepoFileDetailOut.model_validate(file)
