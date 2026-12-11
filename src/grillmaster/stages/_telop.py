"""Telop glue shared by the scan side task, the telop stage and the stages
that read the cards (glossary check, proofread, notes).

Whether a project gets telops is the most specific explicit choice:
`--telop` / `--no-telop`, then its program's `telop` (series over channel),
then `[features] telop`. `enabled` sees no project, so without a run flag it
stays on while the feature or any program may ask, and `applies` decides once
the program is known (`_common.switch_enabled` / `switch_applies`).
"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from loguru import logger

from grillmaster.core.briefing import Briefing
from grillmaster.core.json_artifact import load_model, read_model, write_model
from grillmaster.core.srt import read_srt_file
from grillmaster.core.stage_key import SideTaskKey, StageKey
from grillmaster.events.progress import track
from grillmaster.media.frames import sample_frames
from grillmaster.stages._common import switch_applies, switch_enabled
from grillmaster.stages.base import require
from grillmaster.telop.errors import TelopError
from grillmaster.telop.ocr import SAMPLE_SIZE, gpu_engine, read_frames
from grillmaster.telop.reference import render_reference
from grillmaster.telop.scan import SAMPLE_FPS, TelopCards, TelopScan, build_cards

if TYPE_CHECKING:
    from grillmaster.stages.base import StageContext
    from grillmaster.telop.scan import TelopCard

PROGRESS_SCOPE = "telop"


enabled = switch_enabled("telop")
applies = switch_applies("telop")


def scan(ctx: StageContext) -> TelopScan:
    """The OCR of every sampled frame: `scan.json` when it exists, else
    sampled and read now (and written there). A scan cut short resumes from
    its saved batches; the whole video is sampled again."""
    layout = ctx.layout
    cached = load_model(layout.telop_scan, TelopScan)
    if cached is not None:
        logger.info(f"Telop scan exists, skipping the OCR: {layout.telop_scan}")
        return cached
    # The engine first: a missing extra or GPU fails before the sampling.
    engine = gpu_engine()
    video = require(layout.video, StageKey.COMBINE)
    # A local scratch directory: about a gigabyte of stills, read once, and
    # the project may sit on a network share (`grill telop` on an archive).
    with tempfile.TemporaryDirectory(
        prefix="grill-telop-", ignore_cleanup_errors=True
    ) as samples:
        frames = sample_frames(
            ctx.ffmpeg, video, Path(samples), fps=SAMPLE_FPS, size=SAMPLE_SIZE
        )
        with track(ctx.events, PROGRESS_SCOPE, "Telop OCR", len(frames)) as advance:
            result = read_frames(
                engine, frames, layout.telop_scan_batch, advance=advance
            )
    write_model(layout.telop_scan, result)
    if layout.telop_scan_batches.exists():
        shutil.rmtree(layout.telop_scan_batches)
    return result


def reference(ctx: StageContext) -> str | None:
    """The on-screen text table for a pass over the dialogue subtitles, once
    the scan side task has finished; `None` when the project has no telops."""
    cards = offered_cards(ctx)
    return None if cards is None else render_reference(cards)


def offered_cards(ctx: StageContext) -> list[TelopCard] | None:
    """The cards a pass over the dialogue subtitles sees (`TelopCards.offered`)
    once the scan side task has finished; `None` when the project has no
    telops. A project with telops and no scan fails here: going on without
    the cards would complete the pass on a different input."""
    if not applies(ctx):
        return None
    cards = kept_cards(ctx)
    if cards is None:
        why = (
            "failed (its error is logged above)"
            if ctx.options.complete_run
            else "does not run in a --break-after run (run without it, or --no-telop)"
        )
        raise TelopError(
            f"No telop scan at {ctx.layout.telop_scan}: "
            f"the {SideTaskKey.TELOP_SCAN} side task {why}"
        )
    return cards.offered


def kept_cards(ctx: StageContext) -> TelopCards | None:
    """Every card of the kept scan, once the scan side task has finished;
    `None` without one (no OCR runs for a reader of the cards)."""
    ctx.side_tasks.wait(SideTaskKey.TELOP_SCAN)
    layout = ctx.layout
    found = load_model(layout.telop_scan, TelopScan)
    if found is None:
        return None
    transcript = read_srt_file(require(layout.ja_srt, StageKey.TRANSCRIPT))
    briefing = read_model(
        require(layout.effective_briefing(), StageKey.PREPASS), Briefing
    )
    return build_cards(found, transcript, cast(briefing))


def cast(briefing: Briefing) -> list[str]:
    """The cast's names as cards may write them, for `build_cards`: each
    `name_jp` and every proper noun rendered as a cast member's `name_zh`
    (a variant kanji, 山﨑 for 山崎; a short form renders as itself, so it
    stays out)."""
    full = {character.name_zh for character in briefing.characters}
    return [
        *(character.name_jp for character in briefing.characters),
        *(term.source for term in briefing.proper_nouns if term.target in full),
    ]
