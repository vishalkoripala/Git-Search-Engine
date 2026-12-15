"""Unit tests for the chunking logic — pure functions, no I/O."""

from app.embeddings.chunker import CHUNK_OVERLAP_CHARS, CHUNK_SIZE_CHARS, chunk_text


def test_empty_text_produces_no_chunks() -> None:
    assert chunk_text("") == []
    assert chunk_text("   \n  ") == []


def test_short_text_produces_one_chunk() -> None:
    chunks = chunk_text("A short piece of text.")
    assert len(chunks) == 1
    assert chunks[0].content == "A short piece of text."


def test_long_text_splits_on_paragraph_boundaries() -> None:
    paragraph = "x" * 1000
    text = "\n\n".join([paragraph] * 3)  # ~3000 chars, over CHUNK_SIZE_CHARS

    chunks = chunk_text(text)

    assert len(chunks) > 1
    assert paragraph in "".join(c.content for c in chunks)


def test_oversized_single_block_is_hard_split() -> None:
    huge_block = "y" * (CHUNK_SIZE_CHARS * 3)  # no paragraph breaks at all

    chunks = chunk_text(huge_block)

    assert len(chunks) > 1
    assert all(len(c.content) <= CHUNK_SIZE_CHARS + CHUNK_OVERLAP_CHARS for c in chunks)


def test_consecutive_chunks_overlap() -> None:
    paragraph = "z" * 1000
    text = "\n\n".join([paragraph] * 3)

    chunks = chunk_text(text)

    assert len(chunks) >= 2
    # the tail of chunk N should reappear at the start of chunk N+1
    tail_of_first = chunks[0].content[-50:]
    assert tail_of_first in chunks[1].content
