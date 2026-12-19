"""A translation set on its card's own lines, over the plate they are on.

On a full board (a ranking, a schedule, an order list) no spot beside a card
is free: the rows sit closer than a line of translation is high. There the
translation takes the place of the text it translates, each of its lines on
the row or rows it stands for, over a box in the plate's own colour, so the
board reads as one set in Chinese (owner's call, 2026-12-20; opaque dark
boxes were tried on 2026-10-27 and withdrawn).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from itertools import pairwise
from typing import TYPE_CHECKING

from grillmaster.subtitles.ass import LineBreaks, text_width
from grillmaster.telop.geometry import Rect, span

if TYPE_CHECKING:
    from collections.abc import Sequence

    from grillmaster.telop.ground import Ground

# Character sizes tried, biggest first, from `_LIKE` of the size of the text
# stood for (at least `_USUAL`), so a big plate does not end up near empty.
_BIGGEST, _USUAL, _SMALLEST = 72, 42, 22
_LIKE = 0.8
_ROW_HEIGHT = 1.15
# The box reaches this far past the text it stands for (its outline) and may
# be this much taller when the translation needs two rows.
_PAD = 4
_TALLER = 16
# How much wider than the text it stands for the box may be, least first; a
# wider one is taken only for text too small (under `READABLE`) otherwise.
_WIDER = (1.0, 1.25, 1.5)
READABLE = 32
# Share of another text (of the smaller of the two) a box may cover.
_COVERS = 0.15
# Share of an entry's box its rows fill: less is a sparse block (a table's
# column of cells, a form's label and answer), whose box would hide what is
# between them. Rows of one box each that start within `_FLUSH` of their height
# of the entry's left edge are a paragraph: right of a short one is its plate.
_FILLED = 0.6
_FLUSH = 0.5
# Rows of the card an entry may take, every entry as many: one line for a
# whole list, or for a heading with its notes, names no row of it.
_ROWS = 3
# Rows go on one entry only when the gaps between entries are this many times
# the gaps inside them, and `_PAD` more: in evenly spaced rows nothing tells
# which translation line stands for which.
_APART = 1.5


class OffPlate(Enum):
    """Why a translation is not set on its card's own lines."""

    # Too little comes up with it to be a board.
    ALONE = "alone"
    # It is a caption up with a board, much bigger than its entries.
    CAPTION = "caption"
    # It could be, but less than half of its board can.
    BOARD = "board"
    # The card is vertical or its lines move.
    MOVING = "moving"
    # The text stands on the picture, not on a flat plate.
    PICTURE = "picture"
    # Another reading of the same row has its translation there.
    TWICE = "twice"
    # Its lines do not pair with the card's rows (`rows_for`).
    ROWS = "rows"
    # It is too long; a shorter one fits.
    LONG = "long"
    # Not even one letter fits without covering another text.
    ROOM = "room"


@dataclass(frozen=True, slots=True)
class Plate:
    """One box to draw in the colours of its `ground`, and the rows of text
    centred on it."""

    box: Rect
    ground: Ground
    rows: tuple[str, ...]
    font_size: int


def set_on_plates(
    entries: Sequence[tuple[str, Rect, Ground]],
    *,
    like: float,
    texts: Sequence[Rect],
    view: Rect,
) -> list[Plate] | OffPlate:
    """Each entry's translation on the box of the text it stands for, set
    about as big as that text's characters (`like`); the reason when one does
    not fit without covering one of the other `texts`."""
    biggest = round(min(max(_LIKE * like, _USUAL), _BIGGEST))
    plates: list[Plate] = []
    for line, entry, ground in entries:
        others = [*texts, *(plate.box for plate in plates)]
        fitted = _fitted(line, entry, view, others, biggest)
        if fitted is None:
            shortest = _fitted("\u5b57", entry, view, others, biggest)
            return OffPlate.LONG if shortest else OffPlate.ROOM
        box, rows, size = fitted
        plates.append(Plate(box, ground, rows, size))
    return plates


def rows_for(lines: Sequence[str], own: Sequence[Rect]) -> list[Rect] | None:
    """The box each of a translation's `lines` stands for among the card
    lines `own` it translates, top to bottom: one per row, rows nearest each
    other together (a group name over a name); `None` when they cannot be
    told apart."""
    count = len(lines)
    rows: list[list[Rect]] = []
    for rect in sorted(own, key=lambda rect: rect.y0):
        if rows:
            row = span(rows[-1])
            shared = min(rect.y1, row.y1) - max(rect.y0, row.y0)
            if shared > 0.5 * min(rect.height, row.height):
                rows[-1].append(rect)
                continue
        rows.append([rect])
    if len(rows) < count:
        return None
    gaps = [span(below).y0 - span(above).y1 for above, below in pairwise(rows)]
    widest = sorted(range(len(gaps)), key=gaps.__getitem__, reverse=True)
    between, within = widest[: count - 1], widest[count - 1 :]
    if (
        between
        and within
        and gaps[between[-1]] <= _APART * max(0.0, gaps[within[0]]) + _PAD
    ):
        return None
    cuts = [0, *sorted(n + 1 for n in between), len(rows)]
    entries: list[Rect] = []
    sizes = {end - start for start, end in pairwise(cuts)}
    if len(sizes) > 1 or max(sizes) > _ROWS:
        return None
    for start, end in pairwise(cuts):
        group = rows[start:end]
        entry = span([rect for row in group for rect in row])
        flush = all(
            len(row) == 1 and row[0].x0 - entry.x0 <= _FLUSH * row[0].height
            for row in group
        )
        filled = sum(
            entry.width * row[0].height if flush else sum(rect.area for rect in row)
            for row in group
        )
        if filled < _FILLED * entry.area:
            return None
        entries.append(entry)
    return entries


def _fitted(
    line: str, entry: Rect, view: Rect, texts: Sequence[Rect], biggest: int
) -> tuple[Rect, tuple[str, ...], int] | None:
    """The box over `entry`, and `line` broken into rows at the biggest size
    up to `biggest` that fits it."""
    if not view.hides(entry, 0.98):  # off the picture (a package crop)
        return None
    best: tuple[Rect, tuple[str, ...], int] | None = None
    tall = entry.height + _TALLER
    for wider in _WIDER:
        room = wider * entry.width + 2 * _PAD
        smallest = best[2] + 1 if best else _SMALLEST
        for size in range(biggest, smallest - 1, -2):
            rows = LineBreaks(size, uneven=0.3).broken([line], room)
            width = max(text_width(row, size) for row in rows)
            height = len(rows) * size * _ROW_HEIGHT
            if width > room or height > tall:
                continue
            box = _over(entry, width, height, view)
            if any(_covers(box, text, entry) for text in texts):
                continue
            best = (box, rows, size)
            break
        if best is not None and best[2] >= READABLE:
            break
    return best


def _covers(box: Rect, text: Rect, entry: Rect) -> bool:
    """Whether a `box` over `entry` covers another `text`. What `entry` itself
    overlaps does not count: the boxes read for tight rows run into each
    other."""
    smaller = min(box.area, text.area)
    covered = box.overlap(text) - entry.overlap(text)
    return smaller > 0 and covered >= _COVERS * smaller


def _over(entry: Rect, width: float, height: float, view: Rect) -> Rect:
    """The box covering `entry` with room for a text of `width` by `height`
    in its middle, inside `view`."""
    covered = entry.grown(_PAD)
    middle_x, middle_y = (entry.x0 + entry.x1) / 2, (entry.y0 + entry.y1) / 2
    half_x = max(covered.width, width + 2 * _PAD) / 2
    half_y = max(covered.height, height) / 2
    return Rect(
        max(middle_x - half_x, view.x0),
        max(middle_y - half_y, view.y0),
        min(middle_x + half_x, view.x1),
        min(middle_y + half_y, view.y1),
    )
