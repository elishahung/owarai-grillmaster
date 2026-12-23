"""Where each translated card's translation goes: the first round.

Every translation sits next to the card it translates, so the eye finds it
where the card is: right below it (one side for every item of a list),
right above only when below does not fit in the picture, and away from the
other translations and cards up with it, and from the dialogue (which draws
over it) where staying by its card allows. Above and below are measured on
the card lines it shares columns with, so a tab or corner label off to one
side does not push it away from the rest. Every card line counts by the
text's own extent, not the OCR box around it (`ocr.text_box`), which
reaches well past big text. It leaves with its card, or after
`MAX_SHOWN_S` when the card stays well past that. Positions follow `frame`,
the picture's box on the canvas (a side layout shrinks it, a package crop
zooms it past the canvas edges); translations stay inside its visible part.

Only the translated cards are seen here; `settle.py` then takes the
translations off the rest of the text on the picture.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from grillmaster.core.timecode import TimeRange
from grillmaster.subtitles.ass import LineBreaks, dialogue_rows, text_width
from grillmaster.telop.geometry import Rect, span
from grillmaster.telop.ocr import text_box
from grillmaster.telop.scan import set_vertically

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence

    from grillmaster.core.srt import SrtBlock
    from grillmaster.subtitles.ass import DialogueMargins, PictureBox
    from grillmaster.telop.colours import LineColours
    from grillmaster.telop.margin import Note
    from grillmaster.telop.scan import Box
    from grillmaster.telop.screen import LookedLine
    from grillmaster.telop.select import TelopSubtitle

# Smaller than the dialogue: it sits in the picture, often between cards. A translation
# is also smaller than its text, this share of its letters (owner, 2026-12-21: beside a
# small corner caption 42 outshouted it), but no smaller than `_SMALLEST`.
FONT_SIZE = 42
_SHARE = 0.8
_SMALLEST = 28
# Keeps a translation inside the picture.
MARGIN_H = 60
MARGIN_V = 28
# Room between a translation and its card.
GAP = 8
# What covering a share of a placed translation or a card line costs (of
# the smaller of the two), against `_AWAY` for moving it a picture height
# from its card: another translation is unreadable, a translated line
# (its own card's or another's) hidden leaves its translation nothing to be
# read against, a line no one translates is only partly hidden, and a
# translation far from its card loses what it belongs to.
_COVER_TRANSLATION = 10.0
_COVER_TRANSLATED = 10.0
_COVER_CARD = 1.0
_AWAY = 3.0
# Away is measured from the preferred spot or from the same spot on the
# card's other side, which costs this instead: measured from the preferred
# spot alone, crossing the card cost its height, so a big caption's
# translation stayed under the dialogue rather than go above it (owner:
# plainly wrong, 2026-10-29). About what crossing a name plate cost before.
# (Measured from the nearest card line instead, a board's translation
# jumped to its far lines.)
_OTHER_SIDE = 0.3
# The dialogue draws over a translation, so a line of it the dialogue covers
# is lost while that cue is up. Hidden for a moment, it is read the rest of
# the time and stays by its card (owner's call: a translation away from its
# card is worse than one under a cue), so the share of its lines and time
# hidden counts squared; at 10 a cue up a tenth of the time still pulled
# translations off their captions (2026-10-29, every selection).
COVER_DIALOGUE = 5.0
# A line the dialogue only touches is read, but jammed against it (owner's
# call, 2026-10-29: a caption's translation touching the cue's outline); it
# counts this share of a hidden one, so a free spot right by its card on
# another side wins.
CROWDED = 0.5
# A spot nearer another card than its own reads as that card's translation.
_AMBIGUOUS = 1.0
# What a translation may cover of another text (or of itself, over a longer line:
# `Rect.collides`) and still be clear of it.
CLEAR = 0.1
# Letters are at most this much higher than wide.
_TALLEST = 1.6
# A rendered line's height in its font size, outline included (a column's width).
LINE = 1.2
# A card up longer than `MAX_SHOWN_S + SHOWN_TOLERANCE_S` has its
# translation leave `MAX_SHOWN_S` after it appears: by then it is read
# (owner's call; most cards are up 4-8 s). A shorter card keeps it to the end.
MAX_SHOWN_S = 10.0
SHOWN_TOLERANCE_S = 5.0
# The picture is looked at this long after a card came up (or halfway, when it
# leaves sooner): by then it has faded in.
_SETTLED_S = 1.5
# libass keeps the font's horizontal glyphs for the brackets and marks below
# beside CJK in `VERTICAL_STYLE_NAME`, so they take their vertical forms
# (measured 2026-10-28); commas, stops, colons and semicolons keep theirs.
# Each line is a column, right to left; a column too long for the room goes
# on in the next one (`_breaks`).
_VERTICAL_FORMS = str.maketrans(
    {
        "「": "\N{PRESENTATION FORM FOR VERTICAL LEFT CORNER BRACKET}",
        "」": "\N{PRESENTATION FORM FOR VERTICAL RIGHT CORNER BRACKET}",
        "『": "\N{PRESENTATION FORM FOR VERTICAL LEFT WHITE CORNER BRACKET}",
        "』": "\N{PRESENTATION FORM FOR VERTICAL RIGHT WHITE CORNER BRACKET}",
        "（": "\N{PRESENTATION FORM FOR VERTICAL LEFT PARENTHESIS}",
        "）": "\N{PRESENTATION FORM FOR VERTICAL RIGHT PARENTHESIS}",
        "(": "\N{PRESENTATION FORM FOR VERTICAL LEFT PARENTHESIS}",
        ")": "\N{PRESENTATION FORM FOR VERTICAL RIGHT PARENTHESIS}",
        "《": "\N{PRESENTATION FORM FOR VERTICAL LEFT DOUBLE ANGLE BRACKET}",
        "》": "\N{PRESENTATION FORM FOR VERTICAL RIGHT DOUBLE ANGLE BRACKET}",
        "〈": "\N{PRESENTATION FORM FOR VERTICAL LEFT ANGLE BRACKET}",
        "〉": "\N{PRESENTATION FORM FOR VERTICAL RIGHT ANGLE BRACKET}",
        "【": "\N{PRESENTATION FORM FOR VERTICAL LEFT BLACK LENTICULAR BRACKET}",
        "】": "\N{PRESENTATION FORM FOR VERTICAL RIGHT BLACK LENTICULAR BRACKET}",
        "〔": "\N{PRESENTATION FORM FOR VERTICAL LEFT TORTOISE SHELL BRACKET}",
        "〕": "\N{PRESENTATION FORM FOR VERTICAL RIGHT TORTOISE SHELL BRACKET}",
        "…": "\N{PRESENTATION FORM FOR VERTICAL HORIZONTAL ELLIPSIS}",
        "⋯": "\N{PRESENTATION FORM FOR VERTICAL HORIZONTAL ELLIPSIS}",
        "‥": "\N{PRESENTATION FORM FOR VERTICAL TWO DOT LEADER}",
        "—": "\N{PRESENTATION FORM FOR VERTICAL EM DASH}",
        "―": "\N{PRESENTATION FORM FOR VERTICAL EM DASH}",
        "ー": "\N{CJK UNIFIED IDEOGRAPH-4E28}",
        "～": "\N{PRESENTATION FORM FOR VERTICAL WAVY LOW LINE}",
        "〜": "\N{PRESENTATION FORM FOR VERTICAL WAVY LOW LINE}",
        "~": "\N{PRESENTATION FORM FOR VERTICAL WAVY LOW LINE}",
        "!": "！",
        "?": "？",
    }
)
# Letters and digits, with the marks that hold a number or a name together.
_RUN = re.compile(r"[.,%+&'/-]*[A-Za-z0-9](?:[A-Za-z0-9.,:%+&'/-]*[A-Za-z0-9%+])?")
_FULL_WIDTH = ord("\N{FULLWIDTH DIGIT ZERO}") - ord("0")
# A broken line's part may be 20 % longer or shorter than an even one to end
# after a pause rather than inside a phrase (owner's call, 2026-10-29).
_UNEVEN = 0.2
# Setting a vertical translation in more, shorter columns to fit beside its
# card costs this much per extra column (against `_AWAY` per picture height
# it moves).
_MORE_COLUMNS = 0.1
# A column is at most this many times as tall as the text it is of, or this many letters:
# a long translation of a short text in one ran over the faces above it (owner,
# 2026-12-23).
_TALLER = 1.5
_SHORT = 5


@dataclass(frozen=True, slots=True)
class Cue:
    """A dialogue line's time and the box of each row it is drawn in."""

    span: TimeRange
    rows: tuple[Rect, ...]


def dialogue_cues(dialogue: Sequence[SrtBlock], margins: DialogueMargins) -> list[Cue]:
    return [
        Cue(block.time_range, tuple(Rect(*row) for row in rows))
        for block in dialogue
        if (rows := dialogue_rows(block.text, margins))
    ]


@dataclass(frozen=True, slots=True)
class Layout:
    """One way to set a translation: its estimated size (libass's measured
    glyph advances), its lines as drawn (rows top to bottom, each centred;
    for a vertical text, columns right to left, from the top) and the
    length of each."""

    width: float
    height: float
    lines: tuple[str, ...]
    lengths: tuple[float, ...]
    vertical: bool
    size: int

    @property
    def size_at_origin(self) -> Rect:
        return Rect(0, 0, self.width, self.height)

    @property
    def line(self) -> float:
        """A line's height (a column's width)."""
        return self.size * LINE


@dataclass(frozen=True, slots=True)
class Card:
    """One translation to draw: its `lines`, the boxes on the canvas of the
    card lines it translates (`own`) and of the card's other lines
    (`beside`), and the ways to set it, fewest columns first (one for a
    horizontal text)."""

    item: TelopSubtitle
    lines: list[str]
    own: list[Rect]
    beside: list[Rect]
    layouts: list[Layout]

    @property
    def column(self) -> bool:
        """Whether the text it translates is one, whatever else is on its card: its
        translation is set and placed as one too."""
        return self.layouts[0].vertical

    def facing(self, x0: float, x1: float) -> Rect:
        """The box around the translated lines a translation spanning `x0` to
        `x1` sits above or below, all as a row has them (`lay`): those it shares
        columns with, so a card's line set off to the side (a corner label, a tab)
        does not push it away from the rest; all of them when it shares none."""
        own = [self.lay(rect) for rect in self.own]
        return span([rect for rect in own if rect.x0 < x1 and x0 < rect.x1] or own)

    @property
    def texts(self) -> list[str]:
        """The text of each of its `own` lines, as OCR read it; none when the
        item's text does not tell them apart (a hand edit)."""
        texts = self.item.ja.split(" / ")
        return texts if len(texts) == len(self.own) else []

    def distance(self, rect: Rect) -> float:
        return min(rect.distance(own) for own in self.own)

    def right_by(self, rect: Rect) -> bool:
        return self.distance(rect) <= GAP + 1

    @property
    def character(self) -> float:
        """The size of its biggest line's characters."""
        return max(self.lay(line).height for line in self.own)

    @property
    def main(self) -> Rect:
        """Its biggest line."""
        return max(self.own, key=lambda line: line.area)

    @property
    def letters(self) -> float:
        """How high its letters are: `character`, but no more than its main text is
        long for its characters, as the box of a slanted one is."""
        ems = text_width(max(self.texts, key=len, default=""), 1) or 1.0
        return min(self.character, _TALLEST * self.lay(self.main).width / ems)

    def lay(self, rect: Rect) -> Rect:
        """A `rect` as a row of text has it: what is right of a column is under it;
        and back."""
        return rect.transposed if self.column else rect

    @property
    def looked_lines(self) -> list[LookedLine]:
        """Where the colours of each of its `own` lines are read."""
        at = faded_in(self.item.start, self.item.end)
        texts = self.texts or [""] * len(self.own)
        return [
            (at, box, text) for box, text in zip(self.item.boxes, texts, strict=True)
        ]

    @property
    def up(self) -> TimeRange:
        """When the card itself is."""
        return TimeRange(self.item.start, self.item.end)

    @property
    def shown(self) -> TimeRange:
        """When the translation is up: with its card, or the first
        `MAX_SHOWN_S` of it when the card stays well past that."""
        start, end = self.item.start, self.item.end
        if end - start > MAX_SHOWN_S + SHOWN_TOLERANCE_S:
            end = start + MAX_SHOWN_S
        return TimeRange(start, end)

    def card_up_with(self, other: Card) -> bool:
        """Whether `other`'s card is on screen while this translation is."""
        return self.shown.overlaps(other.up)

    def shown_with(self, other: Card) -> bool:
        """Whether `other`'s translation is on screen while this one is."""
        return self.shown.overlaps(other.shown)

    def dialogue(self, cues: Iterable[Cue]) -> list[tuple[tuple[Rect, ...], float]]:
        """The rows of each of the `cues` up with this translation, and the
        share of its time they are."""
        shown = self.shown
        return [
            (cue.rows, shared / shown.duration)
            for cue in cues
            if (shared := shown.overlap(cue.span)) > 0
        ]


def _layout(lines: tuple[str, ...], size: int, *, vertical: bool) -> Layout:
    lengths = tuple(text_width(line, size) for line in lines)
    across, longest = len(lines) * size * LINE, max(lengths)
    width, height = (across, longest) if vertical else (longest, across)
    return Layout(width, height, lines, lengths, vertical, size)


def _breaks(size: int) -> LineBreaks:
    return LineBreaks(size, uneven=_UNEVEN)


def set_upright(line: str) -> str:
    """A `line` with what libass would leave lying in a column stood up: its
    marks, and letters and digits that are all by themselves (the 1 of a first
    round) in their full-width form, as in print. With a longer run among them
    (`M-1`, 12), which can only lie, they all lie: one column, one way."""
    if all(len(run) == 1 for run in _RUN.findall(line)):
        line = _RUN.sub(lambda run: chr(ord(run[0]) + _FULL_WIDTH), line)
    return line.translate(_VERTICAL_FORMS)


def _vertical_layouts(
    lines: Sequence[str], size: int, frame: PictureBox, height: float
) -> list[Layout]:
    """Columns at most `_TALLER` times the `height` of their text, then two or three times
    shorter ones, to fit beside a card with something above or below it."""
    full = frame.height - 2 * MARGIN_V
    lines = [set_upright(line) for line in lines]
    longest = max(text_width(line, size) for line in lines)
    tallest = min(longest, full, max(_TALLER * height, _SHORT * size))
    layouts: dict[tuple[str, ...], Layout] = {}
    for parts in (1, 2, 3):
        room = tallest / parts
        if parts > 1 and room < 2 * size:
            break
        columns = _breaks(size).broken(lines, room, picture=full)
        if columns not in layouts:
            layouts[columns] = _layout(columns, size, vertical=True)
    return list(layouts.values())


def faded_in(start: float, end: float) -> float:
    """When to look at what is up from `start` to `end`."""
    return start + min(_SETTLED_S, (end - start) / 2)


def on_canvas(box: Box, frame: PictureBox) -> Rect:
    """A text's own extent on the canvas, without the OCR margin."""
    x0, y0, x1, y1 = text_box(box)
    return Rect(
        frame.x + x0 * frame.width,
        frame.y + y0 * frame.height,
        frame.x + x1 * frame.width,
        frame.y + y1 * frame.height,
    )


def card_of(item: TelopSubtitle, frame: PictureBox) -> Card | None:
    lines = [line.strip() for line in item.zh.splitlines() if line.strip()]
    if not lines:
        return None

    own = [on_canvas(box, frame) for box in item.boxes]
    beside = [on_canvas(box, frame) for box in item.beside]
    view = frame.visible
    column = set_vertically(item.boxes)
    letters = max(line.width if column else line.height for line in own)
    size = round(min(max(_SHARE * letters, _SMALLEST), FONT_SIZE))
    if column:
        layouts = _vertical_layouts(lines, size, view, span(own).height)
    else:
        rows = _breaks(size).broken(lines, view.width - 2 * MARGIN_H)
        layouts = [_layout(rows, size, vertical=False)]
    return Card(item, lines, own, beside, layouts)


def _place(
    card: Card,
    frame: PictureBox,
    *,
    others: Sequence[Card],
    translations: Sequence[Rect],
    cues: Sequence[Cue],
    clear_covered: bool,
) -> tuple[Rect, Layout] | None:
    """Where and how to draw `card`, `None` when there is no place beside it, among the
    `others` translated cards, the `translations` already placed and the dialogue `cues`
    that are up with it: the cheapest spot of any of its layouts (see `_spot`), a layout
    costing `_MORE_COLUMNS` per line (only a vertical text has more than one layout).
    With `clear_covered` (a package crop, which raises the dialogue onto low cards;
    owner's call: never on the full frame) that spot may then rise clear of the dialogue
    (`_clear_of_cues`)."""
    their_lines = [rect for other in others for rect in (*other.own, *other.beside)]
    cards = (card, *others)
    obstacles = [
        *((rect, _COVER_TRANSLATED) for each in cards for rect in each.own),
        *((rect, _COVER_CARD) for each in cards for rect in each.beside),
        *((rect, _COVER_TRANSLATION) for rect in translations),
    ]
    dialogue = card.dialogue(cues)
    choices: list[tuple[float, Rect, Layout]] = []
    for layout in card.layouts:
        spot = _spot(
            card,
            layout,
            frame,
            obstacles=obstacles,
            dialogue=dialogue,
            their_lines=their_lines,
        )
        if spot is not None:
            cost, rect = spot
            choices.append((cost + _MORE_COLUMNS * len(layout.lines), rect, layout))
    if not choices:
        return None
    _, rect, layout = min(choices, key=lambda choice: choice[0])
    if clear_covered and (
        cleared := _clear_of_cues(
            rect,
            layout,
            card,
            dialogue=dialogue,
            obstacles=obstacles,
            their_lines=their_lines,
            lowest=frame.y + MARGIN_V,
        )
    ):
        rect = cleared
    return rect, layout


def _right_by(card: Card, x0: float, width: float, height: float) -> list[Rect]:
    """The places right under and right over the lines of a `card` that one from `x0`
    on faces, all as a row has them (`Card.lay`)."""
    facing = card.facing(x0, x0 + width)
    return [
        Rect(x0, top, x0 + width, top + height)
        for top in (facing.y1 + GAP, facing.y0 - GAP - height)
    ]


def places(
    card: Card,
    layout: Layout,
    view: Rect,
    *,
    margin: float,
    along: Iterable[float],
    beyond: Iterable[float] = (),
) -> list[Rect]:
    """Every place there is beside a card, the only source of them: under its text or
    over it (right or left of a column), inside the `view` (`margin` from its sides
    where the text allows). There is none at the ends of the text, where a translation
    would read on as the rest of it (owner, 2026-12-22); none at all when the card
    leaves no room.

    As a row has them (`Card.lay`), `along` are left sides to try, each moved to where
    the shorter of the translation and what is seen of the card's main line (a crop
    cuts some) has a quarter of it over or under the other; `beyond` are tops to try further off than right by the lines it
    faces. Those right under come first, then those right over."""
    size, main = card.lay(layout.size_at_origin), card.lay(card.main.within(view))
    inside = card.lay(_inside(view, margin))
    if main.width < 0:
        return []
    width, height = size.width, size.height
    shared = min(width, main.width) / 4
    first, last = main.x0 + shared - width, main.x1 - shared
    # A text by the edge of the picture keeps its translation, past the margin.
    left = max(first, min(inside.x0, last))
    right = min(last, max(inside.x1 - width, first))
    tops = sorted(set(beyond))
    by: list[tuple[Rect, Rect]] = []
    further: list[Rect] = []
    for x0 in dict.fromkeys(min(max(x, left), right) for x in along):
        under, over = _right_by(card, x0, width, height)
        by.append((under, over))
        further += [
            Rect(x0, top, x0 + width, top + height)
            for top in tops
            if top > under.y0 or top < over.y0
        ]
    return [
        card.lay(rect)
        for rect in (*(under for under, _ in by), *(over for _, over in by), *further)
        if inside.y0 <= rect.y0 and rect.y1 <= inside.y1
    ]


def _inside(view: Rect, margin: float) -> Rect:
    return Rect(
        view.x0 + margin, view.y0 + MARGIN_V, view.x1 - margin, view.y1 - MARGIN_V
    )


def _preferred(card: Card, layout: Layout, inside: Rect) -> tuple[Rect, Rect]:
    """The preferred place and the same on the card's other side: right below the lines
    it faces and centred on the card, or right above them when below does not fit; for
    a column, right of it or left of it."""
    size, text = card.lay(layout.size_at_origin), card.lay(span(card.own))
    inside = card.lay(inside)
    centred = (text.x0 + text.x1 - size.width) / 2
    x0 = max(min(centred, inside.x1 - size.width), inside.x0)
    under, over = _right_by(card, x0, size.width, size.height)
    fits = under.y1 <= inside.y1
    first, second = (under, over) if fits else (over, under)
    return card.lay(first), card.lay(second)


def hidden(
    rect: Rect,
    layout: Layout,
    dialogue: Sequence[tuple[Sequence[Rect], float]],
    *,
    touched: float,
) -> float:
    """The share of its lines and time that a translation set in `layout` at
    `rect` loses to the `dialogue` (`Card.dialogue`; see `_hidden_by`)."""
    return sum(
        share * _hidden_by(rect, layout, rows, touched=touched)
        for rows, share in dialogue
    )


def _hidden_by(
    rect: Rect, layout: Layout, cue: Sequence[Rect], *, touched: float
) -> float:
    """The share of a translation set in `layout` at `rect` that the rows of
    a `cue` hide: each of its lines counts for the part of its length they
    cover at least half across (a row's height, a column's width), and
    `touched` of that where they only touch it or come within `GAP`."""
    if layout.vertical:
        # A column is a row turned a quarter, the first one rightmost.
        rect, cue = rect.transposed, [row.transposed for row in cue]
        lines = [
            Rect(
                rect.x0,
                rect.y1 - (n + 1) * layout.line,
                rect.x0 + length,
                rect.y1 - n * layout.line,
            )
            for n, length in enumerate(layout.lengths)
        ]
    else:
        centre = (rect.x0 + rect.x1) / 2
        lines = [
            Rect(
                centre - length / 2,
                rect.y0 + n * layout.line,
                centre + length / 2,
                rect.y0 + (n + 1) * layout.line,
            )
            for n, length in enumerate(layout.lengths)
        ]
    hidden = 0.0
    for line in lines:

        def along(rows: Sequence[Rect], line: Rect = line) -> float:
            """The share of `line`'s length the `rows` reach along it."""
            reach = max(min(line.x1, row.x1) - max(line.x0, row.x0) for row in rows)
            return max(0.0, reach) / max(1.0, line.x1 - line.x0)

        over = [row for row in cue if line.overlap(row) > 0]
        across = sum(min(line.y1, row.y1) - max(line.y0, row.y0) for row in over)
        if across >= layout.line / 2:
            hidden += along(over)
        elif near := [row for row in cue if line.distance(row) <= GAP]:
            hidden += touched * along(near)
    return hidden / len(lines)


def _spot(
    card: Card,
    layout: Layout,
    frame: PictureBox,
    *,
    obstacles: Sequence[tuple[Rect, float]],
    dialogue: Sequence[tuple[Sequence[Rect], float]],
    their_lines: Sequence[Rect],
) -> tuple[float, Rect] | None:
    """The cheapest spot for `card` set in `layout`, and its cost, `None` when there
    is no place for it: the share of the smaller of it and each obstacle (every line
    of the cards up, translated or not, and the translations) the two overlap,
    weighted (another translation most), so half a short card line hidden counts as
    half however wide the translation; its distance from the preferred spot; and
    being nearer another card's line than its own. Spots tried (`places`): centred or
    against a side edge of any obstacle, right by the card or against a top or bottom
    edge of any obstacle. The `dialogue` (each cue's rows and share of the time) then
    adds the share of its lines and time it hides, squared, to that spot and to those
    right by the card (against a cue's edges too), and the cheapest of them wins."""
    view = Rect(frame.x, frame.y, frame.x + frame.width, frame.y + frame.height)
    preferred, other_side = _preferred(card, layout, _inside(view, MARGIN_H))

    def spots(edges: Sequence[Rect]) -> list[Rect]:
        # As a row has them, like the places.
        usual = card.lay(preferred)
        along, beyond = [usual.x0], list[float]()
        for edge in map(card.lay, edges):
            along += (edge.x0 - GAP - usual.width, edge.x1 + GAP)
            beyond += (edge.y0 - GAP - usual.height, edge.y1 + GAP)
        return places(card, layout, view, margin=MARGIN_H, along=along, beyond=beyond)

    # Every spot has the same area, so each obstacle's weight per pixel
    # covered is fixed (a hand-edited box may have none: count it a pixel).
    per_pixel = [
        (o, weight / max(1.0, min(preferred.area, o.area))) for o, weight in obstacles
    ]

    def away(rect: Rect) -> float:
        """Moving from the preferred spot, or from the same spot on the
        card's other side plus `_OTHER_SIDE`, whichever is less."""

        def moved(usual: Rect) -> float:
            off = abs(rect.x0 - usual.x0) + abs(rect.y0 - usual.y0)
            return _AWAY * off / frame.height

        return min(moved(preferred), moved(other_side) + _OTHER_SIDE)

    def placed(rect: Rect) -> float:
        covered = sum(weight * rect.overlap(o) for o, weight in per_pixel)
        return covered + away(rect) + _AMBIGUOUS * ambiguous(rect, card, their_lines)

    def lost_at(rect: Rect, touched: float) -> float:
        return hidden(rect, layout, dialogue, touched=touched)

    def cost(rect: Rect, touched: float) -> float:
        return placed(rect) + COVER_DIALOGUE * lost_at(rect, touched) ** 2

    # The dialogue only moves a translation it hides, and only to another
    # spot right by the card (another side, along an edge), never away from
    # it (owner's call: a translation away from its card is worse than one
    # under a cue). One it only crowds only weighs the card's other side,
    # no further off the card's middle (slid along an edge, it left its
    # card). One it covers under its card takes the other side when that is
    # better, else slides along an edge; one above its card or beside it
    # weighs both at once (below it is nearer the dialogue and the edge).
    # Owner's calls, 2026-10-29.
    edges = [rect for rect, _ in obstacles]
    if not (found := spots(edges)):
        return None
    own = _cheapest(found, placed, at_least=away)
    touched = 0.0 if lost_at(own, 0.0) else CROWDED
    if not (lost := lost_at(own, touched)):
        return placed(own), own
    cue_edges = [row for rows, _ in dialogue for row in rows]
    by_card = [
        rect
        for rect in spots([*edges, *cue_edges])
        if card.right_by(rect) and lost_at(rect, touched) < lost
    ]
    sides = [rect for rect in by_card if not _slid(rect, own, card)]
    under = not card.column and not above_card(own, card)

    def key(rect: Rect) -> float:
        return cost(rect, touched)

    best = min([own, *(sides if touched or under else by_card)], key=key)
    if best is own and under and not touched:
        best = min([own, *by_card], key=key)
    return cost(best, touched), best


def _cheapest(
    rects: Sequence[Rect],
    cost: Callable[[Rect], float],
    *,
    at_least: Callable[[Rect], float],
) -> Rect:
    """The first of the `rects` with the least `cost`. `at_least` is a quick
    lower bound of it: a board has tens of thousands of spots, nearly all too
    far away to win whatever they cover."""
    bounds = [at_least(rect) for rect in rects]
    best = (math.inf, 0)
    for n in sorted(range(len(rects)), key=bounds.__getitem__):
        if bounds[n] > best[0]:
            break
        best = min(best, (cost(rects[n]), n))
    return rects[best[1]]


def ambiguous(rect: Rect, card: Card, their_lines: Sequence[Rect]) -> bool:
    """Whether `rect` is nearer another card's line than its own card: it
    would read as that card's translation."""
    nearest = card.distance(rect)
    return any(rect.distance(line) < nearest for line in their_lines)


def _clear_of_cues(
    rect: Rect,
    layout: Layout,
    card: Card,
    *,
    dialogue: Sequence[tuple[Sequence[Rect], float]],
    obstacles: Sequence[tuple[Rect, float]],
    their_lines: Sequence[Rect],
    lowest: float,
) -> Rect | None:
    """`rect` raised just clear of the cues that hide it, or `None`.

    It rises only when it sits above its card, those cues also cover most
    of the card lines it faces (a card under the dialogue has no readable
    place to sit by) and together they are up for at least half its time
    (hidden for a moment, it is read the rest of it), and only to a spot
    inside the picture that covers no obstacle and is not `ambiguous`."""
    if card.column or not above_card(rect, card):
        return None
    facing = card.facing(rect.x0, rect.x1)
    hiding = [
        (cue, share)
        for cue, share in dialogue
        if 2 * sum(facing.overlap(row) for row in cue) >= facing.area
        and _hidden_by(rect, layout, cue, touched=0.0) > 0
    ]
    if 2 * sum(share for _, share in hiding) < 1:
        return None
    bottom = min(row.y0 for cue, _ in hiding for row in cue) - GAP
    raised = Rect(rect.x0, bottom - layout.height, rect.x1, bottom)
    if (
        raised.y0 < lowest
        or any(raised.overlap(obstacle) for obstacle, _ in obstacles)
        or ambiguous(raised, card, their_lines)
    ):
        return None
    return raised


def _slid(rect: Rect, own: Rect, card: Card) -> bool:
    """Whether `rect` is further off the middle of its card than `own`
    along the card (sideways for a row above or below it, up or down for a
    column beside it)."""
    rect, own, extent = map(card.lay, (rect, own, span(card.own)))
    middle = extent.x0 + extent.x1

    def off(each: Rect) -> float:
        return abs(each.x0 + each.x1 - middle)

    return off(rect) > off(own) + 1


def above_card(rect: Rect, card: Card) -> bool:
    """Whether a translation in `rect` is above the card lines it faces (left of a
    column)."""
    rect = card.lay(rect)
    facing = card.facing(rect.x0, rect.x1)
    return rect.y0 + rect.y1 < facing.y0 + facing.y1


def up_with(card: Card, cards: Iterable[Card]) -> list[Card]:
    """The other `cards` on screen while `card`'s translation is."""
    return [other for other in cards if other is not card and card.card_up_with(other)]


@dataclass(slots=True)
class Placed:
    """A translation where it is drawn: `layout` in `rect`, or as small `notes`
    (`margin.py`); in the `colours` of the card's lines it translates (`paint.py`)."""

    card: Card
    rect: Rect
    layout: Layout
    notes: Sequence[Note] = ()
    colours: Sequence[LineColours] = ()

    @property
    def boxes(self) -> list[Rect]:
        """What it covers."""
        return [note.box for note in self.notes] if self.notes else [self.rect]


def beside_cards(
    cards: Sequence[Card],
    view: PictureBox,
    cues: Sequence[Cue],
    *,
    clear_covered: bool,
    which: Iterable[int] | None = None,
    settled: Iterable[Placed] = (),
) -> dict[int, Placed]:
    """The translations of `which` (by index; all) beside their cards, one after the
    other, off each other and those `settled` before; none for one without a place."""
    before, found = list(settled), dict[int, Placed]()
    for n in range(len(cards)) if which is None else which:
        card = cards[n]
        spot = _place(
            card,
            view,
            others=up_with(card, cards),
            translations=boxes_up_with(card, [*before, *found.values()]),
            cues=cues,
            clear_covered=clear_covered,
        )
        if spot is not None:
            found[n] = Placed(card, *spot)
    return found


def boxes_up_with(card: Card, placed: Iterable[Placed]) -> list[Rect]:
    """What the translations `placed` that are up with `card`'s cover."""
    return [box for each in placed if each.card.shown_with(card) for box in each.boxes]
