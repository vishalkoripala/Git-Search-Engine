"""Liveness and readiness checks.

Liveness answers "is the process up and able to handle requests at all" —
it does no I/O and should essentially never fail while the process is
running. Readiness answers "is this instance ready to serve real traffic" —
it actually reaches Postgres and Redis, so a database outage correctly
takes this instance out of a load balancer's rotation without killing it.
"""

import asyncpg
import redis.asyncio as redis
from fastapi import APIRouter, status
from fastapi.responses import JSONResponse

from app.core.config import get_settings

router = APIRouter(tags=["health"])


@router.get("/health/live")
async def liveness() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/health/ready")
async def readiness() -> JSONResponse:
    settings = get_settings()
    checks: dict[str, str] = {}

    try:
        conn = await asyncpg.connect(settings.database_url, timeout=2)
        try:
            await conn.execute("SELECT 1")
            checks["postgres"] = "ok"
        finally:
            await conn.close()
    except Exception as exc:  # noqa: BLE001
        checks["postgres"] = f"error: {exc}"

    try:
        client = redis.from_url(settings.redis_url, socket_timeout=2)
        try:
            await client.ping()
            checks["redis"] = "ok"
        finally:
            await client.aclose()
    except Exception as exc:  # noqa: BLE001
        checks["redis"] = f"error: {exc}"

    all_ok = all(v == "ok" for v in checks.values())
    return JSONResponse(
        status_code=status.HTTP_200_OK if all_ok else status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"status": "ok" if all_ok else "degraded", "checks": checks},
    )
