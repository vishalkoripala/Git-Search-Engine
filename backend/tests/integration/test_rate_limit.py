"""Integration test for the fixed-window rate limiter. Lowers the
threshold via monkeypatch rather than firing 100+ real requests."""

import pytest
from httpx import ASGITransport, AsyncClient

import app.core.rate_limit as rate_limit_module
from app.core.cache import redis_client
from app.main import app


async def _clear_rate_limit_keys() -> None:
    async for key in redis_client.scan_iter("ratelimit:*"):
        await redis_client.delete(key)


@pytest.mark.asyncio
async def test_rate_limit_returns_429_after_threshold(monkeypatch) -> None:
    monkeypatch.setattr(rate_limit_module, "RATE_LIMIT_REQUESTS", 3)
    await _clear_rate_limit_keys()

    transport = ASGITransport(app=app)
    statuses = []
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            for _ in range(5):
                response = await client.get("/api/v1/facets")
                statuses.append(response.status_code)

        assert statuses[:3] == [200, 200, 200]
        assert 429 in statuses[3:]
    finally:
        await _clear_rate_limit_keys()


@pytest.mark.asyncio
async def test_health_checks_are_exempt_from_rate_limiting(monkeypatch) -> None:
    monkeypatch.setattr(rate_limit_module, "RATE_LIMIT_REQUESTS", 1)
    await _clear_rate_limit_keys()

    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            statuses = [
                (await client.get("/api/v1/health/live")).status_code for _ in range(5)
            ]

        assert statuses == [200, 200, 200, 200, 200]
    finally:
        await _clear_rate_limit_keys()
