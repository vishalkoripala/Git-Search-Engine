"""Tests the public GitHub ingestion and job-status API."""

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

from app.db.session import async_session_factory, get_db
from app.ingestion.job_tracking import JOB_TYPE_INGEST_REPOSITORY
from app.main import app
from app.models import IngestionJob, RepoFile, Repository

ADMIN_KEY = "test-admin-key-" + "x" * 24
ADMIN_HEADERS = {"X-Admin-Key": ADMIN_KEY}


@pytest.fixture(autouse=True)
def isolate_rate_limiter(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "app.core.rate_limit.redis_client.incr",
        AsyncMock(return_value=1),
    )
    monkeypatch.setattr("app.core.rate_limit.redis_client.expire", AsyncMock())
    monkeypatch.setattr(
        "app.core.admin_auth.get_settings",
        lambda: SimpleNamespace(admin_api_key=ADMIN_KEY),
    )


@pytest.mark.asyncio
async def test_ingest_endpoint_normalizes_github_url_and_enqueues() -> None:
    repository = {
        "id": 123,
        "full_name": "fastapi/fastapi",
        "owner": {"login": "fastapi"},
    }
    github_client = SimpleNamespace(
        get_repository=AsyncMock(return_value=repository), aclose=AsyncMock()
    )
    queued_task = SimpleNamespace(id="task-123")
    with (
        patch("app.api.v1.routes.repositories.GitHubClient", return_value=github_client),
        patch(
            "app.api.v1.routes.repositories.mark_job_pending", new_callable=AsyncMock
        ) as mark_pending,
        patch(
            "app.api.v1.routes.repositories.ingest_repository_task.delay",
            return_value=queued_task,
        ) as enqueue,
    ):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/api/v1/repositories/ingest",
                json={"repository": "https://github.com/fastapi/fastapi.git"},
                headers=ADMIN_HEADERS,
            )

    assert response.status_code == 202
    assert response.json() == {
        "repository": "fastapi/fastapi",
        "status": "pending",
        "task_id": "task-123",
    }
    github_client.get_repository.assert_awaited_once_with("fastapi/fastapi")
    github_client.aclose.assert_awaited_once()
    mark_pending.assert_awaited_once()
    enqueue.assert_called_once_with(repository)


@pytest.mark.asyncio
async def test_ingest_endpoint_rejects_non_github_urls() -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/api/v1/repositories/ingest",
            json={"repository": "https://example.com/org/repo"},
            headers=ADMIN_HEADERS,
        )

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_ingestion_job_list_returns_persisted_status() -> None:
    now = datetime.now(UTC)
    job = IngestionJob(
        target="fastapi/fastapi",
        status="completed",
        attempt_count=1,
        last_error=None,
        created_at=now,
        started_at=now,
        completed_at=now,
    )
    result = SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [job]))
    session = SimpleNamespace(execute=AsyncMock(return_value=result))

    async def override_db():
        yield session

    app.dependency_overrides[get_db] = override_db
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(
                "/api/v1/ingestion-jobs?target=fastapi%2Ffastapi",
                headers=ADMIN_HEADERS,
            )
    finally:
        app.dependency_overrides.pop(get_db, None)

    assert response.status_code == 200
    assert response.json()["items"][0]["target"] == "fastapi/fastapi"
    assert response.json()["items"][0]["status"] == "completed"


@pytest.mark.asyncio
async def test_semantic_search_reports_missing_voyage_key() -> None:
    with patch("app.api.v1.routes.search.get_settings") as get_settings:
        get_settings.return_value.voyage_api_key = None
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/api/v1/semantic-search?q=dependency+injection")

    assert response.status_code == 503
    assert "VOYAGE_API_KEY" in response.json()["detail"]


@pytest.mark.asyncio
async def test_discovery_explains_github_token_requirement() -> None:
    with patch("app.api.v1.routes.repositories.get_settings") as get_settings:
        get_settings.return_value.github_token = None
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/api/v1/repositories/discover",
                json={"query": "language:Python", "limit": 10},
                headers=ADMIN_HEADERS,
            )

    assert response.status_code == 503
    assert "GITHUB_TOKEN" in response.json()["detail"]


@pytest.mark.asyncio
async def test_index_stats_reports_live_catalog_counts() -> None:
    now = datetime.now(UTC)
    targets = ["test-org/stats-one", "test-org/stats-two"]
    async with async_session_factory() as session:
        repos = [
            Repository(
                github_id=uuid.uuid4().int % 1_000_000_000,
                full_name=f"test-org/stats-{uuid.uuid4().hex[:8]}",
                owner="test-org",
                name=f"stats-{uuid.uuid4().hex[:8]}",
            )
            for _ in range(2)
        ]
        session.add_all(repos)
        await session.flush()
        session.add(
            RepoFile(
                repository_id=repos[0].id,
                path="README.md",
                extension=".md",
                size_bytes=10,
                content="stats test",
                content_hash="e" * 64,
            )
        )
        for target in targets:
            session.add(
                IngestionJob(
                    job_type=JOB_TYPE_INGEST_REPOSITORY,
                    target=target,
                    status="completed",
                    attempt_count=1,
                    created_at=now,
                    started_at=now,
                    completed_at=now,
                )
            )
        await session.commit()

    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/api/v1/index-stats", headers=ADMIN_HEADERS)

        assert response.status_code == 200
        assert response.json()["repositories"] >= 2
        assert response.json()["files"] >= 1
        assert response.json()["completed_imports"] >= 2
    finally:
        async with async_session_factory() as session:
            await session.execute(
                IngestionJob.__table__.delete().where(IngestionJob.target.in_(targets))
            )
            for repo in repos:
                await session.delete(repo)
            await session.commit()


@pytest.mark.asyncio
async def test_admin_endpoints_reject_missing_key() -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        jobs = await client.get("/api/v1/ingestion-jobs")
        ingest = await client.post(
            "/api/v1/repositories/ingest",
            json={"repository": "fastapi/fastapi"},
        )

    assert jobs.status_code == 401
    assert ingest.status_code == 401


@pytest.mark.asyncio
async def test_admin_endpoints_are_disabled_without_configured_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.core.admin_auth.get_settings",
        lambda: SimpleNamespace(admin_api_key=None),
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/v1/index-stats", headers=ADMIN_HEADERS)

    assert response.status_code == 503
    assert "ADMIN_API_KEY" in response.json()["detail"]
