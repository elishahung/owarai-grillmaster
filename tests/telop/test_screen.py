"""Translations placed with every text on the picture known (`screen.py`,
`ground.py`, `plates.py`, `settle.py`), on real boxes."""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from grillmaster.core.srt import SrtBlock
from grillmaster.core.timecode import TimeRange, format_timecode_line
from grillmaster.media.frames import Keyframes
from grillmaster.subtitles.ass import FULL_PICTURE, PictureBox
from grillmaster.telop import screen as screen_module
from grillmaster.telop.align import Align, alignment, is_list
from grillmaster.telop.follow import following
from grillmaster.telop.geometry import Rect, span
from grillmaster.telop.ground import Ground
from grillmaster.telop.placement import Card, Placed, card_of
from grillmaster.telop.plates import ANYWHERE, Entry, rows_for, set_on_plates
from grillmaster.telop.preview import (
    _placement_notes,  # pyright: ignore[reportPrivateUsage]
)
from grillmaster.telop.render import PLATE_STYLE_NAMES, place, render_telop_ass
from grillmaster.telop.scan import TelopScan, TextRead
from grillmaster.telop.screen import (
    PictureLook,
    Screen,
    ScreenText,
    screen_texts,
)
from grillmaster.telop.select import TelopSubtitle, TelopSubtitles
from grillmaster.telop.settle import (
    _boards,  # pyright: ignore[reportPrivateUsage]
    _limit,  # pyright: ignore[reportPrivateUsage]
)
from grillmaster.telop.surface import Surface

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence

    from tests.fakes import FakeFfmpeg

    from grillmaster.telop.ground import Colour
    from grillmaster.telop.scan import Box

BLUE: Colour = (0, 170, 230)
WHITE: Colour = (255, 255, 255)
START, END = 10.0, 16.0


@dataclass(slots=True)
class FlatScreen(Screen):
    """A screen whose texts are all set on a blue plate, but the `bare`, in
    bold, but the `thin`. The `unsure` look white until blue is named."""

    bare: Collection[Box] = field(default_factory=tuple["Box", ...])
    thin: Collection[Box] = field(default_factory=tuple["Box", ...])
    unsure: Collection[Box] = field(default_factory=tuple["Box", ...])

    def ground(
        self, time: float, box: Box, among: Collection[Colour] = ()
    ) -> Ground | None:
        def among_these(boxes: Collection[Box]) -> bool:
            return any(abs(box[1] - each[1]) < 0.02 for each in boxes)

        if among_these(self.unsure) and BLUE not in among:
            return Ground(WHITE, (16, 16, 16), 0.5, sure=False)
        plate = next(iter(among), None) if among_these(self.bare) else BLUE
        if plate is None:
            return None
        return Ground(plate, WHITE, 0.25 if among_these(self.thin) else 0.5)

    def cell_around(self, time: float, text: Box, outer: Box, plate: Colour) -> Box:
        return outer

    def letters_around(self, time: float, text: Box, outer: Box, plate: Colour) -> Box:
        return text

    @property
    def keyframes(self) -> Keyframes:
        return Keyframes([n * 2.0 for n in range(30)], 60.0, (1, 1), b"")

    def where(self, time: float, box: Box, colour: Colour) -> list[bool]:
        there = any(
            text.span.start <= time < text.span.end
            and Rect(*text.box).overlap(Rect(*box)) > 0
            for text in self.texts
        )
        return [True, not there]

    def on_strip(
        self, time: float, text: Box, outer: Box, plate: Colour, *, vertical: bool
    ) -> bool:
        return True

    def fill(self, time: float, box: Box, ground: Ground) -> list[tuple[Box, Colour]]:
        return [(self.seen(box), ground.plate)]


def colours(ground: Ground | None) -> tuple[Colour, Colour] | None:
    return None if ground is None else (ground.plate, ground.ink)


def flat_screen(
    fake_ffmpeg: FakeFfmpeg,
    boxes: Sequence[Box],
    *,
    moving: Collection[Box] = (),
    bare: Collection[Box] = (),
    thin: Collection[Box] = (),
    unsure: Collection[Box] = (),
) -> FlatScreen:
    return FlatScreen(
        [
            ScreenText(
                TimeRange(START, END),
                box,
                "ほか",
                steady=box not in moving,
            )
            for box in boxes
        ],
        fake_ffmpeg,
        Path("video.mp4"),
        bare=bare,
        thin=thin,
        unsure=unsure,
    )


def telops(*cards: tuple[str, Sequence[Box]], ja: str = "ja") -> TelopSubtitles:
    return TelopSubtitles(
        items=[
            TelopSubtitle(
                id=n, start=START, end=END, ja=ja, zh=zh, boxes=list(boxes), beside=[]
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


def letter_sizes(drawn: list[str]) -> list[int]:
    return [int(size) for size in re.findall(r"\\fs(\d+)", "".join(drawn))]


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
    # The boxes are all under the texts: those of tight rows overlap.
    assert all("\\1c&HE6AA00&\\p1}m " in box for box in drawn[:5])
    assert [text.rpartition("}")[2] for text in drawn[5:]] == [
        "錄廣播節目",
        "NHK錄影",
        "朝日電視台錄影①（單人）",
        "朝日電視台錄影②（單人）",
        "工作人員",
    ]
    # On the block itself, in white on the dark blue.
    assert drawn[5].startswith("{\\an5\\pos(492,308)\\fs70\\1c&HFFFFFF&}")


def test_off_a_board_translations_that_hide_nothing_keep_their_spots(
    fake_ffmpeg: FakeFfmpeg,
):
    # Two in a column and one off it are no list yet.
    some = (SCHEDULE.items[n] for n in (0, 1, 4))
    few = telops(*((item.zh, item.boxes) for item in some))

    ass = render_telop_ass(few, screen=flat_screen(fake_ffmpeg, BLOCKS))

    assert ass == render_telop_ass(few)


def test_a_name_over_the_picture_takes_the_plate_of_its_card(
    fake_ffmpeg: FakeFfmpeg,
):
    # 有吉クイズ 2026-01-11, 1:15: six people's plates, the group's name on the
    # photo above each; beside them the translations covered the faces below.
    people = telops(
        *(
            (
                "團名\n名字（35歲）",
                [(x, 0.36, x + 0.08, 0.39), (x, 0.40, x + 0.12, 0.45)],
            )
            for x in (0.05, 0.20, 0.35, 0.50, 0.65, 0.80)
        )
    )
    boxes = [box for item in people.items for box in item.boxes]
    screen = flat_screen(fake_ffmpeg, boxes, bare=boxes[::2])

    drawn = events(render_telop_ass(people, screen=screen))

    assert len(drawn) == 4 * len(people.items)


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


def test_a_row_unsure_of_its_plate_is_read_again_among_its_board_s(
    fake_ffmpeg: FakeFfmpeg,
):
    sure = flat_screen(fake_ffmpeg, [*BLOCKS, *TRAVEL])
    unsure = flat_screen(fake_ffmpeg, [*BLOCKS, *TRAVEL], unsure=[ASAHI_1])

    assert render_telop_ass(SCHEDULE, screen=unsure) == render_telop_ass(
        SCHEDULE, screen=sure
    )


# かまいたちの知らんけど 2026-12-19, 24:34: the rounds down the side of a score
# table.
ROUNDS: tuple[Box, ...] = tuple(
    (0.055, 0.265 + 0.137 * n, 0.24, 0.365 + 0.137 * n) for n in range(4)
)


def test_a_few_texts_in_one_column_are_a_board(fake_ffmpeg: FakeFfmpeg):
    rounds = telops(*((f"第{n}關", [box]) for n, box in enumerate(ROUNDS, 1)))

    drawn = events(render_telop_ass(rounds, screen=flat_screen(fake_ffmpeg, ROUNDS)))

    assert len(drawn) == 2 * len(ROUNDS)


def test_what_is_set_alike_is_a_list():
    column = [Rect(100, 100 * n, 300 + 40 * n, 100 * n + 50) for n in range(3)]
    row = [Rect(400 * n, 100, 400 * n + 200, 150) for n in range(3)]
    captions = [
        Rect(100, 100, 900, 160),
        Rect(400, 500, 700, 540),
        Rect(0, 900, 90, 990),
    ]

    assert is_list(column)
    assert is_list(row)
    assert not is_list(captions)
    assert not is_list(row[:2])


def timed(*spans: tuple[float, float, Box, str]) -> list[ScreenText]:
    return [
        ScreenText(TimeRange(start, end), box, text, steady=True)
        for start, end, box, text in spans
    ]


def shown_at(placed: Sequence[Placed], zh: str) -> list[tuple[float, float]]:
    return [
        (each.card.item.start, each.card.item.end)
        for each in placed
        if each.card.item.zh == zh and each.plates
    ]


def test_plates_follow_their_text_and_come_back_with_it(fake_ffmpeg: FakeFfmpeg):
    # かまいたちの知らんけど 2026-12-19, 8:37-14:51: the headings of one table,
    # translated only on the board that left with them.
    heads = [(0.15 + 0.14 * n, 0.64, 0.25 + 0.14 * n, 0.69) for n in range(5)]
    subtitles = telops(*((f"第{n}位", [box]) for n, box in enumerate(heads)))
    texts = timed(
        *((4.0, 8.0, box, "ja") for box in heads),
        # The last one stays a second longer than its card.
        *((START - 0.15, END + 0.15, box, "ja") for box in heads[:4]),
        (START - 0.15, END + 1.15, heads[4], "ja"),
        *((20.0, 24.0, box, "other") for box in heads),
    )
    screen = replace(flat_screen(fake_ffmpeg, []), texts=texts)

    placed = place(subtitles, screen=screen)

    assert shown_at(placed, "第0位") == [(4.15, 7.85), (START, END)]
    assert shown_at(placed, "第4位") == [(4.15, 7.85), (START, END + 1)]
    # Read in two goes with a gap, it stays up through both.
    gap = timed(
        (START - 2.15, START + 2, heads[0], "ja"),
        (START + 4, END + 2.15, heads[0], "ja"),
    )
    screen.texts = [*texts[1:], *gap]
    assert shown_at(place(subtitles, screen=screen), "第0位")[0] == (START - 2, END + 2)
    assert len(place(subtitles, screen=screen, follow=False)) == len(heads)


def test_a_text_translated_in_another_box_is_not_translated_twice(
    fake_ffmpeg: FakeFfmpeg,
):
    # 芸人総選挙2026 part 3, 45:08: a name read with the photo beside it.
    heads = [(0.15 + 0.14 * n, 0.64, 0.25 + 0.14 * n, 0.69) for n in range(5)]
    subtitles = telops(*((f"第{n}位", [box]) for n, box in enumerate(heads)))
    wider = (0.11, 0.64, 0.25, 0.69)
    subtitles.items.append(
        subtitles.items[0].model_copy(
            update={"id": 9, "start": 30.0, "end": 36.0, "boxes": [wider]}
        )
    )
    texts = timed(
        *((START, END, box, "ja") for box in heads),
        (30.0, 36.0, heads[0], "ja"),
        (30.0, 36.0, wider, "ja"),
    )
    screen = replace(flat_screen(fake_ffmpeg, []), texts=texts)

    assert len(place(subtitles, screen=screen)) == len(subtitles.items)


def test_a_text_read_with_small_kana_or_big_is_one_text(fake_ffmpeg: FakeFfmpeg):
    # かまいたちの知らんけど 2026-12-19, 25:17: 炙って, read 炙つて for two seconds.
    heads = [(0.15 + 0.14 * n, 0.64, 0.25 + 0.14 * n, 0.69) for n in range(5)]
    subtitles = telops(
        *((f"第{n}位", [box]) for n, box in enumerate(heads)), ja="炙って"
    )
    texts = timed(
        *((START, END, box, "炙って") for box in heads),
        *((END, END + 4, box, "炙つて") for box in heads),
    )
    screen = replace(flat_screen(fake_ffmpeg, []), texts=texts)

    placed = place(subtitles, screen=screen)

    assert shown_at(placed, "第0位") == [(START, END + 3.85)]


def test_a_text_that_stays_is_drawn_over_itself_or_not_at_all(fake_ffmpeg: FakeFfmpeg):
    # The same, 19:12: a dish's name up for two minutes. Beside it a translation
    # would be in the way that long.
    dish: Box = (0.03, 0.89, 0.23, 0.94)
    subtitles = telops(("厚切牛肚", [dish]))
    subtitles.items[0].returning = True

    (over,) = place(subtitles, screen=flat_screen(fake_ffmpeg, [dish]))
    (out,) = place(subtitles, screen=flat_screen(fake_ffmpeg, [dish], bare=[dish]))

    assert over.plates
    assert out.left_out


def test_a_text_drawn_over_itself_keeps_nothing_off_the_place_beside_it(
    fake_ffmpeg: FakeFfmpeg,
):
    name: Box = (0.40, 0.40, 0.60, 0.45)
    caption: Box = (0.40, 0.55, 0.60, 0.60)
    alone = telops(("字幕", [caption]))
    both = telops(("隊名", [name]), ("字幕", [caption]))
    both.items[0].returning = True
    # Off a plate it is not drawn at all.
    screen = flat_screen(fake_ffmpeg, [name, caption], bare=[name, caption])

    (_, beside) = place(both, screen=screen)
    (free,) = place(alone, screen=screen)

    assert beside.rect == free.rect


def test_a_translation_settled_on_plates_is_drawn_whatever_is_seen_later(
    fake_ffmpeg: FakeFfmpeg, monkeypatch: pytest.MonkeyPatch
):
    heads = [(0.15 + 0.14 * n, 0.64, 0.25 + 0.14 * n, 0.69) for n in range(5)]
    subtitles = telops(*((f"第{n}位", [box]) for n, box in enumerate(heads)))
    screen = flat_screen(fake_ffmpeg, heads)
    placed = place(subtitles, screen=screen, follow=False)
    assert all(each.plates for each in placed)
    monkeypatch.setattr(Surface, "over", lambda *_: None)

    followed = following(placed, screen, FULL_PICTURE)

    assert [each.plates for each in followed] == [each.plates for each in placed]


def test_a_row_read_after_the_rest_of_its_table_goes_with_it(fake_ffmpeg: FakeFfmpeg):
    # M-1グランプリ2025, 43:54: 3回戦, read four seconds late among eight 2回戦.
    rows = [(0.139, 0.351 + n * 0.067, 0.226, 0.410 + n * 0.067) for n in range(7)]
    subtitles = telops(*((f"第{n}輪", [box]) for n, box in enumerate(rows)))
    late = subtitles.items[1]
    late.start = START + 4
    spans = [(START + 4 * (n == 1), END, box, "ja") for n, box in enumerate(rows)]
    screen = replace(flat_screen(fake_ffmpeg, []), texts=timed(*spans))

    placed = place(subtitles, screen=screen)

    assert all(each.plates for each in placed)


def test_a_column_is_set_on_its_strip(fake_ffmpeg: FakeFfmpeg):
    # M-1グランプリ2025, 7:47: the finalists' names on strips side by side.
    strips = [(0.045 + 0.058 * n, 0.79, 0.075 + 0.058 * n, 0.95) for n in range(6)]
    subtitles = telops(*((f"第{n}組「Evers」", [box]) for n, box in enumerate(strips)))

    screen = flat_screen(fake_ffmpeg, strips)

    placed = place(subtitles, screen=screen)
    drawn = events(render_telop_ass(subtitles, screen=screen))

    for each, (x0, y0, x1, y1) in zip(placed, strips, strict=True):
        (plate,) = each.plates or []
        assert plate.vertical
        text = Rect(x0 * 1920, y0 * 1080, x1 * 1920, y1 * 1080).grown(-4)
        assert span([plate.box, text]) == plate.box
    assert "\\fn@Noto Sans CJK TC\\frz270" in drawn[-1]
    assert drawn[-1].endswith("第5組﹁Evers﹂")


def test_a_plate_does_not_cut_into_a_name_left_as_it_is(fake_ffmpeg: FakeFfmpeg):
    # チャンスの時間 #390, 37:55: the group's column is translated, the name's, read
    # in a box that runs into it, reads right as it is.
    columns: list[tuple[Box, Box]] = [
        (
            (x0 / 1920, 57 / 1080, (x0 + 29) / 1920, 146 / 1080),
            ((x0 - 23) / 1920, 77 / 1080, (x0 + 8) / 1920, 177 / 1080),
        )
        for x0 in range(276, 1800, 300)
    ]
    board = telops(*(("前大仰天", [group]) for group, _ in columns), ja="元大仰天")
    for item, (_, name) in zip(board.items, columns, strict=True):
        item.beside = [name]
    screen = flat_screen(fake_ffmpeg, [box for pair in columns for box in pair])

    placed = place(board, screen=screen)

    for each, (group, _) in zip(placed, columns, strict=True):
        (plate,) = each.plates or []
        # Halfway between the two boxes; the name's letters end there.
        assert plate.box.x0 == pytest.approx(group[0] * 1920 + 4)


def test_a_text_is_covered_to_its_ends_whatever_runs_into_them():
    # The same, 54:50: the box around a slanted label runs into the end of a column.
    name = Rect(100, 50, 300, 90)

    assert _limit(name, [Rect(290, 0, 400, 140)]) == ANYWHERE
    assert _limit(name, [Rect(310, 40, 400, 100)]).x1 == 310
    assert _limit(name, [Rect(310, 100, 400, 140)]) == ANYWHERE
    assert _limit(name, [Rect(90, 84, 310, 130)]).y1 == 87


def test_a_small_text_between_two_rows_keeps_room_for_its_letters():
    row = Rect(100, 500, 400, 528)
    above, below = Rect(100, 476, 400, 504), Rect(100, 524, 400, 552)

    assert _limit(row, [above]).y0 == 502
    assert _limit(row, [above, below]) == ANYWHERE


def test_one_translation_over_a_row_and_a_column_is_told_to_the_selector(
    fake_ffmpeg: FakeFfmpeg,
):
    # The same, 39:07: a stamp with a round (a row) over its result (a column).
    stamps: list[list[Box]] = [
        [(x0, 0.08, x0 + 0.075, 0.14), (x0 + 0.01, 0.15, x0 + 0.065, 0.32)]
        for x0 in (0.01, 0.2, 0.4, 0.6, 0.8)
    ]
    board = telops(*(("第1輪晉級", boxes) for boxes in stamps), ja="1回戦 / 通過")
    screen = flat_screen(fake_ffmpeg, [box for boxes in stamps for box in boxes])

    notes = _placement_notes(place(board, screen=screen, follow=False))

    assert sum("a row and a column" in note for note in notes) == len(stamps)


def test_a_column_s_letters_are_not_held_against_its_length(
    fake_ffmpeg: FakeFfmpeg,
):
    strips = [(0.045 + 0.058 * n, 0.79, 0.055 + 0.058 * n, 0.95) for n in range(6)]
    subtitles = telops(*((f"第{n}組", [box]) for n, box in enumerate(strips)))

    placed = place(subtitles, screen=flat_screen(fake_ffmpeg, strips), follow=False)

    assert all(plate.font_size < 32 for each in placed for plate in each.plates or [])
    assert _placement_notes(placed) == []


@pytest.mark.parametrize("comes_back", [True, False])
def test_a_text_that_comes_back_is_set_over_itself(
    fake_ffmpeg: FakeFfmpeg, comes_back: bool
):
    # The same, 17:39: a dish's name in the corner, beside which nothing is
    # hidden; up for minutes, translated once.
    dish: Box = (0.03, 0.89, 0.23, 0.94)
    texts = timed((START, END, dish, "ja"), (30.0, 40.0, dish, "ja"))
    screen = replace(
        flat_screen(fake_ffmpeg, []), texts=texts if comes_back else texts[:1]
    )

    placed = place(telops(("鹽蔥牛舌", [dish])), screen=screen)

    assert [bool(each.plates) for each in placed] == [True] * 2 * comes_back or [False]


def test_a_big_text_that_comes_back_needs_a_strip_of_its_own(
    monkeypatch: pytest.MonkeyPatch, fake_ffmpeg: FakeFfmpeg
):
    # チャンスの時間, 見取り図じゃん: captions and lyrics set on the picture.
    text: Box = (0.2, 0.4, 0.5, 0.5)
    outer: Box = (0.1, 0.3, 0.6, 0.6)
    strip = still(((0.15, 0.38, 0.55, 0.52), BLUE), ground=[(90, 80, 70)])
    wall = still(ground=[BLUE])

    assert screen_over(monkeypatch, fake_ffmpeg, strip).on_strip(
        1.0, text, outer, BLUE, vertical=False
    )
    assert not screen_over(monkeypatch, fake_ffmpeg, wall).on_strip(
        1.0, text, outer, BLUE, vertical=False
    )


def test_a_translation_beside_a_text_a_plate_covers_is_left_out(
    fake_ffmpeg: FakeFfmpeg,
):
    heads = [(0.15 + 0.14 * n, 0.64, 0.25 + 0.14 * n, 0.69) for n in range(5)]
    subtitles = telops(*((f"第{n}位", [box]) for n, box in enumerate(heads)))
    again = subtitles.items[2].model_copy(
        update={"id": 9, "start": 30.0, "end": 36.0, "ja": "ja?"}
    )
    subtitles.items.append(again)
    texts = timed(
        *((START, END, box, "ja") for box in heads),
        *((29.0, 37.0, box, "ja") for box in heads),
    )
    screen = replace(flat_screen(fake_ffmpeg, []), texts=texts)

    placed = place(subtitles, screen=screen)

    assert len(placed) == 2 * len(heads)
    assert all(each.plates for each in placed)

    # Covered for a moment only, it is still needed for the rest of its time.
    (late,) = timed((35.4, 40.0, heads[2], "ja"))
    screen.texts = [*texts[:5], *texts[5:7], late, *texts[8:]]
    assert any(not each.plates for each in place(subtitles, screen=screen))


def test_with_no_clean_spot_a_translation_hides_what_little_it_can(
    fake_ffmpeg: FakeFfmpeg,
):
    # かまいたちの知らんけど 2026-12-19, 14:47, without plates: a scrap of a board
    # held behind 嶋佐の予想, in its card, sent the translation onto the price.
    heading: Box = (0.548, 0.642, 0.655, 0.692)
    scrap: Box = (0.631, 0.614, 0.661, 0.643)
    price: Box = (0.576, 0.699, 0.658, 0.764)
    left: Box = (0.414, 0.642, 0.540, 0.692)
    right: Box = (0.663, 0.642, 0.807, 0.692)
    card = telops(("嶋佐的預測", [heading]))
    card.items[0].beside = [scrap]
    screen = replace(
        flat_screen(fake_ffmpeg, [heading, scrap, price, left, right]), plates=False
    )

    (blind,) = place(card)
    (placed,) = place(card, screen=screen)

    assert blind.rect.y0 > blind.card.own[0].y1
    assert placed.rect.y1 < placed.card.own[0].y0


def test_a_translation_keeps_off_a_date(fake_ffmpeg: FakeFfmpeg):
    # M-1グランプリ2025, 4:19: the round above its dates, which need no translation.
    stage: Box = (0.435, 0.437, 0.566, 0.500)
    dates: Box = (0.397, 0.509, 0.604, 0.564)
    texts = timed((START, END, stage, "1回戦"), (START, END, dates, "8/1-10/5"))
    screen = replace(flat_screen(fake_ffmpeg, [], bare=[stage]), texts=texts)

    (placed,) = place(telops(("第1輪", [stage])), screen=screen)

    assert placed.rect.y1 <= stage[1] * 1080


def test_without_plates_every_translation_is_beside_its_text(fake_ffmpeg: FakeFfmpeg):
    screen = flat_screen(fake_ffmpeg, [*BLOCKS, *TRAVEL])

    placed = place(SCHEDULE, screen=replace(screen, plates=False))

    assert len(placed) == len(SCHEDULE.items)
    assert not any(each.plates for each in placed)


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


def test_a_board_translated_row_by_row_goes_on_its_plates(fake_ffmpeg: FakeFfmpeg):
    # 88-77 part 398, 4:36: every name of the ranking translated hides nothing
    # untranslated, but neither the rows nor the columns leave room beside one.
    rows = [(y / 1000, (y + 60) / 1000) for y in range(145, 700, 80)]
    names: list[Box] = [(0.07, top, 0.22, bottom) for top, bottom in rows]
    ranks: list[Box] = [(0.01, top, 0.06, bottom) for top, bottom in rows]
    scores: list[Box] = [(0.23, top, 0.30, bottom) for top, bottom in rows]
    ranking = telops(*((f"第{n}位藝人", [row]) for n, row in enumerate(names, 1)))
    screen = flat_screen(fake_ffmpeg, [*names, *ranks, *scores])
    screen.texts = [
        replace(text, text="ほか" if text.box in names else "ja")
        for text in screen.texts
    ]

    drawn = events(render_telop_ass(ranking, screen=screen))

    assert len(drawn) == 2 * len(names)


def test_a_caption_up_with_a_board_is_not_part_of_it(fake_ffmpeg: FakeFfmpeg):
    caption: Box = (0.45, 0.72, 0.95, 0.92)
    both = telops(
        *((item.zh, item.boxes) for item in SCHEDULE.items if item.zh != "工作人員"),
        ("用假節目的會議把人叫來", [caption]),
    )
    screen = flat_screen(fake_ffmpeg, [*BLOCKS[:4], caption, *TRAVEL])

    drawn = events(render_telop_ass(both, screen=screen))

    (beside,) = [text for text in drawn if text.startswith(("{\\an2", "{\\an8"))]
    assert beside.endswith("用假節目的會議把人叫來")


def test_rows_whose_boxes_run_into_each_other_still_take_plates(
    fake_ffmpeg: FakeFfmpeg,
):
    # 88-77 part 398, 7:05: a news list, each box read a fifth into the next.
    rows: list[Box] = [
        (0.04, 0.2 + n * 0.046, 0.46, 0.258 + n * 0.046) for n in range(6)
    ]
    news = telops(*((f"第{n}則藝人界新聞", [row]) for n, row in enumerate(rows, 1)))

    drawn = events(render_telop_ass(news, screen=flat_screen(fake_ffmpeg, rows)))

    assert len(drawn) == 2 * len(rows)


def test_a_row_read_twice_does_not_get_two_plates_on_each_other(
    fake_ffmpeg: FakeFfmpeg,
):
    # 芸人総選挙2026 part 1, 34:56: 12吉村 read inside 崇(平成ノブシコブシ).
    rows: list[Box] = [(0.50, 0.2 + n * 0.1, 0.81, 0.29 + n * 0.1) for n in range(6)]
    twice: Box = (0.507, 0.205, 0.568, 0.28)
    ranking = telops(
        *((f"第{n}位", [row]) for n, row in enumerate(rows, 1)), ("吉村", [twice])
    )

    drawn = events(
        render_telop_ass(ranking, screen=flat_screen(fake_ffmpeg, [*rows, twice]))
    )

    # The fuller reading keeps its plate; the other is not drawn on it.
    assert sum("\\p1}" in event for event in drawn) == len(rows)
    assert not any("\\fs" in event and event.endswith("吉村") for event in drawn)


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
    cards = [card_at(start, n) for start in (0.0, 1.4, 2.8) for n in range(5)]

    first, second = _boards(cards, FULL_PICTURE)

    assert first == (list(range(10)), [])
    assert second == (list(range(10, 15)), [])


def card_at(start: float, n: int) -> Card:
    card = card_of(
        TelopSubtitle(
            id=n, start=start, end=start + 8, ja="ja", zh="字", boxes=[LINE], beside=[]
        ),
        FULL_PICTURE,
    )
    assert card is not None
    return card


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
    view = Rect(0, 0, 1920, 1080)
    paired = rows_for(lines, own)
    if paired is None:
        return []
    entries = [
        Entry(
            line,
            span([rect for row in rows for rect in row]),
            rows=len(rows),
            height=min(rect.height for row in rows for rect in row),
            ground=Ground(BLUE, WHITE, 0.5),
            cell=view,
        )
        for line, rows in zip(lines, paired, strict=True)
    ]
    plates = set_on_plates(entries, texts=[], view=view)
    assert isinstance(plates, list)
    return [(plate.box, plate.rows) for plate in plates]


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


def test_a_paragraph_with_a_short_last_line_is_one_entry():
    # ブクロ連載 2026-10-31, 19:44: a chat bubble of two lines.
    first, last = Rect(150, 410, 700, 445), Rect(152, 455, 260, 490)

    ((box, _),) = on_plates(["不好意思，我去針灸，現在剛結束！"], [first, last])

    assert box.x1 >= first.x1
    # Set elsewhere than at the start of the line it is something else.
    answer = Rect(590, 455, 700, 490)
    assert on_plates(["不好意思"], [first, answer]) == []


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

    assert [(t.span.start, t.span.end, t.informs, t.steady) for t in texts] == [
        (0.0, 4.0, True, False),
        (0.0, 4.0, True, True),
        (0.0, 4.0, True, True),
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


def screen_over(
    monkeypatch: pytest.MonkeyPatch, fake_ffmpeg: FakeFfmpeg, frame: bytes
) -> Screen:
    """A screen over a video of one `frame`."""
    monkeypatch.setattr(screen_module, "read_frame", lambda *_, **__: frame)
    return Screen([], fake_ffmpeg, Path("video.mp4"))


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


@pytest.mark.parametrize(
    ("strip", "above"),
    [((230, 230, 232), (30, 60, 160)), ((40, 170, 240), (12, 12, 12))],
    ids=["a frame around the strip", "the next row's strokes"],
)
def test_a_text_as_high_as_its_strip_shows_the_strip_beside_it(
    monkeypatch: pytest.MonkeyPatch,
    fake_ffmpeg: FakeFfmpeg,
    strip: Colour,
    above: Colour,
):
    frame = still(
        ((0.1, 0.2, 0.6, 0.3), strip),
        ((0.1, 0.18, 0.6, 0.2), above),
        ((0.1, 0.3, 0.6, 0.32), above),
        *(
            ((0.2 + n * 0.02, 0.2, 0.213 + n * 0.02, 0.3), (12, 12, 12))
            for n in range(15)
        ),
        ground=[(0, 120, 0)],
    )
    screen = screen_over(monkeypatch, fake_ffmpeg, frame)

    # Black text is no colour of its own: it takes the black that reads here.
    assert colours(screen.ground(1.0, (0.2, 0.2, 0.5, 0.3))) == (strip, (16, 16, 16))


@pytest.mark.parametrize(
    ("core", "ink"),
    [((250, 250, 250), WHITE), ((215, 154, 198), (215, 154, 198))],
    ids=["white letters blurred into their plate", "pale pink letters"],
)
def test_thin_letters_have_the_colour_they_are_not_blurred_to(
    monkeypatch: pytest.MonkeyPatch, fake_ffmpeg: FakeFfmpeg, core: Colour, ink: Colour
):
    # チャンスの時間 #390, 37:55: a small serif name, pale pink on purple.
    plate = (143, 52, 120)
    frame = still(
        *(
            ((0.2 + n * 0.02, 0.2, 0.208 + n * 0.02, 0.3), (215, 154, 198))
            for n in range(15)
        ),
        *(((0.203 + n * 0.02, 0.2, 0.205 + n * 0.02, 0.3), core) for n in range(15)),
        ground=[plate],
    )
    screen = screen_over(monkeypatch, fake_ffmpeg, frame)

    assert colours(screen.ground(1.0, (0.2, 0.2, 0.5, 0.3))) == (plate, ink)


def test_a_table_s_cell_is_not_the_colour_of_its_lines(
    monkeypatch: pytest.MonkeyPatch, fake_ffmpeg: FakeFfmpeg
):
    # ロンドンハーツ 2026-12-01, 16:43: the box read for さや香 新山 reaches from
    # one black line of the table to the next, so both its sides are black.
    line, paper = (12, 12, 12), (250, 250, 250)
    cell: Box = (0.2, 0.2, 0.32, 0.26)
    frame = still(
        ((0.1, 0.1, 0.5, 0.4), paper),
        ((0.195, 0.1, 0.2, 0.4), line),
        ((0.32, 0.1, 0.325, 0.4), line),
        *(((0.201 + n * 0.015, 0.21, 0.206 + n * 0.015, 0.25), line) for n in range(8)),
        ground=[(0, 120, 0)],
    )
    screen = screen_over(monkeypatch, fake_ffmpeg, frame)

    assert colours(screen.ground(1.0, cell)) == (paper, (16, 16, 16))
    # A box off the picture has nothing to read, one over all of it no
    # surroundings; one that reaches past both sides (a package enlarges the
    # picture) is read as far as it is seen.
    assert screen.ground(1.0, (1.1, 0.2, 1.2, 0.26)) is None
    assert screen.ground(1.0, (-0.1, -0.1, 1.1, 1.1)) is None
    assert colours(screen.ground(1.0, (-0.01, 0.6, 1.01, 0.7))) == ((0, 120, 0), WHITE)


def test_a_plate_stops_at_the_lines_around_its_cell(
    monkeypatch: pytest.MonkeyPatch, fake_ffmpeg: FakeFfmpeg
):
    # ロンドンハーツ 2026-12-01, 16:43: the plates wiped out the table's lines.
    line, paper = (12, 12, 12), (250, 250, 250)
    table = [((x, 0.1, x + 0.003, 0.4), line) for x in (0.195, 0.325)]
    strokes = [((0.21 + n * 0.02, 0.21, 0.22 + n * 0.02, 0.25), line) for n in range(5)]
    frame = still(((0.1, 0.1, 0.5, 0.4), paper), *table, *strokes, ground=[(0, 120, 0)])
    screen = screen_over(monkeypatch, fake_ffmpeg, frame)
    text, outer = (0.2, 0.2, 0.32, 0.26), (0.19, 0.19, 0.33, 0.27)

    x0, y0, x1, y1 = screen.cell_around(1.0, text, outer, paper)

    assert x0 == pytest.approx(0.198, abs=0.002)
    assert x1 == pytest.approx(0.325, abs=0.002)
    # Nothing to stop at above and below.
    assert (y0, y1) == (0.19, 0.27)


def test_a_plate_covers_the_outline_of_the_text_it_stands_for(
    monkeypatch: pytest.MonkeyPatch, fake_ffmpeg: FakeFfmpeg
):
    # 耳の穴かっぽじって聞け 2026-12-07, 12:56: a white outline round the whole
    # line on black, no plate between it and the strokes.
    frame = still(
        ((0.2, 0.2, 0.5, 0.3), WHITE),
        ((0.21, 0.22, 0.49, 0.28), (250, 250, 0)),
        ground=[(16, 16, 2)],
    )
    screen = screen_over(monkeypatch, fake_ffmpeg, frame)
    outer = (0.19, 0.19, 0.51, 0.31)

    assert screen.cell_around(1.0, (0.2, 0.2, 0.5, 0.3), outer, (16, 16, 2)) == outer


def test_a_plate_stops_where_its_chip_ends(
    monkeypatch: pytest.MonkeyPatch, fake_ffmpeg: FakeFfmpeg
):
    # 見取り図じゃん 2026-11-12, 20:37: the box read for 75点 reaches past the
    # white box it is on, over the dark strip.
    frame = still(((0.2, 0.2, 0.5, 0.3), WHITE), *STROKES, ground=[(20, 20, 60)])
    screen = screen_over(monkeypatch, fake_ffmpeg, frame)
    text, outer = (0.21, 0.21, 0.49, 0.312), (0.19, 0.19, 0.51, 0.33)

    assert screen.cell_around(1.0, text, outer, WHITE)[3] == pytest.approx(
        0.3, abs=0.002
    )
    # A colour that is nowhere says nothing.
    assert screen.cell_around(1.0, text, outer, (0, 200, 0)) == outer


def test_a_box_as_wide_as_its_chip_is_set_on_the_chip(
    monkeypatch: pytest.MonkeyPatch, fake_ffmpeg: FakeFfmpeg
):
    # 見取り図じゃん 2026-11-12, 20:37: 記録なし, green on white in a green glow;
    # the box ends on the blurred edges of the white.
    green = (20, 140, 10)
    frame = still(
        ((0.2, 0.2, 0.5, 0.3), (130, 170, 120)),
        ((0.2015, 0.2, 0.4985, 0.3), WHITE),
        *(((0.205 + n * 0.02, 0.21, 0.219 + n * 0.02, 0.29), green) for n in range(14)),
        ground=[(18, 86, 9)],
    )
    screen = screen_over(monkeypatch, fake_ffmpeg, frame)

    assert colours(screen.ground(1.0, (0.2, 0.2, 0.5, 0.3))) == (WHITE, green)


def test_a_box_wider_than_its_chip_is_on_the_chip_its_neighbours_know(
    monkeypatch: pytest.MonkeyPatch, fake_ffmpeg: FakeFfmpeg
):
    # かまいたちの知らんけど 2026-12-19, 14:47: 屋敷の予想, white on a black tab,
    # read into the white frame around it.
    black = (0, 0, 0)
    frame = still(
        ((0.15, 0.15, 0.55, 0.35), WHITE),
        ((0.2021, 0.2, 0.4979, 0.3), black),
        *(((0.215 + n * 0.03, 0.22, 0.225 + n * 0.03, 0.28), WHITE) for n in range(9)),
        ground=[(90, 80, 70)],
    )
    screen = screen_over(monkeypatch, fake_ffmpeg, frame)
    box: Box = (0.2, 0.2, 0.5, 0.3)

    alone = screen.ground(1.0, box)
    assert alone is not None
    assert (alone.plate, alone.sure) == (black, False)
    # A neighbour that shows less than the frame does is not taken up.
    assert colours(screen.ground(1.0, box, [(200, 0, 0)])) == colours(alone)
    assert colours(screen.ground(1.0, box, [(200, 0, 0), black])) == (black, WHITE)


def test_a_text_that_fills_its_chip_is_on_the_chip(
    monkeypatch: pytest.MonkeyPatch, fake_ffmpeg: FakeFfmpeg
):
    # かまいたちの知らんけど 2026-12-19, 17:39: 牛ハラミ(タレ・塩ダレ), thin white
    # letters from one end of a teal strip to the other.
    teal = (16, 153, 152)
    box: Box = (0.2, 0.2, 0.5, 0.3)
    frame = still(
        (box, teal),
        *(
            ((0.2 + n * 0.0745, 0.21, 0.2 + n * 0.0745 + 0.002, 0.29), WHITE)
            for n in range(5)
        ),
        ((0.2, 0.2, 0.201, 0.3), WHITE),
        ((0.499, 0.2, 0.5, 0.3), WHITE),
        ground=[(10, 10, 10), (250, 250, 0), (0, 90, 250), (250, 0, 160)],
    )

    ground = screen_over(monkeypatch, fake_ffmpeg, frame).ground(1.0, box)

    assert ground is not None
    assert (ground.plate, ground.sure) == (teal, True)


def test_a_busy_strip_is_not_the_colour_of_its_neighbours_letters(
    monkeypatch: pytest.MonkeyPatch, fake_ffmpeg: FakeFfmpeg
):
    # The same, 14:36: 牛角上ハラミ in heavy black letters on a yellow strip, among
    # headings on black.
    yellow, black = (244, 221, 3), (16, 16, 16)
    box: Box = (0.2, 0.2, 0.5, 0.3)
    frame = still(
        (box, yellow),
        *(
            ((0.215 + n * 0.028, 0.22, 0.237 + n * 0.028, 0.28), black)
            for n in range(10)
        ),
        ((0.2, 0.2, 0.23, 0.3), (240, 120, 10)),
        ground=[(10, 10, 10), (250, 250, 0), (0, 90, 250), (250, 0, 160)],
    )

    ground = screen_over(monkeypatch, fake_ffmpeg, frame).ground(1.0, box, [black])

    assert colours(ground) == (yellow, black)


def test_the_outline_of_a_column_s_letters_is_not_its_plate(
    monkeypatch: pytest.MonkeyPatch, fake_ffmpeg: FakeFfmpeg
):
    # ロンドンハーツ 2026-12-15, 17:02: a name in pink letters outlined in white, set
    # straight on the picture.
    box: Box = (0.5, 0.1, 0.54, 0.6)
    frame = still(
        *(((0.51, 0.1 + n * 0.1, 0.53, 0.195 + n * 0.1), WHITE) for n in range(5)),
        *(
            ((0.517, 0.12 + n * 0.1, 0.523, 0.17 + n * 0.1), (240, 80, 130))
            for n in range(5)
        ),
        ground=[(70, 110, 100), (150, 60, 40), (30, 40, 120), (200, 180, 60)],
    )

    assert screen_over(monkeypatch, fake_ffmpeg, frame).ground(1.0, box) is None


def test_a_metal_plate_is_filled_row_by_row(
    monkeypatch: pytest.MonkeyPatch, fake_ffmpeg: FakeFfmpeg
):
    # あちこちオードリー 2026-11-17, 2:27: 蛙亭 / 2位, outlined letters on a plate
    # that is bright in the middle; column by column the outline was painted.
    def shine(y: float) -> Colour:
        grey = round(215 - 600 * abs(y - 0.4))
        return (grey, grey, grey)

    rows = [0.3 + n / 200 for n in range(40)]
    box: Box = (0.3, 0.35, 0.5, 0.45)
    outline = (78, 76, 78)
    frame = still(
        *(((0.2, y, 0.6, y + 0.006), shine(y)) for y in rows),
        *(((0.31 + n * 0.04, 0.34, 0.34 + n * 0.04, 0.46), outline) for n in range(5)),
        *(((0.315 + n * 0.04, 0.35, 0.335 + n * 0.04, 0.45), WHITE) for n in range(5)),
        ground=[(0, 120, 0)],
    )

    pieces = screen_over(monkeypatch, fake_ffmpeg, frame).fill(
        1.0, box, Ground((210, 210, 210), INK, 0.6)
    )

    assert len(pieces) > 1
    assert all(min(colour) > 150 for _, colour in pieces)
    for (_, y0, _, y1), colour in pieces:
        assert colour[0] == pytest.approx(shine((y0 + y1) / 2)[0], abs=12)


def test_a_text_cut_to_a_sliver_has_no_plate_to_read(
    monkeypatch: pytest.MonkeyPatch, fake_ffmpeg: FakeFfmpeg
):
    # A package crop may leave a pixel or two of a text.
    shades = [(10, 10, 10), (250, 250, 0), (0, 90, 250), (120, 200, 90), (250, 0, 160)]
    screen = screen_over(monkeypatch, fake_ffmpeg, still(ground=shades))

    assert screen.ground(1.0, (0.5, 0.5, 0.5 + 2 / 960, 0.6)) is None


def test_a_plate_covers_the_letters_that_stick_out_of_their_text(
    monkeypatch: pytest.MonkeyPatch, fake_ffmpeg: FakeFfmpeg
):
    # ロンドンハーツ 2026-12-01, 7:20: the top and the last stroke of 田渕 stuck
    # out of the plate.
    ink, row = (210, 170, 20), (160, 169, 235)
    frame = still(
        ((0.0, 0.1, 1.0, 0.4), row),
        ((0.2, 0.19, 0.5, 0.3), ink),
        ((0.48, 0.2, 0.515, 0.3), ink),
        # Below, the text reaches the end of its row: nothing to go up to.
        ((0.2, 0.3, 0.5, 0.4), ink),
        ground=[(0, 120, 0)],
    )
    screen = screen_over(monkeypatch, fake_ffmpeg, frame)

    letters = screen.letters_around(
        1.0, (0.2, 0.21, 0.5, 0.39), (0.17, 0.17, 0.53, 0.42), row
    )

    assert letters == pytest.approx((0.2, 0.19, 0.515, 0.39), abs=0.002)


INK = (12, 12, 12)
STROKES = [((0.21 + n * 0.02, 0.22, 0.22 + n * 0.02, 0.28), INK) for n in range(14)]


def test_a_plate_on_a_gradient_is_filled_with_it(
    monkeypatch: pytest.MonkeyPatch, fake_ffmpeg: FakeFfmpeg
):
    # ロンドンハーツ 2026-12-01, 0:19: a list on soft green lights; plates of one
    # green showed as patches.
    shades = [
        ((0.2 + n * 0.05, 0.1, 0.25 + n * 0.05, 0.4), (60 + n * 20, 200, 60 + n * 20))
        for n in range(6)
    ]
    frame = still(*shades, *STROKES, ground=[(0, 120, 0)])
    box: Box = (0.2, 0.2, 0.5, 0.3)

    pieces = screen_over(monkeypatch, fake_ffmpeg, frame).fill(
        1.0, box, Ground((110, 200, 110), INK, 0.5)
    )

    # Darker to lighter, each a little under the next.
    assert [colour[0] for _, colour in pieces] == [60, 80, 100, 120, 140, 160]
    assert all((piece[1], piece[3]) == (0.2, 0.3) for piece, _ in pieces)
    starts = [piece[0] for piece, _ in pieces]
    ends = [piece[2] for piece, _ in pieces]
    assert all(
        0 < end - start < 0.003 for end, start in zip(ends, starts[1:], strict=False)
    )
    assert ends[-1] == 0.5
    assert starts == pytest.approx([0.2 + n * 0.05 for n in range(6)], abs=0.007)


def test_a_chip_as_tight_as_its_text_is_not_filled_with_what_is_around_it(
    monkeypatch: pytest.MonkeyPatch, fake_ffmpeg: FakeFfmpeg
):
    # 見取り図じゃん 2026-11-12, 20:37: the scores' white boxes on a black strip.
    chip: Box = (0.2, 0.2, 0.5, 0.3)
    frame = still((chip, WHITE), *STROKES, ground=[(20, 20, 60)])

    pieces = screen_over(monkeypatch, fake_ffmpeg, frame).fill(
        1.0, chip, Ground(WHITE, INK, 0.5)
    )

    assert pieces == [(chip, WHITE)]


def test_a_plate_s_colour_its_neighbours_lent_gives_way_to_the_picture_s(
    monkeypatch: pytest.MonkeyPatch, fake_ffmpeg: FakeFfmpeg
):
    # ロンドンハーツ 2026-12-01, 0:19: (特番含む) on white, taken for the green
    # of the list; under one stroke nothing of the white shows.
    frame = still(
        ((0.1, 0.1, 0.6, 0.4), (240, 240, 240)),
        *STROKES,
        ((0.3, 0.2, 0.32, 0.3), INK),
        ground=[(0, 120, 0)],
    )
    box: Box = (0.2, 0.2, 0.5, 0.3)

    pieces = screen_over(monkeypatch, fake_ffmpeg, frame).fill(
        1.0, box, Ground((110, 220, 110), INK, 0.5, sure=False)
    )

    assert pieces == [(box, (240, 240, 240))]


def test_a_line_that_touches_the_text_is_known_by_going_on(
    monkeypatch: pytest.MonkeyPatch, fake_ffmpeg: FakeFfmpeg
):
    # ロンドンハーツ 2026-12-01, 19:48: きしたかの 高野 fills its cell, so there
    # is nothing of the plate between its first stroke and the line.
    line, paper = (12, 12, 12), (250, 250, 250)
    frame = still(
        ((0.1, 0.1, 0.5, 0.5), paper),
        ((0.2, 0.1, 0.203, 0.5), line),
        *(((0.205 + n * 0.02, 0.27, 0.215 + n * 0.02, 0.33), line) for n in range(6)),
        ground=[(0, 120, 0)],
    )
    screen = screen_over(monkeypatch, fake_ffmpeg, frame)

    text, outer = (0.197, 0.27, 0.33, 0.33), (0.18, 0.26, 0.35, 0.34)

    assert screen.cell_around(1.0, text, outer, paper)[0] == pytest.approx(
        0.203, abs=0.002
    )


def test_a_line_that_reads_like_its_text_is_left_as_it_is(fake_ffmpeg: FakeFfmpeg):
    # 耳の穴かっぽじって聞け 2026-12-07, 12:55: the scores under the names were
    # set again, smaller than those beside them.
    names: list[Box] = [(0.05 + n * 0.18, 0.2, 0.2 + n * 0.18, 0.26) for n in range(5)]
    scores: list[Box] = [
        (0.08 + n * 0.18, 0.3, 0.17 + n * 0.18, 0.42) for n in range(5)
    ]
    board = telops(
        *(("Westland\n98", pair) for pair in zip(names, scores, strict=True)),
        ja="ウエストランド / 98",
    )

    drawn = events(
        render_telop_ass(board, screen=flat_screen(fake_ffmpeg, [*names, *scores]))
    )

    assert [event.rpartition("}")[2] for event in drawn[5:]] == ["Westland"] * 5


def test_a_label_right_above_a_kept_name_does_not_cut_into_it(
    fake_ffmpeg: FakeFfmpeg,
):
    # 水曜日のダウンタウン 2026-12-16, 33:54: the box of アイドル runs into that
    # of 宮本琢磨, whose letters lost their tops.
    names: list[Box] = [
        (0.1 + n * 0.17, 0.686, 0.2 + n * 0.17, 0.723) for n in range(5)
    ]
    labels: list[Box] = [(x0, 0.672, x0 + 0.03, 0.691) for x0, *_ in names]
    board = telops(
        *(("偶像\n宮本琢磨", pair) for pair in zip(labels, names, strict=True)),
        ja="アイドル / 宮本琢磨",
    )

    drawn = events(
        render_telop_ass(board, screen=flat_screen(fake_ffmpeg, [*names, *labels]))
    )

    # There is no room beside the name: both are set again.
    assert sum(event.endswith("宮本琢磨") for event in drawn) == 5


def test_big_texts_get_letters_about_as_big(fake_ffmpeg: FakeFfmpeg):
    # ロンドンハーツ 2026-12-01, 3:54: a top three in rows 190 px high.
    rows: list[Box] = [(0.2, 0.02 + n * 0.19, 0.8, 0.19 + n * 0.19) for n in range(5)]
    board = telops(*(("岸高野", [row]) for row in rows))

    drawn = events(render_telop_ass(board, screen=flat_screen(fake_ffmpeg, rows)))

    sizes = letter_sizes(drawn)
    assert len(sizes) == 5
    # Capped at 72 px they were drawn at 93.
    assert min(sizes) > 130


def test_a_small_label_beside_a_text_does_not_set_its_size(fake_ffmpeg: FakeFfmpeg):
    # 水曜日のダウンタウン 2025-12-24, 62:20: 死亡原因 in small print and the cause
    # in big letters are one entry, set as small as the label.
    rows: list[list[Box]] = [
        [(0.2, y, 0.25, y + 0.028), (0.255, y, 0.6, y + 0.055)]
        for y in (0.1 + n * 0.15 for n in range(5))
    ]
    board = telops(*(("死因：失血身亡", row) for row in rows))

    drawn = events(
        render_telop_ass(
            board, screen=flat_screen(fake_ffmpeg, [box for row in rows for box in row])
        )
    )

    sizes = letter_sizes(drawn)
    assert len(sizes) == 5
    assert min(sizes) >= 42


def test_the_letters_of_a_board_are_about_one_size(fake_ffmpeg: FakeFfmpeg):
    # 芸人総選挙2026 part 1, 34:56: 72 px beside 39 px on rows of one height.
    rows: list[Box] = [(0.08, 0.2 + n * 0.09, 0.33, 0.28 + n * 0.09) for n in range(6)]
    names = ["設樂統（香蕉人）"] * 5 + ["平子祐希（Arco & Peace）"]
    ranking = telops(*((name, [row]) for name, row in zip(names, rows, strict=True)))

    drawn = events(render_telop_ass(ranking, screen=flat_screen(fake_ffmpeg, rows)))

    sizes = letter_sizes(drawn)
    assert max(sizes) <= 1.5 * min(sizes)
    # The long one is set narrower rather than much smaller.
    (long,) = [event for event in drawn if "Arco" in event]
    (narrow,) = re.findall(r"\\fscx(\d+)", long)
    assert 75 <= int(narrow) < 80


@pytest.mark.parametrize(("thin", "bold"), [(2, True), (3, False)])
def test_a_board_is_set_in_one_weight_as_most_of_its_texts_are(
    fake_ffmpeg: FakeFfmpeg, thin: int, bold: bool
):
    rows: list[Box] = [(0.3, 0.2 + n * 0.1, 0.6, 0.25 + n * 0.1) for n in range(5)]
    board = telops(*((f"第{n}列", [row]) for n, row in enumerate(rows)))

    ass = render_telop_ass(
        board, screen=flat_screen(fake_ffmpeg, rows, thin=rows[:thin])
    )

    styles = re.findall(r"^Dialogue: [^,]*,[^,]*,[^,]*,([^,]*),", ass, re.MULTILINE)
    assert styles == [PLATE_STYLE_NAMES[bold]] * 10


def anchors(drawn: list[str]) -> list[tuple[str, int]]:
    """The anchor and the x of every translation on a plate."""
    found = re.findall(r"\\(an[456])\\pos\((\d+),", "".join(drawn))
    return [(anchor, int(x)) for anchor, x in found]


@pytest.mark.parametrize(
    ("side", "expected"),
    [(0.0, ("an4", 192)), (0.5, ("an5", 576)), (1.0, ("an6", 960))],
)
def test_a_list_is_set_flush_like_its_texts(
    fake_ffmpeg: FakeFfmpeg, side: float, expected: tuple[str, int]
):
    # 芸人総選挙2026 part 1, 47:09: a lunch's items, flush left; M-1 2026, 38:50:
    # a pair's results by year, flush right.
    widths = (0.40, 0.18, 0.30, 0.12, 0.24)
    starts = [0.1 + side * (0.4 - width) for width in widths]
    rows: list[Box] = [
        (x0, 0.2 + n * 0.07, x0 + width, 0.25 + n * 0.07)
        for n, (x0, width) in enumerate(zip(starts, widths, strict=True))
    ]
    menu = telops(*(("大熱狗", [row]) for row in rows))

    drawn = events(render_telop_ass(menu, screen=flat_screen(fake_ffmpeg, rows)))

    assert anchors(drawn) == [expected] * 5


def test_a_text_read_in_two_is_level_with_its_column(fake_ffmpeg: FakeFfmpeg):
    # 芸人総選挙2026 part 1, 34:56: 平子祐希 and (アルコ&ピース) are two texts of
    # one row, the second level with nothing.
    rows: list[list[Box]] = [
        [(0.1, 0.2 + n * 0.07, 0.3 + n * 0.04, 0.25 + n * 0.07)] for n in range(4)
    ]
    rows.append([(0.1, 0.48, 0.19, 0.53), (0.2, 0.485, 0.42, 0.53)])
    ranking = telops(*(("平子祐希", row) for row in rows))
    boxes = [box for row in rows for box in row]

    drawn = events(render_telop_ass(ranking, screen=flat_screen(fake_ffmpeg, boxes)))

    assert anchors(drawn) == [("an4", 192)] * 5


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


def test_a_line_without_room_on_its_side_is_set_in_the_middle():
    # かまいガチ 2026-10-28, 3:02: a count's small label, others right beside it.
    view = Rect(0, 0, 1920, 1080)
    label, beside = Rect(260, 100, 290, 124), Rect(226, 100, 246, 124)
    entry = Entry("按讚數", label, 1, 24, Ground(BLUE, WHITE, 0.5), view)

    plates = set_on_plates(
        [replace(entry, align=Align.RIGHT)], texts=[beside], view=view
    )

    assert isinstance(plates, list)
    assert [plate.align for plate in plates] == [Align.MIDDLE]


def test_the_rows_of_a_plate_keep_the_pitch_they_were_sized_for(
    fake_ffmpeg: FakeFfmpeg,
):
    # 2026-10-31, 19:44: a chat's bubbles; the gothic's own line pitch is wider.
    rows: list[Box] = [(0.3, 0.1 + n * 0.16, 0.5, 0.2 + n * 0.16) for n in range(5)]
    chat = telops(*(("不好意思，我去針灸，現在剛結束！", [row]) for row in rows))

    drawn = events(render_telop_ass(chat, screen=flat_screen(fake_ffmpeg, rows)))

    first, second = (
        next(event for event in drawn if text in event) for text in ("不好", "結束")
    )
    tops = [int(re.findall(r"\\pos\(\d+,(\d+)\)", each)[0]) for each in (first, second)]
    size = int(re.findall(r"\\fs(\d+)", first)[0]) / 1.293
    assert tops[1] - tops[0] == pytest.approx(1.15 * size, abs=1.5)
    assert sum(tops) / 2 < (rows[0][1] + rows[0][3]) / 2 * 1080


def test_a_translation_beside_its_card_keeps_off_a_board_s_plates(
    fake_ffmpeg: FakeFfmpeg,
):
    rows: list[Box] = [(0.30, 0.20 + n * 0.1, 0.60, 0.25 + n * 0.1) for n in range(5)]
    caption: Box = (0.30, 0.05, 0.60, 0.18)
    # Placed first, but no entry of the board: twice as high as its rows.
    cards = telops(
        ("大字幕", [caption]), *((f"第{n}列", [r]) for n, r in enumerate(rows))
    )

    drawn = events(
        render_telop_ass(cards, screen=flat_screen(fake_ffmpeg, [*rows, caption]))
    )

    assert len(drawn) == 11
    (beside,) = [event for event in drawn if "大字幕" in event]
    ((x, y),) = re.findall(r"\\pos\((\d+),(\d+)\)", beside)
    top, bottom = (int(y) - 48, int(y)) if "\\an2" in beside else (int(y), int(y) + 48)
    assert not any(
        x0 * 1920 < int(x) < x1 * 1920 and top < y1 * 1080 and bottom > y0 * 1080
        for x0, y0, x1, y1 in rows
    )


def test_a_chip_as_tight_as_its_text_keeps_its_colours(
    monkeypatch: pytest.MonkeyPatch, fake_ffmpeg: FakeFfmpeg
):
    # 有吉クイズ 2025-10-25, 11:46: 出発から20分, white on a green chip over a
    # pale map; the chip ends where the text's box does.
    green, pale = (20, 110, 30), (200, 220, 160)
    frame = still(
        ((0.1, 0.8, 0.2, 0.9), green),
        *(((0.11 + n * 0.02, 0.82, 0.12 + n * 0.02, 0.88), WHITE) for n in range(4)),
        ground=[pale],
    )
    screen = screen_over(monkeypatch, fake_ffmpeg, frame)

    ground = screen.ground(1.0, (0.1, 0.8, 0.2, 0.9))
    assert colours(ground) == (green, WHITE)
    # The share of the box the four strokes take up.
    assert ground is not None
    assert ground.strokes == pytest.approx(0.24, abs=0.03)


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

    assert colours(screen.ground(3.0, (0.12, 0.12, 0.38, 0.18))) == (
        (240, 235, 230),
        (200, 20, 20),
    )
    # Set straight on the picture: no plate, unless its board has them.
    assert screen.ground(3.02, caption) is None
    found = screen.ground(3.0, caption, among=[BLUE])
    assert found is not None
    assert found.plate == BLUE
    assert stills == [3.0]
