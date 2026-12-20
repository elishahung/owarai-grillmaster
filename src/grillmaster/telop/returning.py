"""Texts that stay or come back: a score table's names, the label of a picture
kept in a corner, a banner; but also logos, corner titles and name boards on the
set. A card of them is `recurring` and was never offered but on a board: for as
long as its text a translation would have been in the way for minutes. It is
explained once, beside the text, when that first comes up (owner, 2026-12-21: over
the text, for all of its time, it took the show's design away), so each text is
offered once, and the selector tells those worth it from the logos.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from grillmaster.subtitles.ass import FULL_PICTURE
from grillmaster.telop.placement import on_canvas
from grillmaster.telop.reading import Bands, key, misread, same_place
from grillmaster.telop.scan import CardKind, has_japanese

if TYPE_CHECKING:
    from collections.abc import Iterable

    from grillmaster.telop.geometry import Rect
    from grillmaster.telop.scan import CardLine, TelopCard, TelopCards

# A text up for less than this in one place, all in all, is a scrap of something
# longer, or is gone before it is read.
_LONG_S = 5.0


@dataclass(frozen=True, slots=True)
class Returning:
    """The first showing of a text that stays or comes back long enough to read a
    translation: `showings` in all, `seconds` long together."""

    card: TelopCard
    showings: int
    seconds: float


@dataclass(slots=True)
class _Place:
    """A text in one place, by the box and the reading of its longest showing, and
    the `card` it is offered as."""

    rect: Rect
    key: str
    card: TelopCard
    showings: int = 0
    seconds: float = 0.0
    shown: bool = False


def returning(cards: TelopCards, shown: Iterable[TelopCard]) -> list[Returning]:
    """One card for each text that stays or comes back, in time order, but those the
    `shown` cards have."""
    places: list[_Place] = []
    bands = Bands[_Place]()

    def place_of(card: TelopCard, line: CardLine) -> _Place:
        rect, text = on_canvas(line.box, FULL_PICTURE), key(line.text)
        for place in bands.near(rect):
            if same_place(rect, place.rect) and misread(text, place.key):
                return place
        place = _Place(rect, text, card)
        places.append(place)
        bands.add(rect, place)
        return place

    recurring = [card for card in cards.cards if card.kind is CardKind.RECURRING]
    for card in sorted(recurring, key=lambda card: card.start - card.end):
        for line in card.lines:
            if has_japanese(line.text):
                place = place_of(card, line)
                place.showings += 1
                place.seconds += card.end - card.start
                if card.end - card.start >= _LONG_S and card.start < place.card.start:
                    place.card = card
    for card in shown:
        for line in card.lines:
            if has_japanese(line.text):
                place_of(card, line).shown = True
    found: dict[int, Returning] = {}
    offered = {place.key for place in places if place.shown}
    for place in sorted(places, key=lambda place: place.card.start):
        if place.key in offered or place.seconds < _LONG_S:
            continue
        offered.add(place.key)
        known = found.get(place.card.id)
        if known is None or place.seconds > known.seconds:
            found[place.card.id] = Returning(place.card, place.showings, place.seconds)
    return list(found.values())
