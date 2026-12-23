"""Telop stage, before the notes: once the dialogue subtitles are final, build
the cards from the scan (waiting for the scan side task, or scanning now
when it did not finish), let the telop agent keep and translate the
worthwhile ones beside the final subtitles and the effective briefing, and
write `.subs/telop.cht.json`, which packaging burns in by each card and
the compose delivery step adds to `video.cht.ass`.

Whether it runs is decided in `stages._telop`. `.work/16_telop/` keeps
`cards.json` (the rules' view, rewritten every run), the session, the
fetched frames and the previews of boards. The deliverable is hand-editable; `grill reset <id> --only
telop` selects again from the kept scan. `grill telop` runs this stage on a
finished or archived project whatever its ledger says, then composes
`video.cht.ass` again; `grill package` burns it in.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from loguru import logger

from grillmaster.core.briefing import Briefing
from grillmaster.core.json_artifact import read_model, write_model
from grillmaster.core.model_spec import Role
from grillmaster.core.srt import read_srt_file
from grillmaster.core.stage_key import SideTaskKey, StageKey
from grillmaster.core.tool_session import PreviewBoardTool, ToolSession
from grillmaster.stages import _telop
from grillmaster.stages._common import frames_tool, program_rules, role_params
from grillmaster.stages.base import StageDef, require
from grillmaster.subtitles.structure import check_aligned
from grillmaster.telop.accents import find_accents
from grillmaster.telop.colour_model import require_model
from grillmaster.telop.errors import TelopError
from grillmaster.telop.ocr import require_packages
from grillmaster.telop.scan import build_cards
from grillmaster.telop.screen import Screen
from grillmaster.telop.select import (
    Offer,
    SelectInputs,
    TelopSubtitles,
    build_select_task,
    to_subtitles,
)

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from grillmaster.config.model import AppConfig
    from grillmaster.config.secrets import Secrets
    from grillmaster.project.layout import ProjectLayout
    from grillmaster.stages.base import StageContext

# A board's small print must stay legible in its preview.
_PREVIEW_SIDE = 1280


def _run(ctx: StageContext) -> str:
    layout = ctx.layout
    transcript = read_srt_file(require(layout.ja_srt, StageKey.TRANSCRIPT))
    subtitles = read_srt_file(require(layout.cht_srt, StageKey.FINALIZE))
    if problems := check_aligned(transcript, subtitles):
        raise TelopError(
            f"{layout.cht_srt} does not pair with {layout.ja_srt} block by block: "
            f"{'; '.join(problems)}"
        )
    briefing = read_model(
        require(layout.effective_briefing(), StageKey.PREPASS), Briefing
    )
    ctx.side_tasks.wait(SideTaskKey.TELOP_SCAN)
    scan = _telop.scan(ctx)
    cards = build_cards(scan, transcript, _telop.cast(briefing))
    offer = Offer.of(cards)
    find_accents(offer.answerable, Screen.of(scan, ctx.ffmpeg, layout.video))
    write_model(layout.telop_cards, cards)
    logger.info(
        f"Telop pre-filter offers {len(offer.answerable)} of {len(cards.cards)} cards "
        f"for selection, {len(offer.staying)} of them texts that stay or come back: "
        f"{layout.telop_cards}"
    )
    result = TelopSubtitles()
    if offer.answerable:
        tools = ToolSession(
            project_root=layout.root,
            frames=frames_tool(ctx, Role.TELOP, layout.telop_frames_dir),
            check_srt=None,
            watch_clip=None,
            preview_board=PreviewBoardTool(
                video=layout.video,
                cards=layout.telop_cards,
                scan=layout.telop_scan,
                dialogue=layout.cht_srt,
                previews_dir=layout.telop_previews_dir,
                max_side=_PREVIEW_SIDE,
            )
            if offer.boards
            else None,
        )
        inputs = SelectInputs(
            offer=offer,
            transcript=transcript,
            subtitles=subtitles,
            briefing=briefing,
            program_instruction=program_rules(
                ctx.config, ctx.state.source
            ).instruction_text(StageKey.TELOP),
        )
        answer = ctx.agents.run(
            build_select_task(inputs, session_dir=ctx.session_dir(), tools=tools)
        )
        result = to_subtitles(
            cards.cards,
            answer.output,
            staying={each.card.id for each in offer.staying},
        )
    write_model(layout.telop_cht_json, result)
    logger.success(f"Selected {len(result.items)} telops: {layout.telop_cht_json}")
    return f"{len(result.items)} telops"


def _outputs(layout: ProjectLayout) -> Sequence[Path]:
    return (layout.telop_cht_json,)


def _preflight(_config: AppConfig, _secrets: Secrets) -> None:
    """The OCR extra and the colour model, before any stage runs: missing one would
    otherwise fail this last stage after the whole translation."""
    require_packages()
    require_model()


STAGE = StageDef(
    key=StageKey.TELOP,
    label="Telop translation",
    weight=2,
    run=_run,
    outputs=_outputs,
    enabled=_telop.enabled,
    applies=_telop.applies,
    preflight=_preflight,
    params=role_params(Role.TELOP),
)
