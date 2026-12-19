"""The second round of placement: off the text nobody translated.

The first round (`placement.py`) sees the translated cards only. Here the
`Screen` adds every text the OCR scan read: each translation whose spot hides
untranslated text, and only those and the boards they are on, is settled
again, so every other one keeps its spot exactly (taken as obstacles by every
translation, they made as many spots worse as better, 2026-10-28):

- right by its card where it hides nothing (`_free_spot`);
- else on its card's own lines (`plates.py`);
- else it stays, unless the rest of its board went on plates: then it is not
  drawn.

Measured in docs/reports/2026-12-20_telop-hiding-untranslated-text.md.
"""

from __future__ import annotations

from dataclasses import dataclass
from statistics import median
from typing import TYPE_CHECKING

from grillmaster.telop.geometry import Rect, span
from grillmaster.telop.placement import (
    COVER_DIALOGUE,
    CROWDED,
    GAP,
    MARGIN_V,
    ambiguous,
    frame_box,
    hidden,
    on_canvas,
    up_with,
)
from grillmaster.telop.plates import rows_for, set_on_plates

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence

    from grillmaster.subtitles.ass import PictureBox
    from grillmaster.telop.placement import Card, Cue, Placed
    from grillmaster.telop.plates import Plate
    from grillmaster.telop.screen import Colour, Screen, ScreenText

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
# Translations coming up within `_BOARD_S` of each other, at least `_BOARD` of
# them, are a board: once one of them hides text, the whole board goes on its
# plates when at least `_BOARD_SHARE` of it can, so it reads one way. The rest
# then take their neighbours' plate, and one that still finds no room is not
# drawn: on a full board it would lie over another entry (owner's preference:
# a missing translation over a superfluous one).
_BOARD = 5
_BOARD_S = 1.5
_BOARD_SHARE = 0.5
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


@dataclass(frozen=True, slots=True)
class _Surroundings:
    """The text up with a translation: `untranslated` Japanese text it may
    hide, `texts` everything that is not its card's own (untranslated text of
    any size or script, the other cards' translated lines), and whether its
    card's lines stay `in_place`."""

    untranslated: list[Rect]
    texts: list[Rect]
    in_place: bool


def resettle(
    placed: Sequence[Placed], screen: Screen, frame: PictureBox, cues: Sequence[Cue]
) -> None:
    """Settles the translations that hide untranslated text again, in place."""
    settling = _Settling(placed, screen, frame)
    hiding = [
        n
        for n, each in enumerate(placed)
        if any(
            each.rect.hides(text, _HIDES) for text in settling.around[n].untranslated
        )
    ]
    on_boards = [settling.board_on_plates(each) for each in _boards(placed, hiding)]
    crowded = {n for rest in on_boards for n in rest}
    for n in sorted({*hiding, *crowded}):
        each = placed[n]
        if each.plates:
            continue
        if spot := _free_spot(
            each, settling.around[n], settling.beside(n), frame.visible, cues
        ):
            each.rect = spot
        elif n in crowded:
            each.left_out = True
        elif (
            max(line.height for line in each.card.own) <= _LONE_HEIGHT * frame.height
            and (plates := settling.plates(n))
            and not _under_dialogue(each.card, plates, cues)
        ):
            each.plates = plates


def _boards(placed: Sequence[Placed], hiding: Sequence[int]) -> list[set[int]]:
    """The boards the `hiding` translations are on, by index."""
    boards: list[set[int]] = []
    seen: set[int] = set()
    for n in hiding:
        if n in seen:
            continue
        card = placed[n].card
        board = {
            m
            for m, other in enumerate(placed)
            if m not in seen
            and abs(other.card.item.start - card.item.start) <= _BOARD_S
            and other.card.shown_with(card)
        }
        seen |= board
        if len(board) >= _BOARD:
            boards.append(board)
    return boards


class _Settling:
    """The translations as they are settled again, with what is `around`
    each; they are named by their index in `placed`."""

    def __init__(
        self, placed: Sequence[Placed], screen: Screen, frame: PictureBox
    ) -> None:
        self._placed = placed
        self._screen = screen
        self._frame = frame
        texts = [(text, on_canvas(text.box, frame)) for text in screen.texts]
        cards = [each.card for each in placed]
        self.around = [_surroundings(card, cards, texts) for card in cards]

    def beside(self, n: int, leave: Collection[int] = ()) -> list[Rect]:
        """The other translations up with the `n`th, but those to `leave`."""
        card = self._placed[n].card
        return [
            box
            for m, other in enumerate(self._placed)
            if m != n and m not in leave and other.shown.overlaps(card.shown)
            for box in other.boxes
        ]

    def board_on_plates(self, board: Collection[int]) -> list[int]:
        """Sets a whole board on its plates, when enough of it can be, and
        returns those left beside their cards over something else."""
        found = {m: on for m in sorted(board) if (on := self.plates(m, board))}
        if len(found) < _BOARD_SHARE * len(board):
            return []
        for m, on in found.items():
            self._placed[m].plates = on
        rest = sorted(set(board) - found.keys())
        colours = {plate.colour for on in found.values() for plate in on}
        for m in rest:
            self._placed[m].plates = self.plates(m, rest, colours)
        return [
            m
            for m in rest
            if not (each := self._placed[m]).plates
            and (
                any(each.rect.collides(text, _CLEAR) for text in self.around[m].texts)
                or any(each.rect.overlap(box) for box in self.beside(m, rest))
            )
        ]

    def plates(
        self, n: int, leave: Collection[int] = (), among: Collection[Colour] = ()
    ) -> list[Plate] | None:
        """The `n`th translation on its card's own lines, off everything else
        but the translations to `leave`; `None` when it cannot be: a vertical
        card, lines that move, are not on a plate (`Screen.plate`, which takes
        `among`), cannot be paired with the translation's or have no room."""
        card, frame = self._placed[n].card, self._frame
        if not self.around[n].in_place or card.layouts[0].vertical:
            return None
        entries = rows_for(card.lines, card.own)
        if entries is None:
            return None
        shown = card.shown
        time = shown.start + min(_SETTLED_S, shown.duration / 2)

        def colour(rect: Rect) -> Colour | None:
            return self._screen.plate(time, frame_box(rect, frame), among)

        return set_on_plates(
            list(zip(card.lines, entries, strict=True)),
            like=min(line.height for line in card.own),
            texts=[*self.around[n].texts, *self.beside(n, leave)],
            view=_rect(frame.visible),
            colour=colour,
        )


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
