"""Integration tests for /autocomplete and /facets — seeded under a
unique marker embedded in both the name (for autocomplete's prefix
matching) and the description (for facets' full-text scoping), so
assertions hold regardless of other data already in the database.
"""

import uuid

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.db.session import async_session_factory
from app.main import app
from app.models import Repository


@pytest_asyncio.fixture
async def seeded_repos():
    marker = uuid.uuid4().hex[:8]
    specs = [
        (f"{marker}flaskrestful", f"marker{marker} REST extension for Flask", 300, "Python", "MIT"),
        (f"{marker}flasgger", f"marker{marker} Swagger docs for Flask", 50, "Python", "MIT"),
        (
            f"{marker}djangorest",
            f"marker{marker} REST framework for Django",
            900,
            "Python",
            "BSD-3-Clause",
        ),
        (f"{marker}expressrouter", f"marker{marker} routing for Express", 120, "JavaScript", "MIT"),
    ]

    async with async_session_factory() as session:
        created = []
        for name, description, stars, language, license_spdx in specs:
            repo = Repository(
                github_id=uuid.uuid4().int % 1_000_000_000,
                full_name=f"test-{marker}/{name}",
                owner=f"test-{marker}",
                name=name,
                description=description,
                stars=stars,
                primary_language=language,
                license_spdx=license_spdx,
            )
            session.add(repo)
            created.append(repo)
        await session.commit()
        for repo in created:
            await session.refresh(repo)

        yield marker, created

        for repo in created:
            await session.delete(repo)
        await session.commit()


@pytest.mark.asyncio
async def test_autocomplete_matches_prefix(seeded_repos) -> None:
    marker, repos = seeded_repos
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/v1/autocomplete", params={"q": f"{marker}flas"})

    assert response.status_code == 200
    full_names = {s["full_name"] for s in response.json()["suggestions"]}
    flask_repos = {r.full_name for r in repos if "flas" in r.name}
    django_repo = next(r for r in repos if "django" in r.name)

    assert flask_repos == full_names  # exactly these two, isolated by marker
    assert django_repo.full_name not in full_names


@pytest.mark.asyncio
async def test_autocomplete_ranks_more_similar_matches_first(seeded_repos) -> None:
    marker, _repos = seeded_repos
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/v1/autocomplete", params={"q": f"{marker}flaskrest"})

    suggestions = response.json()["suggestions"]
    assert suggestions
    assert "flaskrestful" in suggestions[0]["full_name"]


@pytest.mark.asyncio
async def test_facets_language_excludes_its_own_filter(seeded_repos) -> None:
    marker, _repos = seeded_repos
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get(
            "/api/v1/facets", params={"q": f"marker{marker}", "language": "Python"}
        )

    languages = {f["value"]: f["count"] for f in response.json()["language"]}

    assert languages.get("Python") == 3
    assert languages.get("JavaScript") == 1


@pytest.mark.asyncio
async def test_facets_counts_by_license(seeded_repos) -> None:
    marker, _repos = seeded_repos
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/v1/facets", params={"q": f"marker{marker}"})

    licenses = {f["value"]: f["count"] for f in response.json()["license"]}

    assert licenses.get("MIT") == 3
    assert licenses.get("BSD-3-Clause") == 1
