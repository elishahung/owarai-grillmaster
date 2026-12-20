"""A draft of one board's translations, placed as the render places them, with
notes on what is wrong and whether the translator can change it.

A board can be drawn before the rest is translated since boards are placed
first (`settle.py`); only an earlier board still up could change it.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import TYPE_CHECKING

from grillmaster.subtitles.ass import script
from grillmaster.telop.errors import TelopError
from grillmaster.telop.placement import faded_in
from grillmaster.telop.plates import READABLE, OffPlate
from grillmaster.telop.render import HEADER, draw, place
from grillmaster.telop.scan import VERTICAL_RATIO
from grillmaster.telop.select import TelopSelection, make_validator, to_subtitles

if TYPE_CHECKING:
    from collections.abc import Sequence

    from grillmaster.core.srt import SrtBlock
    from grillmaster.telop.boards import Board
    from grillmaster.telop.placement import Placed
    from grillmaster.telop.screen import Screen
    from grillmaster.telop.select import KeptTelop, TelopSubtitle, TelopSubtitles

# Letters under `READABLE`, and under this share of the height of the text they
# stand for, are worth a shorter translation.
_SQUEEZED = 0.6
_NUMBER = re.compile(r"\d+")
_KANA = re.compile(r"[ぁ-ゖァ-ヺ]")
_LEAVE = "leave it, no wording changes this"
# Told once for the whole board, not entry by entry.
_OF_THE_BOARD = {
    # Does not say how many make a board: entries could be added to reach it.
    OffPlate.ALONE: (
        "Set beside their cards, as a few entries on their own are, which is "
        "fine: {entries}. Split one only when it runs separate items together"
    ),
    OffPlate.CAPTION: (
        "Set beside their cards, as captions much bigger than the board's entries "
        "are, which is fine: {entries}"
    ),
    OffPlate.BOARD: (
        "Set beside their cards although they fit over their text, because most "
        "of the board does not: {entries}. Fix the others"
    ),
}
_OF_AN_ENTRY = {
    OffPlate.ROWS: (
        "its lines do not pair with the rows of the text: give each separate item "
        "its own entry"
    ),
    OffPlate.LONG: "too long for its text: say it shorter",
    OffPlate.MOVING: f"the text moves: {_LEAVE}",
    OffPlate.PICTURE: f"the text is not on a flat plate: {_LEAVE}",
    OffPlate.CHANGES: f"the picture behind the text changes: {_LEAVE}",
    OffPlate.ROOM: f"too close to other text: {_LEAVE}",
    OffPlate.TWICE: (
        "another entry stands for the same row, read twice: keep the better one"
    ),
}


@dataclass(frozen=True, slots=True)
class BoardPreview:
    """The `script` (ASS) drawing a draft of a board, the moment to look `at`
    it (video seconds), and `notes` on it, one line each."""

    at: float
    script: str
    notes: list[str]


def board_of(kept: Sequence[KeptTelop], boards: Sequence[Board]) -> Board:
    """The board a draft is of; raises `TelopError` when its ids are not all
    on one."""
    ids = {entry.id for entry in kept}
    for board in boards:
        if ids and ids <= {card.id for card in board.answerable}:
            return board
    raise TelopError(
        "Pass the entries of one board: ids named on it, all of the same board "
        "(cards of the table are not previewed)."
    )


def preview_board(
    kept: Sequence[KeptTelop],
    board: Board,
    *,
    screen: Screen,
    dialogue: Sequence[SrtBlock],
) -> BoardPreview:
    """Raises `ValidationFailure` like the final answer would."""
    selection = TelopSelection(kept=list(kept))
    make_validator({card.id: len(card.lines) for card in board.answerable})(selection)
    subtitles = to_subtitles(board.cards, selection)
    if not subtitles.items:
        raise TelopError("Every translation reads exactly like its text: none is drawn")
    placed = place(subtitles, dialogue=dialogue, screen=screen, follow=False)
    latest = max(each.card.item.start for each in placed)
    earliest = max(min(each.card.item.end for each in placed), latest)
    return BoardPreview(
        at=faded_in(latest, earliest),
        script=script(HEADER, draw(placed, screen=screen)),
        notes=[*_placement_notes(placed), *_left_in_japanese(subtitles, board)],
    )


def _named(each: Placed) -> str:
    item = each.card.item
    return f'id {item.id} "{item.ja}" -> "{item.zh}"'


def _placement_notes(placed: Sequence[Placed]) -> list[str]:
    notes = [
        note.format(
            entries="; ".join(_named(each) for each in placed if each.off is off)
        )
        for off, note in _OF_THE_BOARD.items()
        if any(each.off is off for each in placed)
    ]
    for each in placed:
        if each.off in _OF_AN_ENTRY:
            how = "not drawn" if each.left_out else "beside its text, not over it"
            notes.append(f"{_named(each)}: {how}; {_OF_AN_ENTRY[each.off]}")
        elif each.plates:
            own = each.card.own
            if any(line.height >= VERTICAL_RATIO * line.width for line in own) and any(
                line.width >= VERTICAL_RATIO * line.height for line in own
            ):
                notes.append(
                    f"{_named(each)}: one translation over a row and a column: give "
                    "each its own entry, on its own lines"
                )
            if lost := _lost_ranks(each.card.item):
                notes.append(
                    f"{_named(each)}: covers the {', '.join(lost)} its text begins "
                    "with: add it to the translation if it is a rank or a count"
                )
            size = min(plate.font_size for plate in each.plates)
            height = min(each.card.lay(line).height for line in each.card.own)
            if size < min(READABLE, _SQUEEZED * height):
                notes.append(
                    f"{_named(each)}: letters of {size} px over a text "
                    f"{height:.0f} px high; a shorter translation would be bigger"
                )
    return notes


def _lost_ranks(item: TelopSubtitle) -> list[str]:
    """The numbers its lines begin with that a translation leaves out: OCR
    reads the rank of a row and its name as one text here and there."""
    said = _NUMBER.findall(unicodedata.normalize("NFKC", item.zh))
    lines = unicodedata.normalize("NFKC", item.ja).split(" / ")
    ranks = [match[0] for line in lines if (match := _NUMBER.match(line.strip()))]
    return [rank for rank in ranks if rank not in said]


def _left_in_japanese(subtitles: TelopSubtitles, board: Board) -> list[str]:
    """The lines with kana no translation stands for (a label copied into
    several cards has one box)."""
    covered = {box for item in subtitles.items for box in item.boxes}
    left = [
        f"[{card.id}.{number}] {line.text}"
        for card in board.answerable
        for number, line in enumerate(card.lines, 1)
        if line.box not in covered and _KANA.search(line.text)
    ]
    return [f"Still in Japanese: {'; '.join(left)}"] if left else []
