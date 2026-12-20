"""Plates follow their text: what is set over a text is up for as long as that
text is, and again each time it comes back in the same place.

The selector is offered a text that is on screen for long over the episode (a
table's headings) only on a board that leaves with it (`boards.py`), and a
card's lines need not leave together: the headings of one table were Chinese,
Japanese and half of each by turns. Beside its card such a translation would be
in the way for minutes; over it, it is the picture that has changed.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from functools import reduce
from typing import TYPE_CHECKING

from grillmaster.core.timecode import TimeRange
from grillmaster.telop.geometry import Rect, span
from grillmaster.telop.placement import ONE_TEXT, frame_box, on_canvas
from grillmaster.telop.scan import SAMPLE_FPS, card_inset, normalize

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from grillmaster.subtitles.ass import PictureBox
    from grillmaster.telop.placement import Card, Placed
    from grillmaster.telop.plates import Plate
    from grillmaster.telop.screen import Screen

# A text is in the same place when each side is within this share of its height:
# the box read for it varies by a few pixels.
_SAME_PLACE = 0.25
# A text is covered when this share of it is.
_COVERED = 0.8
# The scan loses a text for a moment (a flash, a misreading): spans this close
# are one.
_LOST_S = 1.1


class TextTimes:
    """When each text of the `screen` is up, and where on the canvas."""

    def __init__(self, screen: Screen, frame: PictureBox) -> None:
        inset = card_inset(SAMPLE_FPS)
        self._texts: defaultdict[str, list[tuple[TimeRange, Rect]]] = defaultdict(list)
        for text in screen.texts:
            if text.steady:
                up = text.span.padded(-inset)
                self._texts[normalize(text.text)].append(
                    (up, on_canvas(text.box, frame))
                )

    def of(self, card: Card) -> list[TimeRange]:
        """When all the texts a translation stands for are in their place."""
        up = [
            _joined(
                time
                for time, rect in self._texts.get(normalize(text), ())
                if _same_place(rect, line)
            )
            for text, line in zip(card.texts, card.own, strict=False)
        ]
        return reduce(_both, up) if up else []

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
    followed = list(on_plates)
    for n, each in enumerate(on_plates):
        wanted = [time for time in times.of(each.card) if not each.card.up.holds(time)]
        if not wanted:
            continue
        others = [
            *(other for m, other in enumerate(followed) if m != n),
            *(p for p in placed if not p.plates and not _covers(each, p.card)),
        ]
        taken = [p.card.up for p in others if _share_a_text(p.card, each.card)]
        for time in wanted:
            own = followed[n].card.up
            here = time.overlaps(own)
            up = own.joined(time) if here else time
            if any(up.overlaps(other) for other in taken):
                continue
            if (then := _at(each, up, screen, frame)) is None:
                continue
            if here:
                followed[n] = then
            else:
                followed.append(then)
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


def _both(times: Sequence[TimeRange], others: Sequence[TimeRange]) -> list[TimeRange]:
    """When one of the `times` and one of the `others` is."""
    return [
        TimeRange(max(a.start, b.start), min(a.end, b.end))
        for a in times
        for b in others
        if a.overlaps(b)
    ]


def _joined(times: Iterable[TimeRange]) -> list[TimeRange]:
    joined: list[TimeRange] = []
    for time in sorted(times, key=lambda time: time.start):
        if joined and time.start - joined[-1].end <= _LOST_S:
            joined[-1] = joined[-1].joined(time)
        else:
            joined.append(time)
    return joined


def _same_place(rect: Rect, line: Rect) -> bool:
    near = _SAME_PLACE * line.height
    return all(
        abs(a - b) <= near
        for a, b in (
            (rect.x0, line.x0),
            (rect.y0, line.y0),
            (rect.x1, line.x1),
            (rect.y1, line.y1),
        )
    )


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


def _at(
    each: Placed, up: TimeRange, screen: Screen, frame: PictureBox
) -> Placed | None:
    """`each` at another time, in the colours its texts are in by then; `None`
    when one of them shows no plate."""
    item = each.card.item.model_copy(update={"start": up.start, "end": up.end})
    card = replace(each.card, item=item)
    plates: list[Plate] = []
    for plate in each.plates or ():
        text = span([line for line in card.own if line.overlap(plate.box)])
        ground = screen.ground(
            card.looked_at, frame_box(text, frame), {plate.ground.plate}
        )
        if ground is None:
            return None
        plates.append(replace(plate, ground=ground))
    return replace(each, card=card, plates=plates)
