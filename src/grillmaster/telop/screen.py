"""What else is on the picture while a translation is up: every text the OCR
scan read, translated or not, and the flat plates the text is set on.

Placement (`render.py`) sees the translated cards in `telop.cht.json` only;
from here it learns of the text nobody translated (kanji left as written,
recurring names, labels) and whether a card's own plate can carry its
translation (`plates.py`).
"""

from __future__ import annotations

import math
from bisect import bisect_left
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from grillmaster.core.timecode import TimeRange
from grillmaster.media.frames import read_frame, read_keyframes
from grillmaster.telop.fill import fill
from grillmaster.telop.ground import (
    cell_around,
    letters_around,
    main_colour,
    on_strip,
    patch,
    read_ground,
    where,
)
from grillmaster.telop.ocr import SAMPLE_SIZE
from grillmaster.telop.scan import has_japanese, readable_lines

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence
    from pathlib import Path

    from grillmaster.media.ffmpeg import FfmpegRunner
    from grillmaster.media.frames import Keyframes
    from grillmaster.telop.ground import Colour, Ground
    from grillmaster.telop.scan import Box, TelopScan
    from grillmaster.telop.select import TelopSubtitles


@dataclass(frozen=True, slots=True)
class ScreenText:
    """One `text` read on the picture: `box` in fractions of the frame,
    `steady` when it keeps its place while it is up (a scrolling list does
    not, so nothing can be set over it)."""

    span: TimeRange
    box: Box
    text: str
    steady: bool

    @property
    def informs(self) -> bool:
        """Whether a viewer loses something when it is hidden: Japanese text, a
        date, a price, a score; not a logo or a mark."""
        return has_japanese(self.text) or any(map(str.isdecimal, self.text))


def screen_texts(scan: TelopScan) -> list[ScreenText]:
    """Every readable text of the scan with its own times: a card's lines
    share theirs only to within a second."""
    return [
        ScreenText(
            TimeRange(start, end),
            line.box,
            line.text,
            line.steady,
        )
        for start, end, line in readable_lines(scan)
    ]


# The shape of the picture, in pixels.
_WIDTH, _HEIGHT = SAMPLE_SIZE
# A still is read at this size: enough for a plate's colour and the lines
# around it.
_STILL = (960, 540)
# Stills kept (1.5 MB each): the cards of a board are gone through one by one,
# each at every time it comes back, then painted from the same stills.
_KEPT = 160
# The size keyframes are kept at: all of them are, some hundred MB an hour.
_KEYFRAME = (320, 180)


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
    of `video`, read a still at a time, as a render with `look` shows it.
    Without `plates` every translation goes beside its text, none over it."""

    texts: Sequence[ScreenText]
    runner: FfmpegRunner
    video: Path
    look: PictureLook | None = None
    plates: bool = True
    # The colours strips and cells were seen to change to (`surface.py`).
    lit: set[Colour] = field(default_factory=set["Colour"], init=False, repr=False)
    _keyframes: Keyframes | None = field(default=None, init=False, repr=False)
    _grounds: dict[tuple[float, Box, frozenset[Colour]], Ground | None] = field(
        default_factory=dict["tuple[float, Box, frozenset[Colour]]", "Ground | None"],
        init=False,
        repr=False,
    )
    # By time and the render's filters, if it is one of the render.
    _stills: dict[tuple[float, str | None], bytes] = field(
        default_factory=dict[tuple[float, str | None], bytes], init=False, repr=False
    )

    def seen(self, box: Box) -> Box:
        """Where a `box` of the source picture is on the rendered one."""
        return box if self.look is None else self.look.seen(box)

    def ground(
        self, time: float, box: Box, among: Collection[Colour] = ()
    ) -> Ground | None:
        """What the text in `box` is set on at `time` (`read_ground`)."""
        asked = (round(time, 1), box, frozenset(among))
        if asked not in self._grounds:
            self._grounds[asked] = read_ground(
                self._still(time), _STILL, self.seen(box), among
            )
        return self._grounds[asked]

    def where(self, time: float, box: Box, colour: Colour) -> list[bool]:
        """Which pixels of a `box` have a `colour` at `time`, at the keyframes'
        size."""
        return where(colour, self._patch(time, box))

    def main_colour(self, time: float, box: Box) -> Colour | None:
        """The colour there is most of in a `box` at `time`, at that size."""
        return main_colour(self._patch(time, box))

    def _patch(self, time: float, box: Box) -> list[Colour]:
        keys = self.keyframes
        n = bisect_left(keys.times, time)
        if n < len(keys.times) and keys.times[n] == time:
            return patch(keys.frame(n), keys.size, self.seen(box))
        by = _STILL[0] // keys.size[0]
        return patch(self._still(time), _STILL, self.seen(box), by)

    @property
    def keyframes(self) -> Keyframes:
        """The whole video a look every few seconds, in the render's colours."""
        if self._keyframes is None:
            self._keyframes = read_keyframes(
                self.runner,
                self.video,
                _KEYFRAME,
                filters=None if self.look is None else self.look.filters,
            )
        return self._keyframes

    # Where things are is told from the source picture, whatever the look: the
    # rendered one is turned a little, and the edges of a cell read there were a
    # few pixels off, inside the letters of a text that fills it.
    def cell_around(self, time: float, text: Box, outer: Box, plate: Colour) -> Box:
        """`ground.cell_around` at `time`, in fractions of the source picture."""
        return cell_around(self._still(time, source=True), _STILL, text, outer, plate)

    def letters_around(self, time: float, text: Box, outer: Box, plate: Colour) -> Box:
        """`ground.letters_around` at `time`, in fractions of the source
        picture."""
        return letters_around(
            self._still(time, source=True), _STILL, text, outer, plate
        )

    def on_strip(
        self, time: float, text: Box, outer: Box, plate: Colour, *, vertical: bool
    ) -> bool:
        """`ground.on_strip` at `time`."""
        still = self._still(time, source=True)
        return on_strip(still, _STILL, text, outer, plate, vertical=vertical)

    def fill(self, time: float, box: Box, ground: Ground) -> list[tuple[Box, Colour]]:
        """`fill.fill` at `time`: the pieces are where they are painted, on the
        rendered picture."""
        return fill(self._still(time), _STILL, self.seen(box), ground)

    def _still(self, time: float, *, source: bool = False) -> bytes:
        """The picture at `time` as rendered, or as the `source` has it."""
        filters = None if source or self.look is None else self.look.filters
        at = (round(time, 1), filters)
        if at not in self._stills:
            if len(self._stills) >= _KEPT:
                del self._stills[next(iter(self._stills))]
            self._stills[at] = read_frame(
                self.runner, self.video, at[0], _STILL, filters=filters
            )
        return self._stills[at]


@dataclass(frozen=True, slots=True)
class TelopLayer:
    """The translations to draw and the picture they are drawn over, always
    together: placed blind, they cover the text nobody translated."""

    subtitles: TelopSubtitles
    screen: Screen
