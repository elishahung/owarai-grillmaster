"""What a text is set on for as long as it is there. A box over it has one
colour; on a picture that moves on behind the text it would be a patch of another
one by turns. So a text's surface is looked at all through its time before
anything goes over it: it stays the same, or it is a strip or a cell, known for
sure, that changes as a whole (a row lit up), in which case the box changes with it.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from itertools import takewhile
from typing import TYPE_CHECKING

from grillmaster.core.timecode import TimeRange
from grillmaster.telop.geometry import span
from grillmaster.telop.ground import in_place, same_colour, share
from grillmaster.telop.placement import faded_in, frame_box, on_canvas

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence

    from grillmaster.subtitles.ass import PictureBox
    from grillmaster.telop.geometry import Rect
    from grillmaster.telop.ground import Colour, Ground
    from grillmaster.telop.placement import Card
    from grillmaster.telop.scan import Box
    from grillmaster.telop.screen import Screen

# A text is not looked at this close to its end.
_EDGE_S = 0.5
# The surface is still there while this share of what it showed around the letters
# shows, and the letters too while it is this much like it.
_STILL_THERE = 0.6
_AS_MUCH = 0.2
# And while where it shows correlates this much with where it did: a white shirt can
# show as much white as a table's row
# (docs/reports/2026-12-21_telop-plates-after-their-text.md).
_IN_PLACE = 0.3
# Looks that may find neither (a hand, a flash).
_MISSED = 0.2
# A change of colour is timed to this, and one shorter than this is none.
_TIMED_S = 0.2
_FLASH_S = 0.6
# What a strip about as high as its text ends within, in the text's height.
STRIP = 1.0
# Rows this close, in the height of the lower of the two, are on one plate (a group
# name over a name) when neither is higher than this many times the other (a caption
# by a small label).
_NEXT_ROW = 0.5
_LIKE_ROW = 2.0


@dataclass(frozen=True, slots=True)
class Spot:
    """One text by its box on the frame, what it is set on, and the box just
    around it and the rows next to it, which a plate about as big as them does not
    fill."""

    box: Box
    around: Box
    ground: Ground
    vertical: bool


@dataclass(frozen=True, slots=True)
class Look:
    """What each of a card's texts is set on for a `time`."""

    time: TimeRange
    grounds: tuple[Ground, ...]


@dataclass(frozen=True, slots=True)
class _Seen:
    """A `ground` a spot was seen on, and which of its pixels showed the plate."""

    ground: Ground
    shown: list[bool]

    def still(self, now: list[bool]) -> bool:
        """Whether the plate shows `now` as it did around the letters."""
        before = share(self.shown)
        return (
            abs(share(now) - before) <= _AS_MUCH * before
            and in_place(self.shown, now) >= _IN_PLACE
        )


class Surface:
    """What the `spots` of one card are set on, first seen at `time`."""

    def __init__(self, screen: Screen, spots: Sequence[Spot], time: float) -> None:
        self._screen = screen
        self._spots = spots
        self._time = time
        # The grounds each spot has been seen on.
        self._known = [[self._seen(spot, spot.ground, time)] for spot in spots]
        # The colours seen there that were the picture's.
        self._pictures: list[list[Colour]] = [[] for _ in spots]

    def _seen(self, spot: Spot, ground: Ground, time: float) -> _Seen:
        return _Seen(ground, self._screen.where(time, spot.box, ground.plate))

    def there(self, time: float) -> bool:
        """Whether the texts look to be there at `time`, read or not: their
        surfaces show, no more of them than with letters on, and around the same
        letters."""
        return all(
            any(
                seen.still(self._screen.where(time, spot.box, seen.ground.plate))
                for seen in known
            )
            for spot, known in zip(self._spots, self._known, strict=True)
        )

    def there_between(self, start: float, end: float) -> bool:
        """`there` all through a gap in what was read."""
        keys = self._keys(start + _EDGE_S, end - _EDGE_S)
        return all(map(self.there, keys or [(start + end) / 2]))

    def reaching(self, time: TimeRange, longest: float) -> TimeRange:
        """A `time` with the moments before and after it, up to the `longest`, the
        texts are `there` without having been read."""
        first = max(time.start - longest, 0.0)
        # There is nothing to look at past the end of the video.
        last = min(time.end + longest, self._screen.keyframes.end - _TIMED_S)
        before = self._keys(first, time.start - _EDGE_S)[::-1]
        after = self._keys(time.end + _EDGE_S, last)
        return TimeRange(
            self._reach(time.start, before, first), self._reach(time.end, after, last)
        )

    def _reach(self, edge: float, keys: Sequence[float], limit: float) -> float:
        there = list(takewhile(self.there, keys))
        # The nearest may be of another showing, with a gap before this one.
        if not there or not self.there((edge + there[0]) / 2):
            return edge
        gone = keys[len(there)] if len(there) < len(keys) else limit
        return _turn(self.there, there[-1], gone, _EDGE_S)[0]

    def _keys(self, start: float, end: float) -> list[float]:
        times = self._screen.keyframes.times
        return times[bisect_left(times, start) : bisect_right(times, end)]

    def _looks(self, showing: TimeRange) -> list[float]:
        """At each keyframe once it has faded in, or just then."""
        start = faded_in(showing.start, showing.end)
        return self._keys(start, showing.end - _EDGE_S) or [start]

    def over(self, showings: Sequence[TimeRange]) -> list[Look] | None:
        """What the texts are set on over the `showings`, in spans of one colour
        each; `None` when it is the picture, or changes like one. A showing most
        looks do not find the surface in is none of it, not moments missed: the
        colour of the others would be a patch there."""
        every = [(showing, self._looks(showing)) for showing in showings]
        missed = _MISSED * sum(len(times) for _, times in every)
        kept: list[tuple[TimeRange, list[float], list[tuple[Ground, ...] | None]]] = []
        for showing, times in every:
            seen = [self._at(time) for time in times]
            lost = seen.count(None)
            missed -= lost
            if missed < 0:
                return None
            if 2 * lost <= len(seen):
                kept.append((showing, times, seen))
            elif showing.start <= self._time < showing.end:
                return None
        return [look for each in kept for look in self._spans(*each)]

    def _spans(
        self,
        showing: TimeRange,
        times: Sequence[float],
        looks: Sequence[tuple[Ground, ...] | None],
    ) -> list[Look]:
        now = next(look for look in looks if look is not None)
        start, before = showing.start, showing.start
        spans: list[Look] = []
        for time, look in zip(times, looks, strict=True):
            if look is not None and look != now:
                changed = self._changed(before, time, now)
                if changed - start >= _FLASH_S:
                    spans.append(Look(TimeRange(start, changed), now))
                    start = changed
                now = look
            before = time
        return [*spans, Look(TimeRange(start, showing.end), now)]

    def _changed(self, before: float, after: float, now: tuple[Ground, ...]) -> float:
        """When, between two looks, it stopped being as it is `now`."""
        return _turn(lambda time: self._at(time) == now, before, after, _TIMED_S)[1]

    def _at(self, time: float) -> tuple[Ground, ...] | None:
        grounds = [self._ground(n, time) for n in range(len(self._spots))]
        found = tuple(ground for ground in grounds if ground is not None)
        return found if len(found) == len(grounds) else None

    def _ground(self, n: int, time: float) -> Ground | None:
        """What the `n`th spot is set on at `time`; `None` for the picture."""
        screen, spot, known = self._screen, self._spots[n], self._known[n]
        for seen in known:
            shows = share(screen.where(time, spot.box, seen.ground.plate))
            # One that did not show then cannot still be there.
            if shows >= _STILL_THERE * share(seen.shown) > 0:
                return seen.ground
        if not spot.ground.sure:
            return None
        # A new colour is looked at closely once.
        colour, pictures = screen.main_colour(time, spot.box), self._pictures[n]
        if colour is None or any(same_colour(colour, other) for other in pictures):
            return None
        # One that a row of the table was clearly lit up in may be less clear here.
        lit = {other for other in screen.lit if same_colour(colour, other)}
        ground = screen.ground(time, spot.box, lit)
        if (
            ground is None
            or not (ground.sure or lit)
            or any(same_colour(ground.plate, seen.ground.plate) for seen in known)
            or not screen.on_strip(
                time, spot.box, spot.around, ground.plate, vertical=spot.vertical
            )
        ):
            pictures.append(colour)
            return None
        if ground.sure:
            screen.lit.add(ground.plate)
        known.append(self._seen(spot, ground, time))
        return ground


def surface_of(
    screen: Screen,
    card: Card,
    texts: Iterable[tuple[Rect, Ground]],
    frame: PictureBox,
) -> Surface:
    """What the `texts` of a `card` are set on."""
    at = card.looked_at
    up = [
        on_canvas(text.box, frame)
        for text in screen.texts
        if text.span.start <= at < text.span.end
    ]
    return Surface(
        screen,
        [
            Spot(
                frame_box(text, frame),
                frame_box(
                    _with_rows(card, text, up).grown(STRIP * card.character), frame
                ),
                ground,
                card.vertical,
            )
            for text, ground in texts
        ],
        at,
    )


def _with_rows(card: Card, text: Rect, up: Iterable[Rect]) -> Rect:
    """A `text` of a `card` with those of the texts `up` that are the rows right
    above and below it."""
    laid = card.lay(text)
    rows = [laid]
    for other in map(card.lay, up):
        shared = min(laid.x1, other.x1) - max(laid.x0, other.x0)
        low, high = sorted((laid.height, other.height))
        if (
            shared > 0
            and high <= _LIKE_ROW * low
            and laid.distance(other) <= _NEXT_ROW * low
        ):
            rows.append(other)
    return card.stand(span(rows))


def _turn(
    holds: Callable[[float], bool], last: float, gone: float, within: float
) -> tuple[float, float]:
    """The `last` time something holds and the first it is `gone`, brought
    `within` so much of each other."""
    while abs(gone - last) > within:
        middle = (last + gone) / 2
        if holds(middle):
            last = middle
        else:
            gone = middle
    return last, gone
