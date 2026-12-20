"""A draft of one board's translations, placed as the render places them, with
notes on what is wrong and whether the translator can change it.

A board can be drawn before the rest is translated since many that come up together
are placed first (`settle.py`); only an earlier board still up could change it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from grillmaster.subtitles.ass import script
from grillmaster.telop.errors import TelopError
from grillmaster.telop.placement import faded_in
from grillmaster.telop.render import HEADER, draw, place
from grillmaster.telop.select import TelopSelection, make_validator, to_subtitles

if TYPE_CHECKING:
    from collections.abc import Sequence

    from grillmaster.core.srt import SrtBlock
    from grillmaster.telop.boards import Board
    from grillmaster.telop.placement import Placed
    from grillmaster.telop.screen import Screen
    from grillmaster.telop.select import KeptTelop, TelopSubtitles

_KANA = re.compile(r"[ぁ-ゖァ-ヺ]")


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
    placed = place(subtitles, dialogue=dialogue, screen=screen)
    latest = max(each.card.item.start for each in placed)
    earliest = max(min(each.card.item.end for each in placed), latest)
    return BoardPreview(
        at=faded_in(latest, earliest),
        script=script(HEADER, draw(placed)),
        notes=[*_placement_notes(placed), *_left_in_japanese(subtitles, board)],
    )


def _named(each: Placed) -> str:
    item = each.card.item
    return f'id {item.id} "{item.ja}" -> "{item.zh}"'


def _placement_notes(placed: Sequence[Placed]) -> list[str]:
    notes: list[str] = []
    for each in placed:
        if each.left_out:
            notes.append(
                f"{_named(each)}: not drawn, there is no room for it: say it shorter, "
                "or give each separate item its own entry"
            )
        elif any(note.narrow < 1 for note in each.notes):
            notes.append(
                f"{_named(each)}: squeezed, longer than its text: say it shorter"
            )
    return notes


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
