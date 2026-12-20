"""The colours of a text on the picture: what its small note is set in."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from statistics import median
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

    from grillmaster.telop.scan import Box

type Colour = tuple[int, int, int]


@dataclass(frozen=True, slots=True)
class Look:
    """The colour of a note's letters and of the outline they read on."""

    letters: Colour
    outline: Colour


_BLACK: Colour = (16, 16, 16)
_WHITE: Colour = (255, 255, 255)
# Letters have a colour when its channels are this far apart.
_TINT = 50
# The letters of a text stand out from what they are on by this much luma, on this
# share of its box.
_CONTRAST = 80
_INK = 0.06
# Colours are counted in bins this wide per channel.
_BIN = 32
# Letters lighter than this are outlined in black, the others in white.
_LIGHT = 127
# The ring around a text that shows what it is on (pixels).
_RING = 4


def look_of(still: bytes, size: tuple[int, int], box: Box) -> Look:
    """The look of a note on the text in `box` of a `still` (RGB, `size` pixels): in
    the colour of its letters, pure black or white when they are grey."""
    width, height = size
    left, top = round(box[0] * width), round(box[1] * height)
    right, bottom = round(box[2] * width), round(box[3] * height)

    def pixels(x0: int, y0: int, x1: int, y1: int) -> list[Colour]:
        starts = (
            (y * width + x) * 3
            for y in range(max(y0, 0), min(y1, height))
            for x in range(max(x0, 0), min(x1, width))
        )
        return [(still[at], still[at + 1], still[at + 2]) for at in starts]

    inside = pixels(left, top, right, bottom)
    if not inside:  # off the picture
        return Look(_WHITE, _BLACK)
    ground = _most_common(
        pixels(left - _RING, top - _RING, right + _RING, bottom + _RING)
    )
    readable = [p for p in inside if abs(_luma(p) - _luma(ground)) >= _CONTRAST]
    plain = _BLACK if _luma(ground) > _LIGHT else _WHITE
    letters = _most_common(readable) if len(readable) >= _INK * len(inside) else plain
    if max(letters) - min(letters) < _TINT:
        letters = plain
    return Look(letters, _BLACK if _luma(letters) > _LIGHT else _WHITE)


def _luma(colour: Colour) -> float:
    red, green, blue = colour
    return 0.3 * red + 0.59 * green + 0.11 * blue


def _most_common(pixels: Sequence[Colour]) -> Colour:
    """The middle of the bin most of the `pixels` are in."""

    def binned(pixel: Colour) -> Colour:
        red, green, blue = pixel
        return (red // _BIN, green // _BIN, blue // _BIN)

    ((common, _),) = Counter(map(binned, pixels)).most_common(1)
    shades = [pixel for pixel in pixels if binned(pixel) == common]
    red, green, blue = (round(median(values)) for values in zip(*shades, strict=True))
    return (red, green, blue)
