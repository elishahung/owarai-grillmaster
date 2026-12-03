"""Local videos: a video file already on disk, translated as a project.

A manifest (`grill <local.json>`, read by `sources.manifest`) names the file
and the metadata no platform can supply: a TVer live special's recording, a
video downloaded by other means, a file from elsewhere. Its `source` keeps a
platform identity (the project's ID and platform, the URL date research
reads); without one, its `id` names a `Platform.LOCAL` project. Manifests
are strict: an unknown key, both or neither of `id` / `source`, or a missing
title fail loudly.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Self

from pydantic import Field, model_validator

from grillmaster.core.models import StrictModel
from grillmaster.core.source_id import Platform, SourceId, parse_source
from grillmaster.sources.errors import SourceError


class LocalVideoError(SourceError):
    """A local video cannot become a project's download."""


class LocalManifest(StrictModel):
    """One local video: exactly one of `source` (a platform URL or ID, whose
    ID and platform the project takes) and `id` (alphanumeric, a
    `Platform.LOCAL` project). `video` and `poster` may be relative to the
    manifest (`resolved`); without a `poster` the download stage takes a
    frame of the video. `talents` are names."""

    id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9]+$")
    source: str | None = None
    video: Path
    poster: Path | None = None
    title: str = Field(min_length=1)
    description: str | None = None
    series: str | None = None
    channel: str | None = None
    broadcast_date: date | None = None
    talents: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _one_identity(self) -> Self:
        if (self.id is None) == (self.source is None):
            raise ValueError("give exactly one of id and source")
        _ = self.run_source  # ValueError on an unknown source URL
        return self

    @property
    def run_source(self) -> SourceId:
        """The project's identity: the source's, else `id` on `Platform.LOCAL`."""
        if self.id is not None:
            return SourceId(Platform.LOCAL, self.id)
        assert self.source is not None  # noqa: S101 - `_one_identity` holds
        return parse_source(self.source)

    def resolved(self, base: Path) -> LocalManifest:
        """`video` and `poster` made absolute against `base`."""
        return self.model_copy(
            update={
                "video": base / self.video,
                "poster": None if self.poster is None else base / self.poster,
            }
        )
