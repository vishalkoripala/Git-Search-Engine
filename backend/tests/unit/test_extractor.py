"""Unit tests for extraction filtering logic — pure decision functions,
no network or database needed, so these run instantly anywhere."""

import hashlib
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.ingestion import extractor
from app.ingestion.extractor import MAX_FILE_SIZE_BYTES, _extract_file, _should_skip_dir


def test_should_skip_known_generated_dirs() -> None:
    assert _should_skip_dir("node_modules") is True
    assert _should_skip_dir("vendor") is True
    assert _should_skip_dir(".git") is True


def test_should_skip_dotdirs_not_explicitly_listed() -> None:
    assert _should_skip_dir(".idea") is True


def test_should_not_skip_ordinary_source_dirs() -> None:
    assert _should_skip_dir("src") is False
    assert _should_skip_dir("tests") is False


def test_extract_file_rejects_oversized_file(tmp_path) -> None:
    big_file = tmp_path / "big.py"
    big_file.write_text("x" * (MAX_FILE_SIZE_BYTES + 1))

    assert _extract_file(big_file, tmp_path) is None


def test_extract_file_rejects_disallowed_extension(tmp_path) -> None:
    binary_like = tmp_path / "image.png"
    binary_like.write_bytes(b"\x89PNG\r\n")

    assert _extract_file(binary_like, tmp_path) is None


def test_extract_file_detects_readme_and_computes_hash(tmp_path) -> None:
    readme = tmp_path / "README.md"
    content = "# Hello\n\nThis is a test repo.\n"
    readme.write_text(content)

    result = _extract_file(readme, tmp_path)

    assert result is not None
    assert result.is_readme is True
    assert result.detected_lang == "Markdown"
    assert result.content_hash == hashlib.sha256(content.encode("utf-8")).hexdigest()


@pytest.mark.asyncio
async def test_clone_failure_raises_instead_of_returning_empty_success(
    monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(extractor.tempfile, "mkdtemp", lambda **_kwargs: str(tmp_path))
    monkeypatch.setattr(extractor.shutil, "rmtree", lambda *_args, **_kwargs: None)
    process = SimpleNamespace(
        returncode=128,
        communicate=AsyncMock(return_value=(b"", b"fatal: repository unavailable")),
    )
    monkeypatch.setattr(
        extractor.asyncio,
        "create_subprocess_exec",
        AsyncMock(return_value=process),
    )

    with pytest.raises(RuntimeError, match="repository unavailable"):
        await extractor.clone_and_extract("https://github.com/example/missing.git")
