"""What else is on the picture while a translation is up: every text the OCR
scan read, translated or not, and the colours a text is in.

Placement (`placement.py`) sees the translated cards in `telop.cht.json` only;
from here it learns of the text nobody translated (kanji left as written,
recurring names, labels).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from grillmaster.core.timecode import TimeRange
from grillmaster.media.frames import read_frame
from grillmaster.telop.colours import look_of
from grillmaster.telop.scan import has_japanese, readable_lines

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from grillmaster.media.ffmpeg import FfmpegRunner
    from grillmaster.telop.colours import Look
    from grillmaster.telop.scan import Box, TelopScan
    from grillmaster.telop.select import TelopSubtitles


@dataclass(frozen=True, slots=True)
class ScreenText:
    """One `text` read on the picture: `box` in fractions of the frame."""

    span: TimeRange
    box: Box
    text: str

    @property
    def informs(self) -> bool:
        """Whether a viewer loses something when it is hidden: Japanese text, a
        date, a price, a score, the one letter of a group or an answer; not a logo
        or a mark."""
        return (
            has_japanese(self.text)
            or any(map(str.isdecimal, self.text))
            or (len(self.text) == 1 and self.text.isalpha())
        )


def screen_texts(scan: TelopScan) -> list[ScreenText]:
    """Every readable text of the scan with its own times: a card's lines
    share theirs only to within a second. A letter or a digit by itself too, which no
    card has: it names a group or an answer. Another single character is mostly a
    piece of a longer text."""
    return [
        ScreenText(TimeRange(start, end), line.box, line.text)
        for start, end, line in readable_lines(scan, characters=1)
        if len(line.text) > 1 or line.text.isascii()
    ]


# A still is read at this size: enough for the colour of a text.
_STILL = (960, 540)
# Stills kept (1.5 MB each): the cards of one moment are gone through one by one.
_KEPT = 8


@dataclass(slots=True)
class Screen:
    """The picture a telop layer is drawn over: its `texts`, and the colours of
    `video`, read a still at a time."""

    texts: Sequence[ScreenText]
    runner: FfmpegRunner
    video: Path
    _stills: dict[float, bytes] = field(
        default_factory=dict[float, bytes], init=False, repr=False
    )

    def look(self, time: float, box: Box) -> Look:
        """The look of a note on the text in `box` at `time` (`look_of`)."""
        at = round(time, 1)
        if at not in self._stills:
            if len(self._stills) >= _KEPT:
                del self._stills[next(iter(self._stills))]
            self._stills[at] = read_frame(self.runner, self.video, at, _STILL)
        return look_of(self._stills[at], _STILL, box)


@dataclass(frozen=True, slots=True)
class TelopLayer:
    """The translations to draw and the picture they are drawn over, always
    together: placed blind, they cover the text nobody translated."""

    subtitles: TelopSubtitles
    screen: Screen
