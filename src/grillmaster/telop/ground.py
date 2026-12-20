"""What a text is set on: the flat plate behind it and its own colour, read
from the pixels of a still."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from statistics import correlation, median
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Sequence

    from grillmaster.telop.scan import Box

type Colour = tuple[int, int, int]


@dataclass(frozen=True, slots=True)
class Ground:
    """What a text looks like on the picture: the colour of the `plate` it is
    set on and of its `ink`, and the share of its box its letters take up
    (`strokes`, their outline included): how bold they are. It is `sure` when
    the plate shows in the box itself, not only around it or on a neighbour."""

    plate: Colour
    ink: Colour
    strokes: float
    sure: bool = True


# A colour that fills `_FIELD` of a text's box and of the ring around it is its
# plate, whatever the sides show (the lines of a table), unless it is that of
# bold strokes, the next row's in the ring: those thin out towards the ends of
# the box, to under `_THINNER` of their share in it.
_FIELD = 0.4
_THINNER = 0.9
# Else the outermost columns of the box, `_EDGE` pixels each side: of one colour
# for at least `_CHIP`, they are the chip the text sits on, however little of it
# reaches past the text; or else those one pixel in, a box as wide as its chip
# ends on the chip's blurred edge.
_EDGE = 3
_CHIP = 0.7
# Or a colour that fills this much of the box, more than most strokes do.
_MOSTLY = 0.7
# Else a plate's colour is the most common one (in bins this wide per channel) of
# the ring this far around the text, or of its right or left side alone:
# whichever goes on furthest beside the text, as a strip does, and for at least
# `_SIDES` of it. In tight rows the ring holds mostly the frame of the strip or
# the strokes of the next row. There is a plate when at least `_FLAT` of the
# box, ring included, is within `_NEAR` per channel of that colour: thick
# outlined text leaves a seventh to a third of its box to the plate, and a
# plate may be shaded or marbled (70 card lines looked at, 2026-12-20). A
# caption set straight on the picture has no such colour.
_BIN = 32
_RING = 4
_NEAR = 48
_FLAT = 0.15
_SIDES = 0.4
# Or, when there is more of it in the box, a colour on this share of a line all the
# way round inside it, up to 1/`_DEEP` of its height in, and on this share of it.
_ROUND = 0.6
_DEEP = 5
_BETWEEN = 0.25
# Letters that take up this share of their box, measured with `_NEAR`, are bold
# (docs/reports/2026-12-20_telop-hiding-untranslated-text.md).
_BOLD = 0.34
# A strip has ended on a row of pixels with less than this share of its colour.
_ENDED = 0.2
# The text's own colour is taken when it is one (its channels `_TINT` apart;
# outlined in white, black text reads on plates it would not alone), stands out
# from the plate by `_CONTRAST` of luma and fills `_INK` of the box; else black
# on a plate lighter than `_LIGHT` and white on a darker one.
_TINT = 50
_CONTRAST = 80
_INK = 0.06
_LIGHT = 127
# Thin letters are mostly blurred into their plate: a colour within `_MIXED` of
# a mix of the plate with black or white is theirs only when nothing in the box
# goes on further that way, on `_PURE` of it.
_MIXED = 24
_PURE = 0.01
_BLACK: Colour = (16, 16, 16)
_WHITE: Colour = (255, 255, 255)


# The lines around a text (a table's grid, the frame of its strip) are looked
# for from `_INWARD` pixels inside its box, which may reach past them, on
# `_SAMPLES` points along each column and row. One is a line when `_LINE` of it
# is off the plate's colour and one with `_GAP` of it on the plate lies between
# it and the text, from `_AT_THE_EDGE` of the box on (without that gap it is
# the outline of bold letters), or when
# it goes on in one colour, `_LINE` of it, a text's height past the text on both
# sides, with another colour `_BESIDE` pixels to either side: strokes end with
# the text. With no line there is one where the plate, once seen, ends for good:
# the box read for a text may start past the end of its chip.
_INWARD = 8
_AT_THE_EDGE = 3
_SAMPLES = 48
_LINE = 0.9
_GAP = 0.5
_BESIDE = 3
# A row or column of pixels with at most this share off the plate has no letters
# on it.
_CLEAR = 0.01


@dataclass(frozen=True, slots=True)
class Still:
    """RGB pixels, read along columns and rows."""

    data: bytes | memoryview
    width: int
    height: int

    def along(
        self, at: int, start: int, stop: int, *, down: bool, whole: bool = False
    ) -> list[Colour]:
        """Up to `_SAMPLES` pixels, or the `whole`, of column `at` (`down`), or
        of row `at`, from `start` to `stop`."""
        across, length = (
            (self.width, self.height) if down else (self.height, self.width)
        )
        if not 0 <= at < across:
            return []
        start, stop = max(start, 0), min(stop, length)
        every = 1 if whole else max(1, (stop - start) // _SAMPLES)
        steps = range(start, stop, every)
        return [self.pixel(at, n) if down else self.pixel(n, at) for n in steps]

    def pixel(self, x: int, y: int) -> Colour:
        at = (y * self.width + x) * 3
        return (self.data[at], self.data[at + 1], self.data[at + 2])

    def within(self, x0: int, y0: int, x1: int, y1: int) -> list[Colour]:
        """Every pixel of a box, as far as it is on the still."""
        return [
            self.pixel(x, y)
            for y in range(max(y0, 0), min(y1, self.height))
            for x in range(max(x0, 0), min(x1, self.width))
        ]

    def bounds(self, box: Box) -> tuple[int, int, int, int]:
        """`box` in pixels, as far as it is on the still."""
        return (
            max(round(box[0] * self.width), 0),
            max(round(box[1] * self.height), 0),
            min(round(box[2] * self.width), self.width),
            min(round(box[3] * self.height), self.height),
        )


def cell_around(
    still: bytes, size: tuple[int, int], text: Box, outer: Box, plate: Colour
) -> Box:
    """As much of the `outer` box around the `text` as lies inside the lines
    around it, when it is set on `plate`."""
    picture = Still(still, *size)
    left, top, right, bottom = picture.bounds(text)
    far_left, far_top, far_right, far_bottom = picture.bounds(outer)

    def first_line(steps: range, start: int, stop: int, *, down: bool) -> int | None:
        past = bottom - top

        def goes_on(at: int) -> bool:
            line, before, after = (
                picture.along(each, start - past, stop + past, down=down)
                for each in (at, at - _BESIDE, at + _BESIDE)
            )
            if not line or not before or not after:
                return False
            colour = _most_common(line)
            return _near(colour, line) >= _LINE * len(line) and all(
                _near(colour, side) <= (1 - _GAP) * len(side)
                for side in (before, after)
            )

        gap = seen = False
        end: int | None = None
        for deep, at in zip(range(_INWARD, -1 - len(steps), -1), steps, strict=False):
            pixels = picture.along(at, start, stop, down=down)
            if not pixels:
                return None
            on_plate = _near(plate, pixels) / len(pixels)
            if goes_on(at) or (gap and on_plate <= 1 - _LINE):
                return at
            gap = gap or (deep <= _AT_THE_EDGE and on_plate >= _GAP)
            seen = seen or on_plate >= _GAP
            if on_plate > 1 - _LINE:
                end = None
            elif end is None:
                end = at
        return end if seen else None

    x0 = first_line(range(left + _INWARD, far_left - 1, -1), top, bottom, down=True)
    x1 = first_line(range(right - _INWARD, far_right), top, bottom, down=True)
    y0 = first_line(range(top + _INWARD, far_top - 1, -1), left, right, down=False)
    y1 = first_line(range(bottom - _INWARD, far_bottom), left, right, down=False)
    width, height = size
    return (
        outer[0] if x0 is None else (x0 + 1) / width,
        outer[1] if y0 is None else (y0 + 1) / height,
        outer[2] if x1 is None else x1 / width,
        outer[3] if y1 is None else y1 / height,
    )


def patch(
    still: bytes | memoryview, size: tuple[int, int], box: Box, by: int = 1
) -> list[Colour]:
    """The pixels of a `box`, or those of the `still` made smaller `by` so many
    times: letters blur into what they are on, so shares of the two compare only at
    one size."""
    width, height = size
    small = Still(still, width // by, height // by)
    x0, y0, x1, y1 = small.bounds(box)
    picture = Still(still, width, height)
    if by == 1:
        return picture.within(x0, y0, x1, y1)
    return [
        _mean(picture.within(x * by, y * by, (x + 1) * by, (y + 1) * by))
        for y in range(y0, y1)
        for x in range(x0, x1)
    ]


def where(colour: Colour, pixels: Sequence[Colour]) -> list[bool]:
    """Which of the `pixels` have a `colour`."""
    r, g, b = colour
    return [
        abs(x - r) <= _NEAR and abs(y - g) <= _NEAR and abs(z - b) <= _NEAR
        for x, y, z in pixels
    ]


def share(shown: Sequence[bool]) -> float:
    """How much of a box has a colour, by `where` it is `shown`."""
    return sum(shown) / len(shown) if shown else 0.0


def in_place(shown: Sequence[bool], other: Sequence[bool]) -> float:
    """The correlation of `where` a colour is in a box at two times; 0 when it is
    all over the box or nowhere at one of them, which tells nothing of places."""
    if any(all(look) or not any(look) for look in (shown, other)):
        return 0.0
    return correlation(shown, other)


def main_colour(pixels: Sequence[Colour]) -> Colour | None:
    """The colour there is most of; `None` for no pixels."""
    return _most_common(pixels) if pixels else None


def _mean(colours: Sequence[Colour]) -> Colour:
    red, green, blue = (
        sum(values) // len(colours) for values in zip(*colours, strict=True)
    )
    return (red, green, blue)


def on_strip(
    still: bytes,
    size: tuple[int, int],
    text: Box,
    outer: Box,
    plate: Colour,
    *,
    vertical: bool,
) -> bool:
    """Whether the `plate` a `text` is set on ends above and below it (a
    `vertical` one's on either side) before the edges of the `outer` box: a strip
    or a chip, not a wall behind a caption that goes on."""
    picture = Still(still, *size)
    left, top, right, bottom = picture.bounds(text)
    far_left, highest, far_right, lowest = picture.bounds(outer)

    def ends(lines: range) -> bool:
        start, stop = (top, bottom) if vertical else (left, right)
        return any(
            _near(plate, pixels) < _ENDED * len(pixels)
            for at in lines
            if (pixels := picture.along(at, start, stop, down=vertical))
        )

    if vertical:
        return ends(range(left - 1, far_left - 1, -1)) and ends(range(right, far_right))
    return ends(range(top - 1, highest - 1, -1)) and ends(range(bottom, lowest))


def letters_around(
    still: bytes, size: tuple[int, int], text: Box, outer: Box, plate: Colour
) -> Box:
    """The box of all the letters of a `text` set on `plate`, which may stick
    out of it, as far as the `outer` box: on each side up to the first row or
    column of pixels without any; as it is where there is none (something else
    starts there)."""
    picture = Still(still, *size)
    left, top, right, bottom = picture.bounds(text)
    far_left, far_top, far_right, far_bottom = picture.bounds(outer)

    def lettered(steps: range, start: int, stop: int, *, down: bool) -> int:
        """How many of the `steps` away from the text have letters on them."""
        for count, at in enumerate(steps):
            pixels = picture.along(at, start, stop, down=down, whole=True)
            if pixels and _near(plate, pixels) >= (1 - _CLEAR) * len(pixels):
                return count
        return 0

    x0 = lettered(range(left - 1, far_left - 1, -1), top, bottom, down=True)
    x1 = lettered(range(right, far_right), top, bottom, down=True)
    y0 = lettered(range(top - 1, far_top - 1, -1), left, right, down=False)
    y1 = lettered(range(bottom, far_bottom), left, right, down=False)
    width, height = size
    return (
        text[0] - x0 / width,
        text[1] - y0 / height,
        text[2] + x1 / width,
        text[3] + y1 / height,
    )


def in_bold(grounds: Iterable[Ground]) -> bool:
    """Whether most of the texts on these `grounds` are set in bold."""
    return median(ground.strokes for ground in grounds) >= _BOLD


def read_ground(
    still: bytes, size: tuple[int, int], box: Box, among: Collection[Colour] = ()
) -> Ground | None:
    """The flat plate the text in `box` is set on in a `still` (RGB, `size`
    pixels), and the text's own colour; `None` when it is set straight on the
    picture. With `among` (plates of its neighbours) a text that shows none of
    its own (a tight cell's frame) is on the one it has most of, and so is one
    that has more of it than of what is around it (a box wider than its chip)."""
    picture = Still(still, *size)
    width, height = size
    left, top, right, bottom = picture.bounds(box)
    inside: list[Colour] = []
    edges: list[Colour] = []
    further_in: list[Colour] = []
    ring: list[Colour] = []
    before: list[Colour] = []
    after: list[Colour] = []
    for y in range(max(top - _RING, 0), min(bottom + _RING, height)):
        for x in range(max(left - _RING, 0), min(right + _RING, width)):
            pixel = picture.pixel(x, y)
            if not top <= y < bottom:
                ring.append(pixel)
            elif left <= x < right:
                inside.append(pixel)
                deep = min(x - left, right - 1 - x)
                if deep < _EDGE:
                    edges.append(pixel)
                if 1 <= deep <= _EDGE:
                    further_in.append(pixel)
            else:
                ring.append(pixel)
                (before if x < left else after).append(pixel)
    if not inside or not ring:  # off the picture, or all of it
        return None
    own = (
        _field(inside, edges, ring)
        or _chip(inside, edges, ring)
        or _chip(inside, further_in, ring)
        or _filled(inside, edges, ring)
    )
    plate = own or _plate(inside, ring, before, after)
    if own is None:
        framed = _framed(picture, (left, top, right, bottom), inside)
        if framed and (plate is None or _near(plate, inside) < _BETWEEN * len(inside)):
            # A frame's paler edge is near the plate in it.
            plate = next((c for c in among if same_colour(c, framed)), framed)
    if plate is None and among:
        plate = max(among, key=lambda colour: _near(colour, [*inside, *ring]))
    if plate is None:
        return None
    if own is None and among:
        # Either guess gives way to a neighbour's plate there is more of in the
        # box, where letters may have its colour too, and not so much less of at
        # the box's sides, where they thin out.
        def shown(colour: Colour) -> float:
            return sum(_near(colour, part) / len(part) for part in (inside, edges))

        rival = max(among, key=shown)
        if shown(rival) > shown(plate) and _near(rival, inside) > _near(plate, inside):
            plate = rival
    strokes = 1 - _near(plate, inside) / len(inside)
    return Ground(plate, _ink(inside, plate), strokes, sure=own is not None)


def _field(
    inside: Sequence[Colour], edges: Sequence[Colour], ring: Sequence[Colour]
) -> Colour | None:
    field = _most_common(inside)
    share, at_edges, around = (
        _near(field, pixels) / len(pixels) for pixels in (inside, edges, ring)
    )
    if min(share, around) >= _FIELD and at_edges >= _THINNER * share:
        return field
    return None


def _chip(
    inside: Sequence[Colour], edges: Sequence[Colour], ring: Sequence[Colour]
) -> Colour | None:
    if not edges:  # a text cut to a sliver by the picture's edge
        return None
    chip = _most_common(edges)
    if _near(chip, edges) >= _CHIP * len(edges) and _flat(chip, inside, ring):
        return chip
    return None


def _filled(
    inside: Sequence[Colour], edges: Sequence[Colour], ring: Sequence[Colour]
) -> Colour | None:
    """The plate of a text as tight in its chip as letters that touch its ends.
    Heavy letters fill as much, but between them is what is around them."""
    plate = _most_common(inside)
    share, at_edges = (_near(plate, part) / len(part) for part in (inside, edges))
    if share < _MOSTLY or at_edges < _FIELD:
        return None
    around = _most_common(ring)
    between = not same_colour(around, plate) and (
        _near(around, inside) >= _FLAT * len(inside)
    )
    return None if between else plate


def _framed(
    picture: Still,
    bounds: tuple[int, int, int, int],
    inside: Sequence[Colour],
) -> Colour | None:
    """The colour most of the way round inside a text's box, where few letters
    are: that of a strip too busy to show it otherwise."""
    left, top, right, bottom = bounds
    high = min(bottom - top, right - left)
    for deep in range(1, max(2, high // _DEEP)):
        x0, y0, x1, y1 = left + deep, top + deep, right - deep, bottom - deep
        around = [
            *picture.within(x0, y0, x1, y0 + 1),
            *picture.within(x0, y1 - 1, x1, y1),
            *picture.within(x0, y0, x0 + 1, y1),
            *picture.within(x1 - 1, y0, x1, y1),
        ]
        if not around:
            return None
        plate = _most_common(around)
        if _near(plate, around) >= _ROUND * len(around) and _near(
            plate, inside
        ) >= _BETWEEN * len(inside):
            return plate
    return None


def _plate(
    inside: Sequence[Colour],
    ring: Sequence[Colour],
    before: Sequence[Colour],
    after: Sequence[Colour],
) -> Colour | None:
    sides = [*after, *before]
    plates = [
        colour
        for edge in (ring, after, before)
        if edge
        and _flat(colour := _most_common(edge), inside, ring)
        and _near(colour, sides) >= _SIDES * len(sides)
    ]
    return max(plates, key=lambda colour: _near(colour, sides), default=None)


def _flat(colour: Colour, inside: Sequence[Colour], ring: Sequence[Colour]) -> bool:
    """Whether enough of a text's box and the `ring` around it is `colour`."""
    near = _near(colour, inside) + _near(colour, ring)
    return near >= _FLAT * (len(inside) + len(ring))


def _near(colour: Colour, pixels: Sequence[Colour]) -> int:
    """How many of the `pixels` are within `_NEAR` of `colour`."""
    return sum(where(colour, pixels))


def _ink(inside: Sequence[Colour], plate: Colour) -> Colour:
    """The colour of the text on a `plate`: the most common one `inside` its
    box that reads on it, when that is not black, white or grey; else the
    better of black and white."""
    light = luma(plate)
    readable = [pixel for pixel in inside if abs(luma(pixel) - light) >= _CONTRAST]
    if len(readable) >= _INK * len(inside):
        ink = _most_common(readable)
        if max(ink) - min(ink) >= _TINT and not _blurred(ink, plate, inside):
            return ink
    return _BLACK if light > _LIGHT else _WHITE


def _blurred(ink: Colour, plate: Colour, inside: Sequence[Colour]) -> bool:
    """Whether an `ink` is black or white letters blurred into their `plate`."""
    pure = _WHITE if luma(ink) > luma(plate) else _BLACK
    part = median(
        (seen - on) / (full - on)
        for seen, on, full in zip(ink, plate, pure, strict=True)
        if full != on
    )
    if apart(ink, mixed(plate, pure, part)) > _MIXED:
        return False
    nearer = apart(ink, pure) - _MIXED
    further = sum(apart(pixel, pure) < nearer for pixel in inside)
    return further >= _PURE * len(inside)


def apart(a: Colour, b: Colour) -> int:
    """How far two colours are from each other, on the channel they differ most."""
    return max(abs(a[0] - b[0]), abs(a[1] - b[1]), abs(a[2] - b[2]))


def same_colour(a: Colour, b: Colour) -> bool:
    return apart(a, b) <= _NEAR


def luma(colour: Colour) -> float:
    red, green, blue = colour
    return 0.3 * red + 0.59 * green + 0.11 * blue


def _most_common(pixels: Sequence[Colour]) -> Colour:
    def binned(pixel: Colour) -> Colour:
        red, green, blue = pixel
        return (red // _BIN, green // _BIN, blue // _BIN)

    ((common, _),) = Counter(map(binned, pixels)).most_common(1)
    shades = [pixel for pixel in pixels if binned(pixel) == common]
    return middle(shades)


def mixed(start: Colour, end: Colour, share: float) -> Colour:
    """The colour a `share` of the way from `start` to `end`."""
    red, green, blue = (
        round(low + (high - low) * share) for low, high in zip(start, end, strict=True)
    )
    return (red, green, blue)


def middle(colours: Sequence[Colour]) -> Colour:
    """The median of each channel."""
    red, green, blue = (round(median(values)) for values in zip(*colours, strict=True))
    return (red, green, blue)
