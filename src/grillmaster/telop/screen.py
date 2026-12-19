"""What else is on the picture while a translation is up: every text the OCR
scan read, translated or not, and the flat plates the text is set on.

Placement (`render.py`) sees the translated cards in `telop.cht.json` only;
from here it learns of the text nobody translated (kanji left as written,
recurring names, labels) and whether a card's own plate can carry its
translation (`plates.py`).
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field
from statistics import median
from typing import TYPE_CHECKING

from grillmaster.core.timecode import TimeRange
from grillmaster.media.frames import read_frame
from grillmaster.telop.ocr import SAMPLE_SIZE
from grillmaster.telop.scan import has_japanese, readable_lines

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence
    from pathlib import Path

    from grillmaster.media.ffmpeg import FfmpegRunner
    from grillmaster.telop.scan import Box, TelopScan
    from grillmaster.telop.select import TelopSubtitles

type Colour = tuple[int, int, int]


@dataclass(frozen=True, slots=True)
class ScreenText:
    """One text read on the picture: `box` in fractions of the frame,
    `steady` when it keeps its place while it is up (a scrolling list does
    not, so nothing can be set over it)."""

    span: TimeRange
    box: Box
    japanese: bool
    steady: bool


def screen_texts(scan: TelopScan) -> list[ScreenText]:
    """Every readable text of the scan with its own times: a card's lines
    share theirs only to within a second."""
    return [
        ScreenText(
            TimeRange(start, end), line.box, has_japanese(line.text), line.steady
        )
        for start, end, line in readable_lines(scan)
    ]


# The shape of the picture, in pixels.
_WIDTH, _HEIGHT = SAMPLE_SIZE
# A still is read at this size: enough for a plate's colour.
_STILL = (960, 540)
# A plate's colour is the most common one (in bins this wide per channel) in
# the ring this far around the text, where its strokes do not reach. There is
# a plate when at least `_FLAT` of the box, ring included, is within `_NEAR`
# per channel of that colour: thick outlined text leaves a third of its box
# to the plate, and a plate may be shaded or marbled (70 card lines looked at,
# 2026-12-20). A caption set straight on the picture has no such colour.
_BIN = 32
_RING = 4
_NEAR = 48
_FLAT = 0.25
# Stills kept: the cards of a board come up over a second or so.
_KEPT = 4


@dataclass(frozen=True, slots=True)
class PictureLook:
    """What a render does to the picture before it burns the layers: its
    ffmpeg `filters`, and the geometry among them, about the middle of the
    frame: enlarged by `scale` (across, down), then turned clockwise by
    `radians`. Beside a card that is too little to see; a plate must cover
    its text to the pixel, in the colour the picture ends up with."""

    filters: str
    scale: tuple[float, float]
    radians: float

    def seen(self, box: Box) -> Box:
        """Where a `box` of the source picture ends up (the box around it)."""
        cos, sin = math.cos(self.radians), math.sin(self.radians)
        corners = [
            (
                (x - 0.5) * self.scale[0] * _WIDTH,
                (y - 0.5) * self.scale[1] * _HEIGHT,
            )
            for x in (box[0], box[2])
            for y in (box[1], box[3])
        ]
        xs = [0.5 + (x * cos - y * sin) / _WIDTH for x, y in corners]
        ys = [0.5 + (x * sin + y * cos) / _HEIGHT for x, y in corners]
        return (min(xs), min(ys), max(xs), max(ys))


@dataclass(slots=True)
class Screen:
    """The picture a telop layer is drawn over: its `texts`, and the plates
    of `video`, read a still at a time, as a render with `look` shows it."""

    texts: Sequence[ScreenText]
    runner: FfmpegRunner
    video: Path
    look: PictureLook | None = None
    _stills: dict[float, bytes] = field(
        default_factory=dict[float, bytes], init=False, repr=False
    )

    def seen(self, box: Box) -> Box:
        """Where a `box` of the source picture is on the rendered one."""
        return box if self.look is None else self.look.seen(box)

    def plate(
        self, time: float, box: Box, among: Collection[Colour] = ()
    ) -> Colour | None:
        """The colour of the flat plate the text in `box` is set on at
        `time`; `None` when it is set straight on the picture. With `among`
        (the plates of the board it is on) a text whose surroundings show no
        plate (a tight cell's frame) is on the one it has most of."""
        time = round(time, 1)
        if time not in self._stills:
            if len(self._stills) >= _KEPT:
                del self._stills[next(iter(self._stills))]
            self._stills[time] = read_frame(
                self.runner,
                self.video,
                time,
                _STILL,
                filters=self.look.filters if self.look else None,
            )
        return _plate_colour(self._stills[time], self.seen(box), among)


@dataclass(frozen=True, slots=True)
class TelopLayer:
    """The translations to draw and the picture they are drawn over, always
    together: placed blind, they cover the text nobody translated."""

    subtitles: TelopSubtitles
    screen: Screen


def _plate_colour(still: bytes, box: Box, among: Collection[Colour]) -> Colour | None:
    width, height = _STILL
    left, right = round(box[0] * width), round(box[2] * width)
    top, bottom = round(box[1] * height), round(box[3] * height)
    ring: list[Colour] = []
    inside: list[Colour] = []
    for y in range(max(top - _RING, 0), min(bottom + _RING, height)):
        for x in range(max(left - _RING, 0), min(right + _RING, width)):
            at = (y * width + x) * 3
            pixel = (still[at], still[at + 1], still[at + 2])
            (inside if left <= x < right and top <= y < bottom else ring).append(pixel)
    if not ring:
        return None

    def binned(pixel: Colour) -> Colour:
        red, green, blue = pixel
        return (red // _BIN, green // _BIN, blue // _BIN)

    ((common, _),) = Counter(map(binned, ring)).most_common(1)
    shades = [pixel for pixel in ring if binned(pixel) == common]
    red, green, blue = (round(median(values)) for values in zip(*shades, strict=True))
    pixels = [*inside, *ring]

    def near(colour: Colour) -> int:
        """How many of the pixels are within `_NEAR` of `colour`."""
        r, g, b = colour
        return sum(
            1
            for x, y, z in pixels
            if abs(x - r) <= _NEAR and abs(y - g) <= _NEAR and abs(z - b) <= _NEAR
        )

    around = (red, green, blue)
    if near(around) >= _FLAT * len(pixels):
        return around
    return max(among, key=near, default=None)
