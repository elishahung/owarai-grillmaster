"""Translations placed off the text nobody translated (`screen.py`,
`plates.py`, `resettle.py`), on real boxes."""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from grillmaster.core.srt import SrtBlock
from grillmaster.core.timecode import TimeRange, format_timecode_line
from grillmaster.subtitles.ass import FULL_PICTURE, PictureBox
from grillmaster.telop import screen as screen_module
from grillmaster.telop.geometry import Rect
from grillmaster.telop.placement import Placed, card_of
from grillmaster.telop.plates import rows_for, set_on_plates
from grillmaster.telop.render import render_telop_ass
from grillmaster.telop.resettle import (
    _boards,  # pyright: ignore[reportPrivateUsage]
)
from grillmaster.telop.scan import TelopScan, TextRead
from grillmaster.telop.screen import PictureLook, Screen, ScreenText, screen_texts
from grillmaster.telop.select import TelopSubtitle, TelopSubtitles

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence

    from tests.fakes import FakeFfmpeg

    from grillmaster.telop.scan import Box
    from grillmaster.telop.screen import Colour

BLUE: Colour = (0, 170, 230)
START, END = 10.0, 16.0


@dataclass(slots=True)
class FlatScreen(Screen):
    """A screen whose texts are all set on a blue plate, but the `bare`."""

    bare: Collection[Box] = field(default_factory=tuple["Box", ...])

    def plate(
        self, time: float, box: Box, among: Collection[Colour] = ()
    ) -> Colour | None:
        bare = any(abs(box[1] - each[1]) < 0.02 for each in self.bare)
        return next(iter(among), None) if bare else BLUE


def flat_screen(
    fake_ffmpeg: FakeFfmpeg,
    boxes: Sequence[Box],
    *,
    moving: Collection[Box] = (),
    bare: Collection[Box] = (),
) -> FlatScreen:
    return FlatScreen(
        [
            ScreenText(
                TimeRange(START, END), box, japanese=True, steady=box not in moving
            )
            for box in boxes
        ],
        fake_ffmpeg,
        Path("video.mp4"),
        bare=bare,
    )


def telops(*cards: tuple[str, Sequence[Box]]) -> TelopSubtitles:
    return TelopSubtitles(
        items=[
            TelopSubtitle(
                id=n, start=START, end=END, ja="ja", zh=zh, boxes=list(boxes), beside=[]
            )
            for n, (zh, boxes) in enumerate(cards, 1)
        ]
    )


def events(ass: str) -> list[str]:
    return [
        line.split(",,", 2)[-1].split(",,", 1)[-1]
        for line in ass.splitlines()
        if line.startswith("Dialogue:")
    ]


# 芸人総選挙2026 part 2, 15:37: a day's schedule, blocks of work with grey
# 移動 (travel) rows between them, which no one translates.
RADIO: Box = (0.183, 0.256, 0.329, 0.319)
NHK: Box = (0.185, 0.425, 0.326, 0.491)
ASAHI_1: Box = (0.135, 0.567, 0.378, 0.639)
ASAHI_2: Box = (0.135, 0.797, 0.378, 0.869)
STAFF: Box = (0.638, 0.815, 0.744, 0.872)
TRAVEL: tuple[Box, ...] = (
    (0.240, 0.357, 0.271, 0.389),
    (0.240, 0.529, 0.270, 0.560),
    (0.235, 0.667, 0.276, 0.711),
)
SCHEDULE = telops(
    ("錄廣播節目", [RADIO]),
    ("NHK錄影", [NHK]),
    ("朝日電視台錄影①（單人）", [ASAHI_1]),
    ("朝日電視台錄影②（單人）", [ASAHI_2]),
    ("工作人員", [STAFF]),
)
BLOCKS = (RADIO, NHK, ASAHI_1, ASAHI_2, STAFF)


def test_a_board_whose_rows_hide_text_is_set_on_its_plates(fake_ffmpeg: FakeFfmpeg):
    screen = flat_screen(fake_ffmpeg, [*BLOCKS, *TRAVEL])

    drawn = events(render_telop_ass(SCHEDULE, screen=screen))

    # A box in the plate's colour (BGR), then the translation on it, for
    # every card: the ones that hid nothing too, so the board reads one way.
    assert len(drawn) == 10
    assert all("\\1c&HE6AA00&\\p1}m " in box for box in drawn[::2])
    assert [text.rpartition("}")[2] for text in drawn[1::2]] == [
        "錄廣播節目",
        "NHK錄影",
        "朝日電視台錄影①（單人）",
        "朝日電視台錄影②（單人）",
        "工作人員",
    ]
    # On the block itself, in white on the dark blue.
    assert drawn[1].startswith("{\\an5\\pos(492,310)\\bord0\\shad0\\fs54\\1c&HFFFFFF&}")


def test_translations_that_hide_nothing_keep_their_spots(fake_ffmpeg: FakeFfmpeg):
    plain = render_telop_ass(SCHEDULE)

    assert render_telop_ass(SCHEDULE, screen=flat_screen(fake_ffmpeg, BLOCKS)) == plain


def test_a_board_s_row_off_a_plate_takes_its_neighbours_and_one_without_room_goes(
    fake_ffmpeg: FakeFfmpeg,
):
    # The label under the second block leaves its translation no room there
    # either: too long for the box, the rows above and below are taken.
    tight = telops(
        *((item.zh, item.boxes) for item in SCHEDULE.items if item.zh != "NHK錄影"),
        ("特別節目" * 20, [NHK]),
    )
    around: tuple[Box, ...] = (
        (0.060, 0.425, 0.184, 0.491),
        (0.327, 0.425, 0.450, 0.491),
    )
    screen = flat_screen(fake_ffmpeg, [*BLOCKS, *TRAVEL, *around], bare=[ASAHI_1])

    drawn = events(render_telop_ass(tight, screen=screen))

    assert len(drawn) == 8
    assert any(text.endswith("朝日電視台錄影①（單人）") for text in drawn)
    assert not any("特別節目" in text for text in drawn)


# 華大さんと千鳥くん 2026-11-24, 20:05: 小学5年生 over a red 面白くない / 大悟
# plate; the name is recurring text, so nobody translated it.
CHILD: Box = (0.036, 0.032, 0.170, 0.095)
NOT_FUNNY: Box = (0.061, 0.103, 0.147, 0.150)
DAIGO: Box = (0.055, 0.140, 0.156, 0.242)
VERDICT = telops(("小學五年級\n覺得不好笑：大悟", [CHILD, NOT_FUNNY]))


def test_a_card_with_room_beside_it_is_translated_there(fake_ffmpeg: FakeFfmpeg):
    before, *_ = events(render_telop_ass(VERDICT))
    assert "\\an8\\pos(" in before

    screen = flat_screen(fake_ffmpeg, [CHILD, NOT_FUNNY, DAIGO])
    (after,) = events(render_telop_ass(VERDICT, screen=screen))

    found = re.search(r"\\pos\((\d+),(\d+)\)", after)
    assert found is not None
    # Right of the plate, its top rows level with the card, off the name.
    assert int(found[1]) > 0.170 * 1920
    assert int(found[2]) < 0.140 * 1080
    assert "\\p1" not in after


def blocked(box: Box) -> list[Box]:
    """Untranslated words filling every spot beside `box`."""
    x0, y0, x1, y1 = box
    height = y1 - y0
    words = [(0.05 * n, 0.05 * n + 0.045) for n in range(1, 19)]
    return [
        *((a, y0 - height, b, y0 - 0.002) for a, b in words),
        *((a, y1 + 0.002, b, y1 + height) for a, b in words),
        *((a, y0, b, y1) for a, b in words if b < x0 or a > x1),
    ]


LINE: Box = (0.35, 0.45, 0.65, 0.50)
CAPTION: Box = (0.35, 0.45, 0.65, 0.55)


def test_a_lone_card_without_room_is_set_on_its_plate(fake_ffmpeg: FakeFfmpeg):
    card = telops(("這是唯一的位置", [LINE]))

    drawn = events(
        render_telop_ass(card, screen=flat_screen(fake_ffmpeg, [LINE, *blocked(LINE)]))
    )

    assert len(drawn) == 2
    assert "\\p1}" in drawn[0]


@pytest.mark.parametrize(
    "why", ["scrolls", "no plate", "under the dialogue", "a big caption"]
)
def test_a_lone_card_that_cannot_take_a_plate_stays(fake_ffmpeg: FakeFfmpeg, why: str):
    line = CAPTION if why == "a big caption" else LINE
    card = telops(("這是唯一的位置", [line]))
    screen = flat_screen(
        fake_ffmpeg,
        [line, *blocked(line)],
        moving=[line] if why == "scrolls" else (),
        bare=[line] if why == "no plate" else (),
    )
    # Eight rows reach from the bottom up over the middle of the picture.
    rows = "\n".join(["一二三四五六七八九十一二三四五六七八"] * 9)
    dialogue = (
        [SrtBlock(1, format_timecode_line(START, END), rows)]
        if why == "under the dialogue"
        else []
    )

    ass = render_telop_ass(card, screen=screen, dialogue=dialogue)

    assert ass == render_telop_ass(card, dialogue=dialogue)


def test_a_board_s_row_that_cannot_take_a_plate_goes_beside_its_card(
    fake_ffmpeg: FakeFfmpeg,
):
    # The caption's label moves; text right below and above it, not beside.
    taken: tuple[Box, ...] = ((0.632, 0.874, 0.943, 0.984), (0.632, 0.740, 0.80, 0.812))
    screen = flat_screen(fake_ffmpeg, [*BLOCKS, *TRAVEL, *taken], moving=[STAFF])

    drawn = events(render_telop_ass(SCHEDULE, screen=screen))

    assert len(drawn) == 9
    (beside,) = [text for text in drawn if text.startswith(("{\\an2", "{\\an8"))]
    assert beside.endswith("工作人員")


def test_plates_stay_as_long_as_the_card_and_keep_inside_its_time(
    fake_ffmpeg: FakeFfmpeg,
):
    board = telops(*((item.zh, item.boxes) for item in SCHEDULE.items))
    for item in board.items:
        item.end = START + 20
    screen = flat_screen(fake_ffmpeg, [*BLOCKS, *TRAVEL])
    screen.texts = [
        replace(text, span=TimeRange(START, START + 20)) for text in screen.texts
    ]

    ass = render_telop_ass(board, screen=screen)

    # Past `MAX_SHOWN_S`, where a translation beside its card would leave.
    assert ass.count("Dialogue: 0,0:00:10.10,0:00:29.90,Telop") == 10


def test_boards_close_in_time_settle_each_translation_once(fake_ffmpeg: FakeFfmpeg):
    cards = [placed_at(start, n) for start in (0.0, 1.4, 2.8) for n in range(5)]
    every = list(range(len(cards)))

    first, second = _boards(cards, every)

    assert first == set(range(10))
    assert second == set(range(10, 15))


def placed_at(start: float, n: int) -> Placed:
    card = card_of(
        TelopSubtitle(
            id=n, start=start, end=start + 8, ja="ja", zh="字", boxes=[LINE], beside=[]
        ),
        FULL_PICTURE,
    )
    assert card is not None
    return Placed(card, card.own[0], card.layouts[0])


@pytest.mark.parametrize(
    ("height", "plated"), [(0.050, True), (0.070, False)], ids=["strip", "caption"]
)
def test_what_counts_as_a_big_caption_does_not_change_with_the_layout(
    fake_ffmpeg: FakeFfmpeg, height: float, plated: bool
):
    # `side` shrinks the picture to 0.8: the caption is then under 60 px.
    line: Box = (0.35, 0.45, 0.65, 0.45 + height)
    card = telops(("這是唯一的位置", [line]))
    screen = flat_screen(fake_ffmpeg, [line, *blocked(line)])

    for frame in (FULL_PICTURE, PictureBox(0, 108, 1536, 864)):
        ass = render_telop_ass(card, frame, screen=screen)
        assert ("\\p1" in ass) is plated


def test_a_small_box_over_a_long_line_hides_the_words_under_it():
    caption = Rect(100, 800, 1800, 880)
    translation = Rect(900, 810, 1060, 860)

    assert not translation.hides(caption, 0.1)
    assert translation.collides(caption, 0.1)
    assert not Rect(900, 875, 1060, 925).collides(caption, 0.15)


def test_small_print_behind_a_caption_is_left_out_of_account(fake_ffmpeg: FakeFfmpeg):
    # 出川哲朗のプロ野球順位予想 3:48: a paper in the presenter's hand, its
    # rows a third as high as the player's plate over it.
    plate: Box = (0.10, 0.80, 0.30, 0.88)
    card = telops(("甲斐野央", [plate]))
    paper: list[Box] = [
        (0.12, 0.89 + n * 0.022, 0.28, 0.905 + n * 0.022) for n in (0, 1)
    ]

    ass = render_telop_ass(card, screen=flat_screen(fake_ffmpeg, [plate, *paper]))

    assert ass == render_telop_ass(card)


def on_plates(lines: list[str], own: list[Rect]) -> list[tuple[Rect, tuple[str, ...]]]:
    entries = rows_for(lines, own)
    if entries is None:
        return []
    plates = set_on_plates(
        list(zip(lines, entries, strict=True)),
        like=min(rect.height for rect in own),
        texts=[],
        view=Rect(0, 0, 1920, 1080),
        colour=lambda _: BLUE,
    )
    return [(plate.box, plate.rows) for plate in plates or []]


def test_a_group_over_a_name_is_one_entry():
    # 芸人総選挙2026 TOP50: two entries of a column, a small group name over
    # each name.
    own = [
        Rect(1060, 525, 1240, 550),
        Rect(1090, 548, 1220, 598),
        Rect(1110, 613, 1200, 638),
        Rect(1085, 636, 1245, 686),
    ]

    (first, rows), (second, _) = on_plates(["Long Coat Daddy・堂前透", "秋山龍次"], own)

    assert rows == ("Long Coat", "Daddy・堂前透")
    assert first.y0 < own[0].y0
    assert own[1].y1 < first.y1 < own[2].y0
    assert own[1].y1 < second.y0 < own[2].y0
    assert second.y1 > own[3].y1


def test_lines_that_cannot_be_told_apart_are_not_set_on_plates():
    # ロンドンハーツ 14:12: three rows evenly apart for two translated lines.
    own = [Rect(40, y, 160, y + 40) for y in (300, 360, 420)]

    assert on_plates(["電視節目表第8名", "主題標籤第3名"], own) == []
    assert on_plates(["一", "二", "三", "四"], own) == []
    # 出川哲朗のプロ野球順位予想: a line-up's title and its note close above
    # one cell far below, for two lines (the title, then the note).
    title = [Rect(40, 20, 400, 70), Rect(40, 74, 400, 110), Rect(240, 400, 400, 440)]
    assert on_plates(["三村的理想先發陣容", "以3月12日錄影時的戰力為準"], title) == []
    # One line for a list of four.
    years = [Rect(700, y, 800, y + 40) for y in (300, 344, 388, 432)]
    assert on_plates(["第3輪、第2輪、第3輪、準準決賽"], years) == []
    # A label and its answer far apart on one row: the box would hide what
    # is between them.
    assert on_plates(["填答人"], [own[0], Rect(600, 300, 720, 340)]) == []


def read(text: str, box: Box) -> TextRead:
    return TextRead(box=box, text=text, score=0.99)


def test_the_screen_s_texts_keep_their_own_times_and_tell_what_scrolls():
    def down(n: int) -> Box:
        return (0.1, 0.20 + n * 0.012, 0.4, 0.25 + n * 0.012)

    frames = [
        [
            read("移動", (0.5, 0.5, 0.6, 0.55)),
            read("流れる一覧", down(n)),
            read("91", (0.7, 0.5, 0.8, 0.55)),
            *([read("あとから", (0.5, 0.7, 0.7, 0.75))] if n >= 4 else []),
        ]
        for n in range(8)
    ]
    frames[0].append(read("一瞬", (0.8, 0.8, 0.9, 0.85)))

    texts = screen_texts(TelopScan(fps=2.0, frames=frames))

    assert [(t.span.start, t.span.end, t.japanese, t.steady) for t in texts] == [
        (0.0, 4.0, True, False),
        (0.0, 4.0, True, True),
        (0.0, 4.0, False, True),
        (2.0, 4.0, True, True),
    ]


def still(*painted: tuple[Box, Colour], ground: Sequence[Colour]) -> bytes:
    """A frame of `ground` colours in turn, with boxes painted over it."""
    width, height = screen_module._STILL  # pyright: ignore[reportPrivateUsage]
    pixels = [
        ground[(x // 3 + y // 3) % len(ground)]
        for y in range(height)
        for x in range(width)
    ]
    for (x0, y0, x1, y1), colour in painted:
        for y in range(round(y0 * height), round(y1 * height)):
            for x in range(round(x0 * width), round(x1 * width)):
                pixels[y * width + x] = colour
    return bytes(value for pixel in pixels for value in pixel)


@pytest.fixture
def stills(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The times stills were read at; each shows a red text (strokes) on a
    pale plate at the top, over a ground of six colours."""
    at: list[float] = []
    frame = still(
        ((0.1, 0.1, 0.4, 0.2), (240, 235, 230)),
        *(
            ((0.12 + n * 0.026, 0.12, 0.137 + n * 0.026, 0.18), (200, 20, 20))
            for n in range(10)
        ),
        ground=[
            (10, 10, 10),
            (250, 250, 0),
            (0, 90, 250),
            (120, 200, 90),
            (250, 0, 160),
            (130, 70, 10),
        ],
    )

    def fake(
        _runner: object,
        _video: Path,
        time: float,
        _size: tuple[int, int],
        *,
        filters: object,
    ) -> bytes:
        at.append(time)
        return frame

    monkeypatch.setattr(screen_module, "read_frame", fake)
    return at


def test_plates_follow_what_a_render_does_to_the_picture(fake_ffmpeg: FakeFfmpeg):
    look = PictureLook("eq=contrast=1.03", scale=(1.02, 1.02), radians=0.0)
    card = telops(("這是唯一的位置", [LINE]))
    screen = flat_screen(fake_ffmpeg, [LINE, *blocked(LINE)])

    box, text = events(render_telop_ass(card, screen=screen))
    screen.look = look
    moved_box, moved_text = events(render_telop_ass(card, screen=screen))

    def corner(event: str) -> list[int]:
        return [int(value) for value in event.split("m ")[1].split()[:2]]

    for at, moved, middle in zip(
        corner(box), corner(moved_box), (960, 540), strict=True
    ):
        assert moved == pytest.approx(middle + 1.02 * (at - middle), abs=1)
    assert text.split("}")[1] == moved_text.split("}")[1]
    # Turned clockwise, the right end of a line goes down.
    turned = PictureLook("", scale=(1.0, 1.0), radians=0.01).seen((0.9, 0.5, 0.9, 0.5))
    assert turned[1] > 0.5


def test_a_plate_s_colour_is_read_around_the_text(
    stills: list[float], fake_ffmpeg: FakeFfmpeg
):
    screen = Screen([], fake_ffmpeg, Path("video.mp4"))
    caption: Box = (0.5, 0.5, 0.8, 0.6)

    assert screen.plate(3.0, (0.12, 0.12, 0.38, 0.18)) == (240, 235, 230)
    # Set straight on the picture: no plate, unless its board has them.
    assert screen.plate(3.02, caption) is None
    assert screen.plate(3.0, caption, among=[BLUE]) == BLUE
    assert stills == [3.0]
