"""The telop layer: each translated card drawn beside its own card.

Packaging burns it as one more `subtitles` layer, on the source timeline like
the dialogue, so the package trim and tempo apply to it for free, and under
the dialogue, which always stays on top. A pale yellow keeps the cards apart
from the white dialogue. Where each translation goes is settled in `settle.py`:
a board's on their cards' own lines (`plates.py`), every other one beside its
card (`placement.py`), moved when it hides text nobody translated.

The compose delivery step puts the full-picture layer (`telop_events`) into
`video.cht.ass` with the dialogue and the notes.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from grillmaster.core.fs import atomic_write_text
from grillmaster.core.timecode import ass_centiseconds, format_ass_centiseconds
from grillmaster.subtitles.ass import (
    CANVAS_INFO,
    DIALOGUE_MARGINS,
    FONT_NAME,
    FULL_PICTURE,
    PLAY_RES_X,
    DialogueMargins,
    PictureBox,
    bgr,
    escape_text,
    script,
    script_header,
)
from grillmaster.telop.align import Align
from grillmaster.telop.follow import following
from grillmaster.telop.placement import (
    FONT_SIZE,
    LINE,
    MARGIN_H,
    MARGIN_V,
    above_card,
    beside_cards,
    canvas_rect,
    card_of,
    dialogue_cues,
    frame_box,
)
from grillmaster.telop.plates import PAD, ROW_HEIGHT
from grillmaster.telop.settle import settled

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from grillmaster.core.srt import SrtBlock
    from grillmaster.telop.geometry import Rect
    from grillmaster.telop.ground import Colour
    from grillmaster.telop.placement import Card, Placed
    from grillmaster.telop.plates import Plate
    from grillmaster.telop.screen import Screen
    from grillmaster.telop.select import TelopSubtitles

STYLE_NAME = "Telop"
# A vertical card's translation, set the way libass sets vertical text: the
# font's vertical form (`@` before its name) turned a quarter, so CJK stands
# upright and a Latin run lies along the column.
VERTICAL_STYLE_NAME = "TelopVertical"
TEXT_COLOR = "FFEC8B"
# A translation on plates, by `Placed.bold`: a gothic, as most of the boards
# they cover are (owner's pick, 2026-12-20). Both fonts must be installed (see
# the README).
PLATE_STYLE_NAMES = {False: "TelopPlate", True: "TelopPlateBold"}
_PLATE_FONTS = {False: "Noto Sans CJK TC Medium", True: "Noto Sans CJK TC"}
# libass sizes a font by the height of its line: for characters as big as
# `FONT_NAME`'s (1.12 em a line) the gothic (1.448 em) takes a bigger size. They
# sit this share of it under the middle of the line.
_PLATE_FONT_SCALE = 1.448 / 1.12
_PLATE_FONT_LOW = 0.04
_SIDES = {Align.LEFT: "\\an4", Align.MIDDLE: "\\an5", Align.RIGHT: "\\an6"}


def _style(
    name: str,
    font: str,
    angle: int,
    alignment: int,
    *,
    bold: bool = False,
    edges: str = "5,2",
) -> str:
    """The margins keep the wrapping inside the picture. Every event carries
    its own `\\pos` (and a horizontal one its `\\an`), so the alignment of
    `STYLE_NAME` is a placeholder. `edges` are the outline and the shadow."""
    return (
        f"Style: {name},{font},{FONT_SIZE},&H00{bgr(TEXT_COLOR)},&H000000FF,"
        f"&H00000000,&H7D000000,{-bold},0,0,0,100,100,0,{angle},1,{edges},{alignment},"
        f"{MARGIN_H},{MARGIN_H},{MARGIN_V},1"
    )


STYLES = [
    _style(STYLE_NAME, FONT_NAME, 0, 8),
    _style(VERTICAL_STYLE_NAME, f"@{FONT_NAME}", 270, 7),
    _style(PLATE_STYLE_NAMES[False], _PLATE_FONTS[False], 0, 5, edges="0,0"),
    _style(PLATE_STYLE_NAMES[True], _PLATE_FONTS[True], 0, 5, bold=True, edges="0,0"),
]
HEADER = script_header(CANVAS_INFO, STYLES)


def _prefix(each: Placed, style: str, margins: str) -> str:
    """An event up as long as the translation is, all but its text."""
    start = format_ass_centiseconds(ass_centiseconds(each.shown.start))
    end = format_ass_centiseconds(ass_centiseconds(each.shown.end))
    return f"Dialogue: 0,{start},{end},{style},,{margins},,"


def _anchor(rect: Rect, card: Card) -> str:
    """Override tags drawing a translation in `rect`, anchored on the edge
    facing its card's lines, so the estimated height never opens a gap
    there."""
    x = (rect.x0 + rect.x1) / 2
    if above_card(rect, card):
        return f"{{\\an2\\pos({x:.0f},{rect.y1:.0f})}}"
    return f"{{\\an8\\pos({x:.0f},{rect.y0:.0f})}}"


def _colour(colour: Colour) -> str:
    return f"\\1c&H{bgr(''.join(f'{value:02X}' for value in colour))}&"


def _painted(box: Rect, colour: Colour) -> str:
    """The text of the event that fills a `box`."""
    x0, y0, x1, y1 = (round(edge) for edge in (box.x0, box.y0, box.x1, box.y1))
    return (
        f"{{\\an7\\pos(0,0){_colour(colour)}\\p1}}"
        f"m {x0} {y0} l {x1} {y0} {x1} {y1} {x0} {y1}"
    )


def _plate_rows(plate: Plate, box: Rect, *, bold: bool) -> list[str]:
    """The texts of the events that set a plate's translation in `box`, one per
    row (the font's own line pitch is too wide)."""
    size = round(plate.font_size * _PLATE_FONT_SCALE)
    narrow = "" if plate.narrow == 1 else f"\\fscx{100 * plate.narrow:.0f}"
    side = _SIDES[plate.align]
    look = f"\\fs{size}{narrow}{_colour(plate.ground.ink)}"
    inner = box.grown(-PAD)
    pitch = plate.font_size * ROW_HEIGHT
    if plate.vertical:
        # The turned font's columns, right to left, each on its middle.
        y = plate.align.of(inner.laid_down)
        first = (box.x0 + box.x1 + pitch * (len(plate.rows) - 1)) / 2
        font = f"\\fn@{_PLATE_FONTS[bold]}\\frz270"
        return [
            f"{{{side}\\pos({first - n * pitch:.0f},{y:.0f}){font}{look}}}"
            f"{escape_text(row)}"
            for n, row in enumerate(plate.rows)
        ]
    x = plate.align.of(inner)
    first = (
        box.y0 + box.y1 - pitch * (len(plate.rows) - 1)
    ) / 2 - _PLATE_FONT_LOW * size
    return [
        f"{{{side}\\pos({x:.0f},{first + n * pitch:.0f}){look}}}{escape_text(row)}"
        for n, row in enumerate(plate.rows)
    ]


def place(
    subtitles: TelopSubtitles,
    frame: PictureBox = FULL_PICTURE,
    *,
    dialogue: Sequence[SrtBlock] = (),
    margins: DialogueMargins = DIALOGUE_MARGINS,
    screen: Screen | None = None,
    clear_covered: bool = False,
    follow: bool = True,
) -> list[Placed]:
    """Where each translation goes inside `frame`, in the order they come up,
    those over their text each time it does (unless not to `follow` it):
    off the `dialogue` set within `margins` where it can be (with
    `clear_covered`, clear of it over a card it covers: `_clear_of_cues`) and
    off the untranslated text of the `screen` (`settled`)."""
    cues = dialogue_cues(dialogue, margins)
    cards = [
        card
        for item in sorted(subtitles.items, key=lambda item: (item.start, item.id))
        if (card := card_of(item, frame)) is not None
    ]
    if screen is None:
        return beside_cards(cards, frame.visible, cues, clear_covered=clear_covered)
    placed = settled(cards, screen, frame, cues, clear_covered=clear_covered)
    return following(placed, screen, frame) if follow else placed


def draw(
    placed: Sequence[Placed],
    frame: PictureBox = FULL_PICTURE,
    *,
    screen: Screen | None = None,
) -> list[str]:
    """The `Dialogue` events of the `placed` translations."""
    view = frame.visible
    # Event margins keep the wrapping width inside the picture.
    margins = (
        f"{view.x + MARGIN_H},{PLAY_RES_X - view.x - view.width + MARGIN_H},"
        f"{view.y + MARGIN_V}"
    )
    # Under every text: the boxes of tight rows run into the rows beside them.
    boxes: list[str] = []
    events: list[str] = []
    for each in placed:
        if each.left_out:
            continue
        card, rect, layout = each.card, each.rect, each.layout
        if each.plates and screen is not None:
            prefix = _prefix(each, PLATE_STYLE_NAMES[each.bold], margins)
            for plate in each.plates:
                box = frame_box(plate.box, frame)
                boxes += [
                    prefix + _painted(canvas_rect(piece, frame), colour)
                    for piece, colour in screen.fill(card.looked_at, box, plate.ground)
                ]
                seen = canvas_rect(screen.seen(box), frame)
                rows = _plate_rows(plate, seen, bold=each.bold)
                events += [prefix + row for row in rows]
            continue
        style = VERTICAL_STYLE_NAME if layout.vertical else STYLE_NAME
        prefix = _prefix(each, style, margins)
        if not layout.vertical:
            events.append(
                prefix
                + _anchor(rect, card)
                + "\\N".join(escape_text(row) for row in layout.lines)
            )
            continue
        # One event per column, right to left, anchored on its top right
        # corner (the turned line's top left) and centred in its width.
        for n, column in enumerate(layout.lines):
            x = rect.x1 - n * LINE - (LINE - FONT_SIZE) / 2
            events.append(
                f"{prefix}{{\\pos({x:.0f},{rect.y0:.0f})}}" + escape_text(column)
            )
    return [*boxes, *events]


def telop_events(
    subtitles: TelopSubtitles,
    frame: PictureBox = FULL_PICTURE,
    *,
    dialogue: Sequence[SrtBlock] = (),
    margins: DialogueMargins = DIALOGUE_MARGINS,
    screen: Screen | None = None,
    clear_covered: bool = False,
) -> list[str]:
    """The telop layer's `Dialogue` events (`place`); they take `STYLES`."""
    placed = place(
        subtitles,
        frame,
        dialogue=dialogue,
        margins=margins,
        screen=screen,
        clear_covered=clear_covered,
    )
    return draw(placed, frame, screen=screen)


def render_telop_ass(
    subtitles: TelopSubtitles,
    frame: PictureBox = FULL_PICTURE,
    *,
    dialogue: Sequence[SrtBlock] = (),
    margins: DialogueMargins = DIALOGUE_MARGINS,
    screen: Screen | None = None,
    clear_covered: bool = False,
) -> str:
    """`telop_events` as a script of its own."""
    return script(
        HEADER,
        telop_events(
            subtitles,
            frame,
            dialogue=dialogue,
            margins=margins,
            screen=screen,
            clear_covered=clear_covered,
        ),
    )


def write_telop_ass(
    subtitles: TelopSubtitles,
    path: Path,
    frame: PictureBox,
    *,
    dialogue: Sequence[SrtBlock],
    margins: DialogueMargins,
    screen: Screen | None,
    clear_covered: bool,
) -> None:
    # Atomic and BOM-less UTF-8, like the dialogue ASS.
    atomic_write_text(
        path,
        render_telop_ass(
            subtitles,
            frame,
            dialogue=dialogue,
            margins=margins,
            screen=screen,
            clear_covered=clear_covered,
        ),
    )
