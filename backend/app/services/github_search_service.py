"""Build GitHub repository-search requests and validate their page cursors."""

import hashlib

from app.core.pagination import (
    InvalidCursorError,
    decode_cursor,
    encode_cache_cursor,
)

GITHUB_MAX_SEARCH_RESULTS = 1000


def build_github_query(
    query: str | None,
    *,
    language: str | None,
    min_stars: int | None,
    max_stars: int | None,
    license_spdx: str | None,
    topic: str | None,
    include_archived: bool,
) -> str:
    parts = [query.strip()] if query and query.strip() else []
    if language:
        parts.append(f"language:{language.strip()}")
    if min_stars is not None and max_stars is not None:
        parts.append(f"stars:{min_stars}..{max_stars}")
    elif min_stars is not None:
        parts.append(f"stars:>={min_stars}")
    elif max_stars is not None:
        parts.append(f"stars:<={max_stars}")
    elif not parts:
        parts.append("stars:>0")
    if license_spdx:
        parts.append(f"license:{license_spdx.strip()}")
    if topic:
        parts.append(f"topic:{topic.strip()}")
    if not include_archived:
        parts.append("archived:false")
    return " ".join(parts)


def github_search_cursor_key(query: str, sort: str, page_size: int) -> str:
    digest = hashlib.sha256(f"{query}\0{sort}\0{page_size}".encode()).hexdigest()[:20]
    return f"github-search:{digest}"


def decode_github_search_page(cursor: str | None, key: str, page_size: int) -> int:
    if cursor is None:
        return 1
    decoded = decode_cursor(cursor)
    max_pages = (GITHUB_MAX_SEARCH_RESULTS + page_size - 1) // page_size
    if (
        decoded.sort != "github"
        or decoded.cache_key != key
        or type(decoded.offset) is not int
        or decoded.offset < 2
        or decoded.offset > max_pages
    ):
        raise InvalidCursorError("Cursor was issued for a different GitHub search")
    return decoded.offset


def encode_github_search_cursor(
    key: str, next_page: int, page_size: int, has_more: bool
) -> str | None:
    max_pages = (GITHUB_MAX_SEARCH_RESULTS + page_size - 1) // page_size
    if not has_more or next_page > max_pages:
        return None
    return encode_cache_cursor(sort="github", cache_key=key, offset=next_page)
