"""Where every translation goes once the whole `Screen` is known: every text
the OCR scan read, not only the translated cards `placement.py` sees.

1. A board's translations go on its own lines together (`plates.py`), before
   anything else is placed, so the rest keeps off them.
2. Every other one goes beside its card (`beside_cards`).
3. A row that came up after the rest of its table, and a text that stays or
   comes back, goes on its card's own lines (`plates.py`), or the latter is not
   drawn.
4. One whose spot hides untranslated text is settled again, and no other, so
   the rest keep their spots exactly (taken as obstacles by every translation,
   such texts made as many spots worse as better, 2026-10-28):

   - right by its card where it hides nothing (`_free_spot`);
   - else on its card's own lines (`plates.py`);
   - else it stays, unless the rest of its board went on plates: then it is
     not drawn.

Measured in docs/reports/2026-12-20_telop-hiding-untranslated-text.md.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from itertools import chain, combinations
from statistics import median
from typing import TYPE_CHECKING

from grillmaster.telop.align import alignment, is_list
from grillmaster.telop.boards import together
from grillmaster.telop.follow import TextTimes
from grillmaster.telop.geometry import Rect, span
from grillmaster.telop.ground import in_bold, same_colour
from grillmaster.telop.placement import (
    COVER_DIALOGUE,
    CROWDED,
    GAP,
    MARGIN_V,
    ONE_TEXT,
    Placed,
    ambiguous,
    beside_cards,
    boxes_up_with,
    canvas_rect,
    frame_box,
    hidden,
    on_canvas,
    set_upright,
    up_with,
)
from grillmaster.telop.plates import (
    ANYWHERE,
    READABLE,
    ROW_HEIGHT,
    Entry,
    OffPlate,
    rows_for,
    set_on_plates,
    widest_box,
)
from grillmaster.telop.scan import normalize
from grillmaster.telop.surface import STRIP, surface_of

if TYPE_CHECKING:
    from collections.abc import (
        Callable,
        Collection,
        Iterable,
        Iterator,
        Mapping,
        Sequence,
    )

    from grillmaster.subtitles.ass import PictureBox
    from grillmaster.telop.ground import Colour, Ground
    from grillmaster.telop.placement import Card, Cue
    from grillmaster.telop.plates import Plate
    from grillmaster.telop.screen import Screen, ScreenText

# A translation hides an untranslated text (`ScreenText.informs`) when it covers
# this share of it, or lies on it with `_ON` of itself; a spot it is moved to
# covers less than `_CLEAR` of any (or of itself, over a longer line:
# `Rect.collides`).
_HIDES = 0.3
_ON = 0.5
_CLEAR = 0.1
# Text set in characters under this share of the card's own is left out of
# account: prints and props behind a caption, mostly.
_SMALL_TEXT = 0.5
# Share of the smaller of a text the scan read and a card's line that makes
# them the same one, read in part or with more around it.
_SAME_TEXT = 0.6
# Translations coming up `together`, at least `_BOARD` of them, are a board: it
# goes on its plates as a whole when at least `_BOARD_SHARE` of it can, whether
# or not a translation hides text. Beside their cards that many cover what the
# board shows between its texts (the faces over name plates) or push each other
# out of place. The rest then take their neighbours' plate, and one that still
# finds no room is not drawn: on a full board it would lie over another entry
# (owner's preference: a missing translation over a superfluous one).
_BOARD = 5
_BOARD_SHARE = 0.5
# Fewer are one too when they are set alike, in one column or row (a score
# table, the answers of a quiz), in characters up to this high (in frame
# heights): the names of a title fight are part of the picture.
_LIST_HEIGHT = 1 / 7
# A line this many times as high as the board's usual one counts towards a
# board but is not an entry of it: a caption up at the same time (a heading is
# up to about 1.5).
_CAPTION = 2.0
# Texts whose heights are within this ratio are set alike on a board (`_level`).
_ALIKE = 0.8
# The letters of a text left as it is reach about this share of its height past
# the box read for it.
_PAST = 0.1
# Letters may stick out this far (pixels) past the box OCR read them in.
_PAST_READ = 8
# Off a board, only text up to this high (in frame heights) goes under a plate:
# a strip's title, a row of a list. A big caption is part of the picture and
# keeps its look, unless it comes back and is on a strip of its own (`STRIP`).
_LONE_HEIGHT = 60 / 1080
# Share of the time a translation is up that its card's lines must keep their
# place for it to be set on them.
_IN_PLACE = 0.7
# A box stops halfway into an untranslated row beside its text, when that cuts no
# more than this share off the text: else the two are not rows side by side.
_CUT = 0.2
# With no clean spot a translation moves to one that hides at most this share of
# the text it hides now.
_MUCH_LESS = 0.5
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
    times = TextTimes(screen, frame)
    settling = _Settling(cards, screen, frame, times)
    on_plates: dict[int, Placed] = {}
    off: dict[int, OffPlate] = {}
    crowded: set[int] = set()
    for board, captions in _boards(cards, frame) if screen.plates else ():
        off |= dict.fromkeys(captions, OffPlate.CAPTION)
        crowded |= settling.set_board(board, on_plates, off)
    view = frame.visible
    placed = beside_cards(
        cards, view, cues, settled=on_plates, clear_covered=clear_covered
    )

    def set_alone(
        n: int,
        each: Placed,
        others: Sequence[Rect],
        highest: float,
        among: Collection[Colour] = (),
    ) -> bool:
        height = each.card.character / frame.height
        if not screen.plates or height > highest:
            return False
        plates = settling.plates(n, others, among, listed=bool(among))
        if not isinstance(plates, list):
            each.off = plates if plates is OffPlate.CHANGES else each.off
            return False
        if _under_dialogue(each.card, plates, cues):
            return False
        if not among and height > _LONE_HEIGHT and not settling.on_strips(n):
            return False
        each.plates, each.off = plates, None
        _in_weight([each])
        return True

    for n, (each, around) in enumerate(zip(placed, settling.around, strict=True)):
        if each.plates:
            continue
        each.off = off.get(n, OffPlate.ALONE)
        others = boxes_up_with(each.card, (*placed[:n], *placed[n + 1 :]))
        if each.card.item.returning:
            each.left_out = n in crowded or not set_alone(n, each, others, _LIST_HEIGHT)
            continue
        if n in crowded:
            stays = not any(
                each.rect.collides(text, _CLEAR) for text in around.texts
            ) and not any(each.rect.overlap(box) for box in others)
        else:
            stays = not any(
                each.rect.hides(text, _HIDES) or each.rect.collides(text, _ON)
                for text in around.untranslated
            )
        # A row that came up after the rest of its table.
        if (
            each.off is not OffPlate.TWICE
            and (colours := _table_of(each, placed))
            and set_alone(n, each, others, _LIST_HEIGHT, colours)
        ):
            continue
        # Beside a text that comes back it would be there only now and then.
        back = screen.plates and n not in crowded and times.comes_back(each.card, cards)
        if back and set_alone(n, each, others, _LIST_HEIGHT):
            continue
        # A label kept in a corner while the pictures behind it change.
        if back and each.off is OffPlate.CHANGES:
            each.left_out = True
            continue
        if stays:
            continue
        if spot := _free_spot(each, around, others, view, cues):
            each.rect = spot
        elif n in crowded:
            each.left_out = True
        elif not back and set_alone(n, each, others, _LONE_HEIGHT):
            continue
        elif spot := _less_hiding_spot(each, around, others, view, cues):
            each.rect = spot
    return placed


def _table_of(each: Placed, placed: Sequence[Placed]) -> set[Colour]:
    """The colours of the plates up with a translation that its text is set in one
    list with; none when there is no such list."""
    mates = [
        (mate.card.main, mate.plates)
        for mate in placed
        if mate.plates
        and 2 * mate.card.up.overlap(each.card.up) >= each.card.up.duration
    ]
    return {
        plate.ground.plate
        for (a, plates), (b, others) in combinations(mates, 2)
        if is_list([each.card.main, a, b])
        for plate in (*plates, *others)
    }


def _boards(
    cards: Sequence[Card], frame: PictureBox
) -> list[tuple[list[int], list[int]]]:
    """The boards among the `cards`, by index: the entries of each, and the
    captions up with it."""
    starts = [card.item.start for card in cards]
    height = [card.character for card in cards]
    boards: list[tuple[list[int], list[int]]] = []

    def enough(run: range) -> bool:
        main = [cards[n].main for n in run]
        return len(run) >= _BOARD or (
            median(height[n] for n in run) <= _LIST_HEIGHT * frame.height
            and is_list(main)
        )

    for run in together(starts, enough):
        limit = _CAPTION * median(height[n] for n in run)
        entries = [n for n in run if height[n] < limit]
        boards.append((entries, [n for n in run if height[n] >= limit]))
    return boards


@dataclass(frozen=True, slots=True)
class _Surroundings:
    """The text up with a translation: `untranslated` text it may hide, `texts`
    everything that is not its card's own (untranslated text of any size or
    script, the other cards' translated lines), and whether its card's lines
    stay `in_place`."""

    untranslated: list[Rect]
    texts: list[Rect]
    in_place: bool


class _Settling:
    """The `cards` over their screen, with what is `around` each; they are
    named by their index."""

    def __init__(
        self,
        cards: Sequence[Card],
        screen: Screen,
        frame: PictureBox,
        times: TextTimes,
    ) -> None:
        self._cards = cards
        self._screen = screen
        self._frame = frame
        self._times = times
        texts = [(text, on_canvas(text.box, frame)) for text in screen.texts]
        self.around = [_surroundings(card, cards, texts) for card in cards]
        # What each card's texts show of their plates by themselves.
        self._shown: dict[int, list[Ground | None]] = {}
        # Of the translations last set on plates: the lines set on them, the
        # texts left as they are, and the plates both are on.
        self._entries: dict[int, list[Entry]] = {}
        self._kept: dict[int, list[Rect]] = {}
        self._grounds: dict[int, list[Ground]] = {}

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
        around: dict[int, list[Rect]] = {}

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
                around[n] = boxes_up_with(card, others)
                plates = self.plates(n, around[n], among)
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
        grounds = [ground for n in own for ground in self._grounds[n]]
        sure = [ground for ground in grounds if ground.sure]
        colours = {ground.plate for ground in sure or grounds}
        for n in own:
            if not all(ground.sure for ground in self._grounds[n]):
                plates = self.plates(n, around[n], colours)
                if isinstance(plates, list):
                    own[n] = Placed.on_plates(self._cards[n], plates)
        rest = [n for n in fullest if n not in own]
        set_on(rest, [*before, *own.values()], colours)
        self._level(own, around)
        _in_weight(list(own.values()))
        on_plates |= own
        return set(board) - set(own)

    def _level(
        self, board: dict[int, Placed], around: Mapping[int, Sequence[Rect]]
    ) -> None:
        """Sets the letters over texts of about one height no bigger than most
        of them are: a short translation beside long ones stood out."""
        sizes = [
            (entry.height, plate.font_size)
            for n, each in board.items()
            for entry, plate in zip(self._entries[n], each.plates or (), strict=True)
        ]

        def most(height: float) -> int:
            alike = (s for h, s in sizes if _ALIKE <= h / height <= 1 / _ALIKE)
            return round(median(alike))

        for n, each in board.items():
            self._entries[n] = [
                replace(entry, most=most(entry.height)) for entry in self._entries[n]
            ]
            plates = self._set(n, self._entries[n], self._kept[n], around[n])
            if isinstance(plates, list):
                board[n] = Placed.on_plates(each.card, plates)

    def plates(
        self,
        n: int,
        others: Sequence[Rect],
        among: Collection[Colour] = (),
        *,
        listed: bool = True,
    ) -> list[Plate] | OffPlate:
        """The `n`th translation on its card's own lines, off every other text
        and the `others`, or why it cannot be. One that is not `listed` with
        them is level with its own lines only."""
        card = self._cards[n]
        if not self.around[n].in_place:
            return OffPlate.MOVING
        # A vertical card is set like a horizontal one, laid down.
        lay, stand = card.lay, card.stand
        if (paired := rows_for(card.lines, [lay(own) for own in card.own])) is None:
            return OffPlate.ROWS
        stood_for = [[stand(own) for row in rows for own in row] for rows in paired]
        spans = [span(own) for own in stood_for]
        if (grounds := self._read_grounds(n, spans, among)) is None:
            return OffPlate.PICTURE
        if not self._keeps(card, spans, grounds):
            return OffPlate.CHANGES
        own_rows = [[span(row) for row in rows] for rows in paired]
        around = map(lay, self.around[n].texts) if listed else ()
        up = [*around, *chain(*own_rows)]
        read_in = {
            rect: canvas_rect(box, self._frame)
            for rect, box in zip(card.own, card.item.boxes, strict=True)
        }
        beside = [lay(text) for text in self.around[n].untranslated]
        every: list[Entry] = []
        for line, rows, own, text, ground in zip(
            card.lines, own_rows, stood_for, spans, grounds, strict=True
        ):
            letters, cell = self._room(
                card, text, span([read_in[rect] for rect in own]), ground.plate
            )
            limit = _limit(lay(text), beside)
            every.append(
                Entry(
                    set_upright(line) if card.vertical else line,
                    lay(letters).within(limit),
                    rows=len(rows),
                    # That of its main text, not of a small label read beside it.
                    height=lay(max(own, key=lambda rect: rect.area)).height,
                    ground=ground,
                    cell=lay(cell).within(limit),
                    align=alignment(rows, up),
                    limit=limit,
                )
            )
        # A line that reads like its text (a score, a name in kanji) is left to
        # the original, when the others have room beside that; a label right above
        # a name has not, and cutting into the name looks worse than setting both.
        texts = dict(zip(card.own, card.texts, strict=False))
        new = [
            entry
            for entry, own in zip(every, stood_for, strict=True)
            if normalize(entry.line)
            != normalize("".join(texts.get(rect, "") for rect in own))
        ]
        kept = [_with_letters(entry.text) for entry in every if entry not in new]
        cut = [replace(entry, cell=_off_rows(entry, kept)) for entry in new]
        entries, left = every, list[Rect]()
        plates = None
        if cut and kept and all(map(_keeps_text, new, cut)):
            plates = self._set(n, cut, kept, others)
            if isinstance(plates, list):
                entries, left = cut, kept
        if not isinstance(plates, list):
            plates = self._set(n, entries, left, others)
        if isinstance(plates, list):
            self._entries[n], self._kept[n] = entries, left
            self._grounds[n] = grounds
        return plates

    def _set(
        self,
        n: int,
        entries: Sequence[Entry],
        kept: Sequence[Rect],
        others: Sequence[Rect],
    ) -> list[Plate] | OffPlate:
        card = self._cards[n]
        plates = set_on_plates(
            entries,
            texts=[card.lay(text) for text in (*self.around[n].texts, *others)],
            view=card.lay(_rect(self._frame.visible)),
            kept=kept,
        )
        if card.vertical and isinstance(plates, list):
            return [plate.stood_up for plate in plates]
        return plates

    def on_strips(self, n: int) -> bool:
        """Whether every text of the `n`th card, last set on plates, is on a
        strip about as high as itself."""
        card = self._cards[n]
        return all(
            self._screen.on_strip(
                card.looked_at,
                frame_box(card.stand(entry.text), self._frame),
                frame_box(
                    card.stand(entry.text).grown(STRIP * entry.height), self._frame
                ),
                entry.ground.plate,
                vertical=card.vertical,
            )
            for entry in self._entries[n]
        )

    def _room(
        self, card: Card, text: Rect, read_in: Rect, plate: Colour
    ) -> tuple[Rect, Rect]:
        """A `text` with all of its letters in it, which may stick out a little
        past the box it was `read_in`, and the room inside the lines around it."""
        time = card.looked_at
        reach = read_in.grown(_PAST_READ)
        widest = card.stand(widest_box(card.lay(text)))
        outer = span([widest, reach]).within(_rect(self._frame.visible))
        text_box, outer_box = (frame_box(box, self._frame) for box in (text, outer))
        cell = canvas_rect(
            self._screen.cell_around(time, text_box, outer_box, plate), self._frame
        )
        letters = self._screen.letters_around(
            time, text_box, frame_box(reach.within(cell), self._frame), plate
        )
        return canvas_rect(letters, self._frame), cell

    def _keeps(
        self, card: Card, texts: Sequence[Rect], grounds: Sequence[Ground]
    ) -> bool:
        """Whether what the `texts` of a card are set on stays with them."""
        surface = surface_of(
            self._screen, card, zip(texts, grounds, strict=True), self._frame
        )
        return surface.over(self._times.showings(card, surface)) is not None

    def _read_grounds(
        self, n: int, entries: Sequence[Rect], among: Collection[Colour]
    ) -> list[Ground] | None:
        """What each of the `n`th card's `entries` is set on. One that shows no
        plate of its own (a group name over a name plate stands on the picture, a
        tight cell shows its frame) takes one of its card's, when half of
        them have one, or of those `among`, as does one that is not sure of its
        own and shows more of theirs; `None` when there is none."""
        time = self._cards[n].looked_at
        boxes = [frame_box(entry, self._frame) for entry in entries]
        if n not in self._shown:
            self._shown[n] = [self._screen.ground(time, box) for box in boxes]
        own = self._shown[n]
        plates = set(among)
        if 2 * own.count(None) <= len(own):
            plates |= {ground.plate for ground in own if ground is not None}
        grounds = [
            ground
            if ground and (ground.sure or not among)
            else self._screen.ground(time, box, plates)
            for ground, box in zip(own, boxes, strict=True)
        ]
        # A guess that is the plate of its neighbours is none.
        found = [
            replace(
                ground,
                sure=ground.sure
                or any(same_colour(ground.plate, other) for other in among),
            )
            for ground in grounds
            if ground is not None
        ]
        return found if len(found) == len(grounds) else None


def _in_weight(board: Sequence[Placed]) -> None:
    """Sets a board's translations in bold, all of them or none, as most of the
    texts they stand for are."""
    bold = in_bold(plate.ground for each in board for plate in each.plates or ())
    for each in board:
        each.bold = bold


def _with_letters(text: Rect) -> Rect:
    """The box read for a `text` with all of its letters in it."""
    past = _PAST * text.height
    return Rect(text.x0, text.y0 - past, text.x1, text.y1 + past)


def _keeps_text(entry: Entry, cut: Entry) -> bool:
    """Whether an entry whose cell was `cut` back still covers its own text, but
    for what its box and that of the row beside it overlap by anyway."""
    before, after = (
        min(each.cell.y1, entry.text.y1) - max(each.cell.y0, entry.text.y0)
        for each in (entry, cut)
    )
    return before - after <= _PAST * entry.text.height


def _limit(text: Rect, beside: Iterable[Rect]) -> Rect:
    """How far a box over a `text`, laid down, may go for the texts `beside` it:
    halfway into a row above or below it, whose box runs into its own, and up to
    what is past its ends. One that runs into those is no limit: there are letters
    of its own. There is none either between two rows that leave no room for letters
    one can read: a translation is worth more than their edges."""
    limit = ANYWHERE
    for other in beside:
        # How far the other is from each side of the text; less than none where
        # the boxes overlap.
        left, right = text.x0 - other.x1, other.x0 - text.x1
        above, below = text.y0 - other.y1, other.y0 - text.y1
        aside, apart = max(left, right), max(above, below)
        if aside > 0 and apart > 0:
            continue  # off a corner: the box may go on past it
        if aside > apart:
            if aside < 0:
                continue
            edge = (
                replace(ANYWHERE, x0=other.x1)
                if aside == left
                else replace(ANYWHERE, x1=other.x0)
            )
        elif -apart / 2 > _CUT * text.height:
            continue
        elif apart == above:
            edge = replace(ANYWHERE, y0=min(other.y1, (other.y1 + text.y0) / 2))
        else:
            edge = replace(ANYWHERE, y1=max(other.y0, (other.y0 + text.y1) / 2))
        limit = limit.within(edge)
    return limit if limit.height >= READABLE * ROW_HEIGHT else ANYWHERE


def _off_rows(entry: Entry, kept: Sequence[Rect]) -> Rect:
    """An entry's cell up to the rows above and below it that stay as they are;
    the boxes read for tight rows run into each other."""
    cell, middle = entry.cell, (entry.text.y0 + entry.text.y1) / 2
    top, bottom = cell.y0, cell.y1
    for row in kept:
        if row.x0 < cell.x1 and cell.x0 < row.x1:
            if row.y1 < entry.text.y1:
                top = max(top, min(row.y1, middle))
            elif row.y0 > entry.text.y0:
                bottom = min(bottom, max(row.y0, middle))
    return Rect(cell.x0, top, cell.x1, bottom)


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
        line != theirs and line.collides(theirs, ONE_TEXT)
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
        if text.informs and min(rect.width, rect.height) >= _SMALL_TEXT * size:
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
    cost = _dialogue_cost(placed, cues)
    free = [
        (n, rect)
        for n, rect in _spots(placed, translations, view, aside=True)
        if not any(rect.collides(text, _CLEAR) for text in around.texts)
        and not ambiguous(rect, placed.card, around.texts)
    ]
    return min(free, key=lambda spot: cost(*spot))[1] if free else None


def _less_hiding_spot(
    placed: Placed,
    around: _Surroundings,
    translations: Sequence[Rect],
    view: PictureBox,
    cues: Sequence[Cue],
) -> Rect | None:
    """The spot above or below the card that hides the least text, much less
    (`_MUCH_LESS`) than where the translation is; `None` when there is none."""

    def hides(rect: Rect) -> float:
        return sum(rect.overlap(text) for text in around.texts)

    cost = _dialogue_cost(placed, cues)
    most = _MUCH_LESS * hides(placed.rect)
    better = [
        (n, rect)
        for n, rect in _spots(placed, translations, view, aside=False)
        if hides(rect) <= most
        # Nothing is read into a text that is hidden.
        and not ambiguous(
            rect, placed.card, [text for text in around.texts if not rect.overlap(text)]
        )
    ]
    if not better:
        return None
    return min(better, key=lambda spot: (hides(spot[1]), cost(*spot)))[1]


def _spots(
    placed: Placed, translations: Sequence[Rect], view: PictureBox, *, aside: bool
) -> Iterator[tuple[int, Rect]]:
    """The spots right by the card inside the picture and off every translation,
    each with its place in the order they are tried: those facing the card, and
    `aside` those at its ends."""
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
    for n, (wanted, top) in enumerate([*facing, *ends] if aside else facing):
        x0 = min(max(wanted, inside.x0), inside.x1 - width)
        rect = Rect(x0, top, x0 + width, top + height)
        if (
            top >= inside.y0
            and rect.y1 <= inside.y1
            and card.distance(rect) <= GAP + 1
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
