"""Where every translation goes once the whole `Screen` is known: every text
the OCR scan read, not only the translated cards `placement.py` sees.

There are two ways, and neither covers the artwork (owner, 2026-12-21):

- beside its card, in yellow (`beside_cards`), for a translation that comes up with
  few others and finds a place there;
- as a small note against its text (`margin.py`), as are all of many that come up
  together. One that would hide another text is not drawn.

A spot beside a card is left only when it hides untranslated text, so the rest keep
theirs exactly (taken as obstacles by every translation, such texts made as many spots
worse as better, 2026-10-28: docs/reports/2026-12-20_telop-hiding-untranslated-text.md).
"""

from __future__ import annotations

from dataclasses import dataclass
from statistics import median
from typing import TYPE_CHECKING

from grillmaster.telop.boards import together
from grillmaster.telop.geometry import Rect, span
from grillmaster.telop.margin import note_align, note_size, notes_on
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
    frame_box,
    hidden,
    on_canvas,
    up_with,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Sequence

    from grillmaster.subtitles.ass import PictureBox
    from grillmaster.telop.colours import Look
    from grillmaster.telop.placement import Card, Cue
    from grillmaster.telop.screen import Screen, ScreenText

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
# This many translations coming up `together` are a crowd: beside their cards they
# cover what is between the texts (the faces over name plates) or push each other out
# of place.
_CROWD = 5
# One whose text is this many times as high as the crowd's usual one is a caption up
# at the same time, and settled by itself.
_CAPTION = 2.0
# What trying the next spot of `_free_spot` costs, against `COVER_DIALOGUE`.
_LATER_SPOT = 0.1


def settled(
    cards: Sequence[Card],
    screen: Screen,
    frame: PictureBox,
    cues: Sequence[Cue],
    *,
    clear_covered: bool,
) -> list[Placed]:
    """Every translation where it is drawn; `cards` in the order they come
    up."""
    texts = [(text, on_canvas(text.box, frame)) for text in screen.texts]
    arounds = [_surroundings(card, cards, texts) for card in cards]
    notes = _Notes(cards, arounds, screen, frame)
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
            if _stays(placed[n], arounds[n], up):
                continue
            if spot := _free_spot(placed[n], arounds[n], up, frame.visible, cues):
                placed[n].rect = spot
            else:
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


def _right_by(rect: Rect, card: Card) -> bool:
    return card.distance(rect) <= GAP + 1


def _crowds(cards: Sequence[Card]) -> list[list[int]]:
    """The `cards` that come up together and are many, by index."""
    starts = [card.item.start for card in cards]
    height = [card.letters for card in cards]
    crowds: list[list[int]] = []
    for run in together(starts, lambda run: len(run) >= _CROWD):
        limit = _CAPTION * median(height[n] for n in run)
        crowds.append([n for n in run if height[n] < limit])
    return crowds


class _Notes:
    """Small notes for the `cards`, named by their index, each off the texts
    `around` it."""

    def __init__(
        self,
        cards: Sequence[Card],
        arounds: Sequence[_Surroundings],
        screen: Screen,
        frame: PictureBox,
    ) -> None:
        self._cards = cards
        self._arounds = arounds
        self._screen = screen
        self._frame = frame

    def of(self, crowd: Sequence[int], before: Iterable[Placed]) -> dict[int, Placed]:
        """Those of a `crowd`, next to what was placed `before`; left out when there
        is no room."""
        before = list(before)
        found: dict[int, Placed] = {}
        cards = [self._cards[n] for n in crowd]
        size = note_size(cards)
        align = note_align(cards, [self._arounds[n].texts for n in crowd])
        for n, card in zip(crowd, cards, strict=True):
            small = notes_on(
                card,
                self._look(card),
                size,
                align,
                view=_rect(self._frame.visible).grown(-GAP),
                texts=self._arounds[n].texts,
                taken=boxes_up_with(card, (*before, *found.values())),
            )
            found[n] = Placed(
                card, card.main, card.layouts[0], small or (), left_out=small is None
            )
        return found

    def _look(self, card: Card) -> Look:
        return self._screen.look(card.looked_at, frame_box(card.main, self._frame))


@dataclass(frozen=True, slots=True)
class _Surroundings:
    """The text up with a translation: `untranslated` text it may hide, and `texts`,
    everything that is not its card's own (untranslated text of any size or
    script, the other cards' translated lines)."""

    untranslated: list[Rect]
    texts: list[Rect]


def _rect(box: PictureBox) -> Rect:
    return Rect(box.x, box.y, box.x + box.width, box.y + box.height)


def _same_text(read: Rect, line: Rect) -> bool:
    """Whether a text the scan `read` is the card's `line`, or a part or a
    longer reading of it."""
    return line.hides(read, _SAME_TEXT) or (
        read.hides(line, _SAME_TEXT) and read.area <= 2 * line.area
    )


def _surroundings(
    card: Card, cards: Sequence[Card], texts: Sequence[tuple[ScreenText, Rect]]
) -> _Surroundings:
    shown = card.shown
    enough = min(1.0, shown.duration / 2)
    theirs = [line for other in up_with(card, cards) for line in other.own]
    size = median(min(line.width, line.height) for line in card.own)
    untranslated: list[Rect] = []
    others = list(theirs)
    for text, rect in texts:
        if shown.overlap(text.span) < enough or any(
            _same_text(rect, line) for line in (*card.own, *theirs)
        ):
            continue
        others.append(rect)
        if text.informs and min(rect.width, rect.height) >= _SMALL_TEXT * size:
            untranslated.append(rect)
    return _Surroundings(untranslated, others)


def _free_spot(
    placed: Placed,
    around: _Surroundings,
    translations: Sequence[Rect],
    view: PictureBox,
    cues: Sequence[Cue],
) -> Rect | None:
    """A spot right by the card that hides no text and no translation, least
    hidden by the dialogue, the nearest to the usual one (below, above, then
    beside) first; `None` when there is none."""
    cost = _dialogue_cost(placed, cues)
    free = [
        (n, rect)
        for n, rect in _spots(placed, translations, view)
        if not any(rect.collides(text, CLEAR) for text in around.texts)
        and not ambiguous(rect, placed.card, around.texts)
    ]
    return min(free, key=lambda spot: cost(*spot))[1] if free else None


def _spots(
    placed: Placed, translations: Sequence[Rect], view: PictureBox
) -> Iterator[tuple[int, Rect]]:
    """The spots right by the card inside the picture and off every translation,
    each with its place in the order they are tried: those facing the card, then
    those at its ends."""
    card, layout = placed.card, placed.layout
    extent = span(card.own)
    width, height = layout.width, layout.height
    middle_x = (extent.x0 + extent.x1 - width) / 2
    middle_y = (extent.y0 + extent.y1 - height) / 2
    xs = (middle_x, extent.x0, extent.x1 - width)
    ys = (middle_y, extent.y0, extent.y1 - height)
    rows = [
        (x0, top) for top in (extent.y1 + GAP, extent.y0 - GAP - height) for x0 in xs
    ]
    columns = [
        (x0, top) for x0 in (extent.x1 + GAP, extent.x0 - GAP - width) for top in ys
    ]
    facing, ends = (columns, rows) if layout.vertical else (rows, columns)
    # Nearer the side edges than the first round goes (`MARGIN_H`): what is
    # free beside a full board is often the strip along the edge.
    inside = _rect(view).grown(-MARGIN_V)
    for n, (wanted, top) in enumerate([*facing, *ends]):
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


def _dialogue_cost(placed: Placed, cues: Sequence[Cue]) -> Callable[[int, Rect], float]:
    """What the dialogue hiding a translation in the `n`th spot costs."""
    dialogue = placed.card.dialogue(cues)

    def cost(n: int, rect: Rect) -> float:
        lost = hidden(rect, placed.layout, dialogue, touched=CROWDED)
        return COVER_DIALOGUE * lost**2 + n * _LATER_SPOT

    return cost
