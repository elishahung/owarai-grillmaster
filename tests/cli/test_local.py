from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from grillmaster.cli import app
from grillmaster.core.source_id import Platform
from grillmaster.project.layout import ProjectLayout
from grillmaster.project.store import load_state

if TYPE_CHECKING:
    from pathlib import Path

    from typer.testing import CliRunner

MANIFEST = {
    "id": "m1final",
    "video": "final.mp4",
    "title": "M-1グランプリ 2026 決勝戦進出者発表会見",
}


@pytest.fixture
def manifest(home: Path) -> Path:
    path = home / "plans" / "m1final.json"
    path.parent.mkdir()
    path.write_text(json.dumps(MANIFEST, ensure_ascii=False), encoding="utf-8")
    return path


def test_a_manifest_with_a_video_runs_as_a_local_project(
    cli: CliRunner, projects_root: Path, manifest: Path
):
    result = cli.invoke(app, [str(manifest)])

    assert result.exit_code == 0, result.output
    state = load_state(ProjectLayout.for_id(projects_root, "m1final"))
    assert state.platform is Platform.LOCAL
    assert state.local is not None
    assert state.local.video == manifest.parent / "final.mp4"


@pytest.mark.parametrize(
    "flags",
    [pytest.param(["--parts", "2"], id="parts"), pytest.param(["--chat"], id="chat")],
)
def test_a_local_manifest_refuses_parts_and_chat(
    cli: CliRunner, projects_root: Path, manifest: Path, flags: list[str]
):
    result = cli.invoke(app, [str(manifest), *flags])

    assert result.exit_code == 1
    assert "local video" in result.output
    assert not ProjectLayout.for_id(projects_root, "m1final").project_json.exists()
