"""Redis client for caching — separate from Celery's use of Redis as a
task broker/result backend. This is the app's own connection for
explicit get/set and sorted-set operations (result caching, the
relevance-search ranked-list cache, rate limiting).
"""

import redis.asyncio as redis

from app.core.config import get_settings

settings = get_settings()
redis_client = redis.from_url(settings.redis_url, decode_responses=True)
