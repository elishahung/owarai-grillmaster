"""Telop glue shared by the scan side task, the telop stage, the stages that
read the cards (glossary check, proofread, notes) and the delivery steps that
draw the translations (`layer`).

Whether a project gets telops is the most specific explicit choice:
`--telop` / `--no-telop`, then its program's `telop` (series over channel),
then `[features] telop`. `enabled` sees no project, so without a run flag it
stays on while the feature or any program may ask, and `applies` decides once
the program is known (`_common.switch_enabled` / `switch_applies`).
"""

from __future__ import annotations

import shutil
import tempfile
import time
import traceback
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from loguru import logger

from grillmaster.core.briefing import Briefing
from grillmaster.core.fs import slot_lock
from grillmaster.core.json_artifact import load_model, read_model, write_model
from grillmaster.core.srt import read_srt_file
from grillmaster.core.stage_key import SideTaskKey, StageKey
from grillmaster.core.timecode import format_elapsed
from grillmaster.events.progress import track
from grillmaster.media.frames import sample_frames
from grillmaster.stages._common import switch_applies, switch_enabled, switched
from grillmaster.stages.base import require
from grillmaster.telop.errors import TelopError
from grillmaster.telop.ocr import SAMPLE_SIZE, gpu_engine, read_frames
from grillmaster.telop.reference import render_reference
from grillmaster.telop.scan import SAMPLE_FPS, TelopCards, TelopScan, build_cards
from grillmaster.telop.screen import Screen, TelopLayer, screen_texts
from grillmaster.telop.select import TelopSubtitles

if TYPE_CHECKING:
    from collections.abc import Iterator

    from grillmaster.stages.base import StageContext
    from grillmaster.telop.scan import TelopCard

PROGRESS_SCOPE = "telop"


enabled = switch_enabled("telop")
applies = switch_applies("telop")


def scan(ctx: StageContext) -> TelopScan:
    """The OCR of every sampled frame: `scan.json` when it exists, else
    sampled and read now (and written there), once one of the
    `[telop] max_concurrent_scans` slots every grill process shares is free:
    scans past the GPU's memory slow each other down. A scan cut short
    resumes from its saved batches; the whole video is sampled again."""
    layout = ctx.layout
    cached = load_model(layout.telop_scan, TelopScan)
    if cached is not None:
        logger.info(f"Telop scan exists, skipping the OCR: {layout.telop_scan}")
        return cached
    with slot_lock(
        ctx.locks_dir / SideTaskKey.TELOP_SCAN,
        ctx.config.telop.max_concurrent_scans,
        waiting=lambda: _queued(ctx),
    ):
        # A call of its own: its engine, and so its VRAM, is gone before the
        # slot is, also when it fails.
        try:
            return _read_video(ctx)
        except Exception as error:
            _clear_frames(error)
            raise


def _clear_frames(error: BaseException) -> None:
    """Drop the local variables `error`'s tracebacks keep alive, its causes'
    included: the dashboard holds a failed run's error until the user leaves."""
    link: BaseException | None = error
    while link is not None:
        traceback.clear_frames(link.__traceback__)
        link = link.__cause__ or link.__context__


@contextmanager
def _queued(ctx: StageContext) -> Iterator[None]:
    """Shows and logs the wait for a scan slot (the step's `elapsed_s`
    includes it)."""
    logger.info("Every telop scan slot is taken; waiting for one")
    start = time.monotonic()
    with track(ctx.events, PROGRESS_SCOPE, "Waiting for a telop scan slot", None):
        yield
    waited = format_elapsed(time.monotonic() - start)
    logger.info(f"Waited {waited} for a telop scan slot")


def _read_video(ctx: StageContext) -> TelopScan:
    layout = ctx.layout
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


def layer(ctx: StageContext) -> TelopLayer | None:
    """The translated telops a delivery step draws, over the picture as the
    kept scan read it; `None` for a project without any, with `--no-telop`,
    and for a selection that does not load (left out with a warning). Telops
    whose scan is gone fail: they cannot be kept off the rest of the text."""
    layout = ctx.layout
    if ctx.options.telop is False:
        return None
    subtitles = load_model(layout.telop_cht_json, TelopSubtitles)
    if subtitles is None:
        return None
    found = load_model(layout.telop_scan, TelopScan)
    if found is None:
        raise TelopError(
            f"{layout.telop_cht_json} has no scan to place it by "
            f"({layout.telop_scan}): run `grill telop` on the project, or pass "
            "--no-telop"
        )
    screen = Screen(
        screen_texts(found),
        ctx.ffmpeg,
        layout.video,
        plates=switched(ctx, "telop_plates", default=ctx.config.telop.plates),
    )
    return TelopLayer(subtitles, screen)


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
