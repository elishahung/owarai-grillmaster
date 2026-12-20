"""One text of the picture in the many readings the scan has of it."""

from __future__ import annotations

import unicodedata
from collections import defaultdict
from typing import TYPE_CHECKING

from grillmaster.telop.scan import matched, normalize

if TYPE_CHECKING:
    from collections.abc import Iterator

    from grillmaster.telop.geometry import Rect

# A text is in the same place when each side is within this share of its smaller
# side: the box read for it varies by a few pixels.
_SAME_PLACE = 0.25
# Small kana and big, kana and kanji that look alike.
_SAME_SHAPE = str.maketrans(
    "ぁぃぅぇぉっゃゅょゎァィゥェォッャュョヮヵヶ三二口力工卜八夕千へり",
    "あいうえおつやゆよわアイウエオツヤユヨワカケミニロカエトハタチヘリ",
)
_MARKS = str.maketrans("", "", "\u3099\u309a")
# Another reading this much like a text is that text misread, in one place.
_ALIKE = 0.6
# Places are looked up by bands of the canvas this high.
_BAND = 60


def same_place(rect: Rect, line: Rect) -> bool:
    near = _SAME_PLACE * min(line.width, line.height)
    return all(
        abs(a - b) <= near
        for a, b in (
            (rect.x0, line.x0),
            (rect.y0, line.y0),
            (rect.x1, line.x1),
            (rect.y1, line.y1),
        )
    )


class Bands[T]:
    """Things by where they are on the canvas: those that may be in the
    `same_place` as a text are in its band or the next ones."""

    def __init__(self) -> None:
        self._bands: defaultdict[int, list[T]] = defaultdict(list)

    def add(self, rect: Rect, thing: T) -> None:
        self._bands[_band(rect)].append(thing)

    def near(self, rect: Rect) -> Iterator[T]:
        band = _band(rect)
        for each in (band, band - 1, band + 1):
            yield from self._bands.get(each, ())


def _band(rect: Rect) -> int:
    return int((rect.y0 + rect.y1) / 2 // _BAND)


def key(text: str) -> str:
    """A text as it is looked up: the scan takes letters for others of the same
    shape within one card, and loses the marks of voiced ones."""
    bare = unicodedata.normalize("NFD", normalize(text)).translate(_MARKS)
    return bare.translate(_SAME_SHAPE)


def misread(read: str, text: str) -> bool:
    """Whether one `key` may be the other misread; another number never is."""
    return number(read) == number(text) and (
        2 * matched(read, text) >= _ALIKE * (len(read) + len(text))
    )


def number(text: str) -> str:
    return "".join(letter for letter in text if letter.isdecimal())
