"""Simple fixed-window rate limiting via Redis INCR + EXPIRE — good
enough to protect the API from a single client hammering it. Not
attempting anything more sophisticated (sliding window, token bucket)
since this demonstrates the pattern rather than being a production
rate-limiting product in its own right.
"""

import time
from collections.abc import Awaitable, Callable

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.status import HTTP_429_TOO_MANY_REQUESTS

from app.core.cache import redis_client
from app.core.config import get_settings

RATE_LIMIT_REQUESTS = 100
RATE_LIMIT_WINDOW_SECONDS = 60

_settings = get_settings()
_EXEMPT_PATHS = {
    f"{_settings.api_v1_prefix}/health/live",
    f"{_settings.api_v1_prefix}/health/ready",
}


class RateLimitMiddleware(BaseHTTPMiddleware):
    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        api_prefix = f"{_settings.api_v1_prefix}/"
        if request.url.path in _EXEMPT_PATHS or not request.url.path.startswith(api_prefix):
            return await call_next(request)

        client_ip = request.client.host if request.client else "unknown"
        window = int(time.time()) // RATE_LIMIT_WINDOW_SECONDS
        key = f"ratelimit:{client_ip}:{window}"

        count = await redis_client.incr(key)
        await redis_client.expire(key, RATE_LIMIT_WINDOW_SECONDS)

        if count > RATE_LIMIT_REQUESTS:
            return JSONResponse(
                status_code=HTTP_429_TOO_MANY_REQUESTS,
                content={"detail": "Rate limit exceeded — try again shortly"},
            )

        response = await call_next(request)
        response.headers["X-RateLimit-Limit"] = str(RATE_LIMIT_REQUESTS)
        response.headers["X-RateLimit-Remaining"] = str(max(RATE_LIMIT_REQUESTS - count, 0))
        return response
