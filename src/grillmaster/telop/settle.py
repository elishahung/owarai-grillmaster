"""Where every translation goes once the whole `Screen` is known: every text
the OCR scan read, not only the translated cards `placement.py` sees.

There are two ways, and neither covers the artwork (owner, 2026-12-21):

- beside its card (`beside_cards`), for a translation that comes up with
  few others and finds a place there;
- as a small note against its text (`margin.py`), as are all of many that come up
  together. One that would hide another text is not drawn.

A spot beside a card is left only for untranslated text it lies on, so the rest keep
theirs exactly (taken as obstacles by every translation, such texts made as many spots
worse as better, 2026-10-28: docs/reports/2026-12-20_telop-hiding-untranslated-text.md):
one that hides it always, one on its edge when there is a free spot by the card.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import partial
from itertools import pairwise
from math import inf
from statistics import median
from typing import TYPE_CHECKING

from grillmaster.telop.align import in_list
from grillmaster.telop.boards import together
from grillmaster.telop.geometry import Rect, span
from grillmaster.telop.margin import SMALLEST, note_align, note_size, notes_on
from grillmaster.telop.placement import (
    CLEAR,
    COVER_DIALOGUE,
    CROWDED,
    GAP,
    MARGIN_V,
    Placed,
    ambiguous,
    beside_cards,
    boxes_up_with,
    hidden,
    on_canvas,
    up_with,
)
from grillmaster.telop.scan import CARD_TIMING_S

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Sequence

    from grillmaster.subtitles.ass import PictureBox
    from grillmaster.telop.placement import Card, Cue
    from grillmaster.telop.screen import ScreenText

# A translation hides an untranslated text (`ScreenText.informs`) when it covers
# this share of it, or lies on it with `_ON` of itself.
_HIDES = 0.3
_ON = 0.5
# Text set in characters under this share of the card's own is left out of
# account: prints and props behind a caption, mostly.
_SMALL_TEXT = 0.5
# Share of the smaller of a text the scan read and a card's line that makes
# them the same one, read in part or with more around it.
_SAME_TEXT = 0.6
# This many translations coming up `together` are a crowd, and so are fewer set alike
# in a row or a column (`align.in_list`): beside their cards they cover what is between
# the texts (the faces over name plates) or push each other out of place, and a few
# set apart from the rest looked out of line (owner, 2026-12-21).
_CROWD = 5
# One whose text is this many times as high as the crowd's usual one is a caption up
# at the same time, and settled by itself.
_CAPTION = 2.0
# A text is between a translation and its card when it fills this much of the gap
# between the two, or of itself.
_BETWEEN = 0.25
# What trying the next spot of `_free_spot` costs, against `COVER_DIALOGUE`.
_LATER_SPOT = 0.1


def settled(
    cards: Sequence[Card],
    shown: Sequence[ScreenText],
    frame: PictureBox,
    cues: Sequence[Cue],
    *,
    clear_covered: bool,
) -> list[Placed]:
    """Every translation where it is drawn, off the texts `shown` on the picture;
    `cards` in the order they come up."""
    texts = [(text, on_canvas(text.box, frame)) for text in shown]
    arounds = [_surroundings(card, cards, texts) for card in cards]
    notes = _Notes(cards, arounds, frame, cues)
    placed: dict[int, Placed] = {}
    for crowd in _crowds(cards):
        placed |= notes.of(crowd, placed.values())
    alone = [n for n in range(len(cards)) if n not in placed]
    # A text that stays or comes back is explained where that is in nobody's way, once
    # the rest have their place.
    for returning in (False, True):
        which = [n for n in alone if cards[n].item.returning is returning]
        placed |= beside_cards(
            cards,
            frame.visible,
            cues,
            clear_covered=clear_covered,
            which=which,
            settled=placed.values(),
        )
        for n in which:
            rest = [each for other, each in placed.items() if other != n]
            up = boxes_up_with(cards[n], rest)
            each, around = placed[n], arounds[n]
            stays = _stays(each, around, up) and not _apart(
                each.rect, each.card, around.nearby
            )
            if stays and not _touches(each.rect, around):
                continue
            # One that may stay goes nowhere the dialogue hides more of it.
            lost = _lost(each, cues)
            at_most = lost(each.rect) if stays else inf
            spot = _free_spot(each, around, up, frame.visible, lost, at_most=at_most)
            if spot:
                each.rect = spot
            elif not stays:
                # A note: always, over its own text when nothing else fits.
                placed |= notes.of([n], rest)
    return [placed[n] for n in range(len(cards))]


def _stays(placed: Placed, around: _Surroundings, translations: Sequence[Rect]) -> bool:
    """Whether a translation keeps its place beside its card: it hides no untranslated
    text there, and one of a text that stays is right by it and hides nothing."""
    rect = placed.rect
    if placed.card.item.returning:
        return (
            _right_by(rect, placed.card)
            and not any(rect.collides(text, CLEAR) for text in around.texts)
            and not any(rect.overlap(box) for box in translations)
        )
    return not any(
        rect.hides(text, _HIDES) or rect.collides(text, _ON)
        for text in around.untranslated
    )


def _touches(rect: Rect, around: _Surroundings) -> bool:
    """Whether `rect` lies on the edge of an untranslated text: too little of it to
    become a note for, but a free spot by the card is better (owner, 2026-12-22: over
    the names of two plates side by side, one moved off them and the other not)."""
    return any(rect.collides(text, CLEAR) for text in around.edges)


def _lost(placed: Placed, cues: Sequence[Cue]) -> Callable[[Rect], float]:
    """The share of a translation the dialogue hides in a spot."""
    dialogue = placed.card.dialogue(cues)
    return lambda rect: hidden(rect, placed.layout, dialogue, touched=CROWDED)


def _apart(rect: Rect, card: Card, texts: Sequence[Rect]) -> bool:
    """Whether one of the `texts` lies between `rect` and the line of its `card` it is
    nearest: across the gap between the two, not only nearer. A translation with one
    there read as that one's (owner, 2026-12-21), and moves if it can."""
    own = min(card.own, key=rect.distance)
    xs = sorted((max(own.x0, rect.x0), min(own.x1, rect.x1)))
    ys = sorted((max(own.y0, rect.y0), min(own.y1, rect.y1)))
    gap = Rect(xs[0], ys[0], xs[1], ys[1])
    return gap.area > 0 and any(gap.collides(text, _BETWEEN) for text in texts)


def _right_by(rect: Rect, card: Card) -> bool:
    return card.distance(rect) <= GAP + 1


def _crowds(cards: Sequence[Card]) -> list[list[int]]:
    """The `cards` that come up together and are many, those set alike in a row or a
    column while they are up at the same time (read one after the other, as a row of
    plates often is), and each translation of lines far apart, by index, in the order
    they come up."""
    starts = [card.item.start for card in cards]
    height = [card.letters for card in cards]
    crowds: list[list[int]] = []
    # Counted with the plates of the scene before, already gone, the last of a row was
    # set by itself.
    ends = [card.shown.end for card in cards]
    for run in together(starts, lambda run: len(run) >= _CROWD, ends=ends):
        limit = _CAPTION * median(height[n] for n in run)
        crowds.append([n for n in run if height[n] < limit])
    crowded = {n for crowd in crowds for n in crowd}
    rest = [n for n in range(len(cards)) if n not in crowded]
    up = {
        n: [m for m in rest if m != n and cards[n].shown_with(cards[m])] for n in rest
    }
    listed = {n for n in rest if in_list(cards[n].main, [cards[m].main for m in up[n]])}
    for n in sorted(listed):
        if n not in crowded:
            crowds.append(_connected(n, listed, up))
            crowded.update(crowds[-1])
    crowds += [[n] for n in rest if n not in crowded and _scattered(cards[n])]
    return sorted(crowds, key=lambda crowd: starts[crowd[0]])


def _scattered(card: Card) -> bool:
    """Whether a translation of several lines stands for texts far apart, one well under
    the other or off to one side of it as well: beside the card as one block it was by
    none of them (owner, 2026-12-21); as notes each line is by its own."""
    if len(card.lines) == 1:
        return False
    rows = sorted((card.lay(own) for own in card.own), key=lambda row: row.y0)
    return any(
        low.y0 - high.y1 > max(high.height, low.height)
        or (low.y0 >= high.y1 and (low.x0 >= high.x1 or high.x0 >= low.x1))
        for high, low in pairwise(rows)
    )


def _connected(first: int, listed: set[int], up: dict[int, list[int]]) -> list[int]:
    """The `listed` cards reached from `first` through those up with each."""
    found, ends = {first}, [first]
    while ends:
        ends = [m for n in ends for m in up[n] if m in listed and m not in found]
        found.update(ends)
    return sorted(found)


class _Notes:
    """Small notes for the `cards`, named by their index, each off the texts
    `around` it."""

    def __init__(
        self,
        cards: Sequence[Card],
        arounds: Sequence[_Surroundings],
        frame: PictureBox,
        cues: Sequence[Cue],
    ) -> None:
        self._cards = cards
        self._arounds = arounds
        self._frame = frame
        self._cues = cues

    def of(
        self,
        crowd: Sequence[int],
        before: Iterable[Placed],
    ) -> dict[int, Placed]:
        """Those of a `crowd`, next to what was placed `before`, off the dialogue where
        there is room, else under it, and where nothing fits over
        their own text (owner, 2026-12-21: a note is always the last resort, never
        leaving it out)."""
        before = list(before)
        found: dict[int, Placed] = {}
        cards = [self._cards[n] for n in crowd]
        size = note_size(cards)
        view = _rect(self._frame.visible).grown(-GAP)
        align = note_align(cards, [self._arounds[n].texts for n in crowd])
        for n, card in zip(crowd, cards, strict=True):
            tried = partial(
                notes_on,
                card,
                align=align,
                view=view,
                texts=self._arounds[n].texts,
                taken=boxes_up_with(card, (*before, *found.values())),
            )
            # Off the dialogue where there is room; else under it, as its backing box
            # hides it no more than not drawing it would (owner, 2026-12-21); else
            # smaller; else over its own text.
            small = (
                tried(size, dialogue=self._dialogue(card))
                or tried(size)
                or tried(min(size, SMALLEST))
                or tried(size, inset=True)
            )
            found[n] = Placed(card, card.main, card.layouts[0], small)
        return found

    def _dialogue(self, card: Card) -> list[Rect]:
        """The rows of the dialogue up while a note of `card` is: drawn over it, they
        hide it for that time."""
        return [row for rows, _ in card.dialogue(self._cues) for row in rows]


@dataclass(frozen=True, slots=True)
class _Surroundings:
    """The text up with a translation: `untranslated` text it may hide, `edges`,
    those and the card's own rows that were read badly, `texts`,
    everything that is not its card's own (untranslated text of any size or
    script, the other cards' translated lines), and `nearby`, those of them it may be
    taken for the translation of (not small print)."""

    untranslated: list[Rect]
    edges: list[Rect]
    texts: list[Rect]
    nearby: list[Rect]


def _rect(box: PictureBox) -> Rect:
    return Rect(box.x, box.y, box.x + box.width, box.y + box.height)


def _same_text(read: Rect, line: Rect) -> bool:
    """Whether a text the scan `read` is the card's `line`, or a part or a
    longer reading of it."""
    return line.hides(read, _SAME_TEXT) or (
        read.hides(line, _SAME_TEXT) and read.area <= 2 * line.area
    )


def _with_card(text: ScreenText, card: Card) -> bool:
    """Whether a `text` comes up and leaves with the `card`, as its own rows do."""
    return (
        abs(text.span.start - card.up.start) <= CARD_TIMING_S
        and abs(text.span.end - card.up.end) <= CARD_TIMING_S
    )


def _surroundings(
    card: Card, cards: Sequence[Card], texts: Sequence[tuple[ScreenText, Rect]]
) -> _Surroundings:
    shown = card.shown
    enough = min(1.0, shown.duration / 2)
    theirs = [line for other in up_with(card, cards) for line in other.own]
    size = median(min(line.width, line.height) for line in card.own)
    untranslated: list[Rect] = []
    unsure: list[Rect] = []
    others, nearby = list(theirs), list(theirs)
    for text, rect in texts:
        # One read badly at another time than the card is mostly a logo or the scene.
        if shown.overlap(text.span) < enough or not (
            text.sure or _with_card(text, card)
        ):
            continue
        if any(_same_text(rect, line) for line in (*card.own, *theirs)):
            continue
        others.append(rect)
        if not text.sure:
            unsure.append(rect)
            continue
        if min(rect.width, rect.height) < _SMALL_TEXT * size:
            continue
        nearby.append(rect)
        if text.informs:
            untranslated.append(rect)
    return _Surroundings(untranslated, [*untranslated, *unsure], others, nearby)


def _free_spot(
    placed: Placed,
    around: _Surroundings,
    translations: Sequence[Rect],
    view: PictureBox,
    lost: Callable[[Rect], float],
    *,
    at_most: float,
) -> Rect | None:
    """A spot right by the card that hides no text and no translation, least hidden by
    the dialogue (`lost`, no more than `at_most`), the nearest to the usual one first;
    `None` when there is none."""
    free = [
        (COVER_DIALOGUE * hidden_there**2 + n * _LATER_SPOT, n, rect)
        for n, rect in _spots(placed, translations, view)
        if not any(rect.collides(text, CLEAR) for text in around.texts)
        and not ambiguous(rect, placed.card, around.texts)
        and (hidden_there := lost(rect)) <= at_most
    ]
    return min(free, key=lambda spot: spot[:2])[2] if free else None


def _spots(
    placed: Placed, translations: Sequence[Rect], view: PictureBox
) -> Iterator[tuple[int, Rect]]:
    """The spots right by the card inside the picture and off every translation,
    each with its place in the order they are tried: those facing the card, below and
    above a row (right and left of a column), never at its ends, where a translation
    read on as the rest of its text (owner, 2026-12-21)."""
    card, layout = placed.card, placed.layout
    extent = span(card.own)
    width, height = layout.width, layout.height
    middle_x = (extent.x0 + extent.x1 - width) / 2
    middle_y = (extent.y0 + extent.y1 - height) / 2
    xs = (middle_x, extent.x0, extent.x1 - width)
    ys = (middle_y, extent.y0, extent.y1 - height)
    facing = (
        [(x0, top) for x0 in (extent.x1 + GAP, extent.x0 - GAP - width) for top in ys]
        if layout.vertical
        else [
            (x0, top)
            for top in (extent.y1 + GAP, extent.y0 - GAP - height)
            for x0 in xs
        ]
    )
    # Nearer the side edges than the first round goes (`MARGIN_H`): what is
    # free beside a full board is often the strip along the edge.
    inside = _rect(view).grown(-MARGIN_V)
    for n, (wanted, top) in enumerate(facing):
        x0 = min(max(wanted, inside.x0), inside.x1 - width)
        rect = Rect(x0, top, x0 + width, top + height)
        if (
            top >= inside.y0
            and rect.y1 <= inside.y1
            and _right_by(rect, card)
            and not any(rect.overlap(own) for own in card.own)
            and not any(rect.overlap(other) for other in translations)
        ):
            yield n, rect
