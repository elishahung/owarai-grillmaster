from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from tests.fakes import FakeAgentRunner, make_blocks, make_briefing

from grillmaster.agent_tools.watch_report import ClipReport, WatchRecord, record_path
from grillmaster.agents.errors import AgentConfigError
from grillmaster.config.model import validate_config
from grillmaster.core.briefing import Briefing, TermMapping
from grillmaster.core.json_artifact import read_model, write_model
from grillmaster.core.srt import read_srt_file, write_srt_file
from grillmaster.core.stage_key import StageKey
from grillmaster.postprocess.proofread import (
    TASK_NAME,
    BriefingChange,
    BriefingField,
    BriefingPatch,
    Fix,
    FixCategory,
    ProofreadAnswer,
)
from grillmaster.project.layout import ProjectLayout, session_dir
from grillmaster.stages import finalize, proofread
from grillmaster.stages.base import MissingArtifactError, RunOptions
from grillmaster.telop.scan import TelopScan, TextRead

if TYPE_CHECKING:
    from pathlib import Path

    from tests.stages.conftest import MakeContext

    from grillmaster.project.state import ProjectState

FIX = ProofreadAnswer(
    fixes=[
        Fix(
            block=2,
            current="line 2",
            revised=["第二行"],
            category=FixCategory.MISTRANSLATION,
            reason="原因",
            evidence=None,
        )
    ],
    briefing=BriefingPatch.model_validate(dict.fromkeys(BriefingField)),
    briefing_changes=[],
    summary="已核對。",
)
CORRECTED = make_briefing(summary="corrected")
BRIEFING_FIX = FIX.model_copy(
    update={
        "briefing": FIX.briefing.model_copy(update={"summary": "corrected"}),
        "briefing_changes": [
            BriefingChange(
                field=BriefingField.SUMMARY,
                item="",
                reason="原因",
                evidence="frame_1.jpg",
            )
        ],
    }
)


@pytest.fixture
def config_sections() -> dict[str, Any]:
    # Every block its own chunk: three seams.
    return {"translate": {"chunk_char_limit": 1}}


@pytest.fixture
def project(layout: ProjectLayout) -> ProjectLayout:
    for path in (
        layout.ja_srt,
        layout.ja_voiced_srt,
        layout.merged_srt,
        layout.refined_srt,
        layout.glossary_checked_srt,
    ):
        write_srt_file(path, make_blocks(4))
    write_model(layout.prepass_briefing, make_briefing())
    return layout


def test_proofreads_in_the_stage_directory(
    make_context: MakeContext, project: ProjectLayout, agents: FakeAgentRunner
):
    agents.script[TASK_NAME] = FIX

    result = proofread.STAGE.run(make_context(StageKey.PROOFREAD))

    assert result == "1 fixes, 0 briefing changes"
    assert read_srt_file(project.proofread_srt)[1].text == "第二行"
    assert project.effective_subtitles() == project.proofread_srt
    assert project.effective_briefing() == project.prepass_briefing
    assert project.proofread_report.is_file()
    assert project.proofread_answer.is_file()
    assert "after #1, after #2, after #3" in project.proofread_history.read_text(
        "utf-8"
    )
    task = agents.task(TASK_NAME)
    workdir = project.work_dir(StageKey.PROOFREAD)
    assert task.workdir == workdir
    assert task.session_dir == session_dir(workdir)
    assert task.tools is not None
    assert task.tools.frames is not None
    assert task.tools.frames.frames_dir == project.proofread_frames_dir
    assert task.tools.check_srt is None
    assert '"summary": "summary"' in task.prompt
    assert "Previous episode's renderings" not in task.instructions


PROOFREAD_WATCH_CLIP = {"features": {"proofread_watch_clip": True}}


@pytest.mark.parametrize("config_data", [PROOFREAD_WATCH_CLIP], indirect=True)
def test_the_feature_adds_the_watch_clip_tool(
    make_context: MakeContext, project: ProjectLayout, agents: FakeAgentRunner
):
    project.video.write_bytes(b"mp4")
    agents.script[TASK_NAME] = FIX

    proofread.STAGE.run(make_context(StageKey.PROOFREAD))

    tools = agents.task(TASK_NAME).tools
    assert tools is not None
    assert tools.watch_clip is not None
    assert tools.watch_clip.video == project.video
    assert tools.watch_clip.clips_dir == project.proofread_watch_clip_dir
    assert str(tools.watch_clip.model) == "agy/gemini-helium/medium"
    assert tools.watch_clip.timeout_s == proofread.WATCH_CLIP_TIMEOUT_S
    # Without telops the model reads the captions.
    assert tools.watch_clip.telops is None
    prompt = agents.task(TASK_NAME).prompt
    assert "`watch_clip(start, end, question)`" in prompt
    assert "  - 発話 is a second hearing" in prompt
    assert "テロップ（OCR）" not in prompt


@pytest.mark.parametrize(
    "config_data",
    [{"features": {"proofread_watch_clip": True, "telop": True}}],
    indirect=True,
)
def test_with_telops_watch_clip_takes_its_captions_from_the_cards(
    make_context: MakeContext, project: ProjectLayout, agents: FakeAgentRunner
):
    project.video.write_bytes(b"mp4")
    reads = [TextRead(box=(0.05, 0.85, 0.6, 0.95), text="何も知らない", score=0.99)]
    write_model(project.telop_scan, TelopScan(fps=2.0, frames=[reads] * 4))
    agents.script[TASK_NAME] = FIX

    proofread.STAGE.run(make_context(StageKey.PROOFREAD))

    task = agents.task(TASK_NAME)
    assert task.tools is not None
    assert task.tools.watch_clip is not None
    telops = task.tools.watch_clip.telops
    assert telops is not None
    assert [card.text for card in telops] == ["何も知らない"]
    # The tool's cards are the ones the on-screen text table lists.
    assert f"{telops[0].start:.1f}-{telops[0].end:.1f}\t何も知らない" in task.prompt
    assert "テロップ（OCR）" in task.prompt


@pytest.mark.parametrize("config_data", [PROOFREAD_WATCH_CLIP], indirect=True)
@pytest.mark.parametrize(
    ("errors", "expected"),
    [
        ((None, None), "2 watch_clip calls"),
        ((None, "agy crashed"), "2 watch_clip calls, 1 failed"),
        ((), "0 watch_clip calls"),
    ],
)
def test_the_result_counts_the_failed_watch_clip_calls(
    make_context: MakeContext,
    project: ProjectLayout,
    agents: FakeAgentRunner,
    errors: tuple[str | None, ...],
    expected: str,
):
    project.video.write_bytes(b"mp4")

    def proofread_with_calls(task: object) -> ProofreadAnswer:
        span = project.proofread_watch_clip_dir / "0001.000-0010.000"
        for number, error in enumerate(errors, start=1):
            report = None
            if error is None:
                report = ClipReport(speech=[], captions=[], scene="", answer=None)
            record = WatchRecord(question=None, report=report, error=error)
            write_model(record_path(span, number), record)
        return FIX

    agents.script[TASK_NAME] = proofread_with_calls

    result = proofread.STAGE.run(make_context(StageKey.PROOFREAD))

    assert result == f"1 fixes, 0 briefing changes · {expected}"


@pytest.mark.parametrize(
    "config_data",
    [{**PROOFREAD_WATCH_CLIP, "models": {"watch_clip": "codex/gpt-5.5"}}],
    indirect=True,
)
def test_a_model_that_cannot_watch_fails_before_the_proofread(
    make_context: MakeContext, project: ProjectLayout, agents: FakeAgentRunner
):
    project.video.write_bytes(b"mp4")
    with pytest.raises(AgentConfigError, match="video_input"):
        proofread.STAGE.run(make_context(StageKey.PROOFREAD))
    assert agents.tasks == []


@pytest.mark.parametrize(
    ("features", "expected"),
    [
        ({}, "off"),
        ({"proofread_watch_clip": True}, "agy/gemini-helium/medium"),
    ],
)
def test_the_params_record_the_watch_clip_model(
    tmp_path: Path,
    models: dict[str, str],
    features: dict[str, bool],
    expected: str,
):
    config = validate_config(
        {"agents": {"models": models}, "features": features}, root=tmp_path
    )
    assert proofread.STAGE.params(config)["watch_clip"] == expected


def test_without_the_feature_there_is_no_watch_clip_tool(
    make_context: MakeContext, project: ProjectLayout, agents: FakeAgentRunner
):
    agents.script[TASK_NAME] = FIX

    proofread.STAGE.run(make_context(StageKey.PROOFREAD))

    tools = agents.task(TASK_NAME).tools
    assert tools is not None
    assert tools.watch_clip is None


def test_a_corrected_briefing_becomes_the_effective_one(
    make_context: MakeContext, project: ProjectLayout, agents: FakeAgentRunner
):
    write_model(project.glossary_briefing, make_briefing(summary="checked"))
    agents.script[TASK_NAME] = BRIEFING_FIX

    result = proofread.STAGE.run(make_context(StageKey.PROOFREAD))

    assert result == "1 fixes, 1 briefing changes"
    assert project.effective_briefing() == project.proofread_briefing
    assert read_model(project.proofread_briefing, Briefing) == CORRECTED
    # It proofread the glossary check's copy.
    assert '"summary": "checked"' in agents.task(TASK_NAME).prompt


def test_a_rerun_reads_the_earlier_briefing_again(
    make_context: MakeContext, project: ProjectLayout, agents: FakeAgentRunner
):
    agents.script[TASK_NAME] = BRIEFING_FIX
    proofread.STAGE.run(make_context(StageKey.PROOFREAD))
    agents.script[TASK_NAME] = FIX

    proofread.STAGE.run(make_context(StageKey.PROOFREAD))

    # Never an earlier attempt's own copy.
    assert '"summary": "summary"' in agents.tasks[-1].prompt
    assert not project.proofread_briefing.exists()
    assert project.effective_briefing() == project.prepass_briefing


def test_needs_the_glossary_check(make_context: MakeContext, project: ProjectLayout):
    project.glossary_checked_srt.unlink()

    with pytest.raises(MissingArtifactError, match="glossary"):
        proofread.STAGE.run(make_context(StageKey.PROOFREAD))


def test_skips_once_finalize_ran(
    make_context: MakeContext,
    project: ProjectLayout,
    state: ProjectState,
    agents: FakeAgentRunner,
):
    state.mark_done(StageKey.FINALIZE, elapsed_s=1.0)

    result = proofread.STAGE.run(make_context(StageKey.PROOFREAD))

    assert result == "skipped: finalize already ran"
    assert agents.tasks == []
    assert project.effective_subtitles() == project.glossary_checked_srt


def test_finalize_reads_the_proofread_subtitles(
    make_context: MakeContext, project: ProjectLayout, agents: FakeAgentRunner
):
    agents.script[TASK_NAME] = FIX
    proofread.STAGE.run(make_context(StageKey.PROOFREAD))

    finalize.STAGE.run(make_context(StageKey.FINALIZE))

    assert "第二行" in project.cht_srt.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("flag", "feature", "expected"),
    [(False, False, False), (True, False, True), (False, True, True)],
)
def test_runs_by_the_flag_or_the_feature(
    tmp_path: Path,
    state: ProjectState,
    models: dict[str, str],
    *,
    flag: bool,
    feature: bool,
    expected: bool,
):
    config = validate_config(
        {"agents": {"models": models}, "features": {"proofread": feature}},
        root=tmp_path,
    )
    options = RunOptions(source=state.source_id, proofread=flag)

    assert proofread.STAGE.enabled(options, config) is expected


def test_the_parents_renderings_join_the_instructions(
    tmp_path: Path,
    make_context: MakeContext,
    project: ProjectLayout,
    state: ProjectState,
    agents: FakeAgentRunner,
):
    parent = ProjectLayout(tmp_path / "parent")
    write_model(parent.prepass_briefing, make_briefing())
    write_model(
        parent.glossary_briefing,
        make_briefing(summary="前回").model_copy(
            update={"proper_nouns": [TermMapping(source="なかおき", target="中沖")]}
        ),
    )
    state.parent = parent.root
    agents.script[TASK_NAME] = FIX

    proofread.STAGE.run(make_context(StageKey.PROOFREAD))

    instructions = agents.task(TASK_NAME).instructions
    assert "## Previous episode's renderings" in instructions
    assert '"なかおき": "中沖"' in instructions
    # Only renderings: the parent's story is not this episode's.
    assert "前回" not in instructions
