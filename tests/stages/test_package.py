from __future__ import annotations

import json
from dataclasses import replace
from datetime import date
from typing import TYPE_CHECKING, Any

import pytest
from tests.fakes import EPISODE, encodes, make_briefing, refuse_rename
from tests.package.conftest import PackageFfmpeg, arg_after

from grillmaster.core.fs import SwapError
from grillmaster.core.json_artifact import write_model
from grillmaster.core.source_id import Platform, SourceId
from grillmaster.core.srt import SrtBlock, read_srt_file, write_srt_file
from grillmaster.core.timecode import format_timecode_line
from grillmaster.live_chat.layout import ChatLayout
from grillmaster.live_chat.schema import TranslatedChatLog, TranslatedChatMessage
from grillmaster.media.errors import MediaError
from grillmaster.notes.annotate import Note, Notes
from grillmaster.package.assemble import deliverable_titles
from grillmaster.package.errors import PackageError, PoolError
from grillmaster.package.pools import CURSOR_FILE_NAME
from grillmaster.package.remix import select_remix_segments
from grillmaster.package.render import (
    PACKAGE_LEAD_TRIM_SECONDS,
    FrameCrop,
    package_audio_graph,
    package_output_duration,
)
from grillmaster.pipeline.state_store import StateStore
from grillmaster.project.state import Section
from grillmaster.stages import package
from grillmaster.stages.base import RunOptions, StageContext
from grillmaster.telop.scan import TelopScan
from grillmaster.telop.select import TelopSubtitle, TelopSubtitles

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from tests.fakes import FakeAgentRunner, FakeFfmpeg

    from grillmaster.config.load import LoadedConfig
    from grillmaster.events.bus import EventBus
    from grillmaster.project.layout import ProjectLayout
    from grillmaster.project.state import ProjectState
    from grillmaster.stages.base import Externals

    type MakeContext = Callable[..., StageContext]

SOURCE_SECONDS = 1000.0
BRIEFING = make_briefing(summary="demo")
DESTINATION = "epabc123_show"
# Where the deliverable is rendered before it replaces DESTINATION.
STAGING = f"{DESTINATION}.partial"


@pytest.fixture
def package_root(tmp_path: Path) -> Path:
    return tmp_path / "deliverables"


@pytest.fixture
def config_sections(package_root: Path) -> dict[str, Any]:
    return {
        "paths": {"package": str(package_root)},
        "package": {
            "remix_pool": "noise",
            "inserts": [{"pool": "judge", "output": "judge", "when": "remix"}],
        },
    }


@pytest.fixture
def state(state: ProjectState) -> ProjectState:
    state.name = "show"
    return state


@pytest.fixture
def finished(layout: ProjectLayout) -> ProjectLayout:
    """A project whose stages all ran: video, subtitles, briefing, reports."""
    layout.root.mkdir(parents=True, exist_ok=True)
    layout.video.write_bytes(b"video")
    write_srt_file(
        layout.cht_srt,
        [
            SrtBlock(1, format_timecode_line(0.0, 490.0), "一"),
            SrtBlock(2, format_timecode_line(510.0, 1000.0), "二"),
        ],
    )
    layout.poster.write_bytes(b"poster")
    write_model(layout.prepass_briefing, BRIEFING)
    layout.refine_report.parent.mkdir(parents=True)
    layout.refine_report.write_text("refine report", encoding="utf-8")
    layout.proofread_report.parent.mkdir(parents=True)
    layout.proofread_report.write_text("proofread report", encoding="utf-8")
    return layout


@pytest.fixture
def make(
    *,
    layout: ProjectLayout,
    state: ProjectState,
    loaded: LoadedConfig,
    agents: FakeAgentRunner,
    bus: EventBus,
    externals: Externals,
) -> MakeContext:
    """The package step's context over `ffmpeg`, with run options `options`."""

    def build(ffmpeg: FakeFfmpeg, **options: Any) -> StageContext:
        return StageContext(
            layout=layout,
            store=StateStore(layout, state),
            loaded=loaded,
            options=RunOptions(source=state.source_id, **options),
            agents=agents,
            events=bus,
            externals=replace(externals, ffmpeg=ffmpeg),
            workdir=package.STEP.workdir(layout),
        )

    return build


def burn_in_fake(
    layout: ProjectLayout,
    package_root: Path,
    *,
    staging: str = STAGING,
    lead_trim: float = PACKAGE_LEAD_TRIM_SECONDS,
) -> PackageFfmpeg:
    output = package_root / staging / package.VIDEO_NAME
    expected = package_output_duration(SOURCE_SECONDS - lead_trim)
    return PackageFfmpeg({layout.video: SOURCE_SECONDS, output: expected})


def remix_fake(
    layout: ProjectLayout,
    package_root: Path,
    *,
    noise_seconds: float = 60.0,
    lead_trim: float = PACKAGE_LEAD_TRIM_SECONDS,
) -> PackageFfmpeg:
    """Pools whose files all last `noise_seconds` (one whole file per cut)
    and remix parts of the right length."""
    segments = select_remix_segments(
        [block.time_range for block in read_srt_file(layout.cht_srt)],
        SOURCE_SECONDS,
        start_seconds=lead_trim,
    )
    parts = {
        package_root / STAGING / f"{index}.mp4": 2 * noise_seconds
        + package_output_duration(segment.duration)
        for index, segment in enumerate(segments, start=1)
    }
    return PackageFfmpeg(
        {layout.video: SOURCE_SECONDS, **parts}, default_duration=noise_seconds
    )


def make_pool(package_root: Path, name: str, count: int) -> Path:
    directory = package_root / "pools" / name
    directory.mkdir(parents=True)
    for index in range(1, count + 1):
        (directory / f"{index:03d}.mp4").write_text(f"{name} {index}", encoding="utf-8")
    return directory


def test_burns_in_and_copies_the_artifacts_first(
    make: MakeContext, finished: ProjectLayout, package_root: Path
):
    fake = burn_in_fake(finished, package_root)

    result = package.STEP.run(make(fake))

    target = package_root / DESTINATION
    assert result == str(target)
    assert sorted(path.name for path in target.iterdir()) == [
        "cover.jpg",
        "info.json",
        "proofread.md",
        "refine.md",
        "video.mp4",
    ]
    # Undated and without a nickname: the briefing's program name leads.
    assert json.loads((target / "info.json").read_text("utf-8")) == {
        "titles": deliverable_titles(EPISODE, nickname=None, aired=None),
        "episode": EPISODE.model_dump(),
        **BRIEFING.prompt_dict(),
    }
    # Plain burn-in: no remix, so the remix-only insert is not copied.
    assert not (package_root / "pools").exists()
    assert fake.cwds[0] == finished.root


@pytest.mark.parametrize(
    ("section", "trim"),
    [
        # Past the source's lead-in, as `--parts` gives part 2 on.
        pytest.param(
            Section(start=1800.0, end=1800.0 + SOURCE_SECONDS), True, id="later-part"
        ),
        pytest.param(Section(), False, id="no-trim"),
    ],
)
def test_burns_in_from_the_head(
    make: MakeContext,
    *,
    finished: ProjectLayout,
    package_root: Path,
    state: ProjectState,
    section: Section,
    trim: bool,
):
    state.section = section
    fake = burn_in_fake(finished, package_root, lead_trim=0.0)

    package.STEP.run(make(fake, trim=trim))

    audio = next(argv for argv in encodes(fake) if "-filter_complex" in argv)
    assert arg_after(audio, "-filter_complex") == package_audio_graph(
        0.0, SOURCE_SECONDS
    )


def test_no_trim_remixes_from_the_head(
    make: MakeContext, finished: ProjectLayout, package_root: Path
):
    make_pool(package_root, "sleep", 2)
    make_pool(package_root, "judge", 1)
    fake = remix_fake(finished, package_root, lead_trim=0.0)

    package.STEP.run(make(fake, remix="sleep", trim=False))

    graphs = [
        arg_after(argv, "-filter_complex")
        for argv in encodes(fake)
        if "-filter_complex" in argv
    ]
    # Split in the middle of the gap between the two cues.
    assert package_audio_graph(0.0, 500.0) in graphs


@pytest.mark.parametrize(
    "config_data",
    [
        pytest.param(
            {"programs": {"series": {"番組": {"nickname": "暱稱"}}}},
            id="nickname",
        )
    ],
    indirect=True,
)
def test_titles_lead_with_the_nickname_and_end_with_the_air_date(
    make: MakeContext,
    finished: ProjectLayout,
    package_root: Path,
    state: ProjectState,
):
    state.source.series = "番組"
    state.broadcast_date = date(2026, 11, 17)

    package.STEP.run(
        make(burn_in_fake(finished, package_root, staging=f"261117_{STAGING}"))
    )

    info = json.loads(
        (package_root / f"261117_{DESTINATION}" / "info.json").read_text("utf-8")
    )
    assert [title["title"] for title in info["titles"]] == [
        f"暱稱:{EPISODE.title} 261117",
        f"暱稱:{EPISODE.project} 261117",
    ]


def test_remix_renders_parts_and_carries_the_insert(
    make: MakeContext, finished: ProjectLayout, package_root: Path
):
    noise = make_pool(package_root, "sleep", 2)
    judge = make_pool(package_root, "judge", 3)
    (judge / CURSOR_FILE_NAME).write_text('{"index": 1}', encoding="utf-8")
    fake = remix_fake(finished, package_root)

    package.STEP.run(make(fake, remix="sleep"))

    target = package_root / DESTINATION
    assert sorted(path.name for path in target.iterdir()) == [
        "1.mp4",
        "2.mp4",
        "cover.jpg",
        "info.json",
        "judge.mp4",
        "proofread.md",
        "refine.md",
    ]
    assert (target / "judge.mp4").read_text(encoding="utf-8") == "judge 2"
    assert json.loads((noise / CURSOR_FILE_NAME).read_text("utf-8"))["index"] == 0


def test_a_bare_remix_uses_the_default_pool(
    make: MakeContext, finished: ProjectLayout, package_root: Path
):
    noise = make_pool(package_root, "noise", 2)
    make_pool(package_root, "judge", 1)

    package.STEP.run(make(remix_fake(finished, package_root), remix=True))

    assert (package_root / DESTINATION / "1.mp4").exists()
    assert (noise / CURSOR_FILE_NAME).exists()


@pytest.mark.parametrize(
    "config_data",
    [
        pytest.param(
            {
                "package": {"remix_pool": "noise"},
                "programs": {"series": {"ドキュメンタル": {"remix": True}}},
            },
            id="remix-series",
        )
    ],
    indirect=True,
)
def test_a_remix_program_forces_a_remix_with_the_default_pool(
    make: MakeContext,
    finished: ProjectLayout,
    package_root: Path,
    state: ProjectState,
):
    state.source.series = "ドキュメンタル"
    make_pool(package_root, "noise", 1)

    package.STEP.run(make(remix_fake(finished, package_root)))

    assert (package_root / DESTINATION / "1.mp4").exists()
    assert not (package_root / DESTINATION / package.VIDEO_NAME).exists()


@pytest.mark.parametrize(
    "config_data",
    [
        pytest.param(
            {
                "programs": {
                    "channel": {"日テレ": {"remix": True}},
                    "series": {"ドキュメンタル": {"remix": False}},
                },
            },
            id="series-off-channel-on",
        )
    ],
    indirect=True,
)
def test_a_series_turns_off_its_channels_remix(
    make: MakeContext,
    finished: ProjectLayout,
    package_root: Path,
    state: ProjectState,
):
    state.source.series = "ドキュメンタル"
    state.source.channel = "日テレ"

    package.STEP.run(make(burn_in_fake(finished, package_root)))

    assert (package_root / DESTINATION / package.VIDEO_NAME).exists()


REMIX_SERIES_WITH_INSERT = {
    "package": {
        "remix_pool": "noise",
        "inserts": [{"pool": "ending", "output": "outro"}],
    },
    "programs": {"series": {"ドキュメンタル": {"remix": True, "inserts": ["outro"]}}},
}


@pytest.mark.parametrize(
    "config_data",
    [pytest.param(REMIX_SERIES_WITH_INSERT, id="remix-series")],
    indirect=True,
)
def test_no_remix_overrides_a_remix_program(
    make: MakeContext,
    finished: ProjectLayout,
    package_root: Path,
    state: ProjectState,
):
    state.source.series = "ドキュメンタル"

    # Neither the noise pool nor the remix-only insert's pool exists.
    package.STEP.run(make(burn_in_fake(finished, package_root), remix=False))

    target = package_root / DESTINATION
    assert (target / package.VIDEO_NAME).exists()
    assert not (target / "1.mp4").exists()
    assert not (target / "outro.mp4").exists()


@pytest.mark.parametrize(
    "config_data",
    [
        pytest.param(
            {
                "package": {
                    "inserts": [{"pool": "ending", "output": "outro", "when": "always"}]
                },
            },
            id="always-insert",
        )
    ],
    indirect=True,
)
def test_an_always_insert_rides_along_a_plain_burn_in(
    make: MakeContext, finished: ProjectLayout, package_root: Path
):
    make_pool(package_root, "ending", 1)

    package.STEP.run(make(burn_in_fake(finished, package_root)))

    assert (package_root / DESTINATION / "outro.mp4").exists()


def test_a_missing_insert_pool_fails_before_any_draw(
    make: MakeContext, finished: ProjectLayout, package_root: Path
):
    noise = make_pool(package_root, "sleep", 1)

    with pytest.raises(PoolError, match="judge"):
        package.STEP.run(
            make(PackageFfmpeg({finished.video: SOURCE_SECONDS}), remix="sleep")
        )
    assert not (package_root / DESTINATION).exists()
    assert not (package_root / STAGING).exists()
    assert not (noise / CURSOR_FILE_NAME).exists()


def test_a_missing_noise_pool_draws_no_insert(
    make: MakeContext, finished: ProjectLayout, package_root: Path
):
    judge = make_pool(package_root, "judge", 2)

    with pytest.raises(PoolError, match="sleep"):
        package.STEP.run(
            make(PackageFfmpeg({finished.video: SOURCE_SECONDS}), remix="sleep")
        )
    assert not (judge / CURSOR_FILE_NAME).exists()
    assert not (package_root / STAGING).exists()


def test_an_unsplittable_remix_draws_nothing(
    make: MakeContext, finished: ProjectLayout, package_root: Path
):
    noise = make_pool(package_root, "sleep", 1)
    judge = make_pool(package_root, "judge", 2)
    write_srt_file(finished.cht_srt, [])

    with pytest.raises(PackageError, match="no subtitle time ranges"):
        package.STEP.run(
            make(PackageFfmpeg({finished.video: SOURCE_SECONDS}), remix="sleep")
        )
    assert not (noise / CURSOR_FILE_NAME).exists()
    assert not (judge / CURSOR_FILE_NAME).exists()
    assert not (package_root / STAGING).exists()


def test_a_failed_render_removes_the_folder(
    make: MakeContext, finished: ProjectLayout, package_root: Path
):
    fake = burn_in_fake(finished, package_root)
    fake.fail_encodes = MediaError("ffmpeg failed")

    with pytest.raises(MediaError):
        package.STEP.run(make(fake))
    assert not (package_root / DESTINATION).exists()
    assert not (package_root / STAGING).exists()


def test_a_failed_repackage_keeps_the_previous_deliverable(
    make: MakeContext, finished: ProjectLayout, package_root: Path
):
    package.STEP.run(make(burn_in_fake(finished, package_root)))
    previous = sorted(path.name for path in (package_root / DESTINATION).iterdir())
    fake = burn_in_fake(finished, package_root)
    fake.fail_encodes = MediaError("ffmpeg failed")

    with pytest.raises(MediaError):
        package.STEP.run(make(fake))

    target = package_root / DESTINATION
    assert sorted(path.name for path in target.iterdir()) == previous
    assert sorted(path.name for path in package_root.iterdir()) == [DESTINATION]


def test_a_repackage_replaces_the_previous_deliverable(
    make: MakeContext, finished: ProjectLayout, package_root: Path
):
    stale = package_root / DESTINATION / "stale.mp4"
    stale.parent.mkdir(parents=True)
    stale.write_bytes(b"old")

    package.STEP.run(make(burn_in_fake(finished, package_root)))

    assert not stale.exists()
    assert (package_root / DESTINATION / package.VIDEO_NAME).exists()
    assert sorted(path.name for path in package_root.iterdir()) == [DESTINATION]


def test_missing_subtitles_fail_before_anything_is_created(
    make: MakeContext, finished: ProjectLayout, package_root: Path
):
    finished.cht_srt.unlink()

    with pytest.raises(PackageError, match=r"cht\.srt"):
        package.STEP.run(make(PackageFfmpeg()))
    assert not package_root.exists()


def test_chat_panel_is_rendered_into_the_package_workdir(
    make: MakeContext, finished: ProjectLayout, package_root: Path
):
    log = TranslatedChatLog(
        messages=[
            TranslatedChatMessage(
                id=0, seconds=1.0, author="@a", text="池田", translation="池田"
            )
        ]
    )
    write_model(finished.chat_cht_json, log)
    fake = burn_in_fake(finished, package_root)

    package.STEP.run(make(fake, chat_layout=ChatLayout.SIDE))

    assert finished.chat_panel_ass.exists()
    chain = arg_after(next(a for a in encodes(fake) if "-vf" in a), "-vf")
    assert (
        "pad=1920:1080:0:108:black,subtitles=.work/package/chat.ass,"
        "subtitles=.work/package/dialogue.ass:"
        "force_style='MarginL=10,MarginR=394,MarginV=24',"
    ) in chain


def test_telops_burn_under_the_dialogue_unless_left_out(
    make: MakeContext, finished: ProjectLayout, package_root: Path
):
    telop = TelopSubtitle(
        id=1, start=1.0, end=2.0, ja="ja", zh="字卡", boxes=[(0, 0, 1, 1)], beside=[]
    )
    write_model(finished.telop_cht_json, TelopSubtitles(items=[telop]))
    write_model(finished.telop_scan, TelopScan(fps=2.0, frames=[]))
    fake = burn_in_fake(finished, package_root)

    package.STEP.run(make(fake))

    chain = arg_after(next(a for a in encodes(fake) if "-vf" in a), "-vf")
    assert (
        "subtitles=.work/package/telop.ass,subtitles=.work/package/dialogue.ass,"
    ) in chain
    assert finished.dialogue_ass.read_text(encoding="utf-8").endswith(
        "Default,,0,0,0,,二\n"
    )

    left_out = burn_in_fake(finished, package_root)
    package.STEP.run(make(left_out, telop=False))

    chain = arg_after(next(a for a in encodes(left_out) if "-vf" in a), "-vf")
    assert "telop.ass" not in chain


def test_notes_burn_over_the_telops_under_the_dialogue_unless_left_out(
    make: MakeContext, finished: ProjectLayout, package_root: Path
):
    telop = TelopSubtitle(
        id=1, start=1.0, end=2.0, ja="ja", zh="字卡", boxes=[(0, 0, 1, 1)], beside=[]
    )
    write_model(finished.telop_cht_json, TelopSubtitles(items=[telop]))
    write_model(finished.telop_scan, TelopScan(fps=2.0, frames=[]))
    note = Note(block=1, start=0.0, end=4.0, term="一", text="一：說明", evidence="url")
    write_model(finished.notes_cht_json, Notes(items=[note]))
    fake = burn_in_fake(finished, package_root)

    package.STEP.run(make(fake))

    chain = arg_after(next(a for a in encodes(fake) if "-vf" in a), "-vf")
    assert (
        "subtitles=.work/package/telop.ass,subtitles=.work/package/notes.ass,"
        "subtitles=.work/package/dialogue.ass,"
    ) in chain
    assert "※一：說明" in finished.notes_ass.read_text(encoding="utf-8")

    left_out = burn_in_fake(finished, package_root)
    package.STEP.run(make(left_out, notes=False))

    chain = arg_after(next(a for a in encodes(left_out) if "-vf" in a), "-vf")
    assert "notes.ass" not in chain


def test_a_crop_burns_the_layers_onto_the_cropped_frame(
    make: MakeContext, finished: ProjectLayout, package_root: Path
):
    note = Note(block=1, start=0.0, end=4.0, term="一", text="一：說明", evidence="url")
    write_model(finished.notes_cht_json, Notes(items=[note]))
    fake = burn_in_fake(finished, package_root)

    package.STEP.run(make(fake, crop=FrameCrop(1600, 900)))

    chain = arg_after(next(a for a in encodes(fake) if "-vf" in a), "-vf")
    assert ",crop=1600:900,eq=" in chain
    assert (
        "subtitles=.work/package/notes.ass,subtitles=.work/package/dialogue.ass,"
    ) in chain
    # The note keeps the top of the cropped frame.
    assert r"\pos(960,30)" in finished.notes_ass.read_text(encoding="utf-8")


def test_enabled_only_with_a_package_root(loaded: LoadedConfig, state: ProjectState):
    options = RunOptions(source=state.source_id)
    assert package.STEP.enabled(options, loaded.config)
    unset = loaded.config.model_copy(
        update={"paths": loaded.config.paths.model_copy(update={"package": None})}
    )
    assert not package.STEP.enabled(options, unset)


def test_a_missing_briefing_packages_without_info(
    make: MakeContext,
    finished: ProjectLayout,
    package_root: Path,
    warnings: list[str],
):
    # Migrated projects have no briefing; that must not block packaging.
    finished.prepass_briefing.unlink()
    package.STEP.run(make(burn_in_fake(finished, package_root)))

    assert (package_root / DESTINATION / package.VIDEO_NAME).exists()
    assert not (package_root / DESTINATION / "info.json").exists()
    assert any("No briefing" in warning for warning in warnings)


def test_a_locked_previous_deliverable_fails_before_the_render(
    make: MakeContext,
    finished: ProjectLayout,
    package_root: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    previous = package_root / DESTINATION
    previous.mkdir(parents=True)
    (previous / "video.mp4").write_bytes(b"old")
    refuse_rename(monkeypatch, previous, "video.mp4 is open in a player")
    fake = burn_in_fake(finished, package_root)

    with pytest.raises(SwapError, match="open in a player"):
        package.STEP.run(make(fake))

    assert encodes(fake) == []
    assert sorted(path.name for path in package_root.iterdir()) == [DESTINATION]
    assert (previous / "video.mp4").read_bytes() == b"old"


def preflight(loaded: LoadedConfig, state: ProjectState | None, **options: Any) -> None:
    source = state.source_id if state is not None else SourceId(Platform.TVER, "ep1")
    package.STEP.preflight(RunOptions(source=source, **options), loaded.config, state)


def test_preflight_requires_the_package_root(loaded: LoadedConfig):
    with pytest.raises(PackageError, match="not a directory"):
        preflight(loaded, None)


def test_preflight_checks_the_remix_and_insert_pools(
    loaded: LoadedConfig, package_root: Path
):
    package_root.mkdir()
    preflight(loaded, None)
    make_pool(package_root, "judge", 1)
    with pytest.raises(PoolError, match="sleep"):
        preflight(loaded, None, remix="sleep")
    make_pool(package_root, "sleep", 1)
    preflight(loaded, None, remix="sleep")


@pytest.mark.parametrize(
    "config_data",
    [pytest.param(REMIX_SERIES_WITH_INSERT, id="remix-series")],
    indirect=True,
)
def test_preflight_follows_the_program_rules_once_known(
    loaded: LoadedConfig, package_root: Path, state: ProjectState
):
    package_root.mkdir()
    # Before the metadata the program is unknown: nothing to draw yet.
    preflight(loaded, None)
    state.source.series = "ドキュメンタル"
    with pytest.raises(PoolError, match="ending"):
        preflight(loaded, state)
    make_pool(package_root, "ending", 1)
    with pytest.raises(PoolError, match="noise"):
        preflight(loaded, state)


@pytest.mark.parametrize(
    "config_data",
    [pytest.param(REMIX_SERIES_WITH_INSERT, id="remix-series")],
    indirect=True,
)
def test_preflight_needs_no_pool_with_no_remix(
    loaded: LoadedConfig, package_root: Path, state: ProjectState
):
    package_root.mkdir()
    state.source.series = "ドキュメンタル"

    preflight(loaded, state, remix=False)
