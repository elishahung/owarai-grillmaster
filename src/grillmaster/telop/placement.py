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
from grillmaster.telop.scan import CARD_EDGE_S, set_vertically

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

    from grillmaster.core.srt import SrtBlock
    from grillmaster.subtitles.ass import DialogueMargins, PictureBox
    from grillmaster.telop.plates import OffPlate, Plate
    from grillmaster.telop.scan import Box
    from grillmaster.telop.select import TelopSubtitle

# Smaller than the dialogue: it sits in the picture, often between cards.
FONT_SIZE = 42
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
# A rendered line's height, outline included (a vertical column's width).
LINE = FONT_SIZE * 1.2
# A card up longer than `MAX_SHOWN_S + SHOWN_TOLERANCE_S` has its
# translation leave `MAX_SHOWN_S` after it appears: by then it is read
# (owner's call; most cards are up 4-8 s). A shorter card keeps it to the end.
MAX_SHOWN_S = 10.0
SHOWN_TOLERANCE_S = 5.0
# A plate's colour is read this long after the card came up (or halfway, when
# it leaves sooner): by then it has faded in.
_SETTLED_S = 1.5
# Share of the smaller of two cards' lines that makes them one text of the
# picture, in whatever boxes or words it was read.
ONE_TEXT = 0.5
# libass keeps the font's horizontal glyphs for the brackets and marks below
# beside CJK in `VERTICAL_STYLE_NAME`, so they take their vertical forms
# (measured 2026-10-28); commas, stops, colons and semicolons keep theirs.
# Each line is a column, right to left; a column too long for the room goes
# on in the next one (`_BREAKS`).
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
_BREAKS = LineBreaks(FONT_SIZE, uneven=0.2)
# Setting a vertical translation in more, shorter columns to fit beside its
# card costs this much per extra column (against `_AWAY` per picture height
# it moves).
_MORE_COLUMNS = 0.1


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
    for a vertical card, columns right to left, from the top) and the
    length of each."""

    width: float
    height: float
    lines: tuple[str, ...]
    lengths: tuple[float, ...]
    vertical: bool


@dataclass(frozen=True, slots=True)
class Card:
    """One translation to draw: its `lines`, the boxes on the canvas of the
    card lines it translates (`own`) and of the card's other lines
    (`beside`), and the ways to set it, fewest columns first (one for a
    horizontal card)."""

    item: TelopSubtitle
    lines: list[str]
    own: list[Rect]
    beside: list[Rect]
    layouts: list[Layout]

    def facing(self, x0: float, x1: float) -> Rect:
        """The box around the translated lines a translation spanning `x0` to
        `x1` sits above or below: those it shares columns with, so a card's
        line set off to the side (a corner label, a tab) does not push it
        away from the rest; all of them when it shares none."""
        shared = [rect for rect in self.own if rect.x0 < x1 and x0 < rect.x1]
        return span(shared or self.own)

    @property
    def texts(self) -> list[str]:
        """The text of each of its `own` lines, as OCR read it; none when the
        item's text does not tell them apart (a hand edit)."""
        texts = self.item.ja.split(" / ")
        return texts if len(texts) == len(self.own) else []

    def distance(self, rect: Rect) -> float:
        return min(rect.distance(own) for own in self.own)

    @property
    def vertical(self) -> bool:
        return self.layouts[0].vertical

    @property
    def character(self) -> float:
        """The size of its biggest line's characters."""
        return max(line.width if self.vertical else line.height for line in self.own)

    @property
    def main(self) -> Rect:
        """Its biggest line."""
        return max(self.own, key=lambda line: line.area)

    def lay(self, rect: Rect) -> Rect:
        """A `rect` as a horizontal card has it: a vertical one is set on plates
        like one, laid down."""
        return rect.laid_down if self.vertical else rect

    def stand(self, rect: Rect) -> Rect:
        """`lay` undone."""
        return rect.stood_up if self.vertical else rect

    @property
    def up(self) -> TimeRange:
        """When the card itself is."""
        return TimeRange(self.item.start, self.item.end)

    @property
    def looked_at(self) -> float:
        """When to look at the picture for what it is set on."""
        return faded_in(self.shown.start, self.shown.end)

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


def _layout(lines: tuple[str, ...], *, vertical: bool) -> Layout:
    lengths = tuple(text_width(line, FONT_SIZE) for line in lines)
    size, longest = len(lines) * LINE, max(lengths)
    width, height = (size, longest) if vertical else (longest, size)
    return Layout(width, height, lines, lengths, vertical)


def set_upright(line: str) -> str:
    """A `line` with what libass would leave lying in a column stood up: its
    marks, and letters and digits that are all by themselves (the 1 of a first
    round) in their full-width form, as in print. With a longer run among them
    (`M-1`, 12), which can only lie, they all lie: one column, one way."""
    if all(len(run) == 1 for run in _RUN.findall(line)):
        line = _RUN.sub(lambda run: chr(ord(run[0]) + _FULL_WIDTH), line)
    return line.translate(_VERTICAL_FORMS)


def _vertical_layouts(lines: Sequence[str], frame: PictureBox) -> list[Layout]:
    """Columns as long as the picture allows, then two or three times
    shorter ones, to fit beside a card with something above or below it."""
    full = frame.height - 2 * MARGIN_V
    lines = [set_upright(line) for line in lines]
    longest = max(text_width(line, FONT_SIZE) for line in lines)
    layouts: dict[tuple[str, ...], Layout] = {}
    for parts in (1, 2, 3):
        room = min(longest / parts, full)
        if parts > 1 and room < 2 * FONT_SIZE:
            break
        columns = _BREAKS.broken(lines, room, picture=full)
        if columns not in layouts:
            layouts[columns] = _layout(columns, vertical=True)
    return list(layouts.values())


def canvas_rect(box: Box, frame: PictureBox) -> Rect:
    x0, y0, x1, y1 = box
    return Rect(
        frame.x + x0 * frame.width,
        frame.y + y0 * frame.height,
        frame.x + x1 * frame.width,
        frame.y + y1 * frame.height,
    )


def faded_in(start: float, end: float) -> float:
    """When to look at what is up from `start` to `end`."""
    return start + min(_SETTLED_S, (end - start) / 2)


def frame_box(rect: Rect, frame: PictureBox) -> Box:
    """`canvas_rect` the other way: fractions of the frame."""
    return (
        (rect.x0 - frame.x) / frame.width,
        (rect.y0 - frame.y) / frame.height,
        (rect.x1 - frame.x) / frame.width,
        (rect.y1 - frame.y) / frame.height,
    )


def on_canvas(box: Box, frame: PictureBox) -> Rect:
    """A text's own extent on the canvas, without the OCR margin."""
    return canvas_rect(text_box(box), frame)


def card_of(item: TelopSubtitle, frame: PictureBox) -> Card | None:
    lines = [line.strip() for line in item.zh.splitlines() if line.strip()]
    if not lines:
        return None

    own = [on_canvas(box, frame) for box in item.boxes]
    beside = [on_canvas(box, frame) for box in item.beside]
    view = frame.visible
    # The card's way, as the selector was told it, from all its lines.
    if set_vertically([*item.boxes, *item.beside]):
        return Card(item, lines, own, beside, _vertical_layouts(lines, view))
    room = view.width - 2 * MARGIN_H
    rows = _BREAKS.broken(lines, room)
    return Card(item, lines, own, beside, [_layout(rows, vertical=False)])


def _place(
    card: Card,
    frame: PictureBox,
    *,
    others: Sequence[Card],
    translations: Sequence[Rect],
    cues: Sequence[Cue],
    clear_covered: bool,
) -> tuple[Rect, Layout]:
    """Where and how to draw `card`, among the `others` translated cards,
    the `translations` already placed and the dialogue `cues` that are up
    with it: the cheapest spot of any of its layouts (see `_spot`), a layout
    costing `_MORE_COLUMNS` per line (only a vertical card has more than
    one layout). With `clear_covered` (a package crop, which raises the
    dialogue onto low cards; owner's call: never on the full frame) that
    spot may then rise clear of the dialogue (`_clear_of_cues`)."""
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
        cost, rect = _spot(
            card,
            layout,
            frame,
            obstacles=obstacles,
            dialogue=dialogue,
            their_lines=their_lines,
        )
        choices.append((cost + _MORE_COLUMNS * len(layout.lines), rect, layout))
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


def _preferred(
    card: Card,
    layout: Layout,
    *,
    left: float,
    right: float,
    lowest: float,
    highest: float,
) -> tuple[tuple[float, float], tuple[float, float]]:
    """The preferred spot's left and top, and the same on the card's other
    side: right below the lines it faces and centred on the card, or right
    above them when below does not fit; for a vertical card, right of it and
    centred on it top to bottom, or left of it when right does not fit."""
    extent = span(card.own)
    if layout.vertical:
        beside_right = extent.x1 + GAP
        beside_left = extent.x0 - GAP - layout.width
        top = min(max((extent.y0 + extent.y1 - layout.height) / 2, lowest), highest)
        if beside_right <= right:
            return (beside_right, top), (beside_left, top)
        return (beside_left, top), (beside_right, top)
    centred = min(max((extent.x0 + extent.x1 - layout.width) / 2, left), right)
    facing = card.facing(centred, centred + layout.width)
    above = facing.y0 - GAP - layout.height
    below = facing.y1 + GAP
    if below <= highest:
        return (centred, below), (centred, above)
    return (centred, above), (centred, below)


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
                rect.y1 - (n + 1) * LINE,
                rect.x0 + length,
                rect.y1 - n * LINE,
            )
            for n, length in enumerate(layout.lengths)
        ]
    else:
        centre = (rect.x0 + rect.x1) / 2
        lines = [
            Rect(
                centre - length / 2,
                rect.y0 + n * LINE,
                centre + length / 2,
                rect.y0 + (n + 1) * LINE,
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
        if across >= LINE / 2:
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
) -> tuple[float, Rect]:
    """The cheapest spot for `card` set in `layout`, and its cost: the share
    of the smaller of it and each obstacle (every line of the cards up,
    translated or not, and the translations) the two overlap, weighted
    (another translation most), so half a short card line hidden counts as
    half however wide the translation; its distance from the preferred
    spot; and being nearer another card's line than its own. Spots tried:
    the preferred ones or against a side edge of any obstacle, times the
    preferred ones or against a top or bottom edge of any obstacle, kept
    inside the picture. The `dialogue` (each cue's rows and share of the
    time) then adds the share of its lines and time it hides, squared, to
    that spot and to those right by the card (against a cue's edges too),
    and the cheapest of them wins."""
    width, height = layout.width, layout.height
    left = frame.x + MARGIN_H
    right = frame.x + frame.width - MARGIN_H - width
    lowest = frame.y + MARGIN_V
    # A translation taller than the picture starts at its top.
    highest = max(lowest, frame.y + frame.height - MARGIN_V - height)
    preferred, other_side = _preferred(
        card, layout, left=left, right=right, lowest=lowest, highest=highest
    )

    def spots(edges: Sequence[Rect]) -> list[Rect]:
        xs, ys = (set(both) for both in zip(preferred, other_side, strict=True))
        for rect in edges:
            xs |= {rect.x0 - GAP - width, rect.x1 + GAP}
            ys |= {rect.y0 - GAP - height, rect.y1 + GAP}
        # Kept inside the picture before pairing, so the edges past it
        # collapse into one spot instead of repeating it.
        xs = {min(max(x0, left), right) for x0 in xs}
        ys = {min(max(top, lowest), highest) for top in ys}
        return [
            Rect(x0, top, x0 + width, top + height)
            for x0 in sorted(xs)
            for top in sorted(ys)
        ]

    # Every spot has the same area, so each obstacle's weight per pixel
    # covered is fixed (a hand-edited box may have none: count it a pixel).
    per_pixel = [
        (o, weight / max(1.0, min(width * height, o.area))) for o, weight in obstacles
    ]

    def away(rect: Rect) -> float:
        """Moving from the preferred spot, or from the same spot on the
        card's other side plus `_OTHER_SIDE`, whichever is less."""

        def moved(x0: float, top: float) -> float:
            return _AWAY * (abs(rect.x0 - x0) + abs(rect.y0 - top)) / frame.height

        return min(moved(*preferred), moved(*other_side) + _OTHER_SIDE)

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
    own = _cheapest(spots(edges), placed, at_least=away)
    touched = 0.0 if lost_at(own, 0.0) else CROWDED
    if not (lost := lost_at(own, touched)):
        return placed(own), own
    cue_edges = [row for rows, _ in dialogue for row in rows]
    by_card = [
        rect
        for rect in spots([*edges, *cue_edges])
        if card.distance(rect) <= GAP + 1 and lost_at(rect, touched) < lost
    ]
    sides = [
        rect for rect in by_card if not _slid(rect, own, card, vertical=layout.vertical)
    ]
    under = not layout.vertical and not above_card(own, card)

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
    if layout.vertical or not above_card(rect, card):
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


def _slid(rect: Rect, own: Rect, card: Card, *, vertical: bool) -> bool:
    """Whether `rect` is further off the middle of its card than `own`
    along the card (sideways for a row above or below it, up or down for a
    column beside it)."""
    extent = span(card.own)
    if vertical:
        rect, own, extent = rect.transposed, own.transposed, extent.transposed
    middle = extent.x0 + extent.x1

    def off(each: Rect) -> float:
        return abs(each.x0 + each.x1 - middle)

    return off(rect) > off(own) + 1


def above_card(rect: Rect, card: Card) -> bool:
    """Whether a translation in `rect` is above the card lines it faces."""
    facing = card.facing(rect.x0, rect.x1)
    return rect.y0 + rect.y1 < facing.y0 + facing.y1


def up_with(card: Card, cards: Iterable[Card]) -> list[Card]:
    """The other `cards` on screen while `card`'s translation is."""
    return [other for other in cards if other is not card and card.card_up_with(other)]


@dataclass(slots=True)
class Placed:
    """A translation where it is drawn: `layout` in `rect`, or on its card's
    own lines when it has `plates` (in `bold` or not), or not at all
    (`left_out`); `off` is why it has none, when that was tried
    (`settle.py`)."""

    card: Card
    rect: Rect
    layout: Layout
    plates: list[Plate] | None = None
    bold: bool = False
    left_out: bool = False
    off: OffPlate | None = None

    @classmethod
    def on_plates(cls, card: Card, plates: list[Plate]) -> Placed:
        box = span([plate.box for plate in plates])
        return cls(card, box, card.layouts[0], plates)

    @property
    def shown(self) -> TimeRange:
        """When it is drawn. Plates stay as long as their card: taken off a
        board still up, they would turn it back into Japanese half way. They
        also keep inside the card's own time (`CARD_EDGE_S`), an opaque box
        over the shot before or after would show."""
        if not self.plates:
            return self.card.shown
        return self.card.up.padded(-CARD_EDGE_S)

    @property
    def boxes(self) -> list[Rect]:
        """What it covers. A `returning` one goes over its text or nowhere, so
        the place it has beside its card until then is free."""
        if self.left_out or (self.card.item.returning and not self.plates):
            return []
        return [plate.box for plate in self.plates] if self.plates else [self.rect]


def beside_cards(
    cards: Sequence[Card],
    view: PictureBox,
    cues: Sequence[Cue],
    *,
    clear_covered: bool,
    settled: Mapping[int, Placed] | None = None,
) -> list[Placed]:
    """Every translation beside its card, one after the other in the order of
    `cards`, off those `settled` before (by index), which stay as they are."""
    placed = dict(settled or {})
    for n, card in enumerate(cards):
        if n in placed:
            continue
        rect, layout = _place(
            card,
            view,
            others=up_with(card, cards),
            translations=boxes_up_with(card, placed.values()),
            cues=cues,
            clear_covered=clear_covered,
        )
        placed[n] = Placed(card, rect, layout)
    return [placed[n] for n in range(len(cards))]


def boxes_up_with(card: Card, placed: Iterable[Placed]) -> list[Rect]:
    """What the translations `placed` that are up with `card`'s cover."""
    return [
        box for each in placed if each.shown.overlaps(card.shown) for box in each.boxes
    ]
