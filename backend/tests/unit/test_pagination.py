"""Unit tests for cursor encode/decode — pure logic, no I/O, run instantly
anywhere."""

from datetime import UTC, datetime

import pytest

from app.core.pagination import (
    InvalidCursorError,
    decode_cursor,
    encode_cache_cursor,
    encode_keyset_cursor,
)


def test_roundtrip_numeric_keyset_cursor() -> None:
    cursor = encode_keyset_cursor(sort="stars", sort_key=4200, id=99)
    decoded = decode_cursor(cursor)

    assert decoded.sort == "stars"
    assert decoded.sort_key == 4200
    assert decoded.id == 99


def test_roundtrip_datetime_keyset_cursor() -> None:
    when = datetime(2024, 6, 1, 12, 0, tzinfo=UTC)
    cursor = encode_keyset_cursor(sort="recency", sort_key=when, id=3)
    decoded = decode_cursor(cursor)

    assert decoded.sort_key == when


def test_roundtrip_cache_cursor() -> None:
    cursor = encode_cache_cursor(sort="relevance", cache_key="search:relevance:abc123", offset=40)
    decoded = decode_cursor(cursor)

    assert decoded.sort == "relevance"
    assert decoded.cache_key == "search:relevance:abc123"
    assert decoded.offset == 40
    assert decoded.sort_key is None  # not a keyset cursor — different shape entirely


def test_decode_rejects_garbage() -> None:
    with pytest.raises(InvalidCursorError):
        decode_cursor("not-a-valid-cursor")


def test_cursor_is_not_readable_json() -> None:
    cursor = encode_keyset_cursor(sort="stars", sort_key=1, id=1)
    assert "{" not in cursor  # base64-encoded, not raw JSON
