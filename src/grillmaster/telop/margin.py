"""Small notes: a translation set small against its own text, where there is no room
for one beside the card (owner, 2026-12-21). It reads as a gloss on the card and leaves
the artwork as it is.

There is one way to set them: under the text (right of a column, where Japanese has its
glosses), else above it, unless it is one of a list, whose notes are all on one side;
and where there is no room over its lower edge, as little as it takes to hide no other
text. Those that come up together are one size, less than half as high as their texts,
and level with their left, middle or right as the column these stand in is (`align.py`).
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from statistics import median
from typing import TYPE_CHECKING

from grillmaster.subtitles.ass import text_width
from grillmaster.telop.align import alignment, in_list
from grillmaster.telop.geometry import Rect, span
from grillmaster.telop.placement import CLEAR, set_upright
from grillmaster.telop.scan import set_vertically

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from grillmaster.telop.align import Align
    from grillmaster.telop.placement import Card

# The size of a note's letters against those of its text, and the least and the most
# it is (px on a 1080 high picture): smaller is not read, bigger outshouts the card.
_SHARE = 0.42
_LEAST, _MOST = 26, 34
# Letters are set down to this much narrower to keep to the width of their text.
_NARROWEST = 0.75
# From one row of a note to the next, in the size of its letters.
_ROW_HEIGHT = 1.15
# How much of its height a note may be over its text: so little is the margin of the
# box read for it, and as good as off it; then, with no room above either, step by step.
# Its letters, not its row, are against the box: off the margin a text has in it they
# looked apart from their text (owner, 2026-12-21).
_OFF = (0.0, 0.25)
_OVER = (0.5, 0.75, 1.0, 1.25)


@dataclass(frozen=True, slots=True)
class Note:
    """One `line` of a translation in `box`, its letters `size` high and `narrow`
    times as wide as they are; a column when it is `vertical`."""

    box: Rect
    line: str
    size: int
    narrow: float
    vertical: bool = False


def note_size(cards: Sequence[Card]) -> int:
    """One size for the notes of all the `cards` that come up together."""
    letters = median(card.letters for card in cards)
    return round(min(max(_SHARE * letters, _LEAST), _MOST))


def note_align(cards: Sequence[Card], texts: Sequence[Sequence[Rect]]) -> Align:
    """The side of their texts the notes of the `cards` are level with, as most of
    these are with the other `texts` up with each."""
    found = Counter(
        alignment(
            [_lay(card, own) for own in card.own],
            [_lay(card, text) for text in (*card.own, *up)],
        )
        for card, up in zip(cards, texts, strict=True)
    )
    ((most, _),) = found.most_common(1)
    return most


def notes_on(
    card: Card,
    size: int,
    align: Align,
    *,
    view: Rect,
    texts: Sequence[Rect],
    taken: Sequence[Rect],
) -> list[Note] | None:
    """The notes for the lines of a `card`, each by the text it stands for; `None` when
    one would be out of the `view`, or hide one of the other `texts` or of what is
    `taken`."""
    own = [_lay(card, text) for text in card.own]
    lines = [set_upright(line) if _turned(card) else line for line in card.lines]
    if len(lines) > len(own):
        lines = ["\u3000".join(lines)]
    # The last line stands for all the rows that are left.
    own = [*own[: len(lines) - 1], span(own[len(lines) - 1 :])]
    inside = _lay(card, view)
    blocked = [_lay(card, text) for text in texts]
    before = [_lay(card, box) for box in taken]
    notes: list[Note] = []
    for line, text in zip(lines, own, strict=True):
        width, height = text_width(line, size), size * _ROW_HEIGHT
        narrow = min(1.0, max(text.width / width, _NARROWEST))
        width *= narrow
        level = align.of(text) - align.value * width
        x0 = max(min(level, inside.x1 - width), inside.x0)
        others = [*blocked, *(each for each in own if each is not text)]
        rect = next(
            (
                spot
                for y0 in _tops(text, height, others)
                if (spot := Rect(x0, y0, x0 + width, y0 + height)).within(inside)
                == spot
                and not any(spot.collides(each, CLEAR) for each in others)
                and not any(spot.overlap(box) for box in before)
            ),
            None,
        )
        if rect is None:
            return None
        before.append(rect)
        notes.append(Note(_lay(card, rect), line, size, narrow, vertical=_turned(card)))
    return notes


def _tops(text: Rect, height: float, others: Sequence[Rect]) -> Iterator[float]:
    """Where a note as high as `height` may begin, the best place first."""
    room = height * (1 - 1 / _ROW_HEIGHT) / 2  # in its row, over and under its letters
    under, above = text.y1 - room, text.y0 - height + room
    for over in _OFF:
        yield under - over * height
    # In a list the one note over its row would be out of line, and read as the last
    # row's.
    if not in_list(text, others):
        for over in _OFF:
            yield above + over * height
    for over in _OVER:
        yield under - over * height


def _turned(card: Card) -> bool:
    """Whether the notes of a `card` are columns: as its own text is, whatever else
    was read with it (a column grouped with wide names beside it)."""
    return set_vertically(card.item.boxes)


def _lay(card: Card, rect: Rect) -> Rect:
    """A `rect` as a row of text has it: what is right of a column is under it; and
    back."""
    return rect.transposed if _turned(card) else rect
