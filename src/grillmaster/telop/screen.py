"""What else is on the picture while a translation is up: every text the OCR
scan read, translated or not, and the colours a text is in.

Placement (`placement.py`) sees the translated cards in `telop.cht.json` only;
from here it learns of the text nobody translated (kanji left as written,
recurring names, labels).
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from grillmaster.core.timecode import TimeRange
from grillmaster.media.frames import read_frame
from grillmaster.telop.colour_model import STILL, ColourModel
from grillmaster.telop.colours import colours_of
from grillmaster.telop.reading import number
from grillmaster.telop.scan import MIN_CONFIDENCE, has_japanese, readable_lines

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from grillmaster.media.ffmpeg import FfmpegRunner
    from grillmaster.telop.colour_model import ColourReader
    from grillmaster.telop.colours import LineColours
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

    @property
    def counts(self) -> bool:
        """Whether it is a number, with a unit at most: a rank, a score."""
        return 2 * len(number(self.text)) >= len(self.text)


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


# Where the colours of a line are read: when, the box in fractions of the frame, and the
# text there.
type LookedLine = tuple[float, Box, str]
# Stills read at once.
_READERS = 8


@dataclass(slots=True)
class Screen:
    """The picture a telop layer is drawn over: its `texts`, and the colours of
    `video`, told by a `reader` once for each line."""

    texts: Sequence[ScreenText]
    runner: FfmpegRunner
    video: Path
    reader: ColourReader
    _told: dict[LookedLine, LineColours] = field(default_factory=dict, init=False)

    @classmethod
    def of(cls, scan: TelopScan, runner: FfmpegRunner, video: Path) -> Screen:
        """The picture of a `video` as its `scan` read it."""
        return cls(screen_texts(scan), runner, video, ColourModel())

    def colours(self, cards: Sequence[Sequence[LookedLine]]) -> list[list[LineColours]]:
        """The colours of the lines of each of the `cards`."""
        self._look([line for card in cards for line in card])
        return [[self._told[line] for line in card] for card in cards]

    def _look(self, asked: Sequence[LookedLine]) -> None:
        """Have the colours of the lines `asked` for told, but for those that were."""
        lines = [line for line in dict.fromkeys(asked) if line not in self._told]
        at_once: dict[float, list[int]] = {}
        for n, (time, _, _) in enumerate(lines):
            at_once.setdefault(round(time, 1), []).append(n)

        def cut(time: float) -> list[tuple[int, Any]]:
            still = read_frame(self.runner, self.video, time, STILL)
            return [(n, self.reader.strip(still, lines[n][1])) for n in at_once[time]]

        with ThreadPoolExecutor(_READERS) as pool:
            strips = dict(strip for cuts in pool.map(cut, at_once) for strip in cuts)
        read = self.reader.read(
            [(strips[n], text) for n, (_, _, text) in enumerate(lines)]
        )
        self._told.update(zip(lines, map(colours_of, read), strict=True))


@dataclass(frozen=True, slots=True)
class TelopLayer:
    """The translations to draw and the picture they are drawn over, always
    together: placed blind, they cover the text nobody translated."""

    subtitles: TelopSubtitles
    screen: Screen
