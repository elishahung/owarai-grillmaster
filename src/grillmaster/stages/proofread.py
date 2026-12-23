"""Proofread stage (`--proofread` / `[features] proofread`): an agent's final
proofread of `.work/12_glossary/checked.srt` into
`.work/13_proofread/proofread.srt`, plus `briefing.json` when it corrected the
briefing (+ `answer.json`, `report.md`, and the dossier `aligned.tsv`,
`history.md`; with telops on, the on-screen text once the telop scan has
finished, and with a parent the previous episode's renderings). With
`[features] proofread_watch_clip` the agent also gets the `watch_clip` tool (speech from ElevenLabs Scribe v3 unless `[watch_clip]
speech = false`; the scene from Meta's Muse, `[watch_clip]`; the captions from
the telop scan's cards with telops on, else from Muse too), its
spans kept under `watch_clip/`; the cost of the requests this run made (each
span's records, cached ones cost nothing) is added to the project's
`watch_clip_cost_usd`, even when the proofread fails, since it is paid.

Finalize reads `proofread.srt` once it exists (`layout.effective_subtitles`)
and every later reader the corrected briefing (`layout.effective_briefing`).
On a project whose finalize already ran, the proofread would be paid for and
never delivered (a later stage never re-runs by itself), so it is recorded
as skipped with a warning naming `grill reset <id> --from proofread`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from loguru import logger

from grillmaster.agent_tools.meta import MetaError, read_api_key
from grillmaster.agent_tools.watch_record import billed_records, cost_since
from grillmaster.asr import scribe
from grillmaster.asr.errors import AsrError
from grillmaster.config.errors import ConfigError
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
    from pathlib import Path

    from grillmaster.config.model import AppConfig
    from grillmaster.config.secrets import Secrets
    from grillmaster.stages.base import StageContext
    from grillmaster.telop.scan import TelopCard


# The longest span one `watch_clip` call takes: a preview runs ~50 KB/s, so
# 120 s is ~8 MB once base64'd inline, well under Meta's 50 MB inline limit.
WATCH_CLIP_MAX_SPAN_S = 120.0
# One call's limit, its retry included (gemini's CLI gives an MCP call 10
# min): a 62 s span at `high` answers in ~30 s. A timeout reaches the
# proofread as a tool error.
WATCH_CLIP_TIMEOUT_S = 300.0


def _preflight(config: AppConfig, secrets: Secrets) -> None:
    """With `watch_clip`, the Meta key and, with its speech, the ElevenLabs key."""
    if config.features.proofread_watch_clip:
        secrets.require_watch_clip_keys(speech=config.watch_clip.speech)


def watch_clip_tool(
    ctx: StageContext, telops: Sequence[TelopCard] | None
) -> WatchClipTool | None:
    """`watch_clip` over `video.mp4` into `.work/13_proofread/watch_clip/`
    when enabled, its captions from `telops` (the cards the proofread's
    on-screen text table lists) when the project has them. The tool server
    reads the keys from `.env` alone, so a key only in the environment (which
    passes the preflight) fails here, before the proofread starts."""
    if not ctx.config.features.proofread_watch_clip:
        return None
    settings = ctx.config.watch_clip
    try:
        read_api_key(ctx.env_file)
        if settings.speech:
            scribe.read_api_key(ctx.env_file)
    except (MetaError, AsrError) as error:
        raise ConfigError(
            f"{error}; the watch_clip tool server reads it from there alone"
        ) from error
    return WatchClipTool(
        video=require(ctx.layout.video, StageKey.COMBINE),
        clips_dir=ctx.layout.proofread_watch_clip_dir,
        model=settings.model,
        effort=settings.effort,
        speech=settings.speech,
        env_file=ctx.env_file,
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
    muse = f"{config.watch_clip.model}/{config.watch_clip.effort}"
    return f"scribe + {muse}" if config.watch_clip.speech else muse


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
    clips_dir = layout.proofread_watch_clip_dir
    seen = billed_records(clips_dir)
    spent = 0.0
    try:
        answer = proofread_subtitles(
            inputs, ctx.agents, session_dir=ctx.session_dir(), tools=tools
        )
    finally:
        if tools.watch_clip is not None:
            spent = _record_watch_clip_cost(ctx, clips_dir, seen)
    logger.success(
        f"Proofread applied {len(answer.fixes)} fixes and "
        f"{len(answer.briefing_changes)} briefing changes: {layout.proofread_report}"
    )
    result = (
        f"{len(answer.fixes)} fixes, {len(answer.briefing_changes)} briefing changes"
    )
    if tools.watch_clip is None:
        return result
    return (
        f"{result} · watch_clip ${spent:.4f} · "
        f"project ${ctx.state.watch_clip_cost_usd:.4f}"
    )


def _record_watch_clip_cost(
    ctx: StageContext, clips_dir: Path, seen: frozenset[str]
) -> float:
    """Add the requests billed since `seen` to the project's spend."""
    requests, spent = cost_since(clips_dir, seen)
    if requests:
        ctx.update(lambda state: state.add_watch_clip_cost(spent))
        logger.info(
            f"Stage watch_clip cost: ${spent:.4f} for {requests} requests "
            f"(project total ${ctx.state.watch_clip_cost_usd:.4f})"
        )
    return spent


# No `clear_state`: `watch_clip_cost_usd` is the project's cumulative spend,
# and money paid before a reset stays paid.
STAGE = StageDef(
    key=StageKey.PROOFREAD,
    label="Proofread",
    weight=2,
    run=_run,
    enabled=flag_or_feature("proofread"),
    preflight=_preflight,
    params=role_params(Role.PROOFREAD, watch_clip=_watch_clip_param),
)
