"""Splits file content into overlapping chunks for embedding.

Chunk boundaries prefer blank lines (natural paragraph/block breaks in
both prose and code) over cutting mid-sentence or mid-function, falling
back to a hard split only when a single block is itself bigger than the
target chunk size. Overlap is applied afterward, so a concept split
across a boundary still appears complete in at least one chunk.
"""

from dataclasses import dataclass

CHUNK_SIZE_CHARS = 1500  # roughly 300-400 tokens for typical code/prose
CHUNK_OVERLAP_CHARS = 200


@dataclass
class Chunk:
    index: int
    content: str


def _split_oversized_block(block: str) -> list[str]:
    return [
        block[start : start + CHUNK_SIZE_CHARS]
        for start in range(0, len(block), CHUNK_SIZE_CHARS)
    ]


def _pack_blocks(blocks: list[str]) -> list[str]:
    chunks: list[str] = []
    current = ""
    for block in blocks:
        candidate = f"{current}\n\n{block}" if current else block
        if len(candidate) <= CHUNK_SIZE_CHARS:
            current = candidate
            continue
        if current:
            chunks.append(current)
            current = ""
        if len(block) <= CHUNK_SIZE_CHARS:
            current = block
        else:
            chunks.extend(_split_oversized_block(block))
    if current:
        chunks.append(current)
    return chunks


def _add_overlap(chunks: list[str]) -> list[str]:
    if len(chunks) < 2:
        return chunks
    separator = "\n\n"
    overlap_length = CHUNK_OVERLAP_CHARS - len(separator)
    return [
        chunks[0],
        *[
            f"{chunks[index - 1][-overlap_length:]}{separator}{chunk}"
            for index, chunk in enumerate(chunks[1:], start=1)
        ],
    ]


def chunk_text(text: str) -> list[Chunk]:
    if not text or not text.strip():
        return []
    chunks = _add_overlap(_pack_blocks(text.split("\n\n")))
    return [Chunk(index=index, content=content) for index, content in enumerate(chunks)]
