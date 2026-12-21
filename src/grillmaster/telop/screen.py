"""What else is on the picture while a translation is up: every text the OCR
scan read, translated or not, and the colours a text is in.

Placement (`placement.py`) sees the translated cards in `telop.cht.json` only;
from here it learns of the text nobody translated (kanji left as written,
recurring names, labels).
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import TYPE_CHECKING

from grillmaster.core.timecode import TimeRange
from grillmaster.media.frames import read_frame
from grillmaster.telop.colours import STILL, look_of
from grillmaster.telop.scan import MIN_CONFIDENCE, has_japanese, readable_lines

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from grillmaster.media.ffmpeg import FfmpegRunner
    from grillmaster.telop.colours import Look
    from grillmaster.telop.scan import Box, TelopScan
    from grillmaster.telop.select import TelopSubtitles

# Lettering drawn for a card is often misread, yet there is a text: one read with at
# least this much confidence is kept, though not `sure`.
_UNSURE = 0.5


@dataclass(frozen=True, slots=True)
class ScreenText:
    """One `text` read on the picture: `box` in fractions of the frame; `sure` when it
    was read well enough to be a card's line."""

    span: TimeRange
    box: Box
    text: str
    sure: bool = True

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
    piece of a longer text. One that is not `sure` only when it `informs`."""
    texts = [
        ScreenText(
            TimeRange(start, end),
            line.box,
            line.text,
            sure=line.confidence >= MIN_CONFIDENCE,
        )
        for start, end, line in readable_lines(scan, characters=1, confidence=_UNSURE)
        if len(line.text) > 1 or line.text.isascii()
    ]
    return [text for text in texts if text.sure or text.informs]


# Stills read at once: ffmpeg's decoding and the reading of colours both take time.
_READERS = 8


@dataclass(slots=True)
class Screen:
    """The picture a telop layer is drawn over: its `texts`, and the colours of
    `video`."""

    texts: Sequence[ScreenText]
    runner: FfmpegRunner
    video: Path

    def looks(self, texts: Sequence[tuple[float, Box]]) -> list[Look]:
        """The look of each of the `texts`, named by the time and the box it is in
        (`look_of`)."""
        boxes: dict[float, set[Box]] = {}
        for time, box in texts:
            boxes.setdefault(round(time, 1), set()).add(box)

        def read(at: float) -> dict[Box, Look]:
            still = read_frame(self.runner, self.video, at, STILL)
            return {box: look_of(still, box) for box in boxes[at]}

        with ThreadPoolExecutor(_READERS) as pool:
            found = dict(zip(boxes, pool.map(read, boxes), strict=True))
        return [found[round(time, 1)][box] for time, box in texts]


@dataclass(frozen=True, slots=True)
class TelopLayer:
    """The translations to draw and the picture they are drawn over, always
    together: placed blind, they cover the text nobody translated."""

    subtitles: TelopSubtitles
    screen: Screen
