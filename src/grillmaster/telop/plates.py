"""A translation set on its card's own lines, over the plate they are on.

On a full board (a ranking, a schedule, an order list) no spot beside a card
is free: the rows sit closer than a line of translation is high. There the
translation takes the place of the text it translates, each of its lines on
the row or rows it stands for, over a box in the plate's own colour, so the
board reads as one set in Chinese (owner's call, 2026-12-20; opaque dark
boxes were tried on 2026-10-27 and withdrawn).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from enum import Enum
from itertools import pairwise
from typing import TYPE_CHECKING

from grillmaster.subtitles.ass import LineBreaks, text_width
from grillmaster.telop.align import Align
from grillmaster.telop.geometry import Rect, span

if TYPE_CHECKING:
    from collections.abc import Sequence

    from grillmaster.telop.ground import Ground

# Character sizes tried, biggest first, from `_LIKE` of the size of the text
# stood for (at least `_USUAL`). No upper cap: it left big rows near empty.
_USUAL, _SMALLEST = 42, 22
_LIKE = 0.8
ROW_HEIGHT = 1.15
# The box reaches this far past the text it stands for (its outline) and may
# be this much taller when the translation needs two rows.
PAD = 4
_TALLER = 16
# How much wider than the text it stands for the box may be, least first; a
# wider one is taken only for text too small (under `READABLE`) otherwise.
_WIDER = (1.0, 1.25, 1.5)
READABLE = 32
# Letters are set down to this much narrower, as broadcast captions are, before
# they are set smaller.
_NARROWEST = 0.75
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
# the gaps inside them, and `PAD` more: in evenly spaced rows nothing tells
# which translation line stands for which.
_APART = 1.5


ANYWHERE = Rect(-math.inf, -math.inf, math.inf, math.inf)


class OffPlate(Enum):
    """Why a translation is not set on its card's own lines."""

    # Too little comes up with it to be a board.
    ALONE = "alone"
    # It is a caption up with a board, much bigger than its entries.
    CAPTION = "caption"
    # It could be, but less than half of its board can.
    BOARD = "board"
    # Its lines move.
    MOVING = "moving"
    # The text stands on the picture, not on a flat plate.
    PICTURE = "picture"
    # What it stands on changes while it is there.
    CHANGES = "changes"
    # Another reading of the same row has its translation there.
    TWICE = "twice"
    # Its lines do not pair with the card's rows (`rows_for`).
    ROWS = "rows"
    # It is too long; a shorter one fits.
    LONG = "long"
    # Not even one letter fits without covering another text.
    ROOM = "room"


@dataclass(frozen=True, slots=True)
class Entry:
    """A `line` of a translation and the `text` it stands for on the picture:
    how many `rows` that has, how high its characters are, what it is set on,
    and the `cell` around it that a box over it may fill. Its letters are at
    most `most`, when that is given, and level with the text on the side
    `align`."""

    line: str
    text: Rect
    rows: int
    height: float
    ground: Ground
    cell: Rect
    most: float = math.inf
    align: Align = Align.MIDDLE
    # What the box never goes past: the texts beside it left as they are.
    limit: Rect = ANYWHERE

    @property
    def biggest(self) -> int:
        """The size its letters are tried at first."""
        return round(min(max(_LIKE * self.height, _USUAL), self.most))


@dataclass(frozen=True, slots=True)
class Plate:
    """One box to draw in the colours of its `ground`, and the rows of text
    set to its side `align`, their letters `narrow` times as wide as they
    are. The rows of a `vertical` one are columns, right to left, its left side
    the top."""

    box: Rect
    ground: Ground
    rows: tuple[str, ...]
    font_size: int
    narrow: float
    align: Align
    vertical: bool = False

    @property
    def stood_up(self) -> Plate:
        """A plate set on `laid_down` texts, where they are."""
        return replace(self, box=self.box.stood_up, vertical=True)


def widest_box(text: Rect) -> Rect:
    """The most a box over `text` may take up, level with either side of it."""
    aside = (_WIDER[-1] - 1) * text.width + PAD
    above = _TALLER / 2 + PAD
    return Rect(text.x0 - aside, text.y0 - above, text.x1 + aside, text.y1 + above)


def set_on_plates(
    entries: Sequence[Entry],
    *,
    texts: Sequence[Rect],
    view: Rect,
    kept: Sequence[Rect] = (),
) -> list[Plate] | OffPlate:
    """Each entry on the box of the text it stands for, its letters about as
    big as that text's; the reason when one does not fit without covering one
    of the other `texts` or touching a `kept` one, which is left as it is right
    beside them."""
    plates: list[Plate] = []
    for n, entry in enumerate(entries):
        # Off the card's other rows when it can be. A label right above a name
        # cannot: the boxes are drawn under all letters, so it is enough that
        # its letters are no higher than those it stands for.
        rows = [
            *(plate.box for plate in plates),
            *(other.text for other in entries[n + 1 :]),
        ]
        as_high = min(entry.biggest, max(round(entry.height), _SMALLEST))
        # In the middle when there is no room on the side its text is level with.
        for side in dict.fromkeys((entry.align, Align.MIDDLE)):
            way = replace(entry, align=side)
            fitted = _fitted(
                way, view, [*texts, *rows], kept, entry.biggest
            ) or _fitted(way, view, texts, kept, as_high)
            if fitted is not None:
                break
        else:
            short = replace(entry, align=Align.MIDDLE, line="\u5b57")
            shortest = _fitted(short, view, texts, kept, _SMALLEST)
            return OffPlate.LONG if shortest else OffPlate.ROOM
        plates.append(fitted)
    return plates


def rows_for(
    lines: Sequence[str], own: Sequence[Rect]
) -> list[list[list[Rect]]] | None:
    """The rows each of a translation's `lines` stands for among the card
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
        and gaps[between[-1]] <= _APART * max(0.0, gaps[within[0]]) + PAD
    ):
        return None
    cuts = [0, *sorted(n + 1 for n in between), len(rows)]
    entries: list[list[list[Rect]]] = []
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
        entries.append(group)
    return entries


def _fitted(
    entry: Entry,
    view: Rect,
    texts: Sequence[Rect],
    kept: Sequence[Rect],
    biggest: int,
) -> Plate | None:
    """The plate over an entry's text with its line at the biggest size up to
    `biggest` that fits: inside its cell, else over the lines around it."""
    if not view.hides(entry.text, 0.98):  # off the picture (a package crop)
        return None
    for within in (entry.cell, view.within(entry.limit)):
        best: Plate | None = None
        for wider in _WIDER:
            room = min(wider * entry.text.width + 2 * PAD, _around(entry, within))
            smallest = best.font_size + 1 if best else _SMALLEST
            for size in range(biggest, smallest - 1, -2):
                plate = _set_at(entry, size, room, within)
                if (
                    plate is not None
                    and not any(_covers(plate.box, text, entry.text) for text in texts)
                    and not any(plate.box.overlap(row) for row in kept)
                ):
                    best = plate
                    break
            if best is not None and best.font_size >= READABLE:
                break
        if best is not None:
            return best
    return None


def _set_at(entry: Entry, size: int, room: float, within: Rect) -> Plate | None:
    """The plate with the line set at `size` in a box `room` wide. A text of one
    row keeps to one, its letters narrower, rather than breaking into two; one
    of several keeps its rows."""
    breaks = LineBreaks(size, uneven=0.3)
    plain = breaks.broken([entry.line], room)
    narrowed = breaks.broken([entry.line], room / _NARROWEST)
    ways = [narrowed, plain] if entry.rows == 1 else [plain]
    if len(narrowed) >= entry.rows:
        ways.append(narrowed)
    tall = min(entry.text.height + _TALLER, max(within.height, entry.text.height))
    for rows in ways:
        width = max(text_width(row, size) for row in rows)
        narrow = min(1.0, room / width)
        height = len(rows) * size * ROW_HEIGHT
        if narrow >= _NARROWEST and height <= tall:
            box = _over(entry, narrow * width, height, within)
            return Plate(box, entry.ground, rows, size, narrow, entry.align)
    return None


def _around(entry: Entry, within: Rect) -> float:
    """The width an entry's line can take on from the side it is level with."""
    at = entry.align.of(entry.text)
    before, after = at - within.x0, within.x1 - at
    match entry.align:
        case Align.LEFT:
            return after
        case Align.RIGHT:
            return before
        case Align.MIDDLE:
            return 2 * min(before, after)


def _covers(box: Rect, text: Rect, entry: Rect) -> bool:
    """Whether a `box` over `entry` covers another `text`. What `entry` itself
    overlaps does not count: the boxes read for tight rows run into each
    other."""
    smaller = min(box.area, text.area)
    covered = box.overlap(text) - entry.overlap(text)
    return smaller > 0 and covered >= _COVERS * smaller


def _over(entry: Entry, width: float, height: float, view: Rect) -> Rect:
    """The box covering an entry's text with room for a line of `width` by
    `height` on the side it is level with, as far as it is inside `view`."""
    covered = entry.text.grown(PAD)
    wide = max(covered.width, width + 2 * PAD)
    x0 = entry.align.of(covered) - entry.align.value * wide
    middle = (covered.y0 + covered.y1) / 2
    half = max(covered.height, height) / 2
    return Rect(x0, middle - half, x0 + wide, middle + half).within(view)
