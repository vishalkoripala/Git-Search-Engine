"""CLI entrypoint for running ingestion.

    python -m app.ingestion.cli --repo torvalds/linux
    python -m app.ingestion.cli --query "language:python" --limit 200
    python -m app.ingestion.cli --query "language:python" --limit 200 --sync

By default, --query enqueues one Celery task per discovered repo, so a
worker (`docker compose up worker`, or see the README) processes them in
parallel and this command returns as soon as discovery + enqueueing is
done — it does not wait for ingestion to finish. --sync instead runs
everything sequentially in this process, no worker required; useful for
quick local testing without Celery running at all. --repo always runs
synchronously, since it's one repo and there's nothing to parallelize.
"""

import argparse
import asyncio

import structlog

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import async_session_factory
from app.ingestion.discovery import discover_repositories
from app.ingestion.github_client import GitHubClient
from app.ingestion.pipeline import ingest_repository
from app.workers.tasks import ingest_repository_task

logger = structlog.get_logger(__name__)


async def _ingest_sync(raw_repos: list[dict]) -> None:
    succeeded, failed = 0, 0
    async with async_session_factory() as session:
        for raw in raw_repos:
            try:
                await ingest_repository(session, raw)
                succeeded += 1
            except Exception:
                logger.exception("ingest_failed", full_name=raw.get("full_name"))
                await session.rollback()
                failed += 1
    logger.info("ingestion_run_complete", succeeded=succeeded, failed=failed)


def _enqueue(raw_repos: list[dict]) -> None:
    for raw in raw_repos:
        ingest_repository_task.delay(raw)
    logger.info("ingestion_tasks_enqueued", count=len(raw_repos))


async def _run(args: argparse.Namespace) -> None:
    client = GitHubClient()
    try:
        if args.repo:
            raw_repos = [await client.get_repository(args.repo)]
            await _ingest_sync(raw_repos)
        else:
            raw_repos = await discover_repositories(client, args.query, limit=args.limit)
            logger.info("discovered_repositories", count=len(raw_repos))
            if args.sync:
                await _ingest_sync(raw_repos)
            else:
                _enqueue(raw_repos)
    finally:
        await client.aclose()


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)

    parser = argparse.ArgumentParser(description="Ingest repositories from GitHub.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--query", help='GitHub search qualifiers, e.g. "language:python"')
    group.add_argument("--repo", help='A single repo, e.g. "torvalds/linux"')
    parser.add_argument("--limit", type=int, default=200, help="Max repos to ingest for --query")
    parser.add_argument(
        "--sync",
        action="store_true",
        help="Run sequentially in this process instead of enqueueing to Celery workers",
    )

    asyncio.run(_run(parser.parse_args()))


if __name__ == "__main__":
    main()
