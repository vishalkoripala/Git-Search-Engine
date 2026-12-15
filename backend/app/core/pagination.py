"""Opaque pagination cursors — two shapes, depending on sort mode.

Deterministic sorts (stars, recency) use classic keyset pagination: the
cursor carries the last item's (sort_key, id), and the next page seeks
past it directly against a real index — the technique that makes
pagination scale-independent, unlike OFFSET, which has to scan and
discard every row before the requested offset.

Relevance mode's cursor instead carries a reference into a cached,
pre-ranked candidate list (see search_service.py) plus an offset into
it — "the 47th most relevant result" isn't a stored, seekable column,
but slicing into an already-computed, cached ranking is cheap regardless
of corpus size.

Either way, the cursor also encodes which sort mode it was issued for, so
a cursor from one mode can't be silently reused against another — the
two aren't comparable, and mixing them would produce nonsense results
rather than an error.
"""

import base64
import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any


class InvalidCursorError(ValueError):
    pass


@dataclass
class Cursor:
    sort: str
    sort_key: Any = None
    id: int | None = None
    cache_key: str | None = None
    offset: int | None = None


def _encode(payload: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(payload).encode()).decode()


def encode_keyset_cursor(sort: str, sort_key: Any, id: int) -> str:
    raw_key = sort_key.isoformat() if isinstance(sort_key, datetime) else sort_key
    return _encode({"sort": sort, "sort_key": raw_key, "id": id})


def encode_cache_cursor(sort: str, cache_key: str, offset: int) -> str:
    return _encode({"sort": sort, "cache_key": cache_key, "offset": offset})


def decode_cursor(cursor: str) -> Cursor:
    try:
        payload = json.loads(base64.urlsafe_b64decode(cursor.encode()).decode())
        sort_key = payload.get("sort_key")
        if payload.get("sort") == "recency" and sort_key is not None:
            sort_key = datetime.fromisoformat(sort_key)
        return Cursor(
            sort=payload["sort"],
            sort_key=sort_key,
            id=payload.get("id"),
            cache_key=payload.get("cache_key"),
            offset=payload.get("offset"),
        )
    except (ValueError, KeyError, TypeError) as exc:
        raise InvalidCursorError("Malformed pagination cursor") from exc
