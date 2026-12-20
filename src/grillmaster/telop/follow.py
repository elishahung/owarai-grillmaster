"""Plates follow their text: what is set over a text is up for as long as that
text is, and again each time it comes back in the same place.

A text that is on screen for long over the episode (a table's headings) is
translated once (`boards.py`, `returning.py`), and a card's lines need not
leave together: the headings of one table were Chinese, Japanese and half of
each by turns. Beside its card such a translation would be in the way for
minutes; over it, it is the picture that has changed.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from functools import reduce
from typing import TYPE_CHECKING

from grillmaster.core.timecode import TimeRange
from grillmaster.telop.geometry import Rect, span
from grillmaster.telop.placement import ONE_TEXT, on_canvas
from grillmaster.telop.reading import Bands, key, misread, same_place
from grillmaster.telop.scan import SAMPLE_FPS, card_inset
from grillmaster.telop.surface import Look, surface_of

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence

    from grillmaster.subtitles.ass import PictureBox
    from grillmaster.telop.ground import Ground
    from grillmaster.telop.placement import Card, Placed
    from grillmaster.telop.screen import Screen
    from grillmaster.telop.surface import Surface

# A text is covered when this share of it is.
_COVERED = 0.8
# The scan loses a text for a moment (a flash, a misreading): spans this close
# are one.
_LOST_S = 1.1
# For longer it may still be there, when what it is set on is.
_GONE_S = 5.0
# Another showing this short is a flash.
_BRIEF_S = 1.5


class TextTimes:
    """When each text of the `screen` is up, and where on the canvas."""

    def __init__(self, screen: Screen, frame: PictureBox) -> None:
        inset = card_inset(SAMPLE_FPS)
        self._reads = Bands[_Read]()
        for text in screen.texts:
            if text.steady:
                read = _Read(
                    text.span.padded(-inset),
                    on_canvas(text.box, frame),
                    key(text.text),
                )
                self._reads.add(read.rect, read)

    def of(self, card: Card) -> list[TimeRange]:
        """When all the texts a translation stands for are in their place."""
        up = [
            self._times(key(text), line)
            for text, line in zip(card.texts, card.own, strict=False)
        ]
        return reduce(_both, up) if up else []

    def _times(self, text: str, line: Rect) -> list[TimeRange]:
        """When the `text` is where `line` is: whenever it is read there, and
        while what is read there right before or after is much like it."""
        here = [each for each in self._reads.near(line) if same_place(each.rect, line)]
        sure = [each.time for each in here if each.key == text]
        alike = [each.time for each in here if misread(each.key, text)]
        return [
            time
            for time in _joined([*sure, *alike])
            if any(time.overlaps(known) for known in sure)
        ]

    def showings(self, card: Card, surface: Surface) -> list[TimeRange]:
        """When a translation is over its texts: with its card and each other time
        they are there for a while, through the moments the scan loses them with
        their `surface` still there."""
        joined = _joined(
            [card.up, *self.of(card)],
            lambda gap: (
                gap.duration <= _GONE_S and surface.there_between(gap.start, gap.end)
            ),
        )
        return [
            surface.reaching(time, _GONE_S) if time.overlaps(card.up) else time
            for time in joined
            if time.duration >= _BRIEF_S or time.overlaps(card.up)
        ]

    def comes_back(self, card: Card, cards: Iterable[Card]) -> bool:
        """Whether its texts are up at a time when none of the `cards` is for
        them."""
        again = [time for time in self.of(card) if not time.overlaps(card.up)]
        if not again:
            return False
        taken = [other.up for other in cards if _share_a_text(other, card)]
        return any(not any(time.overlaps(other) for other in taken) for time in again)


def following(
    placed: Sequence[Placed], screen: Screen, frame: PictureBox
) -> list[Placed]:
    """The `placed` translations, those on plates as long as their texts are up
    and once more for each time these come back untranslated."""
    times = TextTimes(screen, frame)
    on_plates = [each for each in placed if each.plates]
    followed: list[Placed] = []
    for n, each in enumerate(on_plates):
        surface = surface_of(screen, each.card, _spots(each), frame)
        others = [
            *followed,
            *on_plates[n + 1 :],
            *(p for p in placed if not p.plates and not _covers(each, p.card)),
        ]
        taken = [p.card.up for p in others if _share_a_text(p.card, each.card)]
        showings: list[TimeRange] = []
        for up in times.showings(each.card, surface):
            if not any(up.overlaps(other) for other in taken):
                showings.append(up)
            elif up.overlaps(each.card.up):
                showings.append(each.card.up)
        looks = surface.over(showings)
        if looks is None:
            # `settle.py` found it steady, on its texts' boxes and not its plates':
            # that stands with its card, its place beside which is given up.
            own = tuple(ground for _, ground in _spots(each))
            looks = [
                Look(time, own) for time in showings if time.overlaps(each.card.up)
            ]
        followed += [_at(each, look) for look in looks]
    # Where the same texts have a plate for most of its time now, nothing is left
    # to say beside them.
    beside = [
        each
        for each in placed
        if not each.plates
        and not any(
            2 * each.card.shown.overlap(other.card.up) >= each.card.shown.duration
            and _covers(other, each.card)
            for other in followed
        )
    ]
    return sorted([*followed, *beside], key=lambda each: each.card.item.start)


@dataclass(frozen=True, slots=True)
class _Read:
    """A text read at a `time` in one place."""

    time: TimeRange
    rect: Rect
    key: str


def _both(times: Sequence[TimeRange], others: Sequence[TimeRange]) -> list[TimeRange]:
    """When one of the `times` and one of the `others` is."""
    return [
        TimeRange(max(a.start, b.start), min(a.end, b.end))
        for a in times
        for b in others
        if a.overlaps(b)
    ]


def _joined(
    times: Iterable[TimeRange], lasts: Callable[[TimeRange], bool] | None = None
) -> list[TimeRange]:
    """The `times` without the moments lost between them, or the gaps it `lasts`
    through."""
    joined: list[TimeRange] = []
    for time in sorted(times, key=lambda time: time.start):
        if joined and (
            time.start - joined[-1].end <= _LOST_S
            or (lasts is not None and lasts(TimeRange(joined[-1].end, time.start)))
        ):
            joined[-1] = joined[-1].joined(time)
        else:
            joined.append(time)
    return joined


def _share_a_text(card: Card, other: Card) -> bool:
    """Whether both stand for a text in one place, in whatever boxes it was
    read: two translations would lie on each other."""
    return any(
        line.collides(theirs, ONE_TEXT) for line in card.own for theirs in other.own
    )


def _covers(placed: Placed, card: Card) -> bool:
    """Whether the plates cover every text the `card` is for."""
    return all(
        any(plate.box.hides(line, _COVERED) for plate in placed.plates or ())
        for line in card.own
    )


def _spots(each: Placed) -> list[tuple[Rect, Ground]]:
    """The texts under the plates of a translation, each with what it is set on."""
    return [
        (
            span([line for line in each.card.own if line.overlap(plate.box)]),
            plate.ground,
        )
        for plate in each.plates or ()
    ]


def _at(each: Placed, look: Look) -> Placed:
    """`each` for the time of a `look`, in the colours its texts are in then."""
    up = look.time
    item = each.card.item.model_copy(update={"start": up.start, "end": up.end})
    plates = [
        replace(plate, ground=ground)
        for plate, ground in zip(each.plates or (), look.grounds, strict=True)
    ]
    return replace(each, card=replace(each.card, item=item), plates=plates)
