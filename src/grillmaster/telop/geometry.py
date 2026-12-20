"""Boxes on the subtitle canvas, in pixels."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence


@dataclass(frozen=True, slots=True)
class Rect:
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def height(self) -> float:
        return self.y1 - self.y0

    @property
    def area(self) -> float:
        return self.width * self.height

    @property
    def transposed(self) -> Rect:
        return Rect(self.y0, self.x0, self.y1, self.x1)

    @property
    def laid_down(self) -> Rect:
        """A column as the row it reads like: top to bottom as left to right, the
        next column (on its left) under it."""
        return Rect(self.y0, -self.x1, self.y1, -self.x0)

    @property
    def stood_up(self) -> Rect:
        """`laid_down` undone."""
        return Rect(-self.y1, self.x0, -self.y0, self.x1)

    def grown(self, by: float) -> Rect:
        return Rect(self.x0 - by, self.y0 - by, self.x1 + by, self.y1 + by)

    def within(self, other: Rect) -> Rect:
        """As much of this box as lies in the `other`."""
        return Rect(
            max(self.x0, other.x0),
            max(self.y0, other.y0),
            min(self.x1, other.x1),
            min(self.y1, other.y1),
        )

    def overlap(self, other: Rect) -> float:
        width = min(self.x1, other.x1) - max(self.x0, other.x0)
        height = min(self.y1, other.y1) - max(self.y0, other.y0)
        return max(0.0, width) * max(0.0, height)

    def hides(self, other: Rect, share: float) -> bool:
        """Whether this box covers at least `share` of `other`."""
        return other.area > 0 and self.overlap(other) >= share * other.area

    def collides(self, other: Rect, share: float) -> bool:
        """Whether the two overlap by at least `share` of the smaller: a
        small box in the middle of a long line hides little of the line, but
        all of the words under it."""
        smaller = min(self.area, other.area)
        return smaller > 0 and self.overlap(other) >= share * smaller

    def distance(self, other: Rect) -> float:
        """The gap between the two boxes (0 when they touch or overlap)."""
        gap_x = max(other.x0 - self.x1, self.x0 - other.x1, 0.0)
        gap_y = max(other.y0 - self.y1, self.y0 - other.y1, 0.0)
        return math.hypot(gap_x, gap_y)


def span(rects: Sequence[Rect]) -> Rect:
    """The box around `rects`."""
    return Rect(
        min(rect.x0 for rect in rects),
        min(rect.y0 for rect in rects),
        max(rect.x1 for rect in rects),
        max(rect.y1 for rect in rects),
    )
