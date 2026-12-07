from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from tests.stages.test_transcript import phrase, write_response

from grillmaster.core.json_artifact import read_model
from grillmaster.core.model_spec import Role
from grillmaster.core.stage_key import StageKey
from grillmaster.pipeline.registry import STAGES
from grillmaster.project.state import SourceInfo
from grillmaster.reveals.find import TASK_NAME, RevealCut, Reveals, RevealsAnswer
from grillmaster.stages import reveals
from grillmaster.stages.base import RunOptions

if TYPE_CHECKING:
    from tests.fakes import FakeAgentRunner
    from tests.stages.conftest import MakeContext

    from grillmaster.config.load import LoadedConfig
    from grillmaster.project.layout import ProjectLayout
    from grillmaster.project.state import ProjectState


@pytest.fixture
def response(layout: ProjectLayout) -> ProjectLayout:
    """One voice stalls before its verdict, with no pause to split on."""
    write_response(
        layout,
        {
            "durationMilliseconds": 10_000,
            "phrases": [phrase(0, "この書類、まあええけど、却下。", 0)],
        },
    )
    return layout


@pytest.fixture
def script() -> dict[str, object]:
    return {
        TASK_NAME: RevealsAnswer(
            cuts=[RevealCut(block=1, answer="却下", kind="result", reason="判定")]
        )
    }


def test_the_stage_runs_between_asr_and_transcript():
    keys = [stage.key for stage in STAGES]
    assert keys.index(StageKey.REVEALS) == keys.index(StageKey.ASR) + 1
    assert keys.index(StageKey.TRANSCRIPT) == keys.index(StageKey.REVEALS) + 1


@pytest.mark.parametrize(
    ("config_data", "expected"),
    [({"features": {"reveals": True}}, True), ({}, False)],
    indirect=["config_data"],
)
def test_enabled_by_the_feature(
    loaded: LoadedConfig, state: ProjectState, expected: bool
) -> None:
    options = RunOptions(source=state.source_id)
    assert reveals.STAGE.enabled(options, loaded.config) is expected


def test_writes_the_cuts_from_the_draft_transcript(
    make_context: MakeContext,
    response: ProjectLayout,
    state: ProjectState,
    agents: FakeAgentRunner,
) -> None:
    state.source = SourceInfo(title="芸人領収書", description="経費の審査")
    state.translation_hint = "大悟が審査する"

    assert reveals.STAGE.run(make_context(StageKey.REVEALS)) == "1 cuts"

    (item,) = read_model(response.reveals_json, Reveals).items
    assert (item.block, item.time, item.answer) == (1, 1.2, "却下")
    task = agents.task(TASK_NAME)
    assert task.role is Role.POSTPROCESS
    assert "1\t0.0\t[V1] この書類、まあええけど、却下。" in task.prompt
    for text in ("芸人領収書", "経費の審査", "大悟が審査する"):
        assert text in task.prompt
    assert task.session_dir == response.work_dir(StageKey.REVEALS) / "session"
    assert task.tools is not None
    assert task.tools.frames is not None
    assert task.tools.frames.frames_dir == response.reveals_frames_dir


def test_a_built_transcript_skips_the_stage(
    make_context: MakeContext, state: ProjectState
) -> None:
    assert reveals.STAGE.applies is not None
    assert reveals.STAGE.applies(make_context(StageKey.REVEALS))

    state.mark_done(StageKey.TRANSCRIPT, elapsed_s=1.0)

    assert not reveals.STAGE.applies(make_context(StageKey.REVEALS))
