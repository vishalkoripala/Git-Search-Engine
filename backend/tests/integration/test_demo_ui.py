"""The live product shell is served by FastAPI without substituting sample data."""

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app


@pytest.mark.asyncio
async def test_live_search_page_and_assets_are_served() -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        page = await client.get("/")
        stylesheet = await client.get("/styles.css")
        app_script = await client.get("/app.js")

    assert page.status_code == 200
    assert "Repo Atlas" in page.text
    assert 'id="search-form"' in page.text
    assert 'id="admin-key"' not in page.text
    assert 'id="ingest-form"' not in page.text
    assert "GitHub's live repository metadata" in page.text
    assert "/demo-data.js" not in page.text
    assert stylesheet.status_code == 200
    assert "Sample preview" not in app_script.text
    assert "/api/v1/github-search" in app_script.text
    assert "is_indexed" in app_script.text
