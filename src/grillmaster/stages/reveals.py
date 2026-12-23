"""Reveals stage: before `ja.srt` is built, an agent finds where a source block
would show a reveal before it is said (a result, a decision, a story's
payoff) and quotes where it begins; the kept cuts go to
`.work/07_reveals/reveals.json`, and the transcript stage opens a block at
each one.

`[features] reveals` switches it; without it the transcript is built without
cuts, and a project whose transcript is already built skips it (`grill reset
<id> --from reveals` redoes both). The agent reads the draft blocks (the
transcript as built without cuts), the platform title and description, and
may look at frames (`.work/07_reveals/frames/`).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from loguru import logger

from grillmaster.asr import mai
from grillmaster.core.json_artifact import write_model
from grillmaster.core.model_spec import Role
from grillmaster.core.stage_key import StageKey
from grillmaster.core.tool_session import ToolSession
from grillmaster.reveals.find import (
    RevealsInputs,
    build_task,
    draft_blocks,
    to_reveals,
)
from grillmaster.stages._common import frames_tool, role_params
from grillmaster.stages.base import StageDef, require

if TYPE_CHECKING:
    from grillmaster.config.model import AppConfig
    from grillmaster.stages.base import RunOptions, StageContext


def _run(ctx: StageContext) -> str:
    layout = ctx.layout
    tokens = mai.srt_tokens(mai.read_response(require(layout.asr_json, StageKey.ASR)))
    blocks = draft_blocks(tokens)
    source = ctx.state.source
    inputs = RevealsInputs(
        title=source.title,
        description=source.description,
        hint=ctx.state.translation_hint,
    )
    tools = ToolSession(
        project_root=layout.root,
        frames=frames_tool(ctx, Role.REVEALS, layout.reveals_frames_dir),
        check_srt=None,
        watch_clip=None,
    )
    answer = ctx.agents.run(
        build_task(inputs, blocks, session_dir=ctx.session_dir(), tools=tools)
    )
    reveals = to_reveals(answer.output, blocks)
    write_model(layout.reveals_json, reveals)
    logger.success(
        f"Wrote {len(reveals.items)} of the agent's {len(answer.output.cuts)} "
        f"reveal cuts: {layout.reveals_json}"
    )
    return f"{len(reveals.items)} cuts"


def _enabled(_options: RunOptions, config: AppConfig) -> bool:
    return config.features.reveals


def _applies(ctx: StageContext) -> bool:
    """Not once the transcript is built: its cuts would go unused."""
    return StageKey.TRANSCRIPT not in ctx.state.stages


STAGE = StageDef(
    key=StageKey.REVEALS,
    label="Find reveals",
    weight=2,
    run=_run,
    enabled=_enabled,
    applies=_applies,
    params=role_params(Role.REVEALS),
)
