"""The manifest a run takes as its source (`grill <manifest.json>`): a local
video when it has a key only a local manifest has, else a compilation. Read once, with a BOM
allowed (`core.json_artifact` reads the same way)."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from pydantic import ValidationError

from grillmaster.sources.compilation import CompilationManifest
from grillmaster.sources.errors import SourceError
from grillmaster.sources.local import LocalManifest

if TYPE_CHECKING:
    from pathlib import Path


# Keys only a local manifest has: one of them (a misspelled `video` beside a
# `source`, say) makes it fail as a local manifest, naming what it lacks.
_LOCAL_ONLY = frozenset({"video", "source", "poster", "description", "talents"})


class ManifestError(SourceError):
    """A run manifest cannot be read or is invalid."""


def load_run_manifest(path: Path) -> CompilationManifest | LocalManifest:
    """The manifest at `path`; a local one's paths resolve against its
    directory."""
    try:
        raw: object = json.loads(path.read_text(encoding="utf-8-sig"))
    except OSError as error:
        raise ManifestError(f"Cannot read the manifest {path}: {error}") from error
    except ValueError as error:
        raise ManifestError(f"Invalid manifest {path}: {error}") from error
    try:
        if isinstance(raw, dict) and not _LOCAL_ONLY.isdisjoint(raw):
            local = LocalManifest.model_validate(raw)
            return local.resolved(path.resolve().parent)
        return CompilationManifest.model_validate(raw)
    except ValidationError as error:
        raise ManifestError(f"Invalid manifest {path}:\n{error}") from error
