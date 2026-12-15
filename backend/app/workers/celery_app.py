"""Celery application instance — Redis doubles as both broker and result
backend, so there's no third service to run just for task queueing.
"""

from celery import Celery

from app.core.config import get_settings

settings = get_settings()

celery_app = Celery("git_search_engine", broker=settings.redis_url, backend=settings.redis_url)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    task_track_started=True,
    # Cloning is I/O-heavy, not CPU-bound — one task at a time per worker
    # process keeps a single worker from grabbing a batch of slow clones
    # and starving other workers of work in the meantime.
    worker_prefetch_multiplier=1,
    # A worker that crashes mid-clone shouldn't silently lose the task —
    # it gets redelivered to another worker instead of just vanishing.
    task_acks_late=True,
)

celery_app.autodiscover_tasks(["app.workers"])
