"""Pydantic schemas for repository detail and file endpoints."""

from datetime import datetime

from pydantic import BaseModel, Field

from app.schemas.search import RepositoryOut


class RepositoryDetailOut(RepositoryOut):
    readme_content: str | None = None
    file_count: int


class RepoFileSummaryOut(BaseModel):
    id: int
    path: str
    extension: str | None
    size_bytes: int
    detected_lang: str | None
    is_readme: bool

    model_config = {"from_attributes": True}


class RepoFileDetailOut(RepoFileSummaryOut):
    content: str


class RepoFilesPage(BaseModel):
    items: list[RepoFileSummaryOut]
    next_cursor: str | None = Field(default=None)


class RepositoryImportRequest(BaseModel):
    repository: str = Field(min_length=1, max_length=500)


class RepositoryDiscoveryRequest(BaseModel):
    query: str = Field(min_length=2, max_length=200)
    limit: int = Field(default=20, ge=1, le=100)


class RepositoryDiscoveryOut(BaseModel):
    discovered: int
    queued: int
    repositories: list[str]


class IngestionJobOut(BaseModel):
    target: str
    status: str
    attempt_count: int
    last_error: str | None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None

    model_config = {"from_attributes": True}


class IngestionJobsOut(BaseModel):
    items: list[IngestionJobOut]


class IndexStatsOut(BaseModel):
    repositories: int
    files: int
    embedded_chunks: int
    completed_imports: int
    active_imports: int
