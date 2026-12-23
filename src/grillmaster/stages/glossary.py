"""Glossary stage: the agent terminology check of `.work/11_refine/refined.srt`
into `.work/12_glossary/checked.srt` (+ `report.md` on changes, `briefing.json`
on an accepted briefing correction, which then becomes the effective
briefing). With telops on, it first waits for the telop scan and gets the
on-screen text as a reference. With a parent, it also gets the previous
episode's renderings.

The agent's files are declared outputs, deleted before each fresh attempt;
its correction is a candidate promoted only after acceptance.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from loguru import logger

from grillmaster.core.model_spec import Role
from grillmaster.core.stage_key import StageKey
from grillmaster.core.tool_session import SrtCheckTool, ToolSession
from grillmaster.glossary.fixed import (
    FIXED_GLOSSARY_GUIDE_PATH,
    FIXED_GLOSSARY_PATH,
    load_fixed_glossary,
)
from grillmaster.postprocess.glossary_check import GlossaryInputs, check_glossary
from grillmaster.stages import _telop
from grillmaster.stages._common import (
    frames_tool,
    official_srt,
    parent_briefing,
    program_rules,
    role_params,
)
from grillmaster.stages.base import StageDef, require

if TYPE_CHECKING:
    from grillmaster.stages.base import StageContext


def _run(ctx: StageContext) -> None:
    layout = ctx.layout
    refined = require(layout.refined_srt, StageKey.REFINE)
    inputs = GlossaryInputs(
        refined_srt=refined,
        ja_voiced_srt=layout.ja_voiced_srt,
        briefing=require(layout.briefing_before(StageKey.GLOSSARY), StageKey.PREPASS),
        official_srt=official_srt(layout),
        fixed_glossary=load_fixed_glossary(),
        fixed_glossary_path=FIXED_GLOSSARY_PATH,
        fixed_glossary_guide_path=FIXED_GLOSSARY_GUIDE_PATH,
        workdir=ctx.workdir,
        output_srt=layout.glossary_checked_srt,
        report=layout.glossary_report,
        briefing_candidate=layout.glossary_briefing_candidate,
        corrected_briefing=layout.glossary_briefing,
        program_instruction=program_rules(
            ctx.config, ctx.state.source
        ).instruction_text(StageKey.GLOSSARY),
        telop_reference=_telop.reference(ctx),
        parent_briefing=parent_briefing(ctx.state),
    )
    tools = ToolSession(
        project_root=layout.root,
        frames=frames_tool(ctx, Role.GLOSSARY, layout.glossary_frames_dir),
        check_srt=SrtCheckTool(reference_srt=refined),
        watch_clip=None,
    )
    outcome = check_glossary(
        inputs, ctx.agents, session_dir=ctx.session_dir(), tools=tools
    )
    logger.success(
        "Glossary check validated: "
        f"subtitles {'changed' if outcome.srt_changed else 'unchanged'}, "
        f"briefing {'corrected' if outcome.briefing_corrected else 'unchanged'}"
    )
    if not outcome.report_written:
        logger.info(
            f"Glossary check report absent (expected at {layout.glossary_report} "
            "only when changes occur)"
        )


STAGE = StageDef(
    key=StageKey.GLOSSARY,
    label="Glossary check",
    weight=2,
    run=_run,
    params=role_params(Role.GLOSSARY),
)
