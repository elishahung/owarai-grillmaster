"""The deliverable folder: its lifetime, its plain-file contents, the burn plan.

The caller fills the folder in a fixed order: plain copies (cover, `info.json`,
reports, inserts) land first so the folder is inspectable while the long
render runs, then the render. `deliverable_dir` builds it under a staging name
and swaps it in only when everything succeeded, so a deliverable is either
complete or the previous one. `PACKAGE_INNER_PATH_RESERVE` is the room its
entries need below the folder (see `project.naming`).
"""

from __future__ import annotations

import json
import shutil
from contextlib import contextmanager
from dataclasses import replace
from typing import TYPE_CHECKING

from loguru import logger
from pydantic import ValidationError

from grillmaster.core.air_date import AIR_DATE_FORMAT
from grillmaster.core.fs import staged_dir
from grillmaster.core.json_artifact import read_model
from grillmaster.core.srt import read_srt_file
from grillmaster.live_chat.layout import ChatLayout
from grillmaster.live_chat.render import chat_placement, write_chat_ass
from grillmaster.live_chat.schema import TranslatedChatLog
from grillmaster.media import probe
from grillmaster.media.errors import MediaError
from grillmaster.notes.annotate import Notes
from grillmaster.notes.render import write_notes_ass
from grillmaster.package.errors import PackageError
from grillmaster.package.inserts import (
    INSERT_OUTPUT_MAX_LENGTH,
    INSERT_SUFFIX_ALLOWANCE,
)
from grillmaster.package.render import BurnPlan, SubtitleLayer
from grillmaster.telop.render import write_telop_ass
from grillmaster.telop.select import TelopSubtitles

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from datetime import date
    from pathlib import Path

    from grillmaster.core.briefing import Briefing, EpisodeInfo
    from grillmaster.media.ffmpeg import FfmpegRunner
    from grillmaster.package.render import FrameCrop

# The deliverable folder is flat. Its fixed entries: the plain burn-in, the
# cover (`extras.cover` copies `cover.png` or `cover.jpg`), `info.json` and
# the agent reports; a remix writes `1.mp4`, `2.mp4`, ... instead of the
# video. `config` reserves these stems (and all-digit ones) so an insert
# output can never collide with them.
VIDEO_FILE_NAME = "video.mp4"
INFO_FILE_NAME = "info.json"
REFINE_REPORT_NAME = "refine.md"
GLOSSARY_REPORT_NAME = "glossary_check.md"
PROOFREAD_REPORT_NAME = "proofread.md"
FIXED_ENTRY_NAMES = (
    VIDEO_FILE_NAME,
    "cover.png",
    "cover.jpg",
    INFO_FILE_NAME,
    REFINE_REPORT_NAME,
    GLOSSARY_REPORT_NAME,
    PROOFREAD_REPORT_NAME,
)
# Remix parts are numbered from 1; no realistic show reaches 100 parts.
_LONGEST_REMIX_PART = "99.mp4"
# Room kept inside the deliverable folder for its own entries (inserts
# included), counting the leading separator; `project.naming` adds the
# staging name on top.
PACKAGE_INNER_PATH_RESERVE = 1 + max(
    *(len(name) for name in FIXED_ENTRY_NAMES),
    len(_LONGEST_REMIX_PART),
    INSERT_OUTPUT_MAX_LENGTH + INSERT_SUFFIX_ALLOWANCE,
)


def require_inputs(*paths: Path) -> None:
    """Fail before creating anything when a render input is missing."""
    for path in paths:
        if not path.is_file():
            raise PackageError(f"Cannot package without {path}")


@contextmanager
def deliverable_dir(destination: Path) -> Iterator[Path]:
    """An empty staging folder that becomes `destination` when the body
    succeeds (`core.fs.staged_dir`): a deliverable is either complete or the
    previous one."""
    with staged_dir(destination) as staging:
        yield staging


def deliverable_titles(
    episode: EpisodeInfo, *, nickname: str | None, aired: date | None
) -> list[dict[str, str]]:
    """The title candidates, the full translation then the project (none
    without one): each kind, content and full deliverable title
    `<program>:<content> <YYMMDD>`, led by `nickname` when the program has
    one (so a nickname edit needs no agent run); an undated deliverable
    drops the date."""
    program = nickname or episode.program
    date_part = "" if aired is None else f" {aired:{AIR_DATE_FORMAT}}"
    candidates = [("完整翻譯", episode.title), ("企劃", episode.project)]
    return [
        {"kind": kind, "title": f"{program}:{content}{date_part}", "content": content}
        for kind, content in candidates
        if content is not None
    ]


def write_info(
    target_dir: Path,
    briefing: Briefing,
    *,
    nickname: str | None,
    aired: date | None,
) -> Path:
    """Write `info.json` in the order a human copies from it: the title
    candidates, the episode listing (the full translated description), then
    the briefing in its prompt view (term lists as objects)."""
    info: dict[str, object] = {
        "titles": deliverable_titles(briefing.episode, nickname=nickname, aired=aired),
        "episode": briefing.episode.model_dump(),
        **briefing.prompt_dict(),
    }
    target = target_dir / INFO_FILE_NAME
    target.write_text(json.dumps(info, ensure_ascii=False, indent=4), encoding="utf-8")
    logger.info(f"Wrote package artifact: {target}")
    return target


def copy_reports(target_dir: Path, reports: Mapping[str, Path]) -> list[Path]:
    """Copy each existing report (`{target name: source}`); absent ones are
    skipped."""
    copies: list[Path] = []
    for name, source in reports.items():
        if not source.is_file():
            continue
        target = target_dir / name
        shutil.copy2(source, target)
        logger.info(f"Copied package artifact: {source} -> {target}")
        copies.append(target)
    return copies


def build_burn_plan(
    runner: FfmpegRunner,
    *,
    video: Path,
    dialogue: Path,
    chat: Path,
    chat_ass: Path,
    layout: ChatLayout,
    crop: FrameCrop | None = None,
) -> BurnPlan:
    """The burn plan: the dialogue, under a chat panel when there is one,
    output at `crop` when given.

    With a translated `chat` and a layout other than `NONE`, the panel is
    rendered to `chat_ass` (at package time, so a layout change only needs a
    re-package) and the picture and dialogue are placed per the layout.
    Otherwise — or when the panel cannot be rendered, with a warning — the
    dialogue burns alone on the full frame. A crop cannot go with a layout
    that shrinks the picture (`PackageError`).
    """
    if layout is ChatLayout.NONE or not chat.exists():
        return BurnPlan.dialogue(dialogue, crop)
    placement = chat_placement(layout)
    try:
        write_chat_ass(
            read_model(chat, TranslatedChatLog),
            probe.duration(runner, video),
            chat_ass,
            layout,
        )
    except (OSError, UnicodeDecodeError, ValidationError, MediaError) as error:
        logger.warning(f"Chat panel skipped ({chat}): {error}")
        return BurnPlan.dialogue(dialogue, crop)
    if crop is not None and placement.picture is not None:
        raise PackageError(
            f"a {crop} crop cannot go with the {layout} chat layout, which "
            "shrinks the picture; pass --chat-layout overlay or none"
        )
    logger.info(f"Rendered {layout} chat panel: {chat_ass}")
    return BurnPlan(
        SubtitleLayer(dialogue),
        under=(SubtitleLayer(chat_ass),),
        picture=placement.picture,
        dialogue_margins=placement.dialogue,
        crop=crop,
    )


def with_telops(
    plan: BurnPlan, telop: Path, telop_ass: Path, dialogue_srt: Path
) -> BurnPlan:
    """`plan` with the translated telops, when `telop` exists: rendered to
    `telop_ass` inside the (possibly shrunk) picture, kept off the dialogue
    (`dialogue_srt`) where it is set, and burned under it, which stays the
    top layer. Ones that cannot be rendered are left out with a warning."""
    if not telop.exists():
        return plan
    try:
        write_telop_ass(
            read_model(telop, TelopSubtitles),
            telop_ass,
            plan.picture_on_canvas,
            dialogue=read_srt_file(dialogue_srt),
            margins=plan.dialogue_margins,
            clear_covered=plan.crop is not None,
        )
    # A malformed SRT raises ValueError, as does an invalid selection
    # (pydantic's ValidationError is one).
    except (OSError, UnicodeDecodeError, ValueError) as error:
        logger.warning(f"Telops skipped ({telop}): {error}")
        return plan
    logger.info(f"Rendered telops: {telop_ass}")
    return replace(plan, under=(*plan.under, SubtitleLayer(telop_ass)))


def with_notes(plan: BurnPlan, notes: Path, notes_ass: Path) -> BurnPlan:
    """`plan` with the notes, when `notes` exists: rendered to `notes_ass`
    at the top of the (possibly shrunk) picture and burned under the
    dialogue. Notes that cannot be rendered are left out with a warning."""
    if not notes.exists():
        return plan
    try:
        # Fixed at the top of what is seen, even when a crop zooms past it.
        write_notes_ass(
            read_model(notes, Notes), notes_ass, plan.picture_on_canvas.visible
        )
    except (OSError, UnicodeDecodeError, ValueError) as error:
        logger.warning(f"Notes skipped ({notes}): {error}")
        return plan
    logger.info(f"Rendered notes: {notes_ass}")
    return replace(plan, under=(*plan.under, SubtitleLayer(notes_ass)))
