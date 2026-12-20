"""The box of a plate in the colours of the picture around it: in the one colour
of its plate it shows as a patch where that is shaded (a gradient, soft lights,
a strip darker to one end)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from grillmaster.telop.ground import Still, apart, luma, middle

if TYPE_CHECKING:
    from collections.abc import Sequence

    from grillmaster.telop.ground import Colour, Ground
    from grillmaster.telop.scan import Box

# A box is filled in strips this many pixels of the still wide, each in the
# colours of the `_RIM` pixels right past its two ends: columns, or rows where
# the plate is shaded from top to bottom in more than one go (a metal shine).
_STRIP = 6
_RIM = 3
# Rows are painted only when their seam shows this much less.
_BETTER = 4
# Both show the plate when they are this much alike, or one is like its colour.
_ALIKE = 40
# Where the text shows its plate itself, a strip no more like it than this has
# the outline of the letters at its end.
_SHADED = 80
# And only when the plate is seen in them between the letters too, on this share
# of the strip and this close (a tight chip has the picture around it), and the
# letters set on it read.
_BETWEEN = 0.15
_CLOSE = 24
_READS = 60
# Strips are as their neighbours are on either side (median), and drawn as one,
# or in one colour from top to bottom, when they differ by no more than `_STEP`.
_BESIDE = 2
_STEP = 5
_BANDS = 8
_UNDER = 2

# The colours of a strip at its two ends: top and bottom, or left and right.
type _Ends = tuple[Colour, Colour]
type _Pixels = tuple[int, int, int, int]


def fill(
    still: bytes, size: tuple[int, int], box: Box, ground: Ground
) -> list[tuple[Box, Colour]]:
    """What to paint over a text in `box`, set on `ground`, in this order. Each
    piece reaches a little (`_UNDER`) under the next ones: no seam between two
    shows the text."""
    picture = Still(still, *size)
    bounds = picture.bounds(box)
    columns = _pieces(picture, box, ground)
    by_columns = _seam(picture, bounds, columns, ground) if columns else 0.0
    if columns and by_columns <= _BETTER:
        return columns
    turned = _Turned(still, picture.height, picture.width)
    rows = [
        (_turn(piece), colour) for piece, colour in _pieces(turned, _turn(box), ground)
    ]
    if rows and (
        not columns or _seam(picture, bounds, rows, ground) + _BETTER < by_columns
    ):
        return rows
    return columns or [(box, ground.plate)]


class _Turned(Still):
    """A still with its rows for columns."""

    def pixel(self, x: int, y: int) -> Colour:
        at = (x * self.height + y) * 3
        return (self.data[at], self.data[at + 1], self.data[at + 2])


def _turn[N: (int, float)](box: tuple[N, N, N, N]) -> tuple[N, N, N, N]:
    return (box[1], box[0], box[3], box[2])


def _strips(picture: Still, bounds: _Pixels, ground: Ground) -> list[_Ends] | None:
    """The colours of each column of a box; `None` when none shows its plate."""
    left, top, right, bottom = bounds
    strips = [
        _ends(picture, (x, top, min(x + _STRIP, right), bottom), ground)
        for x in range(left, right, _STRIP)
    ]
    known = {n: ends for n, ends in enumerate(strips) if ends}
    if not known:
        return None
    if 2 * len(known) < len(strips):
        plain = (ground.plate, ground.plate)
        return _evened([ends or plain for ends in strips])
    # Not the plate's one colour, which may be a neighbour's.
    nearest = (min(known, key=lambda k: abs(k - n)) for n in range(len(strips)))
    return _evened([known[n] for n in nearest])


def _seam(
    picture: Still,
    bounds: _Pixels,
    pieces: Sequence[tuple[Box, Colour]],
    ground: Ground,
) -> float:
    """How unlike the plate that goes on around a painted box its edge is
    (letters may reach past it there)."""
    left, top, right, bottom = bounds

    def painted(x: int, y: int) -> Colour | None:
        across, down = (x + 0.5) / picture.width, (y + 0.5) / picture.height
        return next(
            (
                colour
                for (x0, y0, x1, y1), colour in reversed(pieces)
                if x0 <= across < x1 and y0 <= down < y1
            ),
            None,
        )

    around = [
        *(
            ((x, y), (x, past, x + 1, past + _RIM))
            for x in range(left, right, 2)
            for y, past in ((top, top - _RIM), (bottom - 1, bottom))
        ),
        *(
            ((x, y), (past, y, past + _RIM, y + 1))
            for y in range(top, bottom, 2)
            for x, past in ((left, left - _RIM), (right - 1, right))
        ),
    ]
    off: list[int] = []
    for at, past in around:
        pixels = picture.within(*past)
        if not pixels or (colour := painted(*at)) is None:
            continue
        if apart(plate := middle(pixels), ground.plate) <= _SHADED:
            off.append(apart(plate, colour))
    return sum(off) / len(off) if off else 0.0


def _pieces(picture: Still, box: Box, ground: Ground) -> list[tuple[Box, Colour]]:
    """A `box` painted column by column; nothing when none shows its plate."""
    bounds = picture.bounds(box)
    if (strips := _strips(picture, bounds, ground)) is None:
        return []
    left, _, right, _ = bounds
    columns: list[tuple[float, _Ends]] = []
    for x, ends in zip(range(left, right, _STRIP), strips, strict=True):
        if not columns or max(map(apart, columns[-1][1], ends)) > _STEP:
            columns.append((x / picture.width if columns else box[0], ends))
    pieces: list[tuple[Box, Colour]] = []
    past = [x0 + _UNDER / picture.width for x0, _ in columns[1:]]
    for (x0, ends), x1 in zip(columns, [*past, box[2]], strict=True):
        bands = min(apart(*ends) // _STEP + 1, _BANDS)
        high = (box[3] - box[1]) / bands
        for n in range(bands):
            y0 = box[1] + n * high
            y1 = y0 + high + _UNDER / picture.height
            piece = (x0, y0, min(x1, box[2]), min(y1, box[3]))
            pieces.append((piece, _between(*ends, (n + 0.5) / bands)))
    return pieces


def _ends(picture: Still, strip: _Pixels, ground: Ground) -> _Ends | None:
    """The colours of the plate at the ends of a `strip`, when it shows there."""
    x0, y0, x1, y1 = strip
    beyond = (
        picture.within(x0, y0 - _RIM, x1, y0),
        picture.within(x0, y1, x1, y1 + _RIM),
    )
    rims = [middle(pixels) for pixels in beyond if pixels]
    if ground.sure:
        rims = [colour for colour in rims if apart(colour, ground.plate) <= _SHADED]
    if len(rims) < len(beyond) or apart(*rims) > _ALIKE:
        rims = [colour for colour in rims if apart(colour, ground.plate) <= _ALIKE]
    if not rims:
        return None
    ends = (rims[0], rims[-1])
    shades = (*ends, _between(*ends, 0.5))
    if abs(luma(shades[-1]) - luma(ground.ink)) < _READS:
        return None
    inside = picture.within(x0, y0, x1, y1)
    enough = _BETWEEN * len(inside)
    seen = 0
    for pixel in inside:
        if any(apart(pixel, shade) <= _CLOSE for shade in shades):
            seen += 1
            if seen >= enough:
                return ends
    return None


def _evened(strips: Sequence[_Ends]) -> list[_Ends]:
    around = [strips[max(n - _BESIDE, 0) : n + _BESIDE + 1] for n in range(len(strips))]
    return [
        (middle([ends[0] for ends in some]), middle([ends[1] for ends in some]))
        for some in around
    ]


def _between(start: Colour, end: Colour, share: float) -> Colour:
    red, green, blue = (
        round(low + (high - low) * share) for low, high in zip(start, end, strict=True)
    )
    return (red, green, blue)
