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
# colours of the `_RIM` pixels right above and below it.
_STRIP = 6
_RIM = 3
# Both show the plate when they are this much alike, or one is like its colour.
_ALIKE = 40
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

# The colours of a strip at its top and at its bottom.
type _Ends = tuple[Colour, Colour]


def fill(
    still: bytes, size: tuple[int, int], box: Box, ground: Ground
) -> list[tuple[Box, Colour]]:
    """What to paint over a text in `box`, set on `ground`, in this order. Each
    piece reaches a little (`_UNDER`) under the next ones: no seam between two
    shows the text."""
    picture = Still(still, *size)
    left, top, right, bottom = picture.bounds(box)
    starts = range(left, right, _STRIP)
    strips = [
        _ends(picture, (x, top, min(x + _STRIP, right), bottom), ground) for x in starts
    ]
    known = {n: ends for n, ends in enumerate(strips) if ends}
    if not known:
        return [(box, ground.plate)]
    if 2 * len(known) < len(strips):
        plain = (ground.plate, ground.plate)
        whole = [ends or plain for ends in strips]
    else:
        # Not the plate's one colour, which may be a neighbour's.
        nearest = (min(known, key=lambda k: abs(k - n)) for n in range(len(strips)))
        whole = [known[n] for n in nearest]
    evened = _evened(whole)
    columns: list[tuple[float, _Ends]] = []
    for x, ends in zip(starts, evened, strict=True):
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


def _ends(
    picture: Still, strip: tuple[int, int, int, int], ground: Ground
) -> _Ends | None:
    """The colours of the plate at the ends of a `strip`, when it shows there."""
    x0, y0, x1, y1 = strip
    beyond = (
        picture.within(x0, y0 - _RIM, x1, y0),
        picture.within(x0, y1, x1, y1 + _RIM),
    )
    rims = [middle(pixels) for pixels in beyond if pixels]
    if len(rims) < len(beyond) or apart(*rims) > _ALIKE:
        rims = [colour for colour in rims if apart(colour, ground.plate) <= _ALIKE]
    if not rims:
        return None
    ends = (rims[0], rims[-1])
    shades = (*ends, _between(*ends, 0.5))
    if abs(luma(shades[-1]) - luma(ground.ink)) < _READS:
        return None
    inside = picture.within(x0, y0, x1, y1)
    seen = sum(
        min(apart(pixel, shade) for shade in shades) <= _CLOSE for pixel in inside
    )
    return ends if seen >= _BETWEEN * len(inside) else None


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
