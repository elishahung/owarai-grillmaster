"""Boards: cards that come up together, shown to the selector as one screen.

A ranking, a schedule, a relation chart or a list reaches the selector as
dozens of cards (cells that do not touch) or as one card of many rows; row by
row in a table it could not tell that they are one thing, nor that names among
them are recurring text it was never offered. A board shows everything that
came up at one moment, laid out as on screen, and each piece is named by its
card and line, so the selector can translate a board entry by entry.

What belongs together is told by the moment alone: forms, charts and timelines
share no layout (aligned rows alone missed half of the dense screens
translated so far, 2026-12-20). A camera cut to a set full of signs makes a
board too; the selector drops it as it drops scene text.

`settle.py` finds boards again among the translations that were kept, by the
same moments (`together`, with their ends), to draw each as a whole.
"""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from typing import TYPE_CHECKING

from grillmaster.telop.accents import marked
from grillmaster.telop.scan import CardKind, bounds, has_japanese, in_line

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence

    from grillmaster.telop.scan import Box, TelopCard, TelopCards

# Cards coming up within this of the first one are on one board.
_TOGETHER_S = 1.5
# A board has at least this many different Japanese lines, and half as many on
# offered cards (docs/reports/2026-12-20_telop-hiding-untranslated-text.md).
_LINES = 6
# A recurring card up longer than this after the rest of its board left is a
# corner title that came up with it: translated, it would stay up over minutes
# (the owner's reason for never offering recurring cards by themselves).
_STAYS_S = 5.0
# A card of up to this many lines is one cell (a group name over a name); the
# lines of a bigger one are cells of their own.
_CELL_LINES = 3


@dataclass(frozen=True, slots=True)
class Board:
    """`cards` in time order: the offered ones, the recurring ones with
    Japanese text (a board's heading, names seen all episode), and those
    without any (scores, ranks). The last, and a recurring card that stays up
    after the board (a corner title), are only there to be read."""

    cards: list[TelopCard]

    @property
    def start(self) -> float:
        return min(card.start for card in self.cards)

    @property
    def end(self) -> float:
        """When the last of the cards that are not recurring leaves."""
        return max(card.end for card in _fresh(self.cards))

    @property
    def answerable(self) -> list[TelopCard]:
        """The cards a translation may name: those that leave with the board."""
        latest = self.end + _STAYS_S
        return [
            card
            for card in self.cards
            if has_japanese(card.text)
            and (card.kind is not CardKind.RECURRING or card.end <= latest)
        ]


def together(
    starts: Sequence[float],
    enough: Callable[[range], bool],
    *,
    ends: Sequence[float] | None = None,
) -> list[range]:
    """The runs of things coming up together, by index into their `starts`
    (in order), that are `enough` to be a board; none is on two. With their `ends`, a
    run stops where its first one has left: what comes up then is the next scene's."""
    runs: list[range] = []
    first = 0
    while first < len(starts):
        last = starts[first] + _TOGETHER_S
        if ends is not None:
            last = min(last, ends[first])
        run = range(first, bisect_right(starts, last))
        if enough(run):
            runs.append(run)
            first = run.stop
        else:
            first += 1
    return runs


def find_boards(cards: TelopCards) -> list[Board]:
    ordered = sorted(cards.cards, key=lambda card: card.start)

    def enough(run: range) -> bool:
        group = [ordered[n] for n in run]
        return (
            len(_japanese_boxes(group)) >= _LINES
            and 2 * len(_japanese_boxes(_fresh(group))) >= _LINES
        )

    return [
        Board([ordered[n] for n in run])
        for run in together([card.start for card in ordered], enough)
    ]


def _fresh(cards: Iterable[TelopCard]) -> list[TelopCard]:
    return [card for card in cards if card.kind is not CardKind.RECURRING]


def _japanese_boxes(cards: Iterable[TelopCard]) -> set[Box]:
    """A line copied into several cards (a label) counts once."""
    return {
        line.box for card in cards for line in card.lines if has_japanese(line.text)
    }


@dataclass(frozen=True, slots=True)
class _Cell:
    box: Box
    text: str


def _cells(board: Board) -> list[_Cell]:
    copied = {line.box for card in _fresh(board.cards) for line in card.lines}
    answerable = {card.id for card in board.answerable}
    cells: list[_Cell] = []
    for card in board.cards:
        recurring = card.kind is CardKind.RECURRING
        lines: list[_Cell] = []
        for number, line in enumerate(card.lines, 1):
            if recurring and line.box in copied:
                continue  # Already in the card it labels.
            marks = ("*" if recurring else "") + ('"' if line.echoes_speech else "")
            name = f"[{card.id}.{number}{marks}] " if card.id in answerable else ""
            lines.append(_Cell(line.box, f"{name}{marked(line)}"))
        if len(lines) > _CELL_LINES:
            cells += lines
        elif lines:
            text = " / ".join(line.text for line in lines)
            vertical = " (vertical)" if card.vertical else ""
            cells.append(_Cell(bounds([line.box for line in lines]), text + vertical))
    return cells


def render_board(board: Board) -> str:
    """The board's cells row by row, top to bottom, ` | ` between the cells of
    a row, left to right; a line is named `card.line`, marked `*` when its
    text is up for long over the episode and `"` when the speech says it."""
    rows: list[list[_Cell]] = []
    for cell in sorted(_cells(board), key=lambda cell: cell.box[1] + cell.box[3]):
        if rows and in_line(rows[-1][0].box, cell.box):
            rows[-1].append(cell)
        else:
            rows.append([cell])
    body = "\n".join(
        " | ".join(cell.text for cell in sorted(row, key=lambda cell: cell.box[0]))
        for row in rows
    )
    return f"### {board.start:.1f}-{board.end:.1f}\n{body}"
