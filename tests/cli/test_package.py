from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from tests.pipeline.fakes import Journal, fake_delivery

from grillmaster.cli import app
from grillmaster.cli.args import expand_bare_options
from grillmaster.config.load import CONFIG_FILE_NAME
from grillmaster.live_chat.layout import ChatLayout
from grillmaster.package.render import FrameCrop
from grillmaster.pipeline.registry import Pipeline
from grillmaster.project.layout import ProjectLayout
from grillmaster.project.store import save_state

if TYPE_CHECKING:
    from pathlib import Path

    from tests.cli.conftest import Seen
    from typer.testing import CliRunner

    from grillmaster.project.state import ProjectState
    from grillmaster.stages.base import StageContext


@pytest.fixture
def packaging_home(home: Path) -> Path:
    """`home` with `[paths] package` set."""
    toml = home / CONFIG_FILE_NAME
    text = toml.read_text(encoding="utf-8")
    toml.write_text(text + '\n[paths]\npackage = "deliverables"\n', encoding="utf-8")
    return home


def test_packages_a_project_by_id(
    cli: CliRunner,
    packaging_home: Path,
    layout: ProjectLayout,
    pipeline: Pipeline,
    seen: Seen,
):
    result = cli.invoke(app, ["package", layout.root.name], obj=pipeline)

    assert result.exit_code == 0, result.output
    assert seen.roots == [layout.root]
    options = seen.options[0]
    assert options.remix is None
    assert options.chat_layout is ChatLayout.SIDE
    assert options.complete_run


def test_packages_an_archived_directory(
    cli: CliRunner,
    packaging_home: Path,
    state: ProjectState,
    pipeline: Pipeline,
    seen: Seen,
):
    archived = ProjectLayout(packaging_home.parent / "nas" / "25" / "10" / state.id)
    save_state(archived, state)

    result = cli.invoke(app, ["package", str(archived.root)], obj=pipeline)

    assert result.exit_code == 0, result.output
    assert seen.roots == [archived.root]


@pytest.mark.parametrize(
    ("args", "remix"),
    [
        pytest.param(["--remix"], True, id="bare-remix"),
        pytest.param(["--remix", "sleep"], "sleep", id="named-pool"),
        pytest.param(["--no-remix"], False, id="no-remix"),
    ],
)
def test_remix_flags_are_passed_on(
    cli: CliRunner,
    *,
    packaging_home: Path,
    layout: ProjectLayout,
    pipeline: Pipeline,
    seen: Seen,
    args: list[str],
    remix: str | bool,
):
    argv = expand_bare_options(["package", layout.root.name, *args])

    result = cli.invoke(app, argv, obj=pipeline)

    assert result.exit_code == 0, result.output
    assert seen.options[0].remix == remix


@pytest.mark.parametrize("remix", [["--remix"], ["--remix", "sleep"]])
def test_remix_and_no_remix_fail_together(
    cli: CliRunner,
    *,
    packaging_home: Path,
    layout: ProjectLayout,
    pipeline: Pipeline,
    seen: Seen,
    remix: list[str],
):
    argv = expand_bare_options(["package", layout.root.name, *remix, "--no-remix"])

    result = cli.invoke(app, argv, obj=pipeline)

    assert result.exit_code == 1
    assert seen.options == []


def test_chat_layout_is_passed_on(
    cli: CliRunner,
    packaging_home: Path,
    layout: ProjectLayout,
    pipeline: Pipeline,
    seen: Seen,
):
    result = cli.invoke(
        app, ["package", layout.root.name, "--chat-layout", "none"], obj=pipeline
    )

    assert result.exit_code == 0, result.output
    assert seen.options[0].chat_layout is ChatLayout.NONE


@pytest.mark.parametrize(("flags", "telop"), [([], None), (["--no-telop"], False)])
def test_no_telop_leaves_the_telops_out(
    cli: CliRunner,
    *,
    packaging_home: Path,
    layout: ProjectLayout,
    pipeline: Pipeline,
    seen: Seen,
    flags: list[str],
    telop: bool | None,
):
    result = cli.invoke(app, ["package", layout.root.name, *flags], obj=pipeline)

    assert result.exit_code == 0, result.output
    assert seen.options[0].telop is telop


@pytest.mark.parametrize(("flags", "notes"), [([], None), (["--no-notes"], False)])
def test_no_notes_leaves_the_notes_out(
    cli: CliRunner,
    *,
    packaging_home: Path,
    layout: ProjectLayout,
    pipeline: Pipeline,
    seen: Seen,
    flags: list[str],
    notes: bool | None,
):
    result = cli.invoke(app, ["package", layout.root.name, *flags], obj=pipeline)

    assert result.exit_code == 0, result.output
    assert seen.options[0].notes is notes


@pytest.mark.parametrize(("flags", "trim"), [([], True), (["--no-trim"], False)])
def test_no_trim_keeps_the_lead_in(
    cli: CliRunner,
    *,
    packaging_home: Path,
    layout: ProjectLayout,
    pipeline: Pipeline,
    seen: Seen,
    flags: list[str],
    trim: bool,
):
    result = cli.invoke(app, ["package", layout.root.name, *flags], obj=pipeline)

    assert result.exit_code == 0, result.output
    assert seen.options[0].trim is trim


def test_crop_is_passed_on(
    cli: CliRunner,
    packaging_home: Path,
    layout: ProjectLayout,
    pipeline: Pipeline,
    seen: Seen,
):
    result = cli.invoke(
        app, ["package", layout.root.name, "--crop", "1600x900"], obj=pipeline
    )

    assert result.exit_code == 0, result.output
    assert seen.options[0].crop == FrameCrop(1600, 900)


def test_a_crop_that_is_not_16_9_is_refused(
    cli: CliRunner,
    packaging_home: Path,
    layout: ProjectLayout,
    pipeline: Pipeline,
    seen: Seen,
):
    result = cli.invoke(
        app, ["package", layout.root.name, "--crop", "1600x1000"], obj=pipeline
    )

    assert result.exit_code == 1
    assert "16:9" in result.output
    assert seen.options == []


def test_refuses_without_a_package_root(
    cli: CliRunner, home: Path, layout: ProjectLayout, pipeline: Pipeline, seen: Seen
):
    result = cli.invoke(app, ["package", layout.root.name], obj=pipeline)

    assert result.exit_code == 1
    assert "[paths] package" in result.output
    assert seen.roots == []


def test_unknown_project_fails(
    cli: CliRunner, packaging_home: Path, pipeline: Pipeline, seen: Seen
):
    result = cli.invoke(app, ["package", "epmissing"], obj=pipeline)

    assert result.exit_code == 1
    assert "Error:" in result.output
    assert seen.roots == []


def test_a_failing_step_fails_the_command(
    cli: CliRunner, packaging_home: Path, layout: ProjectLayout
):
    def explode(ctx: StageContext) -> str:
        raise RuntimeError("nvenc out of sessions")

    pipeline = Pipeline(
        (), delivery=(fake_delivery("package", Journal(), action=explode),)
    )

    result = cli.invoke(app, ["package", layout.root.name], obj=pipeline)

    assert result.exit_code == 1
    assert "nvenc out of sessions" in result.output
