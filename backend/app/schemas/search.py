"""Pydantic schemas for the search API."""

from datetime import datetime

from pydantic import BaseModel, Field


class RepositoryOut(BaseModel):
    id: int
    full_name: str
    description: str | None
    primary_language: str | None
    topics: list[str]
    license_spdx: str | None
    stars: int
    forks: int
    is_archived: bool
    repo_pushed_at: datetime | None
    is_indexed: bool = True

    model_config = {"from_attributes": True}


class SearchResponse(BaseModel):
    items: list[RepositoryOut]
    total_count: int | None = None
    source: str = "local"
    next_cursor: str | None = Field(
        default=None, description="Pass back as `cursor` to fetch the next page."
    )


class SemanticSearchHit(RepositoryOut):
    file_path: str
    excerpt: str
    similarity: float


class SemanticSearchResponse(BaseModel):
    items: list[SemanticSearchHit]


class SearchCapabilities(BaseModel):
    semantic_configured: bool
    embedded_chunks: int
    semantic_ready: bool
    message: str | None = None


class AutocompleteSuggestion(BaseModel):
    full_name: str
    description: str | None
    stars: int
    primary_language: str | None

    model_config = {"from_attributes": True}


class AutocompleteResponse(BaseModel):
    suggestions: list[AutocompleteSuggestion]


class FacetValue(BaseModel):
    value: str
    count: int


class FacetsResponse(BaseModel):
    language: list[FacetValue]
    license: list[FacetValue]
