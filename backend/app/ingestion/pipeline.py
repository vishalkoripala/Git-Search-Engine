"""Orchestrates a single repository's ingestion: upsert its metadata, then
clone and upsert its files. Every step is idempotent via Postgres's
INSERT ... ON CONFLICT — re-running this for a repo already ingested
updates it in place (fresh star count, refreshed file content) rather than
erroring on the unique constraint or duplicating rows.
"""

from datetime import datetime

import structlog
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.ingestion.extractor import clone_and_extract
from app.ingestion.job_tracking import (
    JOB_TYPE_INGEST_REPOSITORY,
    mark_job_completed,
    mark_job_failed,
    mark_job_running,
)
from app.models import FileChunk, RepoFile, Repository

logger = structlog.get_logger(__name__)


def _parse_github_datetime(value: str | None) -> datetime | None:
    if value is None:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _repo_values(raw: dict) -> dict:
    return {
        "github_id": raw["id"],
        "full_name": raw["full_name"],
        "owner": raw["owner"]["login"],
        "name": raw["name"],
        "description": raw.get("description"),
        "primary_language": raw.get("language"),
        "topics": raw.get("topics", []),
        "license_spdx": (raw.get("license") or {}).get("spdx_id"),
        "stars": raw.get("stargazers_count", 0),
        "forks": raw.get("forks_count", 0),
        "open_issues": raw.get("open_issues_count", 0),
        "is_fork": raw.get("fork", False),
        "is_archived": raw.get("archived", False),
        "default_branch": raw.get("default_branch") or "main",
        "repo_created_at": _parse_github_datetime(raw.get("created_at")),
        "repo_pushed_at": _parse_github_datetime(raw.get("pushed_at")),
    }


async def upsert_repository(session: AsyncSession, raw: dict) -> Repository:
    """Insert a repository, or update it in place if github_id already
    exists. This is what makes re-running ingestion for the same repo
    safe instead of erroring on the unique constraint."""
    values = _repo_values(raw)
    stmt = (
        pg_insert(Repository)
        .values(**values)
        .on_conflict_do_update(index_elements=["github_id"], set_=values)
        .returning(Repository.id)
    )
    result = await session.execute(stmt)
    repo_id = result.scalar_one()
    await session.commit()
    repository = await session.get(Repository, repo_id)
    await session.refresh(repository)
    return repository


async def upsert_files(session: AsyncSession, repository: Repository) -> int:
    """Clones the repo, extracts its files, and upserts each one keyed on
    (repository_id, path) — same idempotency approach as
    upsert_repository."""
    extracted = await clone_and_extract(
        clone_url=f"https://github.com/{repository.full_name}.git",
        default_branch=repository.default_branch,
    )

    existing_files = (
        await session.execute(
            select(RepoFile.id, RepoFile.path, RepoFile.content_hash).where(
                RepoFile.repository_id == repository.id
            )
        )
    ).all()
    extracted_by_path = {file.path: file for file in extracted}
    existing_by_path = {file.path: (file.id, file.content_hash) for file in existing_files}
    deleted_paths = existing_by_path.keys() - extracted_by_path.keys()
    changed_file_ids = [
        existing_by_path[path][0]
        for path, file in extracted_by_path.items()
        if path in existing_by_path and existing_by_path[path][1] != file.content_hash
    ]

    if changed_file_ids:
        await session.execute(
            delete(FileChunk).where(FileChunk.repo_file_id.in_(changed_file_ids))
        )
    if deleted_paths:
        await session.execute(
            delete(RepoFile).where(
                RepoFile.repository_id == repository.id,
                RepoFile.path.in_(deleted_paths),
            )
        )

    for f in extracted:
        values = {
            "repository_id": repository.id,
            "path": f.path,
            "extension": f.extension,
            "size_bytes": f.size_bytes,
            "detected_lang": f.detected_lang,
            "is_readme": f.is_readme,
            "content": f.content,
            "content_hash": f.content_hash,
        }
        stmt = (
            pg_insert(RepoFile)
            .values(**values)
            .on_conflict_do_update(index_elements=["repository_id", "path"], set_=values)
        )
        await session.execute(stmt)

    await session.commit()
    return len(extracted)


async def ingest_repository(session: AsyncSession, raw: dict) -> tuple[Repository, int]:
    """Full pipeline for one repo: metadata, then files. Tracked via
    ingestion_jobs regardless of whether this is called directly (the
    CLI's --sync mode) or via a Celery task — one code path, one place
    ingestion status gets recorded."""
    target = raw.get("full_name", "unknown")
    await mark_job_running(session, JOB_TYPE_INGEST_REPOSITORY, target)
    try:
        repository = await upsert_repository(session, raw)
        file_count = await upsert_files(session, repository)
    except Exception as exc:
        await mark_job_failed(session, JOB_TYPE_INGEST_REPOSITORY, target, str(exc))
        raise
    await mark_job_completed(session, JOB_TYPE_INGEST_REPOSITORY, target)
    logger.info("repository_ingested", full_name=repository.full_name, files=file_count)
    return repository, file_count
