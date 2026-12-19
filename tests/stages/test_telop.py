from __future__ import annotations

import weakref
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock

import pytest
from tests.fakes import make_blocks, make_briefing
from tests.stages.conftest import complete_side_task

from grillmaster.core.briefing import Character
from grillmaster.core.fs import slot_lock
from grillmaster.core.json_artifact import read_model, write_model
from grillmaster.core.process import ABORT
from grillmaster.core.srt import SrtBlock, write_srt_file
from grillmaster.core.stage_key import SideTaskKey, StageKey
from grillmaster.core.timecode import format_timecode_line
from grillmaster.events.types import ProgressStarted
from grillmaster.pipeline.registry import STAGES, TELOP_ONLY
from grillmaster.project.state import SourceInfo
from grillmaster.project.store import load_state
from grillmaster.stages import _telop, telop_scan
from grillmaster.stages.base import RunOptions
from grillmaster.stages.telop import STAGE
from grillmaster.telop import ocr
from grillmaster.telop.errors import TelopError
from grillmaster.telop.scan import TelopCards, TelopScan, TextRead
from grillmaster.telop.select import (
    TASK_NAME,
    KeptTelop,
    TelopSelection,
    TelopSubtitles,
)

if TYPE_CHECKING:
    from pathlib import Path

    from tests.fakes import FakeAgentRunner, RecordingSink
    from tests.stages.conftest import MakeContext

    from grillmaster.config.load import LoadedConfig
    from grillmaster.project.layout import ProjectLayout
    from grillmaster.project.state import ProjectState

CAPTION = (0.05, 0.85, 0.6, 0.95)
CAPTION_TEXT = "相変わらず何も知らない"


class Waiter:
    def __init__(self) -> None:
        self.waited: list[SideTaskKey] = []

    def wait(self, key: SideTaskKey) -> None:
        self.waited.append(key)


@pytest.fixture
def config_sections() -> dict[str, Any]:
    return {"programs": {"series": {"かまいたちの掟": {"telop": True}}}}


@pytest.fixture
def script() -> dict[str, object]:
    return {
        TASK_NAME: TelopSelection(
            kept=[KeptTelop(id=1, lines=[1], zh="還是什麼都不知道")]
        )
    }


@pytest.fixture
def project(layout: ProjectLayout) -> ProjectLayout:
    """Transcript, final subtitles, briefing and a kept scan: one caption
    shown for 2 s."""
    write_srt_file(layout.ja_srt, make_blocks(2))
    write_srt_file(
        layout.cht_srt,
        [
            SrtBlock(i, format_timecode_line(i * 2.0, i * 2.0 + 1.5), f"第{i}句")
            for i in (1, 2)
        ],
    )
    write_model(layout.prepass_briefing, make_briefing())
    reads = [TextRead(box=CAPTION, text=CAPTION_TEXT, score=0.99)]
    write_model(layout.telop_scan, TelopScan(fps=2.0, frames=[reads] * 4))
    return layout


def test_the_stage_runs_before_the_notes_and_the_scan_after_combine() -> None:
    assert STAGES[-2] is STAGE
    assert STAGES[-1].key is StageKey.NOTES
    assert STAGE.key is StageKey.TELOP
    assert STAGE.outputs is not None
    assert STAGE.applies is _telop.applies
    assert telop_scan.TASK.applies is _telop.applies
    assert telop_scan.TASK.key is SideTaskKey.TELOP_SCAN
    assert telop_scan.TASK.start_after is StageKey.COMBINE
    step, compose = TELOP_ONLY.delivery
    assert (step.key, step.label) == (StageKey.TELOP.value, STAGE.label)
    assert compose.key == "compose"


def _sections(
    *, feature: bool, series: bool | None = None, channel: bool | None = None
) -> dict[str, Any]:
    """`[features] telop` and the `telop` of the series/channel entries (left
    out when `None`)."""
    return {
        "features": {"telop": feature},
        "programs": {
            section: {name: {} if value is None else {"telop": value}}
            for section, name, value in (
                ("series", "かまいたちの掟", series),
                ("channel", "テレビ朝日", channel),
            )
        },
    }


@pytest.mark.parametrize(
    ("config_data", "flag", "expected"),
    [
        (_sections(feature=False), None, False),
        (_sections(feature=True), None, True),
        (_sections(feature=False, channel=True), None, True),
        # A program can only turn it off for itself; others still follow
        # the feature.
        (_sections(feature=True, series=False), None, True),
        (_sections(feature=False), True, True),
        (_sections(feature=True, series=True), False, False),
    ],
    indirect=["config_data"],
)
def test_enabled_by_the_flag_else_the_feature_or_any_telop_program(
    loaded: LoadedConfig, state: ProjectState, flag: bool | None, expected: bool
) -> None:
    options = RunOptions(source=state.source_id, telop=flag)
    assert STAGE.enabled(options, loaded.config) is expected


@pytest.mark.parametrize(
    ("config_data", "flag", "expected"),
    [
        (_sections(feature=False), None, False),
        (_sections(feature=True), None, True),
        (_sections(feature=False, channel=True), None, True),
        (_sections(feature=True, channel=False), None, False),
        # The series overrides its channel.
        (_sections(feature=False, series=True, channel=False), None, True),
        (_sections(feature=True, series=False, channel=True), None, False),
        # The run flag overrides everything.
        (_sections(feature=False, series=False), True, True),
        (_sections(feature=True, series=True), False, False),
    ],
    indirect=["config_data"],
)
def test_applies_by_the_most_specific_choice(
    make_context: MakeContext,
    state: ProjectState,
    flag: bool | None,
    expected: bool,
) -> None:
    state.source = SourceInfo(series="かまいたちの掟", channel="テレビ朝日")
    ctx = make_context(StageKey.TELOP)
    ctx.options = RunOptions(source=state.source_id, telop=flag)
    assert _telop.applies(ctx) is expected


def test_selects_beside_the_final_subtitles_after_the_scan(
    make_context: MakeContext, project: ProjectLayout, agents: FakeAgentRunner
) -> None:
    waiter = Waiter()

    assert STAGE.run(make_context(StageKey.TELOP, waiter)) == "1 telops"

    assert waiter.waited == [SideTaskKey.TELOP_SCAN]
    subtitles = read_model(project.telop_cht_json, TelopSubtitles)
    assert [(item.start, item.end, item.ja, item.zh) for item in subtitles.items] == [
        (0.15, 1.85, CAPTION_TEXT, "還是什麼都不知道")
    ]
    cards = read_model(project.telop_cards, TelopCards)
    assert [card.text for card in cards.cards] == [CAPTION_TEXT]
    assert STAGE.outputs(project) == (project.telop_cht_json,)
    task = agents.task(TASK_NAME)
    assert "line 1\t第1句" in task.prompt
    assert task.session_dir == project.work_dir(StageKey.TELOP) / "session"
    assert task.tools is not None
    assert task.tools.frames is not None
    assert task.tools.frames.frames_dir == project.telop_frames_dir


def test_final_subtitles_that_do_not_pair_with_the_transcript_fail(
    make_context: MakeContext, project: ProjectLayout, agents: FakeAgentRunner
) -> None:
    write_srt_file(project.cht_srt, make_blocks(1))

    with pytest.raises(TelopError, match="block by block"):
        STAGE.run(make_context(StageKey.TELOP))

    assert agents.tasks == []


def test_the_preflight_wants_the_ocr_extra(
    loaded: LoadedConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    STAGE.preflight(loaded.config, loaded.secrets)
    monkeypatch.setattr(ocr, "_PACKAGES", ("grill_no_such_package",))

    with pytest.raises(TelopError, match="uv sync --extra telop"):
        STAGE.preflight(loaded.config, loaded.secrets)


def test_speech_like_cards_reach_the_selector_marked(
    make_context: MakeContext, project: ProjectLayout, agents: FakeAgentRunner
) -> None:
    timecode = format_timecode_line(0.0, 2.0)
    write_srt_file(project.ja_srt, [SrtBlock(1, timecode, CAPTION_TEXT)])
    write_srt_file(project.cht_srt, [SrtBlock(1, timecode, "還是什麼都不知道")])

    STAGE.run(make_context(StageKey.TELOP))

    assert f"\t1\t[1] {CAPTION_TEXT}" in agents.task(TASK_NAME).prompt


def test_no_offered_card_writes_none_without_an_agent(
    make_context: MakeContext, project: ProjectLayout, agents: FakeAgentRunner
) -> None:
    write_model(project.telop_scan, TelopScan(fps=2.0, frames=[]))

    assert STAGE.run(make_context(StageKey.TELOP)) == "0 telops"

    assert agents.tasks == []
    assert read_model(project.telop_cht_json, TelopSubtitles).items == []


def test_grill_telop_selects_again_and_records_the_stage(
    make_context: MakeContext,
    project: ProjectLayout,
    state: ProjectState,
    agents: FakeAgentRunner,
) -> None:
    state.mark_done(StageKey.TELOP, elapsed_s=1.0, params={}, agent_usage=None)
    write_model(project.telop_cht_json, TelopSubtitles())

    step, _ = TELOP_ONLY.delivery
    assert step.run(make_context(StageKey.TELOP)) == "1 telops"

    assert [task.name for task in agents.tasks] == [TASK_NAME]
    assert len(read_model(project.telop_cht_json, TelopSubtitles).items) == 1
    assert load_state(project).is_done(StageKey.TELOP)


def test_the_scan_task_reports_the_kept_scan(
    make_context: MakeContext, project: ProjectLayout, state: ProjectState
) -> None:
    ctx = make_context(SideTaskKey.TELOP_SCAN)

    assert complete_side_task(telop_scan.TASK, ctx) == "4 frames"
    assert load_state(project).side_tasks.telop_scan is not None
    assert state.side_tasks.is_done(SideTaskKey.TELOP_SCAN)


def test_a_scan_cut_short_resumes_and_drops_its_batches(
    make_context: MakeContext, project: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    project.telop_scan.unlink()
    project.video.parent.mkdir(parents=True, exist_ok=True)
    project.video.touch()
    caption = [TextRead(box=CAPTION, text=CAPTION_TEXT, score=0.99)]
    write_model(project.telop_scan_batch(0), ocr._Batch(frames=[caption] * 2))
    sampled = [project.root / f"{i:05d}.jpg" for i in range(1, 6)]
    read: list[str] = []

    def engine(frame: Path) -> list[TextRead]:
        read.append(frame.name)
        return []

    monkeypatch.setattr(_telop, "gpu_engine", lambda: engine)
    monkeypatch.setattr(_telop, "sample_frames", lambda *_, **__: sampled)

    scan = _telop.scan(make_context(SideTaskKey.TELOP_SCAN))

    assert read == ["00003.jpg", "00004.jpg", "00005.jpg"]
    assert scan.frames == [caption, caption, [], [], []]
    assert read_model(project.telop_scan, TelopScan) == scan
    assert not project.telop_scan_batches.exists()


@pytest.mark.parametrize(
    "config_data", [{"telop": {"max_concurrent_scans": 1}}], indirect=True
)
def test_a_scan_past_the_limit_waits_for_a_slot(
    make_context: MakeContext,
    project: ProjectLayout,
    recording_sink: RecordingSink,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx = make_context(SideTaskKey.TELOP_SCAN)
    # Another grill process's scan, holding the one slot.
    other = slot_lock(ctx.locks_dir / SideTaskKey.TELOP_SCAN, 1)
    other.__enter__()
    running = True

    def finish_other(_seconds: float) -> bool:
        nonlocal running
        running = False
        other.__exit__(None, None, None)
        return False

    def engine() -> ocr.OcrEngine:
        assert not running
        return lambda _: []

    monkeypatch.setattr(ABORT, "wait", finish_other)
    monkeypatch.setattr(_telop, "gpu_engine", engine)
    monkeypatch.setattr(_telop, "sample_frames", lambda *_, **__: [])

    # A kept scan needs no slot.
    assert len(_telop.scan(ctx).frames) == 4
    assert running

    project.telop_scan.unlink()
    project.video.parent.mkdir(parents=True, exist_ok=True)
    project.video.touch()
    assert _telop.scan(ctx).frames == []
    assert [
        event.label
        for event in recording_sink.events
        if isinstance(event, ProgressStarted)
    ] == ["Waiting for a telop scan slot", "Telop OCR"]


def test_a_failed_scan_frees_its_engine_before_its_slot(
    make_context: MakeContext, project: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    models: list[weakref.ref[Model]] = []

    class Model:
        """A RapidOCR that fails like one: a library error, wrapped."""

        def __init__(self, params: object) -> None:
            models.append(weakref.ref(self))

        def infer(self) -> None:
            raise ValueError("CUDA failed")

        def __call__(self, _image: str) -> None:
            try:
                self.infer()
            except ValueError as error:
                raise RuntimeError("OCR failed") from error

    onnxruntime = MagicMock()
    onnxruntime.get_available_providers.return_value = ["CUDAExecutionProvider"]
    packages = {"onnxruntime": onnxruntime, "rapidocr": MagicMock(RapidOCR=Model)}
    monkeypatch.setattr(ocr.importlib, "import_module", packages.__getitem__)
    monkeypatch.setattr(_telop, "sample_frames", lambda *_, **__: [project.video])
    project.telop_scan.unlink()
    project.video.parent.mkdir(parents=True, exist_ok=True)
    project.video.touch()

    with pytest.raises(RuntimeError, match="OCR failed") as raised:
        _telop.scan(make_context(SideTaskKey.TELOP_SCAN))

    # The error is still held, as the dashboard holds it.
    assert raised.value.__cause__ is not None
    assert [model() for model in models] == [None]


def test_the_reference_waits_for_the_scan_and_lists_the_offered_cards(
    make_context: MakeContext, project: ProjectLayout, state: ProjectState
) -> None:
    waiter = Waiter()
    ctx = make_context(StageKey.GLOSSARY, waiter)
    assert _telop.reference(ctx) is None
    assert waiter.waited == []

    state.source = SourceInfo(series="かまいたちの掟")
    reference = _telop.reference(ctx)

    assert waiter.waited == [SideTaskKey.TELOP_SCAN]
    assert reference == f"seconds\ttext\n0.1-1.9\t{CAPTION_TEXT}"


def test_a_missing_scan_fails_the_reader(
    make_context: MakeContext, project: ProjectLayout, state: ProjectState
) -> None:
    project.telop_scan.unlink()
    state.source = SourceInfo(series="かまいたちの掟")
    ctx = make_context(StageKey.PROOFREAD)

    with pytest.raises(TelopError, match="telop_scan side task failed"):
        _telop.reference(ctx)

    ctx.options = RunOptions(source=state.source_id, break_after=StageKey.PROOFREAD)
    with pytest.raises(TelopError, match="does not run in a --break-after run"):
        _telop.reference(ctx)


def test_the_scan_task_is_done_while_its_scan_exists(
    make_context: MakeContext, project: ProjectLayout, state: ProjectState
) -> None:
    ctx = make_context(SideTaskKey.TELOP_SCAN)
    complete_side_task(telop_scan.TASK, ctx)
    assert telop_scan.TASK.done(ctx)

    project.telop_scan.unlink()

    assert state.side_tasks.is_done(SideTaskKey.TELOP_SCAN)
    assert not telop_scan.TASK.done(ctx)


def test_the_cast_includes_a_variant_spelling_of_a_cast_name() -> None:
    # A proper noun rendered as a cast member's full name is how cards may
    # write it (山﨑 for 山崎); a short form renders as itself and stays out.
    briefing = make_briefing(names=["山崎凱斗", "山崎"]).model_copy(
        update={
            "characters": [
                Character(name_jp="山崎凱斗", name_zh="山崎凱斗", role_note="staff")
            ]
        }
    )

    assert _telop.cast(briefing) == ["山崎凱斗", "jp0"]
