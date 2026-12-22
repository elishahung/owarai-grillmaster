"""Translations placed with every text on the picture known (`screen.py`,
`settle.py`, `margin.py`, `colours.py`), on real boxes."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from grillmaster.core.srt import SrtBlock
from grillmaster.core.timecode import TimeRange, format_timecode_line
from grillmaster.subtitles.ass import FULL_PICTURE, PictureBox
from grillmaster.telop.align import Align, alignment
from grillmaster.telop.colours import STILL, look_of
from grillmaster.telop.geometry import Rect
from grillmaster.telop.placement import MAX_SHOWN_S, on_canvas
from grillmaster.telop.render import NOTE_STYLE_NAME, place, render_telop_ass
from grillmaster.telop.scan import TelopScan, TextRead
from grillmaster.telop.screen import Screen, ScreenText, screen_texts
from grillmaster.telop.select import TelopSubtitle, TelopSubtitles

if TYPE_CHECKING:
    from collections.abc import Sequence

    from tests.fakes import FakeFfmpeg

    from grillmaster.telop.colours import Colour
    from grillmaster.telop.margin import Note
    from grillmaster.telop.placement import Placed
    from grillmaster.telop.scan import Box

WHITE: Colour = (255, 255, 255)
BLACK: Colour = (0, 0, 0)
PINK: Colour = (243, 117, 211)
PURPLE: Colour = (115, 0, 207)
BLUE: Colour = (40, 70, 190)
LIME: Colour = (222, 240, 0)
RED: Colour = (200, 20, 40)
START, END = 10.0, 16.0


def still(*painted: tuple[Box, Colour], ground: Colour) -> bytes:
    """A frame of one colour with boxes painted over it."""
    width, height = STILL
    pixels = [ground] * (width * height)
    for (x0, y0, x1, y1), colour in painted:
        for y in range(round(y0 * height), round(y1 * height)):
            for x in range(round(x0 * width), round(x1 * width)):
                pixels[y * width + x] = colour
    return bytes(value for pixel in pixels for value in pixel)


def screen_of(fake_ffmpeg: FakeFfmpeg, boxes: Sequence[Box]) -> Screen:
    """A picture with a text in each of the `boxes`."""
    up = TimeRange(START, END)
    texts = [ScreenText(up, box, "ほか") for box in boxes]
    return Screen(texts, fake_ffmpeg, Path("video.mp4"))


def telops(
    *cards: tuple[str, Sequence[Box]], ja: str = "ja", end: float = END
) -> TelopSubtitles:
    return TelopSubtitles(
        items=[
            TelopSubtitle(
                id=n, start=START, end=end, ja=ja, zh=zh, boxes=list(boxes), beside=[]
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


def notes_of(placed: Sequence[Placed]) -> list[Note]:
    return [note for each in placed for note in each.notes]


def canvas(box: Box) -> Rect:
    return Rect(box[0] * 1920, box[1] * 1080, box[2] * 1920, box[3] * 1080)


# 華大さんと千鳥くん 2026-11-24, 20:05: 小学5年生 over a red 面白くない / 大悟
# plate; the name is recurring text, so nobody translated it.
CHILD: Box = (0.036, 0.032, 0.170, 0.095)
NOT_FUNNY: Box = (0.061, 0.103, 0.147, 0.150)
DAIGO: Box = (0.055, 0.140, 0.156, 0.242)
VERDICT = telops(("小學五年級\n覺得不好笑：大悟", [CHILD, NOT_FUNNY]))


def test_a_card_hiding_a_name_moves_off_it_but_not_to_its_ends(fake_ffmpeg: FakeFfmpeg):
    before, *_ = events(render_telop_ass(VERDICT))
    assert "\\an8\\pos(" in before

    screen = screen_of(fake_ffmpeg, [CHILD, NOT_FUNNY, DAIGO])
    (placed,) = place(VERDICT, screen=screen)

    boxes = [note.box for note in placed.notes] or [placed.rect]
    assert not any(box.collides(canvas(DAIGO), 0.1) for box in boxes)
    # Not right of the plate, where it read on as the rest of its rows.
    assert all(box.x0 < CHILD[2] * 1920 for box in boxes)


# M-1打ち上げ 2026-12-21, 29:40: a duo's name on small plates over each one's own.
DUO: list[Box] = [(0.243, 0.719, 0.345, 0.764), (0.654, 0.719, 0.757, 0.764)]
NAMES: list[Box] = [(0.151, 0.787, 0.436, 0.927), (0.630, 0.785, 0.785, 0.934)]


def test_a_translation_on_the_edge_of_a_name_goes_to_the_free_side(
    fake_ffmpeg: FakeFfmpeg,
):
    # One name was read as a row of its card and avoided, the other not: one
    # translation was above its plate, the other on the top of the big name.
    plates = telops(*(("空前Meteor", [box]) for box in DUO))

    placed = place(plates, screen=screen_of(fake_ffmpeg, [*DUO, *NAMES]))

    assert not notes_of(placed)
    assert all(each.rect.y1 <= canvas(DUO[0]).y0 + 10 for each in placed)


def test_a_translation_does_not_leave_the_edge_of_a_text_for_the_dialogue(
    fake_ffmpeg: FakeFfmpeg,
):
    # 有吉クイズ 2026-11-01, 23:31: a memo with a column of text touching the spot
    # above it; the free one under it is where the dialogue is.
    memo: list[Box] = [(0.139, 0.653, 0.270, 0.702), (0.249, 0.712, 0.751, 0.797)]
    column: Box = (0.556, 0.203, 0.622, 0.703)
    card = telops(("【熊元筆記】根本就是戀愛實境秀！！！好開心！！！", memo))
    line = SrtBlock(
        1,
        format_timecode_line(START, END),
        "只要加入我的最愛\n就能一次回顧到目前為止的歷史",
    )
    screen = screen_of(fake_ffmpeg, [*memo, column])

    (alone,) = place(card, screen=screen)
    (placed,) = place(card, screen=screen, dialogue=[line])

    assert alone.rect.y0 > canvas(memo[1]).y0
    assert placed.rect.y1 < canvas(memo[1]).y0


@pytest.mark.parametrize(("end", "moves"), [(END, True), (END + 5, False)])
def test_a_row_of_the_card_read_badly_is_kept_clear(
    fake_ffmpeg: FakeFfmpeg, end: float, *, moves: bool
):
    # シュシュごくサンタ 2026-12-21, 0:20: the drawn second row of a name plate, read
    # with a confidence of 0.69. One up at other times than the card (a logo) is not
    # its row.
    plate: Box = (0.422, 0.769, 0.578, 0.848)
    row = ScreenText(
        TimeRange(START, end), (0.374, 0.833, 0.546, 0.961), "くっき", sure=False
    )
    screen = Screen([row], fake_ffmpeg, Path("video.mp4"))

    (placed,) = place(telops(("野性爆彈 Cookie!", [plate])), screen=screen)

    assert not placed.notes
    assert (placed.rect.y1 < canvas(plate).y0 + 10) is moves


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


def test_a_card_without_room_beside_it_gets_a_small_note(fake_ffmpeg: FakeFfmpeg):
    card = telops(("這是唯一的位置", [LINE]))

    (placed,) = place(card, screen=screen_of(fake_ffmpeg, [LINE, *blocked(LINE)]))

    (note,) = notes_of([placed])
    text = canvas(LINE)
    # Over the lower edge of its own text.
    assert note.box.overlap(text) > 0
    assert text.y0 < note.box.y0 < text.y1
    assert f",{NOTE_STYLE_NAME}," in render_telop_ass(
        card, screen=screen_of(fake_ffmpeg, [LINE, *blocked(LINE)])
    )


def test_a_translation_keeps_off_a_date(fake_ffmpeg: FakeFfmpeg):
    # M-1グランプリ2025, 4:19: the round above its dates, which need no translation.
    stage: Box = (0.435, 0.437, 0.566, 0.500)
    dates: Box = (0.397, 0.509, 0.604, 0.564)
    screen = screen_of(fake_ffmpeg, [stage])
    screen.texts = [
        *screen.texts,
        ScreenText(TimeRange(START, END), dates, "8/1-10/5"),
    ]

    (placed,) = place(telops(("第1輪", [stage])), screen=screen)

    assert placed.rect.y1 <= stage[1] * 1080


def test_small_print_behind_a_caption_is_left_out_of_account(fake_ffmpeg: FakeFfmpeg):
    # 出川哲朗のプロ野球順位予想 3:48: a paper in the presenter's hand, its
    # rows a third as high as the player's plate over it.
    plate: Box = (0.10, 0.80, 0.30, 0.88)
    card = telops(("甲斐野央", [plate]))
    paper: list[Box] = [
        (0.12, 0.89 + n * 0.022, 0.28, 0.905 + n * 0.022) for n in (0, 1)
    ]

    ass = render_telop_ass(card, screen=screen_of(fake_ffmpeg, [plate, *paper]))

    assert ass == render_telop_ass(card)


def test_a_small_box_over_a_long_line_hides_the_words_under_it():
    caption = Rect(100, 800, 1800, 880)
    translation = Rect(900, 810, 1060, 860)

    assert not translation.hides(caption, 0.1)
    assert translation.collides(caption, 0.1)
    assert not Rect(900, 875, 1060, 925).collides(caption, 0.15)


# チャンスの時間 #390, 43:24: a schedule, its rows a few pixels apart.
ROWS: list[Box] = [
    (0.2, 0.2 + 0.12 * n, 0.6 - 0.03 * n, 0.31 + 0.12 * n) for n in range(5)
]
# 牛角, 25:30: the labels of a menu, with a picture's height between its rows.
MENU: list[Box] = [
    (0.06 + 0.17 * n, y0, 0.2 + 0.17 * n, y0 + 0.05)
    for y0 in (0.4, 0.8)
    for n in (0, 1, 2)
]


def test_many_that_come_up_together_are_notes_on_one_side(fake_ffmpeg: FakeFfmpeg):
    menu = telops(*((f"第{n}道菜", [box]) for n, box in enumerate(MENU)))

    notes = notes_of(place(menu, screen=screen_of(fake_ffmpeg, MENU)))

    assert len(notes) == len(MENU)
    assert len({note.size for note in notes}) == 1
    for note, box in zip(notes, map(canvas, MENU), strict=True):
        # Its letters, not its row, are off the text.
        assert -note.size * 0.1 < note.box.y0 - box.y1 < 20


def test_a_few_that_come_up_together_stay_beside_their_cards(fake_ffmpeg: FakeFfmpeg):
    apart: list[Box] = [MENU[0], (0.5, 0.15, 0.62, 0.19), (0.7, 0.62, 0.9, 0.7)]
    few = telops(*((f"第{n}道菜", [box]) for n, box in enumerate(apart)))

    assert not notes_of(place(few, screen=screen_of(fake_ffmpeg, apart)))


def test_a_few_set_alike_in_a_row_are_notes_alike(fake_ffmpeg: FakeFfmpeg):
    # 敗者復活戦 2026 C block, 50:47: the three blocks' winners in a row under a
    # banner, one a note, one beside its card and one left out.
    row = telops(*((f"第{n}道菜", [box]) for n, box in enumerate(MENU[:3])))

    notes = notes_of(place(row, screen=screen_of(fake_ffmpeg, MENU[:3])))

    assert len(notes) == 3
    assert len({round(note.box.y0) for note in notes}) == 1


def timed(boxes: Sequence[Box], times: Sequence[tuple[float, float]]) -> TelopSubtitles:
    """A translation of each of the `boxes`, up from and to its own time."""
    items = telops(*(("來賓", [box]) for box in boxes)).items
    return TelopSubtitles(
        items=[
            item.model_copy(update={"start": start, "end": end})
            for item, (start, end) in zip(items, times, strict=True)
        ]
    )


GUESTS: list[Box] = [(0.04 + 0.16 * n, 0.66, 0.15 + 0.16 * n, 0.71) for n in range(6)]


def test_the_scene_before_is_not_of_the_crowd(fake_ffmpeg: FakeFfmpeg):
    # まいにち大喜利 2026-12-21, 0:07-0:09: two hosts' plates, then a row of guests', the
    # last read half a second late: counted with the hosts, it was set by itself.
    hosts: list[Box] = [(0.225, 0.852, 0.380, 0.947), (0.610, 0.856, 0.772, 0.944)]
    times = [(START - 1.5, START - 0.3)] * 2 + [(START, END)] * 5 + [(START + 0.5, END)]
    plates = timed([*hosts, *GUESTS], times)

    placed = place(plates, screen=screen_of(fake_ffmpeg, GUESTS))

    assert [bool(each.notes) for each in placed] == [False] * 2 + [True] * 6


def test_the_scene_after_does_not_break_up_a_crowd(fake_ffmpeg: FakeFfmpeg):
    # Five texts all over the picture, gone before the next scene's caption comes up.
    apart: list[Box] = [
        (0.05, 0.10, 0.20, 0.15),
        (0.45, 0.22, 0.60, 0.27),
        (0.75, 0.36, 0.90, 0.41),
        (0.10, 0.52, 0.25, 0.57),
        (0.55, 0.68, 0.70, 0.73),
    ]
    times = [(START, START + 1.2)] * 5 + [(START + 1.4, END)]

    placed = place(timed([*apart, LINE], times), screen=screen_of(fake_ffmpeg, []))

    assert [bool(each.notes) for each in placed] == [True] * 5 + [False]


# シュシュごくサンタ 2026-12-21, 24:01-25:00: a chat, a bubble at a time.
CHAT: list[Box] = [
    (0.087, 0.175, 0.297, 0.244),
    (0.085, 0.365, 0.253, 0.428),
    (0.081, 0.568, 0.447, 0.631),
    (0.085, 0.772, 0.362, 0.833),
]


def test_a_list_read_a_line_at_a_time_is_set_alike(fake_ffmpeg: FakeFfmpeg):
    # The translation of one has left when the next but one comes up, but its text has
    # not: by the translations alone each was set by itself, big or small.
    times = [(START + 9 * n, START + 60) for n in range(len(CHAT))]

    placed = place(timed(CHAT, times), screen=screen_of(fake_ffmpeg, CHAT))

    notes = notes_of(placed)
    assert len(notes) == len(CHAT)
    assert len({note.size for note in notes}) == 1


def test_labels_that_stay_make_no_list_of_what_comes_and_goes(fake_ffmpeg: FakeFfmpeg):
    labels: list[Box] = [(0.05, 0.10, 0.20, 0.15), (0.05, 0.20, 0.20, 0.25)]
    slot: Box = (0.05, 0.30, 0.20, 0.35)
    times = [(0.0, 300.0)] * 2 + [(60.0 * n + 30, 60.0 * n + 35) for n in range(3)]

    placed = place(
        timed([*labels, slot, slot, slot], times), screen=screen_of(fake_ffmpeg, [])
    )

    assert not notes_of(placed)


ROW: Box = (0.085, 0.772, 0.362, 0.833)
COLUMN: Box = (0.40, 0.10, 0.44, 0.60)


@pytest.mark.parametrize("text", [ROW, COLUMN, (0.45, 0.45, 0.55, 0.50)])
@pytest.mark.parametrize(
    "line", ["", "「別再打來了！」", "只要加入我的最愛\n就能一次回顧到目前為止的歷史"]
)
@pytest.mark.parametrize("around", [False, True])
def test_a_translation_is_never_at_the_ends_of_its_text(
    fake_ffmpeg: FakeFfmpeg, text: Box, line: str, *, around: bool
):
    dialogue = [SrtBlock(1, format_timecode_line(START, END), line)] if line else []
    others = blocked(text) if around else []

    (placed,) = place(
        telops(("別再打來了！", [text])),
        screen=screen_of(fake_ffmpeg, [text, *others]),
        dialogue=dialogue,
    )

    own = placed.card.lay(canvas(text))
    for box in map(placed.card.lay, placed.boxes):
        shared = min(box.x1, own.x1) - max(box.x0, own.x0)
        assert shared >= 0.2 * min(box.width, own.width)


def test_a_translation_between_two_texts_does_not_go_after_its_own(
    fake_ffmpeg: FakeFfmpeg,
):
    # Same, 24:47: with a bubble close over it and one close under it, the free place
    # was after it.
    over: Box = (0.059, 0.673, 0.429, 0.733)
    under: Box = (0.071, 0.876, 0.428, 0.937)
    chat = telops(*(("回得不對味，算了", [box]) for box in (over, ROW, under)))

    placed = place(chat, screen=screen_of(fake_ffmpeg, [over, ROW, under]))

    for each, text in zip(placed, map(canvas, (over, ROW, under)), strict=True):
        assert all(box.x0 < text.x1 and text.x0 < box.x1 for box in each.boxes)


@pytest.mark.parametrize(
    ("text", "other"),
    [(ROW, (0.90, 0.05, 0.98, 0.95)), (COLUMN, (0.05, 0.62, 0.95, 0.90))],
)
def test_what_else_is_on_the_card_does_not_turn_a_translation_to_the_ends(
    fake_ffmpeg: FakeFfmpeg, text: Box, other: Box
):
    # The way of the whole card, a big column by a row, put it after the row.
    (item,) = telops(("別再打來了！", [text])).items
    card = TelopSubtitles(items=[item.model_copy(update={"beside": [other]})])

    (placed,) = place(card, screen=screen_of(fake_ffmpeg, [text, other]))

    own, (box,) = canvas(text), placed.boxes
    if text == ROW:
        assert box.y0 >= own.y1 or box.y1 <= own.y0
    else:
        assert box.x0 >= own.x1 or box.x1 <= own.x0


@pytest.mark.parametrize(
    "text",
    [
        (0.01, 0.4, 0.11, 0.45),
        (0.89, 0.4, 0.99, 0.45),
        (0.0, 0.4, 0.05, 0.45),
        (0.4, 0.05, 0.43, 0.12),
    ],
)
def test_a_text_a_crop_cuts_keeps_its_translation_in_the_picture(
    fake_ffmpeg: FakeFfmpeg, text: Box
):
    # Zoomed in by a quarter: only 0.1-0.9 of the picture is seen.
    frame = PictureBox(-240, -135, 2400, 1350)

    (placed,) = place(
        telops(("別再打來了！不要再打", [text])),
        frame,
        screen=screen_of(fake_ffmpeg, [text]),
        clear_covered=True,
    )

    seen = Rect(0, 0, 1920, 1080)
    assert all(box.within(seen) == box for box in placed.boxes)


@pytest.mark.parametrize("turned", [False, True])
def test_a_card_as_high_as_the_picture_gets_a_note_inside_it(
    fake_ffmpeg: FakeFfmpeg, *, turned: bool
):
    # ロンドンハーツ 2026-12-01, 0:27: a list from the top of the picture to its end.
    rows: list[Box] = [(0.12, 0.05 + 0.16 * n, 0.8, 0.17 + 0.16 * n) for n in range(6)]
    if turned:
        # Two columns, by either side of the picture.
        rows = [(0.01, 0.1, 0.07, 0.9), (0.93, 0.1, 0.99, 0.9)]
    card = telops(("①出演數　②電視節目表刊載次數", rows))

    (placed,) = place(card, screen=screen_of(fake_ffmpeg, rows))

    assert placed.notes
    assert all(
        note.box.within(Rect(0, 0, 1920, 1080)) == note.box for note in placed.notes
    )


def test_notes_of_tight_rows_lie_over_the_edge_of_their_own_text(
    fake_ffmpeg: FakeFfmpeg,
):
    table = telops(*((f"第{n}行", [box]) for n, box in enumerate(ROWS)))

    notes = notes_of(place(table, screen=screen_of(fake_ffmpeg, ROWS)))

    assert len(notes) == len(ROWS)
    # One straight line down the left.
    assert len({round(note.box.x0) for note in notes}) == 1
    for n, note in enumerate(notes):
        text = canvas(ROWS[n])
        assert text.y0 < note.box.y0
        room = note.size * 0.075
        letters = Rect(note.box.x0, note.box.y0 + room, note.box.x1, note.box.y1 - room)
        # The last, with room under it, lies over it no more than the margin OCR adds.
        over = letters.overlap(text) / letters.area
        assert (over > 0.2) is (n < len(ROWS) - 1)
        # Its letters hide no other row's text.
        assert not any(
            letters.collides(on_canvas(other, FULL_PICTURE), 0.1)
            for other in ROWS
            if other != ROWS[n]
        )


def test_a_note_is_smaller_than_its_text_but_not_too_small(fake_ffmpeg: FakeFfmpeg):
    small: list[Box] = [(0.1, 0.1 * n, 0.3, 0.1 * n + 0.025) for n in range(1, 7)]
    big: list[Box] = [(0.1, 0.18 * n, 0.5, 0.18 * n + 0.12) for n in range(5)]

    sizes = [
        {
            note.size
            for note in notes_of(place(board, screen=screen_of(fake_ffmpeg, rows)))
        }
        for rows in (small, big)
        for board in [telops(*((f"第{n}行", [box]) for n, box in enumerate(rows)))]
    ]

    assert sizes == [{26}, {34}]


def test_each_line_of_a_name_plate_gets_its_note(fake_ffmpeg: FakeFfmpeg):
    # The same, 39:07: a group's name over a name, three beside each other.
    plates: list[tuple[Box, Box]] = [
        ((0.1 + x, y, 0.22 + x, y + 0.05), (0.1 + x, y + 0.06, 0.24 + x, y + 0.14))
        for y in (0.3, 0.8)
        for x in (0.0, 0.3, 0.6)
    ]
    board = telops(*(("前家族炒飯\n大石", pair) for pair in plates), ja="a / b")
    screen = screen_of(fake_ffmpeg, [box for pair in plates for box in pair])

    for each, pair in zip(place(board, screen=screen), plates, strict=True):
        group, name = each.notes
        assert (group.line, name.line) == ("前家族炒飯", "大石")
        # The group's above it, as the name is right under it; the name's under that.
        assert group.box.y1 < canvas(pair[0]).y0 + 8
        assert name.box.y0 > canvas(pair[1]).y1 - 8


def test_a_slanted_label_is_one_of_the_crowd(fake_ffmpeg: FakeFfmpeg):
    # The same, 37:55: a label along an arrow, whose upright box is over twice as high
    # as the level ones.
    slanted = (0.4, 0.6, 0.474, 0.69)
    level: list[Box] = [(0.1 + 0.16 * n, 0.2, 0.17 + 0.16 * n, 0.235) for n in range(5)]
    board = telops(*(("參加M-1", [box]) for box in (*level, slanted)), ja="M-1出場")

    placed = place(board, screen=screen_of(fake_ffmpeg, [*level, slanted]))

    assert all(each.notes for each in placed)


def test_a_caption_up_with_a_crowd_stays_beside_its_card(fake_ffmpeg: FakeFfmpeg):
    caption: Box = (0.6, 0.02, 0.95, 0.2)
    board = telops(
        *((f"第{n}道菜", [box]) for n, box in enumerate(MENU)), ("大標題", [caption])
    )

    *menu, title = place(board, screen=screen_of(fake_ffmpeg, [*MENU, caption]))

    assert all(each.notes for each in menu)
    assert title.notes == ()


def test_a_column_s_note_is_a_column(fake_ffmpeg: FakeFfmpeg):
    names: list[Box] = [(0.1 + 0.16 * n, 0.3, 0.125 + 0.16 * n, 0.5) for n in range(5)]
    board = telops(*(("第1輪晉級", [box]) for box in names))

    ass = render_telop_ass(board, screen=screen_of(fake_ffmpeg, names))

    assert all("\\frz270" in event for event in events(ass))
    assert all(event.endswith("第１輪晉級") for event in events(ass))


def test_a_note_with_no_room_around_it_is_set_over_its_own_text(
    fake_ffmpeg: FakeFfmpeg,
):
    # Set so tight that the next row is over the lower half of each: none is left out
    # (owner, 2026-12-21), those with no room over the middle of their own text.
    rows: list[Box] = [(0.2, 0.2 + 0.02 * n, 0.6, 0.24 + 0.02 * n) for n in range(6)]
    table = telops(*((f"第{n}行", [box]) for n, box in enumerate(rows)))

    placed = place(table, screen=screen_of(fake_ffmpeg, rows))

    for each, box in zip(placed, rows, strict=True):
        (note,) = notes_of([each])
        assert note.box.overlap(canvas(box)) > 0


def test_a_text_that_stays_is_explained_once_out_of_everybody_s_way(
    fake_ffmpeg: FakeFfmpeg,
):
    # M-1 2026, the eve's programme: a title kept up over the talk for minutes.
    title: Box = (0.2, 0.03, 0.6, 0.09)
    kept = telops(("敗部復活賽誰能晉級？", [title]), end=900.0)
    kept.items[0].returning = True
    caption = telops(("字幕", [(0.3, 0.10, 0.5, 0.15)]))
    caption.items[0].id = 2
    both = TelopSubtitles(items=[*kept.items, *caption.items])
    screen = screen_of(fake_ffmpeg, [title, *caption.items[0].boxes])

    stays, other = place(both, screen=screen)

    assert stays.card.shown.duration == MAX_SHOWN_S
    assert other.rect == place(caption, screen=screen)[0].rect
    assert not stays.rect.overlap(other.rect)


@pytest.mark.parametrize(
    ("letters", "ground", "look"),
    [
        (PURPLE, PINK, (PURPLE, PINK)),
        ((250, 240, 60), BLACK, ((250, 240, 60), BLACK)),
        (WHITE, PURPLE, (WHITE, PURPLE)),
        (RED, BLACK, (RED, WHITE)),
        ((90, 90, 90), BLACK, (WHITE, BLACK)),
        ((40, 40, 44), WHITE, (BLACK, WHITE)),
    ],
    ids=["dark", "light", "white", "red on black", "grey on black", "grey on white"],
)
def test_a_translation_is_in_the_colours_of_its_text(
    letters: Colour,
    ground: Colour,
    look: tuple[Colour, Colour],
):
    strokes = [
        ((0.2 + n * 0.02, 0.2, 0.208 + n * 0.02, 0.3), letters) for n in range(15)
    ]
    frame = still(*strokes, ground=ground)
    found = look_of(frame, (0.2, 0.2, 0.5, 0.3))

    assert (found.letters, found.outline) == look


def test_bold_letters_are_not_taken_for_what_they_are_on():
    # 深夜のダイアン 2026-12, 1:08: of four name plates alike the one with the boldest
    # name was read as lime on black, the others as black.
    plate: Box = (0.18, 0.17, 0.52, 0.33)
    strokes = [((0.2 + n * 0.02, 0.2, 0.213 + n * 0.02, 0.3), BLACK) for n in range(15)]
    frame = still((plate, LIME), *strokes, ground=BLACK)
    found = look_of(frame, (0.2, 0.2, 0.493, 0.3))

    assert (found.letters, found.outline) == (BLACK, LIME)


def test_the_outline_is_the_text_s_own():
    # 相席食堂 2026-12, 26:24: white letters in blue over a dark gym.
    strokes = [0.2 + n * 0.02 for n in range(15)]
    frame = still(
        *(((x - 0.004, 0.19, x + 0.012, 0.31), BLUE) for x in strokes),
        *(((x, 0.2, x + 0.008, 0.3), WHITE) for x in strokes),
        ground=(40, 36, 30),
    )
    found = look_of(frame, (0.2, 0.2, 0.488, 0.3))

    assert (found.letters, found.outline) == (WHITE, BLUE)


def test_the_screen_s_texts_keep_their_own_times():
    stays, late = (0.1, 0.1, 0.4, 0.2), (0.1, 0.5, 0.4, 0.6)
    frames = [
        [
            TextRead(box=stays, text="ずっといる", score=1.0),
            *([TextRead(box=late, text="2.5点", score=1.0)] if n >= 4 else []),
        ]
        for n in range(8)
    ]

    texts = screen_texts(TelopScan(fps=2, frames=frames))

    assert [(t.span.start, t.span.end, t.informs) for t in texts] == [
        (0.0, 4.0, True),
        (2.0, 4.0, True),
    ]


def test_a_text_read_badly_is_kept_as_unsure():
    frames = [
        [
            TextRead(box=(0.1, y, 0.4, y + 0.1), text=text, score=score)
            for y, text, score in (
                (0.1, "読めた", 0.9),
                (0.4, "くっき", 0.6),
                (0.7, "ごみ", 0.3),
            )
        ]
    ] * 4

    texts = screen_texts(TelopScan(fps=2, frames=frames))

    assert [(t.text, t.sure) for t in texts] == [("読めた", True), ("くっき", False)]


def test_two_texts_may_be_level_by_chance():
    above, text = Rect(100, 100, 300, 150), Rect(100, 170, 500, 220)

    assert alignment([text], [above, text]) is Align.MIDDLE
    assert alignment([text], [above, text, Rect(100, 240, 420, 290)]) is Align.LEFT
    # Two rows of one paragraph are not.
    assert alignment([above, text], [above, text]) is Align.LEFT


def test_every_row_of_a_list_is_set_alike():
    # The first five, as wide as each other, do not show a side by themselves.
    widths = (200, 200, 200, 200, 200, 120, 160)
    rows = [
        Rect(100, 100 * n, 100 + width, 100 * n + 50) for n, width in enumerate(widths)
    ]

    assert {alignment([row], rows) for row in rows} == {Align.LEFT}
    assert {alignment([row], rows[:5]) for row in rows[:5]} == {Align.MIDDLE}


def test_a_list_whose_long_rows_are_squeezed_to_its_width_is_flush_left():
    # 芸人総選挙2026 part 1, 34:56: a ranking's right half, as read; four rows
    # were read in one with their rank.
    rows = [
        Rect(1070, 288, 1563, 387),
        Rect(964, 379, 1565, 482),
        Rect(1074, 485, 1558, 572),
        Rect(1071, 580, 1370, 667),
        Rect(1190, 674, 1561, 770),
        Rect(1074, 771, 1364, 860),
        Rect(963, 860, 1568, 958),
        Rect(970, 961, 1565, 1053),
    ]

    assert alignment([rows[2]], rows) is Align.LEFT


def test_results_by_year_are_flush_right():
    # M-1 2026, 38:50, as read; a translation may stand for three of the years.
    starts = (1625, 1686, 1685, 1685, 1625, 1685, 1625, 1685, 1557, 1685, 1625)
    rows = [Rect(x0, 28 + n * 77, 1865, 101 + n * 77) for n, x0 in enumerate(starts)]

    assert {alignment([row], rows) for row in rows} == {Align.RIGHT}
    assert alignment(rows[:3], rows) is Align.RIGHT


def test_a_translation_for_more_rows_than_it_has_lines_is_under_the_last(
    fake_ffmpeg: FakeFfmpeg,
):
    # しくじり先生 2026-12-18, 15:09: a company's name, small over its big logo, which a
    # note over the middle of the three rows hid.
    rows: list[Box] = [
        (0.1, 0.1, 0.4, 0.13),
        (0.2, 0.15, 0.3, 0.18),
        (0.1, 0.2, 0.4, 0.3),
    ]
    sign = telops(("致全體員工\nRemaining life股份有限公司", rows))
    others: list[Box] = [(0.6, 0.2 * n, 0.8, 0.2 * n + 0.05) for n in range(4)]
    board = TelopSubtitles(
        items=[
            *sign.items,
            *(
                item.model_copy(update={"id": item.id + 1})
                for item in telops(*(("字", [box]) for box in others)).items
            ),
        ]
    )

    first, *_ = place(board, screen=screen_of(fake_ffmpeg, [*rows, *others]))

    _, name = first.notes
    # No more over it than the margin OCR adds.
    assert name.box.y0 > canvas(rows[2]).y1 - 8


def test_no_note_of_a_ranking_is_above_its_row(fake_ffmpeg: FakeFfmpeg):
    # 芸人総選挙2026 part 3, 47:40: names with a small group over each, so the next
    # one's group blocks the place under a name, and a note above it read as the last
    # one's.
    names: list[Box] = [(0.1, 0.14 + 0.15 * n, 0.3, 0.2 + 0.15 * n) for n in range(5)]
    groups: list[Box] = [
        (0.14, 0.1 + 0.15 * n, 0.26, 0.14 + 0.15 * n) for n in range(6)
    ]
    board = telops(*((f"第{n}名", [box]) for n, box in enumerate(names)))

    notes = notes_of(place(board, screen=screen_of(fake_ffmpeg, [*names, *groups])))

    assert notes
    for note, name in zip(notes, names, strict=True):
        assert note.box.y0 > canvas(name).y0


def test_a_note_goes_to_the_free_side_of_a_column(fake_ffmpeg: FakeFfmpeg):
    # チャンスの時間 #390, 38:00: a relation chart's plates, a name in a column left of
    # its group's. The name's note lay over it, with the picture free on its left.
    plates = [(0.2 + 0.3 * n, 0.2 + 0.4 * m) for n in range(3) for m in range(2)]
    pairs: list[list[Box]] = [
        [(x, y, x + 0.015, y + 0.15), (x - 0.025, y + 0.02, x - 0.004, y + 0.15)]
        for x, y in plates
    ]
    board = telops(*(("前大自然\nRoger沖繩", pair) for pair in pairs))

    placed = place(board, screen=screen_of(fake_ffmpeg, [b for p in pairs for b in p]))

    for each, (group_box, name_box) in zip(placed, pairs, strict=True):
        group, name = each.notes
        assert group.vertical
        assert group.box.x0 > canvas(group_box).x1 - 8
        assert name.box.x1 < canvas(name_box).x0 + 8


def test_a_letter_by_itself_is_a_text_on_the_picture():
    # M-1 2026 preview 2, 2:50: the big C over the word for group, which the
    # translation of that word hid.
    letter: Box = (0.125, 0.79, 0.16, 0.843)
    reads = [
        TextRead(box=letter, text="C", score=0.9),
        TextRead(box=(0.5, 0.5, 0.55, 0.6), text="松", score=0.9),
    ]

    (text,) = screen_texts(TelopScan(fps=2.0, frames=[reads] * 4))

    assert (text.box, text.informs) == (letter, True)


def test_a_column_s_note_is_a_column_whatever_was_read_with_it(fake_ffmpeg: FakeFfmpeg):
    # チャンスの時間 #390, 38:00: a group's name in a column, grouped with the wide
    # names of the plates beside it, had its note laid under it as a row.
    column: Box = (0.253, 0.64, 0.276, 0.821)
    wide: list[Box] = [(0.154, 0.632, 0.224, 0.725), (0.153, 0.856, 0.224, 0.948)]
    names = [(0.6, 0.1 + 0.15 * n, 0.7, 0.13 + 0.15 * n) for n in range(4)]
    board = telops(("前家族炒飯", [column]), *(("名字", [box]) for box in names))
    board.items[0].beside = wide

    first, *_ = place(board, screen=screen_of(fake_ffmpeg, [column, *wide, *names]))

    (note,) = first.notes
    assert note.vertical


def test_a_translation_is_no_bigger_than_its_small_text(fake_ffmpeg: FakeFfmpeg):
    # 敗者復活戦 2026 C block, 1:25: a corner caption 40 px high, its translation 42.
    corner: Box = (0.08, 0.08, 0.35, 0.117)

    (placed,) = place(
        telops(("觀眾評審投票", [corner])), screen=screen_of(fake_ffmpeg, [corner])
    )

    assert placed.layout.size < canvas(corner).height


def test_a_translation_with_another_text_between_it_and_its_card_moves(
    fake_ffmpeg: FakeFfmpeg,
):
    # 敗者復活戦 2026 C block, 50:47: a banner over a row of the blocks' winners; its
    # translation went under the row, far from the banner.
    banner: Box = (0.07, 0.031, 0.573, 0.085)
    row: list[Box] = [(0.033, 0.111, 0.206, 0.154), (0.235, 0.108, 0.411, 0.155)]
    card = telops(("5位藝人評審投票，選出唯一敗部復活的組合！", [banner]))

    (placed,) = place(card, screen=screen_of(fake_ffmpeg, [banner, *row]))

    box = placed.notes[0].box if placed.notes else placed.rect
    assert box.y0 < canvas(row[0]).y0
