"""Celery tasks for ingestion and embedding backfill — thin sync-to-async
bridges around the same pipeline functions the CLIs call directly, so
job tracking, upserts, and error handling all come from one shared code
path regardless of how a repo's ingestion (or embedding) was triggered.
"""

import asyncio
from collections.abc import Coroutine
from concurrent.futures import ThreadPoolExecutor

from app.core.config import get_settings
from app.db.session import async_session_factory, engine
from app.embeddings.backfill import backfill_repository_embeddings
from app.ingestion.pipeline import ingest_repository
from app.workers.celery_app import celery_app


def run_coroutine[T](coro: Coroutine[object, object, T]) -> T:
    """Run async pipeline code without conflicting with an active event loop."""

    async def run_in_new_loop() -> T:
        await engine.dispose()
        try:
            return await coro
        finally:
            await engine.dispose()

    with ThreadPoolExecutor(max_workers=1) as executor:
        return executor.submit(asyncio.run, run_in_new_loop()).result()


async def _ingest_repository_async(raw_repo: dict) -> dict:
    async with async_session_factory() as session:
        repository, file_count = await ingest_repository(session, raw_repo)
        chunk_count = 0
        if get_settings().voyage_api_key:
            chunk_count = await backfill_repository_embeddings(session, repository.id)
        return {
            "full_name": repository.full_name,
            "files": file_count,
            "chunks": chunk_count,
        }


@celery_app.task(
    max_retries=3,
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_backoff_max=300,
    retry_jitter=True,
)
def ingest_repository_task(raw_repo: dict) -> dict:
    """Celery tasks are synchronous by design; this bridges to the async
    pipeline with one asyncio.run() per invocation — the same bridge
    pattern alembic/env.py uses for the async engine. Transient failures
    (a clone that times out, a momentary DB hiccup) get retried up to 3
    times with exponential backoff and jitter, so a bad minute for GitHub
    doesn't permanently fail a repo that would have succeeded on retry.
    """
    return run_coroutine(_ingest_repository_async(raw_repo))


async def _backfill_async(repository_id: int) -> dict:
    async with async_session_factory() as session:
        chunk_count = await backfill_repository_embeddings(session, repository_id)
        return {"repository_id": repository_id, "chunks_created": chunk_count}


@celery_app.task(
    max_retries=3,
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_backoff_max=300,
    retry_jitter=True,
)
def backfill_embeddings_task(repository_id: int) -> dict:
    """Same bridge pattern as ingest_repository_task. Retries cover a
    transient embedding-API failure (a momentary 5xx, a dropped
    connection) — 429s are already handled with their own backoff inside
    EmbeddingClient itself, so a retry here means something beyond normal
    rate limiting went wrong.
    """
    return run_coroutine(_backfill_async(repository_id))
