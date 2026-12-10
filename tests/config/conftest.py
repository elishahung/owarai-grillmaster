from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


@pytest.fixture
def minimal_data(models: dict[str, str]) -> dict[str, Any]:
    """The smallest valid `grill.toml` content: only the required models."""
    return {"agents": {"models": models}}


@pytest.fixture
def write_toml() -> Callable[[Path, str], Path]:
    """Write `grill.toml` text byte-for-byte into a directory."""

    def write(directory: Path, text: str) -> Path:
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / "grill.toml"
        path.write_bytes(text.encode("utf-8"))
        return path

    return write
