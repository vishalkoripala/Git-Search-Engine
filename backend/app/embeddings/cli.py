"""CLI to backfill embeddings for already-ingested repositories.

    python -m app.embeddings.cli --repo torvalds/linux
    python -m app.embeddings.cli --all

Enqueues one Celery task per repository — requires a worker running
(`docker compose up worker`) to actually process them, same as the
ingestion CLI.
"""

import argparse
import asyncio

import structlog
from sqlalchemy import select

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import async_session_factory
from app.models import Repository
from app.workers.tasks import backfill_embeddings_task

logger = structlog.get_logger(__name__)


async def _get_repository_ids(repo_full_name: str | None) -> list[int]:
    async with async_session_factory() as session:
        stmt = select(Repository.id)
        if repo_full_name:
            stmt = stmt.where(Repository.full_name == repo_full_name)
        return [row[0] for row in (await session.execute(stmt)).all()]


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)

    parser = argparse.ArgumentParser(description="Backfill embeddings for ingested repositories.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--all", action="store_true", help="Backfill every ingested repository")
    group.add_argument("--repo", help='A single repo, e.g. "torvalds/linux"')

    args = parser.parse_args()
    repo_ids = asyncio.run(_get_repository_ids(args.repo))

    if not repo_ids:
        logger.warning("no_repositories_found")
        return

    for repo_id in repo_ids:
        backfill_embeddings_task.delay(repo_id)

    logger.info("backfill_tasks_enqueued", count=len(repo_ids))


if __name__ == "__main__":
    main()
