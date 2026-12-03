"""A local-video manifest as the identity of a run."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from tests.pipeline.fakes import Journal, fake_stage

from grillmaster.core.source_id import Platform, SourceId
from grillmaster.core.stage_key import StageKey
from grillmaster.pipeline.projects import find_project, open_project
from grillmaster.pipeline.registry import Pipeline
from grillmaster.project.state import LocalVideo
from grillmaster.project.store import load_state
from grillmaster.sources.local import LocalManifest
from grillmaster.stages.base import RunOptions

if TYPE_CHECKING:
    from grillmaster.config.load import LoadedConfig

MANIFEST = LocalManifest(
    source="https://tver.jp/live/special/lekqzsodzu",
    video=Path("C:/videos/final.mp4"),
    title="M-1グランプリ 2026 決勝戦進出者発表会見",
    series="M-1グランプリ 2026",
)


def manifest_local(manifest: LocalManifest) -> LocalVideo:
    """What `grill <local.json>` stores (`cli.run`)."""
    return LocalVideo.model_validate(manifest.model_dump(exclude={"id", "source"}))


def manifest_options(manifest: LocalManifest = MANIFEST) -> RunOptions:
    return RunOptions(source=manifest.run_source, local=manifest_local(manifest))


def _open(loaded: LoadedConfig, options: RunOptions):
    root = loaded.projects_root
    return open_project(root, options, find_project(root, options, archive_root=None))


def test_a_manifest_becomes_the_local_video_of_a_new_project(loaded: LoadedConfig):
    layout, state = _open(loaded, manifest_options())

    assert state.source_id == SourceId(Platform.TVER, "lekqzsodzu")
    assert state.local == manifest_local(MANIFEST)
    assert load_state(layout) == state


def test_a_manifest_that_changed_is_refused(loaded: LoadedConfig):
    _open(loaded, manifest_options())
    changed = MANIFEST.model_copy(update={"title": "M-1グランプリ 2026 決勝"})

    with pytest.raises(ValueError, match=r"manifest of .* differs"):
        _open(loaded, manifest_options(changed))


def test_a_local_video_run_refuses_chat(loaded: LoadedConfig):
    pipeline = Pipeline((fake_stage(StageKey.METADATA, Journal()),))
    options = replace(manifest_options(), chat=True)

    with pytest.raises(ValueError, match="--chat cannot be used on a local video"):
        pipeline.check(options, loaded.config, loaded.secrets)
    # Resumed by ID: the project's local video decides.
    _, state = _open(loaded, manifest_options())
    with pytest.raises(ValueError, match="--chat"):
        pipeline.check(
            RunOptions(source=state.source_id, chat=True),
            loaded.config,
            loaded.secrets,
            state=state,
        )
