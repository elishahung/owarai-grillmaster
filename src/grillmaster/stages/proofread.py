"""Proofread stage (`--proofread` / `[features] proofread`): an agent's final
proofread of `.work/12_glossary/checked.srt` into
`.work/13_proofread/proofread.srt`, plus `briefing.json` when it corrected the
briefing (+ `answer.json`, `report.md`, and the dossier `aligned.tsv`,
`history.md`; with telops on, the on-screen text once the telop scan has
finished, and with a parent the previous episode's renderings). With
`[features] proofread_watch_clip` the agent also gets the `watch_clip` tool
(the `[agents.models] watch_clip` model hears and watches a span; the captions
come from the telop scan's cards with telops on, else from the model too), its
spans kept under `watch_clip/`. The model is checked before the proofread
starts, and the result counts its calls and the failed ones, which only the
agent sees otherwise.

Finalize reads `proofread.srt` once it exists (`layout.effective_subtitles`)
and every later reader the corrected briefing (`layout.effective_briefing`).
On a project whose finalize already ran, the proofread would be paid for and
never delivered (a later stage never re-runs by itself), so it is recorded
as skipped with a warning naming `grill reset <id> --from proofread`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from loguru import logger

from grillmaster.agent_tools.watch_report import watch_counts
from grillmaster.agents.adapters.base import Capability
from grillmaster.core.model_spec import Role
from grillmaster.core.stage_key import StageKey
from grillmaster.core.tool_session import TelopSpan, ToolSession, WatchClipTool
from grillmaster.glossary.fixed import (
    FIXED_GLOSSARY_GUIDE_PATH,
    FIXED_GLOSSARY_PATH,
    load_fixed_glossary,
)
from grillmaster.postprocess.proofread import ProofreadInputs, proofread_subtitles
from grillmaster.stages import _telop
from grillmaster.stages._common import (
    flag_or_feature,
    frames_tool,
    official_srt,
    parent_briefing,
    program_rules,
    role_params,
    split_source,
)
from grillmaster.stages.base import StageDef, require
from grillmaster.telop.reference import render_reference

if TYPE_CHECKING:
    from collections.abc import Sequence

    from grillmaster.config.model import AppConfig
    from grillmaster.stages.base import StageContext
    from grillmaster.telop.scan import TelopCard


# The longest span one `watch_clip` call takes.
WATCH_CLIP_MAX_SPAN_S = 120.0
# One turn's limit (gemini's CLI gives an MCP call 10 min): a 20 s span takes
# 15-35 s. A timeout reaches the proofread as a tool error.
WATCH_CLIP_TIMEOUT_S = 300.0


def watch_clip_tool(
    ctx: StageContext, telops: Sequence[TelopCard] | None
) -> WatchClipTool | None:
    """`watch_clip` over `video.mp4` into `.work/13_proofread/watch_clip/`
    when enabled, its captions from `telops` (the cards the proofread's
    on-screen text table lists) when the project has them. Raises
    `AgentConfigError` for a model that is gone or cannot watch video."""
    if not ctx.config.features.proofread_watch_clip:
        return None
    ctx.agents.check(Role.WATCH_CLIP, Capability.VIDEO_INPUT)
    return WatchClipTool(
        video=require(ctx.layout.video, StageKey.COMBINE),
        clips_dir=ctx.layout.proofread_watch_clip_dir,
        model=ctx.config.agents.models.watch_clip,
        timeout_s=WATCH_CLIP_TIMEOUT_S,
        max_span_s=WATCH_CLIP_MAX_SPAN_S,
        telops=(
            None
            if telops is None
            else tuple(
                TelopSpan(start=card.start, end=card.end, text=card.text)
                for card in telops
            )
        ),
    )


def _watch_clip_param(config: AppConfig) -> str:
    if not config.features.proofread_watch_clip:
        return "off"
    return str(config.agents.models.watch_clip)


def _run(ctx: StageContext) -> str:
    if ctx.state.is_done(StageKey.FINALIZE):
        logger.warning(
            "Proofread skipped: finalize already ran, so its deliverables would "
            f"ignore it; run `grill reset {ctx.state.id} --from proofread` to "
            "proofread"
        )
        return "skipped: finalize already ran"
    layout = ctx.layout
    _, chunks = split_source(ctx)
    telops = _telop.offered_cards(ctx)
    frames_dirs = (
        layout.prepass_frames_dir,
        *(layout.chunk_frames_dir(*chunk.index_range) for chunk in chunks),
        layout.refine_frames_dir,
        layout.glossary_frames_dir,
    )
    inputs = ProofreadInputs(
        checked_srt=require(layout.glossary_checked_srt, StageKey.GLOSSARY),
        refined_srt=require(layout.refined_srt, StageKey.REFINE),
        merged_srt=require(layout.merged_srt, StageKey.CHUNKS),
        ja_voiced_srt=layout.ja_voiced_srt,
        official_srt=official_srt(layout),
        briefing=require(layout.briefing_before(StageKey.PROOFREAD), StageKey.PREPASS),
        refine_report=layout.refine_report,
        glossary_report=layout.glossary_report,
        frames_dirs=tuple(path for path in frames_dirs if path.is_dir()),
        seams=tuple(chunk.to_index for chunk in chunks[:-1]),
        fixed_glossary=load_fixed_glossary(),
        fixed_glossary_path=FIXED_GLOSSARY_PATH,
        fixed_glossary_guide_path=FIXED_GLOSSARY_GUIDE_PATH,
        workdir=ctx.workdir,
        aligned=layout.proofread_aligned,
        history=layout.proofread_history,
        output_answer=layout.proofread_answer,
        output_srt=layout.proofread_srt,
        output_briefing=layout.proofread_briefing,
        report=layout.proofread_report,
        program_instruction=program_rules(
            ctx.config, ctx.state.source
        ).instruction_text(StageKey.PROOFREAD),
        telop_reference=None if telops is None else render_reference(telops),
        parent_briefing=parent_briefing(ctx.state),
    )
    tools = ToolSession(
        project_root=layout.root,
        frames=frames_tool(ctx, Role.PROOFREAD, layout.proofread_frames_dir),
        check_srt=None,
        watch_clip=watch_clip_tool(ctx, telops),
    )
    answer = proofread_subtitles(
        inputs, ctx.agents, session_dir=ctx.session_dir(), tools=tools
    )
    logger.success(
        f"Proofread applied {len(answer.fixes)} fixes and "
        f"{len(answer.briefing_changes)} briefing changes: {layout.proofread_report}"
    )
    result = (
        f"{len(answer.fixes)} fixes, {len(answer.briefing_changes)} briefing changes"
    )
    if tools.watch_clip is None:
        return result
    calls, failed = watch_counts(tools.watch_clip.clips_dir)
    result = f"{result} · {calls} watch_clip calls"
    if not failed:
        return result
    logger.warning(
        f"{failed} of {calls} watch_clip calls failed; "
        f"see the records under {tools.watch_clip.clips_dir}"
    )
    return f"{result}, {failed} failed"


STAGE = StageDef(
    key=StageKey.PROOFREAD,
    label="Proofread",
    weight=2,
    run=_run,
    enabled=flag_or_feature("proofread"),
    params=role_params(Role.PROOFREAD, watch_clip=_watch_clip_param),
)
