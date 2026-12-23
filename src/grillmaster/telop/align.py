"""How a text lines up with its column: a list flush left or right on the
picture is set flush again, or its translations, longer and shorter than their
texts, start all over the place."""

from __future__ import annotations

from enum import Enum
from typing import TYPE_CHECKING

from grillmaster.telop.geometry import Rect

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence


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


def in_column(text: Rect, texts: Sequence[Rect]) -> bool:
    """Whether a `text` is one of several set alike, one under the other, in a column
    of the `texts`."""
    return any(len(_column(text, texts, side)) >= _ENOUGH for side in Align)


def in_list(text: Rect, texts: Sequence[Rect]) -> bool:
    """Whether a `text` is one of several set alike and next to each other, in one
    column or one row of the `texts`."""
    return in_column(text, texts) or len(_row(text, texts)) >= _ENOUGH


def by_a_column(text: Rect, texts: Sequence[Rect]) -> bool:
    """Whether a `text` is on one line with one of a column of the `texts`, next to it:
    a name in a ranking, by the column of its numbers or its scores."""
    return any(in_column(other, texts) for other in _row(text, texts) - {text})


def _column(row: Rect, texts: Sequence[Rect], side: Align) -> set[Rect]:
    """The `row` and the texts level with it on this `side`, one next to the
    other."""
    level = {text for text in texts if _level(side.of(text), side.of(row), text, row)}
    return _run(
        row, level, lambda last, text: max(text.y0 - last.y1, last.y0 - text.y1)
    )


def _row(text: Rect, texts: Sequence[Rect]) -> set[Rect]:
    """The `text` and those on one line with it, one next to the other."""
    middle = text.y0 + text.height / 2
    level = {
        other
        for other in texts
        if _level(other.y0 + other.height / 2, middle, other, text)
    }
    return _run(
        text, level, lambda last, other: max(other.x0 - last.x1, last.x0 - other.x1)
    )


def _level(one: float, other: float, *texts: Rect) -> bool:
    return abs(one - other) <= _LEVEL * min(text.height for text in texts)


def _run(
    first: Rect, texts: set[Rect], apart: Callable[[Rect, Rect], float]
) -> set[Rect]:
    """The `first` and those of the `texts` reached from it, each about as high as the
    last one and no further `apart` from it than the rows of a list are."""

    def follows(last: Rect, text: Rect) -> bool:
        low, high = sorted((last.height, text.height))
        return low >= _ALIKE * high and -0.5 * low <= apart(last, text) <= _NEXT * high

    run, ends = set[Rect](), {first}
    while ends:
        run |= ends
        texts = texts - ends
        ends = {text for text in texts if any(follows(last, text) for last in ends)}
    return run
