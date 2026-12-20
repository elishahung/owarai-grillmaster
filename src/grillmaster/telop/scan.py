"""From per-frame OCR reads to telop cards, by rules alone.

A scan samples the video at `SAMPLE_FPS` and keeps every text box OCR read
(`TelopScan`). `track_lines` follows each box through consecutive frames
into a line with a start, an end and its most trusted reading; a new
reading in the same place (the next memo in the same frame) starts a new
line. `build_cards` then drops OCR noise, joins lines that share their
timing and touch on screen into cards (stacked, or close on one row: a card
beside another stays apart), copies a recurring label that stays up across
several cards into each card it sits on (an edited-in one, not scene text
such as a shirt print: see `_Recurs`; not where it rarely labels one, as a
logo: see `_LABELLING`) along with the recurring rows under it that come
and go with that card (`_rows_of`), and labels each card:

- `recurring`: every line's text is on screen for over `RECURRING_S`
  across the episode (corner logos and titles, shirt prints, bottle
  labels); near-identical reads and longer texts a line is a fragment of
  count towards it, never a fragment towards a longer text;
- `speech`: every other line repeats the ASR transcript around it;
- `candidate`: anything else.

The selector sees every card with Japanese text (`TelopCards.offered`; the
recurring ones on a board or apart, `returning.py`), each line that repeats the
speech marked: a card can echo the speech and still add a label or a point.
`cards.json` keeps every label, so tuning sees the rules' view.
Boxes are fractions of the frame, so every threshold here is scale-free.
The thresholds were tuned on two episodes (a memo show and a commentary-
card location show); they are not settings.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from enum import Enum, StrEnum
from itertools import combinations, groupby, pairwise
from statistics import fmean, pstdev
from typing import TYPE_CHECKING

from grillmaster.core.models import StrictModel

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Iterator, Sequence

    from grillmaster.core.srt import SrtBlock

SAMPLE_FPS = 2.0
# A track survives this many sampled frames without a matching box.
MAX_GAP_FRAMES = 2
# Lines shorter than this, of one character, or read with less confidence
# are OCR noise (single-frame shirt prints, set decoration).
MIN_LINE_S = 1.0
MIN_CONFIDENCE = 0.7
# Episode-wide seconds after which a text is a fixture, not a card.
RECURRING_S = 60.0
# Share of a line's characters found in the transcript near it.
SPEECH_OVERLAP = 0.6
SPEECH_WINDOW_S = 3.0
# Lines of one card appear and vanish within this of each other.
CARD_TIMING_S = 1.0
# A card shows from its first frame's moment to its last one's (see
# `TelopScan`), widened by this much on each side: it came up somewhere in
# the half sample before and left in the half after, and the bare moments
# cut it short on screen (owner's call, 2026-10-28).
CARD_EDGE_S = 0.1
# A box continues a track at (box overlap, reading match) of at least one
# of these pairs. The match counts a fading-in fragment as a full match,
# and a box in the same place with a different text starts a new line.
_CONTINUES = ((0.5, 0.75), (0.3, 0.9))
_MIN_OVERLAP = min(overlap for overlap, _ in _CONTINUES)
# Share of a text that must match another for the other to count as it.
_SAME_TEXT = 0.8

# A kana or kanji letter (half-width katakana too; not the middle dot or the
# long-vowel mark alone).
_JAPANESE = re.compile(r"[ぁ-ゖァ-ヺｦ-ﾝ㐀-鿿々]")

type Box = tuple[float, float, float, float]


class TextRead(StrictModel):
    """One OCR box: `box` is (x0, y0, x1, y1) as fractions of the frame."""

    box: Box
    text: str
    score: float


class TelopScan(StrictModel):
    """Every sampled frame's OCR reads (the scan cache). Frame `i` stands
    for `i / fps` to `(i + 1) / fps` seconds: ffmpeg's fps filter keeps the
    last video frame before its middle, `(i + 0.5) / fps`."""

    fps: float
    frames: list[list[TextRead]]


class CardKind(StrEnum):
    CANDIDATE = "candidate"
    RECURRING = "recurring"
    SPEECH = "speech"


class CardLine(StrictModel):
    """`echoes_speech`: the line repeats the ASR transcript around it."""

    text: str
    box: Box
    echoes_speech: bool = False


class TelopCard(StrictModel):
    id: int
    start: float
    end: float
    kind: CardKind
    lines: list[CardLine]

    @property
    def text(self) -> str:
        """The lines top to bottom, joined with ` / `."""
        return " / ".join(line.text for line in self.lines)

    @property
    def vertical(self) -> bool:
        """Whether the card is set vertically (see `set_vertically`)."""
        return set_vertically([line.box for line in self.lines])

    @property
    def box(self) -> Box:
        """The box around every line."""
        return bounds([line.box for line in self.lines])


def bounds(boxes: Sequence[Box]) -> Box:
    """The box around `boxes`."""
    return (
        min(box[0] for box in boxes),
        min(box[1] for box in boxes),
        max(box[2] for box in boxes),
        max(box[3] for box in boxes),
    )


class TelopCards(StrictModel):
    """The labelled cards of one episode (`cards.json`)."""

    cards: list[TelopCard]

    @property
    def offered(self) -> list[TelopCard]:
        """The cards the reference tables see and the selector sees one by one:
        those with Japanese text (the others are timer digits, prints, badges,
        English marks and OCR garbage), but not the recurring ones."""
        return [
            card
            for card in self.cards
            if card.kind is not CardKind.RECURRING and has_japanese(card.text)
        ]


# A line keeps its place when at least `_STEADY` of its boxes lie within
# `_STEADY_SIZE` of a character of its last one; a list scrolling by does not.
_STEADY = 0.8
_STEADY_SIZE = 0.5
# A reading with less than this share of a line's characters has a part missing;
# misreadings differ by less.
_WHOLE = 0.9
# Frames in a row a line has one number for it to be the number of a card.
_KEEPS_NUMBER = 3
_DIGITS = re.compile(r"\d+")
# Two boxes this much alike are one the text kept.
_KEPT = 0.8


@dataclass(slots=True)
class TrackedLine:
    """One text box followed through consecutive frames."""

    # Summed OCR confidence per raw reading.
    reads: dict[str, float] = field(default_factory=dict[str, float])
    # Its box and normalized reading in each frame it was read in.
    boxes: list[Box] = field(default_factory=list["Box"])
    readings: list[str] = field(default_factory=list[str])
    frames: list[int] = field(default_factory=list[int])

    @property
    def first(self) -> int:
        return self.frames[0]

    @property
    def last(self) -> int:
        return self.frames[-1]

    @property
    def box(self) -> Box:
        """The last one it was read in without a part missing (a card wiped off
        is still read in part) and that it kept for two frames (one that flies
        off is still read whole), if there is one."""
        enough = _WHOLE * len(normalize(self.text))
        whole = [
            box
            for box, reading in zip(self.boxes, self.readings, strict=True)
            if len(reading) >= enough
        ]
        kept = (
            box
            for before, box in reversed(list(pairwise(whole)))
            if _iou(before, box) >= _KEPT
        )
        return next(kept, whole[-1])

    @property
    def text(self) -> str:
        """The reading with the highest summed confidence."""
        return max(self.reads, key=self.reads.__getitem__)

    @property
    def confidence(self) -> float:
        return sum(self.reads.values()) / len(self.boxes)

    @property
    def steady(self) -> bool:
        """Whether the line keeps its place while it is up (`_STEADY`)."""
        place = self.box
        reach = _STEADY_SIZE * char_size(place)
        kept = sum(1 for box in self.boxes if _shift(box, place) <= reach)
        return kept >= _STEADY * len(self.boxes)


def card_inset(fps: float) -> float:
    """From the time a line was first read to its card's start, and from its
    card's end to the time it was last read."""
    return 0.5 / fps - CARD_EDGE_S


def has_japanese(text: str) -> bool:
    """Whether `text` has a kana or kanji letter."""
    return _JAPANESE.search(text) is not None


def _shift(a: Box, b: Box) -> float:
    """How far a box moved, in frame heights: along each axis as far as both
    its edges went the same way (a reading that grows as it fades in moves
    one edge only)."""

    def moved(low: float, high: float) -> float:
        return min(abs(low), abs(high)) if low * high > 0 else 0.0

    sideways = moved(b[0] - a[0], b[2] - a[2]) / _ASPECT
    return max(sideways, moved(b[1] - a[1], b[3] - a[3]))


def normalize(text: str) -> str:
    """NFKC without spaces and the punctuation OCR drops or doubles."""
    text = unicodedata.normalize("NFKC", text)
    return re.sub(r"[\s。、.,・…!?！？~〜ー\-]+", "", text)


def _iou(a: Box, b: Box) -> float:
    if a[0] >= b[2] or b[0] >= a[2] or a[1] >= b[3] or b[1] >= a[3]:
        return 0.0
    inter = max(0.0, min(a[2], b[2]) - max(a[0], b[0])) * max(
        0.0, min(a[3], b[3]) - max(a[1], b[1])
    )
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union else 0.0


def matched(a: str, b: str) -> int:
    """Characters `a` and `b` share in order."""
    if a == b:
        return len(a)
    blocks = SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks()
    return sum(block.size for block in blocks)


def _same_track(line: TrackedLine, box: Box, reading: str) -> float:
    """How well a box continues `line` (0 = not at all)."""
    overlap = _iou(line.boxes[-1], box)
    if overlap < _MIN_OVERLAP:
        return 0.0
    last = line.readings[-1]
    match = matched(last, reading) / min(len(last), len(reading))
    if any(overlap >= least and match >= most for least, most in _CONTINUES):
        return overlap + match
    return 0.0


def track_lines(scan: TelopScan) -> list[TrackedLine]:
    """Every box followed from frame to frame into lines, by start frame."""
    open_lines: list[TrackedLine] = []
    closed: list[TrackedLine] = []
    for index, reads in enumerate(scan.frames):
        taken: set[int] = set()
        for read in reads:
            reading = normalize(read.text)
            if not reading:
                continue
            best, best_score = None, 0.0
            for line in open_lines:
                if id(line) not in taken:
                    score = _same_track(line, read.box, reading)
                    if score > best_score:
                        best, best_score = line, score
            if best is None:
                best = TrackedLine()
                open_lines.append(best)
            best.reads[read.text] = best.reads.get(read.text, 0.0) + read.score
            best.boxes.append(read.box)
            best.readings.append(reading)
            best.frames.append(index)
            taken.add(id(best))
        closed.extend(line for line in open_lines if index - line.last > MAX_GAP_FRAMES)
        open_lines = [
            line for line in open_lines if index - line.last <= MAX_GAP_FRAMES
        ]
    closed.extend(open_lines)
    return sorted(
        (part for line in closed for part in _by_number(line)),
        key=lambda line: (line.first, line.box[1]),
    )


def _by_number(line: TrackedLine) -> list[TrackedLine]:
    """A line apart for each number it keeps for a while in the same words:
    `結成2年` and the `結成4年` of the next card in its place read as one. A
    counter keeps none, and words read differently are one text misread."""
    starts: list[int] = []
    kept = None
    at = 0
    for reading, run in groupby(line.readings):
        long = len(list(run))
        words = _DIGITS.sub("", reading)
        if words != reading and long >= _KEEPS_NUMBER:
            if kept is None or (kept[0] == words and kept[1] != reading):
                starts.append(at if starts else 0)
            kept = words, reading
        at += long
    if not starts[1:]:
        return [line]
    parts: list[TrackedLine] = []
    for start, stop in pairwise([*starts, len(line.readings)]):
        readings = line.readings[start:stop]
        own = set(readings)
        parts.append(
            TrackedLine(
                reads={
                    raw: score
                    for raw, score in line.reads.items()
                    if normalize(raw) in own
                },
                boxes=line.boxes[start:stop],
                readings=readings,
                frames=line.frames[start:stop],
            )
        )
    return parts


def readable_lines(scan: TelopScan) -> Iterator[tuple[float, float, TrackedLine]]:
    """The tracked lines that are not OCR noise (too short, one character,
    read with little confidence), each with its start and end in seconds."""
    for line in track_lines(scan):
        start, end = line.first / scan.fps, (line.last + 1) / scan.fps
        if (
            end - start >= MIN_LINE_S
            and len(normalize(line.text)) > 1
            and line.confidence >= MIN_CONFIDENCE
        ):
            yield start, end, line


@dataclass(frozen=True, slots=True)
class _Line:
    start: float
    end: float
    text: str
    normalized: str
    box: Box


class _Recurs(Enum):
    NO = "no"
    # Filmed text: moves and rescales with the shot (a shirt print, a
    # bottle, a menu on the wall).
    SCENE = "scene"
    # Edited in: kept to a few places (a corner title, the rows a memo's
    # label sits in) or to one size (a name plate's label wherever the plate
    # is).
    OVERLAY = "overlay"


# A text is an overlay when its `_PLACES` steadiest places (boxes overlapping
# by `_SAME_PLACE`) hold `_PLACED_SHARE` of its time, or its character size
# varies by at most `_SIZE_SPREAD` (standard deviation over mean). Measured
# 2026-10-29 on every scanned project: shirt prints, bottles and menus hold
# at most 0.47 in three places and vary 0.28-0.63 in size; memo labels,
# corner titles and name plates' labels hold 0.49-1.0 or vary 0.03-0.07.
_PLACES = 3
_SAME_PLACE = 0.5
_PLACED_SHARE = 0.5
_SIZE_SPREAD = 0.2


def _seconds(lines: Iterable[_Line]) -> float:
    return sum(line.end - line.start for line in lines)


def _overlay(lines: Sequence[_Line]) -> bool:
    """Whether a text shown as `lines` is edited in (see `_Recurs`)."""
    sizes = [char_size(line.box) for line in lines]
    if pstdev(sizes) <= _SIZE_SPREAD * fmean(sizes):
        return True
    # Each line's place: the lines in the same place as it, measured once.
    places = [
        [other for other in lines if _iou(line.box, other.box) >= _SAME_PLACE]
        for line in lines
    ]
    goal = _PLACED_SHARE * _seconds(lines)
    taken: set[int] = set()
    placed = 0.0
    for _ in range(_PLACES):
        left = [
            [line for line in place if id(line) not in taken]
            for at, place in zip(lines, places, strict=True)
            if id(at) not in taken
        ]
        here = max(left, key=_seconds, default=[])
        placed += _seconds(here)
        if placed >= goal:
            return True
        taken.update(map(id, here))
    return False


def _shown(lines: Sequence[_Line]) -> dict[str, list[_Line]]:
    """Each text's lines and those of every distinct text that holds most of
    it (near-identical reads, longer texts it is a fragment of)."""
    by_text: dict[str, list[_Line]] = {}
    for line in lines:
        by_text.setdefault(line.normalized, []).append(line)
    texts = list(by_text)
    chars = [Counter(text) for text in texts]
    shown = {text: list(by_text[text]) for text in texts}
    for i, a in enumerate(texts):
        for j in range(i + 1, len(texts)):
            b = texts[j]
            # Shared characters bound the in-order match from above.
            if (chars[i] & chars[j]).total() < _SAME_TEXT * min(len(a), len(b)):
                continue
            shared = matched(a, b)
            if shared >= _SAME_TEXT * len(a):
                shown[a] += by_text[b]
            if shared >= _SAME_TEXT * len(b):
                shown[b] += by_text[a]
    return shown


def _recurring(lines: Sequence[_Line], shown: dict[str, list[_Line]]) -> list[_Recurs]:
    """Whether each line's text is on screen for over `RECURRING_S` in all
    (`_shown`), and if so whether filmed or edited in."""

    def recurs(text: str) -> _Recurs:
        where = shown[text]
        if _seconds(where) <= RECURRING_S:
            return _Recurs.NO
        return _Recurs.OVERLAY if _overlay(where) else _Recurs.SCENE

    recurrence = {text: recurs(text) for text in shown}
    return [recurrence[line.normalized] for line in lines]


# A group of recurring lines covering at least this share of the frame is a
# title card (see `_title_card`). A smaller share let in big animated
# captions' fragments and repeated name graphics; the thresholds tried and
# what each let in are in
# docs/reports/2026-12-10_telop-recurring-title-cards-and-cast-plates.md.
_TITLE_AREA = 0.2


def _area(group: Sequence[_Line]) -> float:
    """The share of the frame the box around `group` covers."""
    x0, y0, x1, y1 = bounds([line.box for line in group])
    return (x1 - x0) * (y1 - y0)


def _title_card(group: Sequence[_Line], shown: dict[str, list[_Line]]) -> bool:
    """Whether a group of edited-in recurring lines is a card all the same:
    a big one (`_TITLE_AREA`) whose Japanese lines' texts (`_shown`) are
    shown nowhere else in their places. A full-screen topic, question or
    title card whose words are also the corner title (or a stand on the
    set) is shown there once; logos, corner titles and the set's own text
    come back to their place. A read up while the card is (its track broken
    by a fade or a flicker) is the same showing. Recurrence stays
    episode-wide for labelling (see `_LABELLING`)."""
    start, end = _span(group)
    return _area(group) >= _TITLE_AREA and not any(
        _iou(line.box, other.box) >= _SAME_PLACE
        and (other.end < start - CARD_TIMING_S or other.start > end + CARD_TIMING_S)
        for line in group
        if has_japanese(line.text)
        for other in shown[line.normalized]
    )


# A cast member's name up for at most this long in all is on a plate (see
# `_cast_plate`): up to it the cards let in were guests' plates (a role or
# group over a name); longer let in judges' labels re-shown all episode
# and logos naming a host (same report as `_TITLE_AREA`).
_PLATE_S = 120.0


def _cast_plate(
    group: Sequence[_Line], names: Collection[str], shown: dict[str, list[_Line]]
) -> bool:
    """Whether a group of recurring lines is a cast member's plate: a name in
    `names` (normalized) up for at most `_PLATE_S` in all (`_shown`) and
    another Japanese line (a role, group or stance). A guest's plate
    re-shown each time the guest speaks passes `RECURRING_S`. Plates by
    layout alone (laid out like another card with other words) were
    measured and rejected (2026-12-10): two-row corner titles and logos
    re-shown hundreds of times have plates' layouts too."""
    named = any(
        line.normalized in names
        # On screen, not summed: reads of a name overlap (a variant read, a
        # longer line it is part of).
        and _covered_s((other.start, other.end) for other in shown[line.normalized])
        <= _PLATE_S
        for line in group
    )
    return named and sum(1 for line in group if has_japanese(line.text)) > 1


def _repeats_speech(line: _Line, cues: Sequence[tuple[float, float, str]]) -> bool:
    near = "".join(
        cue
        for start, end, cue in cues
        if end >= line.start - SPEECH_WINDOW_S and start <= line.end + SPEECH_WINDOW_S
    )
    return bool(near) and (
        matched(line.normalized, near) >= SPEECH_OVERLAP * len(line.normalized)
    )


# Boxes are fractions of a 16:9 frame: a height fraction spans 16/9 as many
# pixels as the same width fraction.
_ASPECT = 9 / 16
# Lines of one card sit at most `_STACK_GAP` of a line height apart above
# each other (straight or diagonally, at most a line height sideways), or on
# one row at most `_ROW_GAP` of it apart (a space inside a line; name
# plates or memos side by side sit further apart), and a wider gap above
# is a separate label (map annotations). Lines above each other, or set
# the same way on one row, whose characters differ more than `_SIZE_RATIO`
# times are two cards (a name plate over a caption, a footnote under a
# title, a logo by a caption, a big caption's box reaching into a tagline's
# row).
_STACK_GAP = 0.5
_ROW_GAP = 0.25
_SIZE_RATIO = 3.5
# Share of the shorter line two boxes must share vertically to be on one row
# (horizontally to be in one column of a vertical card).
_ROW_OVERLAP = 0.5
# A line `VERTICAL_RATIO` times taller than wide, in pixels, is set vertically. A
# vertical and a horizontal line share a card only when one labels the
# other: at most `_LABEL_CHARS` characters, each at most `_LABEL_SIZE` of the
# other line's (このあと or 私の好きは beside a caption); otherwise they are
# two cards (a speech bubble beside a vertical caption, a corner title over
# one).
VERTICAL_RATIO = 1.2
_LABEL_CHARS = 6
_LABEL_SIZE = 0.75


def _is_vertical(box: Box) -> bool:
    return box[3] - box[1] > VERTICAL_RATIO * (box[2] - box[0]) / _ASPECT


def char_size(box: Box) -> float:
    """A line's character size, in frame heights: a vertical line's width,
    any other line's height."""
    return (box[2] - box[0]) / _ASPECT if _is_vertical(box) else box[3] - box[1]


def set_vertically(boxes: Sequence[Box]) -> bool:
    """Whether lines read as a vertical card: their biggest characters are
    set vertically (a small horizontal label does not count)."""
    return _is_vertical(max(boxes, key=char_size))


def _may_join(a: _Line, b: _Line) -> bool:
    """Lines set in one direction, or a label and its text."""
    if _is_vertical(a.box) == _is_vertical(b.box):
        return True
    small, big = sorted((a, b), key=lambda line: char_size(line.box))
    return len(small.normalized) <= _LABEL_CHARS and char_size(
        small.box
    ) <= _LABEL_SIZE * char_size(big.box)


class _Touch(Enum):
    ROW = "row"
    STACKED = "stacked"
    DIAGONAL = "diagonal"


def in_line(a: Box, b: Box) -> bool:
    """Whether two boxes share a row."""
    smaller = min(a[3] - a[1], b[3] - b[1])
    shared = min(a[3], b[3]) - max(a[1], b[1])
    return shared >= _ROW_OVERLAP * smaller


def _transposed(box: Box) -> Box:
    """A vertical line's box with its columns, right to left, turned into
    rows, top to bottom, so it is measured and read like a horizontal one
    (its character width as its height)."""
    return (box[1] * _ASPECT, -box[2] / _ASPECT, box[3] * _ASPECT, -box[0] / _ASPECT)


def _touch(a: Box, b: Box) -> _Touch | None:
    """How two boxes touch, if they do. Gaps count in the smaller line's
    height, so a big line does not reach far (map labels, a logo near a
    card); only a corner label may sit as far sideways as the bigger
    characters are big (a vertical line's length would reach across half
    the picture). Two vertical lines are measured as columns, in their
    character width. A vertical and a horizontal line on one row are left to
    `_may_join`: a vertical label inside a caption's box reads as that row
    whatever its size."""
    same_way = _is_vertical(a) == _is_vertical(b)
    if same_way and _is_vertical(a):
        a, b = _transposed(a), _transposed(b)
    small, big = sorted((char_size(a), char_size(b)))
    apart = big > _SIZE_RATIO * small
    height = min(a[3] - a[1], b[3] - b[1])
    gap_x = max(a[0], b[0]) - min(a[2], b[2])
    if in_line(a, b):
        if apart and same_way:
            return None
        return _Touch.ROW if gap_x <= _ROW_GAP * height * _ASPECT else None
    if max(a[1], b[1]) - min(a[3], b[3]) > _STACK_GAP * height or apart:
        return None
    if gap_x < 0:
        return _Touch.STACKED
    return _Touch.DIAGONAL if gap_x <= big * _ASPECT else None


_ABOVE_OR_BELOW = (_Touch.STACKED, _Touch.DIAGONAL)


def _group(lines: Sequence[_Line]) -> list[list[_Line]]:
    """Lines (sorted by start) that share their timing and touch on screen.

    A diagonal neighbour joins unless both lines already have a line
    straight above or below: a memo's corner label belongs to the text
    under it, but the label over the right of two memos side by side does
    not join the left one's text. A vertical and a horizontal line join
    only as a label and its text.
    """
    touching: list[tuple[int, int, _Touch]] = []
    for i, a in enumerate(lines):
        for j in range(i + 1, len(lines)):
            b = lines[j]
            if b.start - a.start > CARD_TIMING_S:
                break
            if (
                abs(a.end - b.end) <= CARD_TIMING_S
                and (touch := _touch(a.box, b.box))
                and _may_join(a, b)
            ):
                touching.append((i, j, touch))
    stacked = {k for i, j, touch in touching if touch is _Touch.STACKED for k in (i, j)}
    parent = list(range(len(lines)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, j, touch in touching:
        if touch is not _Touch.DIAGONAL or not {i, j} <= stacked:
            parent[root(i)] = root(j)
    groups: dict[int, list[_Line]] = {}
    for i, line in enumerate(lines):
        groups.setdefault(root(i), []).append(line)
    return sorted(groups.values(), key=lambda group: group[0].start)


def _shares_an_edge(line: _Line, start: float, end: float) -> bool:
    """Whether a line comes up or leaves with a card on from `start` to
    `end`."""
    return (
        abs(line.start - start) <= CARD_TIMING_S or abs(line.end - end) <= CARD_TIMING_S
    )


def _labels_of(
    group: Sequence[_Line], start: float, end: float, labels: Sequence[_Line]
) -> list[_Line]:
    """Recurring `labels` that stay on screen across `group` (on from `start`
    to `end`), start or end with it, sit above or below it and may join its
    biggest line (set the same way, or labelling it): a label kept up while
    the cards it names change (whose memo, which corner), copied into each
    of them."""
    biggest = max(group, key=lambda line: char_size(line.box))
    return [
        label
        for label in labels
        if label.start <= start + CARD_TIMING_S
        and label.end >= end - CARD_TIMING_S
        and _shares_an_edge(label, start, end)
        and any(_touch(label.box, line.box) in _ABOVE_OR_BELOW for line in group)
        and _may_join(label, biggest)
    ]


# A card's row is up for at least `_ROW_SHARE` of the card's time. Measured
# 2026-11-12 on ten episodes: of 945 rows reached, the 124 up for less were
# a shirt print, a logo, a whiteboard or a screen read for a moment beside
# the card, or a board's tile turned over while the card was up; the rows
# of the captions and boards checked were up for 0.75-1.0 of it.
_ROW_SHARE = 0.5


def _rows_of(
    labels: Sequence[_Line], start: float, end: float, fixtures: Sequence[_Line]
) -> list[_Line]:
    """Recurring `fixtures` that are more rows of a card (on from `start` to
    `end`) under the `labels` copied into it: up only while the card is,
    starting or ending with it, for at least `_ROW_SHARE` of its time, and
    touching a label or another such row. A
    caption whose wording is afterwards kept up as the corner title is
    recurring text row by row, and only the row set against a fresh line
    (its date) labels the card; the rows under that one come and go with
    it."""
    if not labels:
        return []
    labelling = {id(label) for label in labels}
    left = [
        line
        for line in fixtures
        if line.start >= start - CARD_TIMING_S
        and line.end <= end + CARD_TIMING_S
        and _shares_an_edge(line, start, end)
        and line.end - line.start >= _ROW_SHARE * (end - start)
        and id(line) not in labelling
    ]
    rows: list[_Line] = []
    reached = list(labels)
    while reached:
        at = reached.pop()
        apart: list[_Line] = []
        for line in left:
            if _touch(line.box, at.box) and _may_join(line, at):
                rows.append(line)
                reached.append(line)
            else:
                apart.append(line)
        left = apart
    return rows


def _copied(
    groups: Sequence[Sequence[_Line]],
    labels: Sequence[_Line],
    fixtures: Sequence[_Line],
) -> list[list[_Line]]:
    """The recurring lines copied into each fresh group: its labels, and the
    rows under them (`_rows_of`) reached without a line another group
    reaches or is labelled by. A row two cards up together could each claim
    is a board's (a wall of titles, a score sheet): copied into both, it
    would be read twice."""
    spans = [_span(group) for group in groups]
    labelled = [
        _labels_of(group, *span, labels)
        for group, span in zip(groups, spans, strict=True)
    ]
    reached = Counter(
        id(line)
        for found, span in zip(labelled, spans, strict=True)
        for line in (*found, *_rows_of(found, *span, fixtures))
    )
    own = [line for line in fixtures if reached[id(line)] <= 1]
    return [
        [*found, *_rows_of(found, *span, own)]
        for found, span in zip(labelled, spans, strict=True)
    ]


def _span(group: Sequence[_Line]) -> tuple[float, float]:
    return min(line.start for line in group), max(line.end for line in group)


def _side_of(label: _Line, group: Sequence[_Line]) -> int:
    """-1 when every line of `group` sits above `label` (right of a vertical
    one), 1 when every line sits below (left of it), else 0."""
    turn = _transposed if _is_vertical(label.box) else (lambda box: box)

    def middle(box: Box) -> float:
        box = turn(box)
        return (box[1] + box[3]) / 2

    above = [middle(line.box) < middle(label.box) for line in group]
    return -1 if all(above) else 1 if not any(above) else 0


# A recurring text labels cards only at a place where it labels one for at
# least `_LABELLING` of the time it is up there. Measured 2026-11-03 on every
# scanned project: memo labels, recommenders' labels and plates' group names
# label 0.6-1.0 of their time at their place, a tag kept up through a run
# 0.07-0.3; show logos and corner titles 0.00-0.04 (they labelled vertical
# name plates, captions and menus beside them).
_LABELLING = 0.05


def _covered_s(spans: Iterable[tuple[float, float]]) -> float:
    """Seconds inside any of `spans`."""
    total, reached = 0.0, float("-inf")
    for start, end in sorted(spans):
        if end > (begin := max(start, reached)):
            total += end - begin
            reached = end
    return total


def _labelling(groups: Sequence[list[_Line]], labels: Sequence[_Line]) -> list[_Line]:
    """The `labels` that label cards at their place (see `_LABELLING`): a
    place is every label line in the same box (`_SAME_PLACE`) whose text
    matches it or is a fragment of it either way (`_SAME_TEXT`)."""
    spans: dict[int, list[tuple[float, float]]] = {id(label): [] for label in labels}
    for group in groups:
        span = _span(group)
        for label in _labels_of(group, *span, labels):
            spans[id(label)].append(span)

    by_text: dict[str, list[_Line]] = {}
    for label in labels:
        by_text.setdefault(label.normalized, []).append(label)
    chars = {text: Counter(text) for text in by_text}
    alike = {
        text: [
            other
            for other in by_text
            # Shared characters bound the in-order match from above.
            if (chars[text] & chars[other]).total()
            >= (least := _SAME_TEXT * min(len(text), len(other)))
            and matched(text, other) >= least
        ]
        for text in {label.normalized for label in labels if spans[id(label)]}
    }

    kept: list[_Line] = []
    for label in labels:
        if not spans[id(label)]:
            continue
        place = [
            other
            for text in alike[label.normalized]
            for other in by_text[text]
            if _iou(label.box, other.box) >= _SAME_PLACE
        ]
        labelled = _covered_s(span for other in place for span in spans[id(other)])
        up = _covered_s((other.start, other.end) for other in place)
        if labelled >= _LABELLING * up:
            kept.append(label)
    return kept


def _bridged(groups: list[list[_Line]], labels: Sequence[_Line]) -> list[list[_Line]]:
    """Fresh groups shown together on either side of one recurring label,
    as one group: the label is a line of the card it splits (a profile
    plate's middle column whose text is also the corner title)."""
    sharing: dict[int, tuple[_Line, list[int]]] = {}
    for i, group in enumerate(groups):
        for label in _labels_of(group, *_span(group), labels):
            if has_japanese(label.text):
                sharing.setdefault(id(label), (label, []))[1].append(i)
    owner = list(range(len(groups)))
    for label, indices in sharing.values():
        for i, j in combinations(indices, 2):
            (start_i, end_i), (start_j, end_j) = _span(groups[i]), _span(groups[j])
            if (
                owner[i] != owner[j]
                and abs(start_i - start_j) <= CARD_TIMING_S
                and abs(end_i - end_j) <= CARD_TIMING_S
                and _side_of(label, groups[i]) * _side_of(label, groups[j]) == -1
            ):
                gone = owner[j]
                owner = [owner[i] if o == gone else o for o in owner]
    merged: dict[int, list[_Line]] = {}
    for i, group in enumerate(groups):
        merged.setdefault(owner[i], []).extend(group)
    return [sorted(group, key=lambda line: line.start) for group in merged.values()]


def _reading_order(lines: Sequence[_Line]) -> list[_Line]:
    """Rows top to bottom, each left to right; a line shares a row with the
    first of the row when they overlap vertically (a smaller group name
    before a name stays first). A vertical card reads in columns instead,
    right to left, each top to bottom."""
    vertical = set_vertically([line.box for line in lines])
    boxes = {
        id(line): _transposed(line.box) if vertical else line.box for line in lines
    }
    rows: list[list[_Line]] = []
    for line in sorted(lines, key=lambda line: boxes[id(line)][1]):
        if rows and in_line(boxes[id(rows[-1][0])], boxes[id(line)]):
            rows[-1].append(line)
        else:
            rows.append([line])
    return [
        line
        for row in rows
        for line in sorted(row, key=lambda line: boxes[id(line)][0])
    ]


def build_cards(
    scan: TelopScan, transcript: Sequence[SrtBlock], cast: Iterable[str]
) -> TelopCards:
    """The episode's labelled cards (see the module doc); `cast` are the
    cast's names as cards write them (the briefing's `name_jp`)."""
    names = {normalize(name) for name in cast}
    lines = [
        _Line(start, end, line.text, normalize(line.text), line.box)
        for start, end, line in readable_lines(scan)
    ]
    lines.sort(key=lambda line: line.start)
    shown = _shown(lines)
    recurring = dict(zip(map(id, lines), _recurring(lines, shown), strict=True))
    cues = [
        (block.time_range.start, block.time_range.end, normalize(block.text))
        for block in transcript
    ]
    # Fixtures never join fresh lines into one card (a logo under a row of
    # name plates would chain them together); an overlay one only labels a
    # card, and not where it rarely labels one (`_LABELLING`), scene text (a
    # shirt print by a name plate) not even that. Under a label, overlay
    # lines up only while the card is are its other rows (`_copied`).
    fixtures = [line for line in lines if recurring[id(line)] is not _Recurs.NO]
    fresh = [line for line in lines if recurring[id(line)] is _Recurs.NO]
    fresh_groups = _group(fresh)
    overlays = [line for line in fixtures if recurring[id(line)] is _Recurs.OVERLAY]
    labels = _labelling(fresh_groups, overlays)
    bridged = _bridged(fresh_groups, labels)
    # A title card of recurring words (`_title_card`) and a cast member's
    # plate (`_cast_plate`) are cards all the same, less the lines already
    # copied into a card (read twice otherwise; leaving the whole group out
    # lost the lines no card carried, see the report at `_TITLE_AREA`). The
    # other fixture groups are recurring cards.
    copied_rows = _copied(bridged, labels, overlays)
    taken = {id(line) for rows in copied_rows for line in rows}

    def tagged(group: list[_Line]) -> tuple[list[_Line], list[_Line] | None]:
        if all(recurring[id(line)] is _Recurs.OVERLAY for line in group) and (
            _title_card(group, shown) or _cast_plate(group, names, shown)
        ):
            left = [line for line in group if id(line) not in taken]
            if left:
                return left, []
        return group, None

    groups = sorted(
        [
            *zip(bridged, copied_rows, strict=True),
            *map(tagged, _group(fixtures)),
        ],
        key=lambda tagged: tagged[0][0].start,
    )
    inset = card_inset(scan.fps)
    cards: list[TelopCard] = []
    for group, copied in groups:
        start, end = _span(group)
        echoes = set[int]()
        if copied is None:
            kind = CardKind.RECURRING
        else:
            echoes = {id(line) for line in group if _repeats_speech(line, cues)}
            kind = CardKind.SPEECH if len(echoes) == len(group) else CardKind.CANDIDATE
            group.extend(copied)
        ordered = _reading_order(group)
        cards.append(
            TelopCard(
                id=len(cards) + 1,
                start=round(start + inset, 2),
                end=round(end - inset, 2),
                kind=kind,
                lines=[
                    CardLine(
                        text=line.text, box=line.box, echoes_speech=id(line) in echoes
                    )
                    for line in ordered
                ],
            )
        )
    return TelopCards(cards=cards)
