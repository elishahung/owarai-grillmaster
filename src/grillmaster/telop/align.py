"""How a text lines up with its column: a list flush left or right on the
picture is set flush again, or its translations, longer and shorter than their
texts, start all over the place."""

from __future__ import annotations

from enum import Enum
from typing import TYPE_CHECKING

from grillmaster.telop.geometry import Rect

if TYPE_CHECKING:
    from collections.abc import Sequence


# Sides within this share of the character height are level.
_LEVEL = 0.25
# The next text of a column is about as high (`_ALIKE`), over or under the last
# one and at most `_NEXT` character heights from it.
_ALIKE = 0.6
_NEXT = 2.5
# Texts it takes to tell a side: two may be level by chance, but not two rows of
# one text.
_ENOUGH = 3


class Align(Enum):
    """The side of its text a translation is level with, as the share of the
    width left of it."""

    LEFT = 0.0
    MIDDLE = 0.5
    RIGHT = 1.0

    def of(self, rect: Rect) -> float:
        """Where `rect` has this side."""
        return rect.x0 + self.value * rect.width


def alignment(rows: Sequence[Rect], texts: Sequence[Rect]) -> Align:
    """The side the `rows` of a text have in common with the `texts` over and
    under them (their own rows included); the middle when that does not tell:
    texts of one width are level on every side."""
    left, middle, right = (
        max((_column(row, texts, side) for row in rows), key=len) for side in Align
    )
    # Long rows of a list flush left are squeezed to its width and end level too:
    # only one where nothing is level on the left alone is flush right.
    side, column = (Align.RIGHT, right) if left < right else (Align.LEFT, left)
    enough = len(column) >= _ENOUGH or len(column.intersection(rows)) > 1
    return side if enough and len(column) > len(middle) else Align.MIDDLE


def is_list(texts: Sequence[Rect]) -> bool:
    """Whether enough of the `texts` are set alike, in one column or one row."""
    return any(
        max(
            sum(_in_row(text, other) for other in texts),
            *(len(_column(text, texts, side)) for side in Align),
        )
        >= _ENOUGH
        for text in texts
    )


def _in_row(text: Rect, other: Rect) -> bool:
    low, high = sorted((text.height, other.height))
    off = abs(text.y0 + text.y1 - other.y0 - other.y1) / 2
    return low >= _ALIKE * high and off <= _LEVEL * low


def _column(row: Rect, texts: Sequence[Rect], side: Align) -> set[Rect]:
    """The `row` and the texts level with it on this `side`, one next to the
    other."""
    level = {
        text
        for text in texts
        if abs(side.of(text) - side.of(row)) <= _LEVEL * min(row.height, text.height)
    }
    column, ends = set[Rect](), {row}
    while ends:
        column |= ends
        level -= ends
        ends = {text for text in level if any(_next(last, text) for last in ends)}
    return column


def _next(row: Rect, text: Rect) -> bool:
    low, high = sorted((row.height, text.height))
    apart = max(text.y0 - row.y1, row.y0 - text.y1)
    return low >= _ALIKE * high and -0.5 * low <= apart <= _NEXT * high
