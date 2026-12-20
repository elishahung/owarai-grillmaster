"""The telop layer: each translated card drawn beside its own card.

Packaging burns it as one more `subtitles` layer, on the source timeline like
the dialogue, so the package trim and tempo apply to it for free, and under
the dialogue, which always stays on top. Each is in the colours of its card's own
letters (`colours.py`; owner, 2026-12-21: better than one yellow for all). Where each
goes is settled in `settle.py`: beside its card (`placement.py`), or where there is no
room for that as a small note against its text (`margin.py`).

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
from grillmaster.telop.colours import PLAIN
from grillmaster.telop.placement import (
    FONT_SIZE,
    LINE,
    MARGIN_H,
    MARGIN_V,
    above_card,
    beside_cards,
    card_of,
    dialogue_cues,
)
from grillmaster.telop.settle import settled

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from grillmaster.core.srt import SrtBlock
    from grillmaster.telop.colours import Colour, Look
    from grillmaster.telop.geometry import Rect
    from grillmaster.telop.margin import Note
    from grillmaster.telop.placement import Card, Placed
    from grillmaster.telop.screen import Screen
    from grillmaster.telop.select import TelopSubtitles

STYLE_NAME = "Telop"
# A vertical card's translation, set the way libass sets vertical text: the
# font's vertical form (`@` before its name) turned a quarter, so CJK stands
# upright and a Latin run lies along the column.
VERTICAL_STYLE_NAME = "TelopVertical"
# A small note against its text (`margin.py`), in a gothic, whose plain strokes stay
# clear at its size. The font must be installed (see the README).
NOTE_STYLE_NAME = "TelopNote"
_NOTE_FONT = "Noto Sans CJK TC Medium"
# libass sizes a font by the height of its line: for characters as big as
# `FONT_NAME`'s (1.12 em a line) the gothic (1.448 em) takes a bigger size. They
# sit this share of it under the middle of the line.
_NOTE_FONT_SCALE = 1.448 / 1.12
_NOTE_FONT_LOW = 0.04


def _ass(colour: Colour) -> str:
    return bgr("".join(f"{value:02X}" for value in colour))


def _style(
    name: str,
    font: str,
    angle: int,
    alignment: int,
    *,
    edges: str = "5,2",
) -> str:
    """Coloured as `PLAIN`. The margins keep the wrapping inside the picture. Every
    event carries its own `\\pos` (and a horizontal one its `\\an`), so the alignment of
    `STYLE_NAME` is a placeholder. `edges` are the outline and the shadow."""
    return (
        f"Style: {name},{font},{FONT_SIZE},&H00{_ass(PLAIN.letters)},&H000000FF,"
        f"&H00{_ass(PLAIN.outline)},&H7D000000,0,0,0,0,100,100,0,{angle},1,{edges},"
        f"{alignment},"
        f"{MARGIN_H},{MARGIN_H},{MARGIN_V},1"
    )


STYLES = [
    _style(STYLE_NAME, FONT_NAME, 0, 8),
    _style(VERTICAL_STYLE_NAME, f"@{FONT_NAME}", 270, 7),
    _style(NOTE_STYLE_NAME, _NOTE_FONT, 0, 4, edges="3,0"),
]
HEADER = script_header(CANVAS_INFO, STYLES)


def _prefix(each: Placed, style: str, margins: str) -> str:
    """An event up as long as the translation is, in its colours, all but its text."""
    start = format_ass_centiseconds(ass_centiseconds(each.card.shown.start))
    end = format_ass_centiseconds(ass_centiseconds(each.card.shown.end))
    return f"Dialogue: 0,{start},{end},{style},,{margins},,{_colours(each.look)}"


def _anchor(rect: Rect, card: Card) -> str:
    """Override tags drawing a translation in `rect`, anchored on the edge
    facing its card's lines, so the estimated height never opens a gap there."""
    x = (rect.x0 + rect.x1) / 2
    if above_card(rect, card):
        return f"{{\\an2\\pos({x:.0f},{rect.y1:.0f})}}"
    return f"{{\\an8\\pos({x:.0f},{rect.y0:.0f})}}"


def _colours(look: Look) -> str:
    """Override tags for a `look`, none for that of the styles."""
    if look == PLAIN:
        return ""
    return f"{{\\1c&H{_ass(look.letters)}&\\3c&H{_ass(look.outline)}&}}"


def _set_note(note: Note) -> str:
    """The text of the event that sets a note."""
    size, box = round(note.size * _NOTE_FONT_SCALE), note.box
    narrow = "" if note.narrow == 1 else f"\\fscx{100 * note.narrow:.0f}"
    if note.vertical:
        # The turned font's column, from its top, on its middle.
        x, y = (box.x0 + box.x1) / 2, box.y0
        turned = f"\\fn@{_NOTE_FONT}\\frz270"
    else:
        x, y = box.x0, (box.y0 + box.y1) / 2 - _NOTE_FONT_LOW * size
        turned = ""
    return (
        f"{{\\an4\\pos({x:.0f},{y:.0f}){turned}\\fs{size}{narrow}}}"
        f"{escape_text(note.line)}"
    )


def place(
    subtitles: TelopSubtitles,
    frame: PictureBox = FULL_PICTURE,
    *,
    dialogue: Sequence[SrtBlock] = (),
    margins: DialogueMargins = DIALOGUE_MARGINS,
    screen: Screen | None = None,
    clear_covered: bool = False,
) -> list[Placed]:
    """Where each translation goes inside `frame`, in the order they come up:
    off the `dialogue` set within `margins` where it can be (with
    `clear_covered`, clear of it over a card it covers: `_clear_of_cues`) and
    off the untranslated text of the `screen` (`settled`), in the colours it shows."""
    cues = dialogue_cues(dialogue, margins)
    cards = [
        card
        for item in sorted(subtitles.items, key=lambda item: (item.start, item.id))
        if (card := card_of(item, frame)) is not None
    ]
    if screen is None:
        beside = beside_cards(cards, frame.visible, cues, clear_covered=clear_covered)
        return list(beside.values())
    placed = settled(cards, screen.texts, frame, cues, clear_covered=clear_covered)
    drawn = [each for each in placed if not each.left_out]
    looks = screen.looks(
        [(each.card.looked_at, each.card.looked_box) for each in drawn]
    )
    for each, look in zip(drawn, looks, strict=True):
        each.look = look
    return placed


def draw(
    placed: Sequence[Placed],
    frame: PictureBox = FULL_PICTURE,
) -> list[str]:
    """The `Dialogue` events of the `placed` translations."""
    view = frame.visible
    # Event margins keep the wrapping width inside the picture.
    margins = (
        f"{view.x + MARGIN_H},{PLAY_RES_X - view.x - view.width + MARGIN_H},"
        f"{view.y + MARGIN_V}"
    )
    events: list[str] = []
    for each in placed:
        if each.left_out:
            continue
        card, rect, layout = each.card, each.rect, each.layout
        if each.notes:
            prefix = _prefix(each, NOTE_STYLE_NAME, margins)
            events += [prefix + _set_note(note) for note in each.notes]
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
    return events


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
    return draw(placed, frame)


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
