"""The colours of a text on the picture, which its translation is set in: of its
letters and of what is right around them (their outline, or the plate they are on)."""

from __future__ import annotations

from dataclasses import dataclass
from itertools import pairwise, product
from statistics import median
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from grillmaster.telop.scan import Box

type Colour = tuple[int, int, int]


@dataclass(frozen=True, slots=True)
class Look:
    """The colour of a translation's letters and of the outline they read on."""

    letters: Colour
    outline: Colour


_BLACK: Colour = (0, 0, 0)
_WHITE: Colour = (255, 255, 255)
PLAIN = Look(_WHITE, _BLACK)
# A still is read at this size; the pixels below are of it.
STILL = (960, 540)
# A colour is grey when its channels are less than this far apart.
_TINT = 50
# The letters of a text are this far from what they are on, in one channel (red on
# black is hardly lighter), on this share of its box.
_APART = 110
_INK = 0.06
# Letters lighter than this read on an outline with at most this share of their luma,
# the others (a red or a green, dull on black) on one so much lighter.
_BRIGHT = 160
_DARKER = 0.55
_LIGHTER = 80
# Colours are counted in bins this wide per channel.
_BIN = 32
# Lighter than this is white rather than black.
_LIGHT = 127
# The ring around a text that shows what it is on, and how far from a letter its
# outline is looked for: further out is past the edge of a narrow plate.
_RING = 2
# What a text is on is at least this share of its box.
_GROUND = 0.12
# Letters have an outline when this share of their edges has its colour.
_OUTLINED = 0.3


def look_of(still: bytes, box: Box) -> Look:
    """The look of the text in `box` of a `still` (RGB, `STILL` pixels): greys as pure
    black or white, and an outline the letters would not read on as the one of these
    they do."""
    width, height = STILL
    left, top = round(box[0] * width), round(box[1] * height)
    right, bottom = round(box[2] * width), round(box[3] * height)

    def rows(x0: int, y0: int, x1: int, y1: int) -> list[list[Colour]]:
        x0, x1 = max(x0, 0), min(x1, width)
        return [
            [
                (still[at], still[at + 1], still[at + 2])
                for at in range((y * width + x0) * 3, (y * width + x1) * 3, 3)
            ]
            for y in range(max(y0, 0), min(y1, height))
        ]

    lines = rows(left, top, right, bottom)
    inside = [pixel for line in lines for pixel in line]
    if not inside:  # off the picture
        return PLAIN
    x0, y0, x1, y1 = left - _RING, top - _RING, right + _RING, bottom + _RING
    ring = (
        *rows(x0, y0, x1, top),
        *rows(x0, bottom, x1, y1),
        *rows(x0, top, left, bottom),
        *rows(right, top, x1, bottom),
    )
    ground = _ground(inside, [pixel for line in ring for pixel in line])
    letters = [pixel for pixel in inside if _apart(pixel, ground) >= _APART]
    if len(letters) < _INK * len(inside):
        return Look(_BLACK, _WHITE) if _luma(ground) > _LIGHT else PLAIN
    colour = _most_common(letters)
    # On black a dark grey is white, not black.
    pure = _pure(colour, _luma(ground))
    return Look(pure, _outline(lines, colour, pure))


def _ground(inside: Sequence[Colour], around: Sequence[Colour]) -> Colour:
    """The colour a text is on: not the one most of its box is `inside`, which bold
    letters are, but the one of those that most is `around` it."""
    bins, ring = _binned(inside), _binned(around)
    grounds = [each for each in bins if _near(bins, each) >= _GROUND * len(inside)]
    if not grounds:
        return _most_common(inside)
    best = max(grounds, key=lambda each: (_near(ring, each), _near(bins, each)))
    return _middle(bins[best])


def _outline(
    lines: Sequence[Sequence[Colour]], letters: Colour, pure: Colour
) -> Colour:
    """The colour next to the `letters` in rows of `pixels`: the nearest they read on,
    as what is right at a letter is half its colour and what is past a thin outline is
    the picture; black or white when that is no one colour, or not one the `pure`
    letters read on."""
    alike: dict[Colour, bool] = {}

    def ink(pixel: Colour) -> bool:
        if pixel not in alike:
            alike[pixel] = _alike(pixel, letters)
        return alike[pixel]

    inks = [[ink(pixel) for pixel in line] for line in lines]
    beside, edges = list[Colour](), 0
    for line, marks in (
        *zip(lines, inks, strict=True),
        *zip(zip(*lines, strict=True), zip(*inks, strict=True), strict=True),
    ):
        for at, (one, other) in enumerate(pairwise(marks), 1):
            if one is other:
                continue
            edges += 1
            near = line[at : at + _RING] if one else line[max(at - _RING, 0) : at][::-1]
            beside += [pixel for pixel in near if _reads(letters, pixel)][:1]
    if beside:
        colour = _most_common(beside)
        outline = _pure(colour, _LIGHT)
        own = sum(_alike(pixel, colour) for pixel in beside) >= _OUTLINED * edges
        if own and _reads(pure, outline):
            return outline
    return _BLACK if _luma(pure) > _BRIGHT else _WHITE


def _reads(letters: Colour, on: Colour) -> bool:
    """Whether `letters` read on an outline of colour `on`."""
    if _luma(letters) > _BRIGHT:
        return _luma(on) <= _DARKER * _luma(letters)
    return _luma(on) >= _luma(letters) + _LIGHTER


def _pure(colour: Colour, dark: float) -> Colour:
    """A grey as white when it is lighter than `dark`, else as black."""
    if max(colour) - min(colour) >= _TINT:
        return colour
    return _WHITE if _luma(colour) > dark else _BLACK


def _luma(colour: Colour) -> float:
    red, green, blue = colour
    return 0.3 * red + 0.59 * green + 0.11 * blue


def _alike(one: Colour, other: Colour) -> bool:
    return _apart(one, other) <= 1.5 * _BIN


def _apart(one: Colour, other: Colour) -> int:
    red, green, blue = one
    r, g, b = other
    return max(abs(red - r), abs(green - g), abs(blue - b))


def _binned(pixels: Iterable[Colour]) -> dict[Colour, list[Colour]]:
    bins: dict[Colour, list[Colour]] = {}
    for pixel in pixels:
        red, green, blue = pixel
        bins.setdefault((red // _BIN, green // _BIN, blue // _BIN), []).append(pixel)
    return bins


def _near(bins: dict[Colour, list[Colour]], each: Colour) -> int:
    """The pixels in a bin or next to it: the colours of a shaded plate count as one."""
    red, green, blue = each
    return sum(
        len(bins.get((red + r, green + g, blue + b), ()))
        for r, g, b in product((-1, 0, 1), repeat=3)
    )


def _most_common(pixels: Iterable[Colour]) -> Colour:
    bins = _binned(pixels)
    return _middle(
        bins[max(bins, key=lambda each: (_near(bins, each), len(bins[each])))]
    )


def _middle(shades: Sequence[Colour]) -> Colour:
    """The colour of a bin."""
    red, green, blue = (round(median(values)) for values in zip(*shades, strict=True))
    return (red, green, blue)
