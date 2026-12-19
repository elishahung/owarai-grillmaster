"""Where every translation goes once the whole `Screen` is known: every text
the OCR scan read, not only the translated cards `placement.py` sees.

1. A board's translations go on its own lines together (`plates.py`), before
   anything else is placed, so the rest keeps off them.
2. Every other one goes beside its card (`beside_cards`).
3. One whose spot hides untranslated text is settled again, and only those,
   so every other one keeps its spot exactly (taken as obstacles by every
   translation, such texts made as many spots worse as better, 2026-10-28):

   - right by its card where it hides nothing (`_free_spot`);
   - else on its card's own lines (`plates.py`);
   - else it stays, unless the rest of its board went on plates: then it is
     not drawn.

Measured in docs/reports/2026-12-20_telop-hiding-untranslated-text.md.
"""

from __future__ import annotations

from dataclasses import dataclass
from statistics import median
from typing import TYPE_CHECKING

from grillmaster.telop.boards import together
from grillmaster.telop.geometry import Rect, span
from grillmaster.telop.placement import (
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
from grillmaster.telop.plates import OffPlate, rows_for, set_on_plates

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Sequence

    from grillmaster.subtitles.ass import PictureBox
    from grillmaster.telop.ground import Colour, Ground
    from grillmaster.telop.placement import Card, Cue
    from grillmaster.telop.plates import Plate
    from grillmaster.telop.screen import Screen, ScreenText

# A translation hides an untranslated Japanese text when it covers this share
# of it; a spot it is moved to covers less than `_CLEAR` of any (or of
# itself, over a longer line: `Rect.collides`).
_HIDES = 0.3
_CLEAR = 0.1
# Text set in characters under this share of the card's own is left out of
# account: prints and props behind a caption, mostly.
_SMALL_TEXT = 0.5
# Share of the smaller of a text the scan read and a card's line that makes
# them the same one, read in part or with more around it.
_SAME_TEXT = 0.6
# Share of the smaller of two cards' lines that makes them one line of the
# picture read twice, in different words. A label copied into several cards
# (one group name under three names) has the very same box in each.
_READ_TWICE = 0.5
# Translations coming up `together`, at least `BOARD` of them, are a board: it
# goes on its plates as a whole when at least `_BOARD_SHARE` of it can, whether
# or not a translation hides text. Beside their cards that many cover what the
# board shows between its texts (the faces over name plates) or push each other
# out of place. The rest then take their neighbours' plate, and one that still
# finds no room is not drawn: on a full board it would lie over another entry
# (owner's preference: a missing translation over a superfluous one).
BOARD = 5
_BOARD_SHARE = 0.5
# A line this many times as high as the board's usual one counts towards a
# board but is not an entry of it: a caption up at the same time (a heading is
# up to about 1.5).
_CAPTION = 2.0
# Off a board, only text up to this high (in frame heights) goes under a plate:
# a strip's title, a row of a list. A big caption is part of the picture and
# keeps its look.
_LONE_HEIGHT = 60 / 1080
# Share of the time a translation is up that its card's lines must keep their
# place for it to be set on them.
_IN_PLACE = 0.7
# A plate's colour is read this long after the card came up (or halfway, when
# it leaves sooner): by then it has faded in.
_SETTLED_S = 1.5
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
    settling = _Settling(cards, screen, frame)
    on_plates: dict[int, Placed] = {}
    off: dict[int, OffPlate] = {}
    crowded: set[int] = set()
    for board, captions in _boards(cards):
        off |= dict.fromkeys(captions, OffPlate.CAPTION)
        crowded |= settling.set_board(board, on_plates, off)
    view = frame.visible
    placed = beside_cards(
        cards, view, cues, settled=on_plates, clear_covered=clear_covered
    )
    for n, (each, around) in enumerate(zip(placed, settling.around, strict=True)):
        if each.plates:
            continue
        each.off = off.get(n, OffPlate.ALONE)
        others = boxes_up_with(each.card, (*placed[:n], *placed[n + 1 :]))
        if n in crowded:
            stays = not any(
                each.rect.collides(text, _CLEAR) for text in around.texts
            ) and not any(each.rect.overlap(box) for box in others)
        else:
            stays = not any(
                each.rect.hides(text, _HIDES) for text in around.untranslated
            )
        if stays:
            continue
        if spot := _free_spot(each, around, others, view, cues):
            each.rect = spot
        elif n in crowded:
            each.left_out = True
        elif (
            max(line.height for line in each.card.own) <= _LONE_HEIGHT * frame.height
            and isinstance(plates := settling.plates(n, others), list)
            and not _under_dialogue(each.card, plates, cues)
        ):
            each.plates, each.off = plates, None
    return placed


def faded_in(start: float, end: float) -> float:
    """When to look at a board up from `start` to `end`."""
    return start + min(_SETTLED_S, (end - start) / 2)


def _boards(cards: Sequence[Card]) -> list[tuple[list[int], list[int]]]:
    """The boards among the `cards`, by index: the entries of each, and the
    captions up with it."""
    starts = [card.item.start for card in cards]
    height = [max(line.height for line in card.own) for card in cards]
    boards: list[tuple[list[int], list[int]]] = []
    for run in together(starts, lambda run: len(run) >= BOARD):
        limit = _CAPTION * median(height[n] for n in run)
        entries = [n for n in run if height[n] < limit]
        boards.append((entries, [n for n in run if height[n] >= limit]))
    return boards


@dataclass(frozen=True, slots=True)
class _Surroundings:
    """The text up with a translation: `untranslated` Japanese text it may
    hide, `texts` everything that is not its card's own (untranslated text of
    any size or script, the other cards' translated lines), and whether its
    card's lines stay `in_place`."""

    untranslated: list[Rect]
    texts: list[Rect]
    in_place: bool


class _Settling:
    """The `cards` over their screen, with what is `around` each; they are
    named by their index."""

    def __init__(
        self, cards: Sequence[Card], screen: Screen, frame: PictureBox
    ) -> None:
        self._cards = cards
        self._screen = screen
        self._frame = frame
        texts = [(text, on_canvas(text.box, frame)) for text in screen.texts]
        self.around = [_surroundings(card, cards, texts) for card in cards]

    def set_board(
        self,
        board: Collection[int],
        on_plates: dict[int, Placed],
        off: dict[int, OffPlate],
    ) -> set[int]:
        """Sets a whole board on its plates, when enough of it can be, next to
        those already `on_plates`, and returns those it has no plate for;
        `off` gets the reasons."""

        before = list(on_plates.values())
        own: dict[int, Placed] = {}

        def set_on(
            entries: Iterable[int],
            others: Collection[Placed],
            among: Collection[Colour],
        ) -> None:
            for n in entries:
                card = self._cards[n]
                if any(
                    each.shown.overlaps(card.shown) and _read_twice(card, each.card)
                    for each in (*before, *own.values())
                ):
                    off[n] = OffPlate.TWICE
                    continue
                plates = self.plates(n, boxes_up_with(card, others), among)
                if isinstance(plates, list):
                    own[n] = Placed.on_plates(card, plates)
                else:
                    off[n] = plates

        # Of a row read twice the fuller reading comes first.
        fullest = sorted(board, key=lambda n: -sum(r.area for r in self._cards[n].own))
        set_on(fullest, before, ())
        if len(own) < _BOARD_SHARE * len(board):
            off |= dict.fromkeys(own, OffPlate.BOARD)
            return set()
        colours = {
            plate.ground.plate for each in own.values() for plate in each.plates or ()
        }
        rest = [n for n in fullest if n not in own]
        set_on(rest, [*before, *own.values()], colours)
        on_plates |= own
        return set(board) - set(own)

    def plates(
        self, n: int, others: Sequence[Rect], among: Collection[Colour] = ()
    ) -> list[Plate] | OffPlate:
        """The `n`th translation on its card's own lines, off every other text
        and the `others`, or why it cannot be."""
        card = self._cards[n]
        if not self.around[n].in_place or card.layouts[0].vertical:
            return OffPlate.MOVING
        if (entries := rows_for(card.lines, card.own)) is None:
            return OffPlate.ROWS
        if (grounds := self._grounds(card, entries, among)) is None:
            return OffPlate.PICTURE
        return set_on_plates(
            list(zip(card.lines, entries, grounds, strict=True)),
            like=min(line.height for line in card.own),
            texts=[*self.around[n].texts, *others],
            view=_rect(self._frame.visible),
        )

    def _grounds(
        self, card: Card, entries: Sequence[Rect], among: Collection[Colour]
    ) -> list[Ground] | None:
        """What each of a card's `entries` is set on. One that shows no plate
        of its own (a group name over a name plate stands on the picture, a
        tight cell shows its frame) takes one of its card's, when half of
        them have one, or of those `among`; `None` when there is none."""
        shown = card.shown
        time = faded_in(shown.start, shown.end)
        boxes = [frame_box(entry, self._frame) for entry in entries]
        own = [self._screen.ground(time, box) for box in boxes]
        plates = set(among)
        if 2 * own.count(None) <= len(own):
            plates |= {ground.plate for ground in own if ground is not None}
        grounds = [
            ground or self._screen.ground(time, box, plates)
            for ground, box in zip(own, boxes, strict=True)
        ]
        found = [ground for ground in grounds if ground is not None]
        return found if len(found) == len(grounds) else None


def _rect(box: PictureBox) -> Rect:
    return Rect(box.x, box.y, box.x + box.width, box.y + box.height)


def _same_text(read: Rect, line: Rect) -> bool:
    """Whether a text the scan `read` is the card's `line`, or a part or a
    longer reading of it."""
    return line.hides(read, _SAME_TEXT) or (
        read.hides(line, _SAME_TEXT) and read.area <= 2 * line.area
    )


def _read_twice(card: Card, other: Card) -> bool:
    """Whether the two cards have a line of the picture in two readings: one
    translation would lie on the other."""
    return any(
        line != theirs and line.collides(theirs, _READ_TWICE)
        for line in card.own
        for theirs in other.own
    )


def _surroundings(
    card: Card, cards: Sequence[Card], texts: Sequence[tuple[ScreenText, Rect]]
) -> _Surroundings:
    shown = card.shown
    enough = min(1.0, shown.duration / 2)
    up = [
        (text, rect, shared)
        for text, rect in texts
        if (shared := shown.overlap(text.span)) > 0
    ]
    theirs = [line for other in up_with(card, cards) for line in other.own]
    size = median(min(line.width, line.height) for line in card.own)
    untranslated: list[Rect] = []
    others = list(theirs)
    for text, rect, shared in up:
        if shared < enough or any(
            _same_text(rect, line) for line in (*card.own, *theirs)
        ):
            continue
        others.append(rect)
        if text.japanese and min(rect.width, rect.height) >= _SMALL_TEXT * size:
            untranslated.append(rect)
    in_place = all(
        sum(
            shared
            for text, rect, shared in up
            if text.steady and _same_text(rect, line)
        )
        >= _IN_PLACE * shown.duration
        for line in card.own
    )
    return _Surroundings(untranslated, others, in_place)


def _under_dialogue(card: Card, plates: Sequence[Plate], cues: Sequence[Cue]) -> bool:
    """Whether the dialogue covers most of the `plates` for half the time
    they are up: they would blank the card and show nothing in its place."""
    area = sum(plate.box.area for plate in plates)
    covered = sum(
        share
        for rows, share in card.dialogue(cues)
        if 2 * sum(plate.box.overlap(row) for plate in plates for row in rows) >= area
    )
    return 2 * covered >= 1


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
    # Nearer the side edges than the first round goes (`MARGIN_H`): what is
    # free beside a full board is often the strip along the edge.
    inside = _rect(view).grown(-MARGIN_V)
    dialogue = card.dialogue(cues)
    best: tuple[float, Rect] | None = None
    for n, (wanted, top) in enumerate(
        [*columns, *rows] if layout.vertical else [*rows, *columns]
    ):
        x0 = min(max(wanted, inside.x0), inside.x1 - width)
        rect = Rect(x0, top, x0 + width, top + height)
        if (
            top < inside.y0
            or rect.y1 > inside.y1
            or card.distance(rect) > GAP + 1
            or any(rect.overlap(own) for own in card.own)
            or any(rect.collides(text, _CLEAR) for text in around.texts)
            or any(rect.overlap(other) for other in translations)
            or ambiguous(rect, card, around.texts)
        ):
            continue
        lost = hidden(rect, layout, dialogue, touched=CROWDED)
        cost = COVER_DIALOGUE * lost**2 + n * _LATER_SPOT
        if best is None or cost < best[0]:
            best = (cost, rect)
    return best[1] if best else None
