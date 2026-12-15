"""Integration tests for repository detail and file-listing endpoints.
Each test's fixture creates its own repository, so — unlike the search
tests — there's no cross-contamination risk from other data in the shared
dev database: every query here is scoped by repository_id.
"""

import uuid

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.db.session import async_session_factory
from app.main import app
from app.models import RepoFile, Repository


@pytest_asyncio.fixture
async def repo_with_files():
    async with async_session_factory() as session:
        repo = Repository(
            github_id=uuid.uuid4().int % 1_000_000_000,
            full_name=f"test-org/detail-{uuid.uuid4().hex[:8]}",
            owner="test-org",
            name="detail-test",
            description="a repo for testing detail endpoints",
            stars=42,
        )
        session.add(repo)
        await session.commit()
        await session.refresh(repo)

        files = [
            RepoFile(
                repository_id=repo.id,
                path="README.md",
                extension=".md",
                size_bytes=100,
                is_readme=True,
                content="# Detail Test\n\nHello.",
                content_hash="a" * 64,
            ),
            RepoFile(
                repository_id=repo.id,
                path="src/main.py",
                extension=".py",
                size_bytes=200,
                is_readme=False,
                content="print('hello')",
                content_hash="b" * 64,
            ),
            RepoFile(
                repository_id=repo.id,
                path="src/utils.py",
                extension=".py",
                size_bytes=150,
                is_readme=False,
                content="def helper(): pass",
                content_hash="c" * 64,
            ),
        ]
        session.add_all(files)
        await session.commit()
        for f in files:
            await session.refresh(f)

        yield repo, files

        for f in files:
            await session.delete(f)
        await session.delete(repo)
        await session.commit()


@pytest.mark.asyncio
async def test_get_repository_returns_detail_with_readme_and_count(repo_with_files) -> None:
    repo, files = repo_with_files
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get(f"/api/v1/repositories/{repo.id}")

    assert response.status_code == 200
    body = response.json()
    assert body["full_name"] == repo.full_name
    assert body["readme_content"] == "# Detail Test\n\nHello."
    assert body["file_count"] == len(files)


@pytest.mark.asyncio
async def test_get_repository_404_for_missing_id() -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/v1/repositories/999999999")

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_list_files_paginates_in_path_order(repo_with_files) -> None:
    repo, files = repo_with_files
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get(
            f"/api/v1/repositories/{repo.id}/files", params={"page_size": 2}
        )
        first_page = response.json()
        assert len(first_page["items"]) == 2
        assert first_page["next_cursor"] is not None

        response = await client.get(
            f"/api/v1/repositories/{repo.id}/files",
            params={"page_size": 2, "cursor": first_page["next_cursor"]},
        )
        second_page = response.json()
        assert len(second_page["items"]) == 1
        assert second_page["next_cursor"] is None

    all_paths = [item["path"] for item in first_page["items"] + second_page["items"]]
    assert all_paths == sorted(all_paths)
    assert set(all_paths) == {f.path for f in files}


@pytest.mark.asyncio
async def test_get_file_detail_returns_content(repo_with_files) -> None:
    repo, files = repo_with_files
    readme = next(f for f in files if f.is_readme)
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get(f"/api/v1/repositories/{repo.id}/files/{readme.id}")

    assert response.status_code == 200
    assert response.json()["content"] == readme.content


@pytest.mark.asyncio
async def test_get_file_detail_404_for_wrong_repository(repo_with_files) -> None:
    _repo, files = repo_with_files
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # A valid file_id, but requested under a repository_id it doesn't
        # belong to — must 404, not leak the file.
        response = await client.get(f"/api/v1/repositories/999999999/files/{files[0].id}")

    assert response.status_code == 404
