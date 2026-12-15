"""Health check tests.

Liveness needs nothing running and should always pass. Readiness actually
reaches Postgres and Redis, so it only reports "ok" for both when
`docker compose up` (or CI's service containers) are running — see
infra/docker-compose.yml. The test below checks the endpoint's contract
(it responds, and it reports on both dependencies) rather than requiring
"ok" outright, so it doesn't spuriously fail for someone running pytest
without Docker up locally.
"""

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app


@pytest.mark.asyncio
async def test_liveness_returns_ok() -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/v1/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.asyncio
async def test_readiness_reports_dependency_status() -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/v1/health/ready")

    body = response.json()
    assert response.status_code in (200, 503)
    assert set(body["checks"]) == {"postgres", "redis"}
