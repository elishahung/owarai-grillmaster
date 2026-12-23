"""The colours a translation is drawn in (`paint.py`), as the script says them."""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from tests.fakes import FakeColours

from grillmaster.core.timecode import TimeRange
from grillmaster.telop.render import render_telop_ass
from grillmaster.telop.screen import Screen, ScreenText
from grillmaster.telop.select import Accent, TelopSubtitle, TelopSubtitles

if TYPE_CHECKING:
    from collections.abc import Sequence

    from tests.fakes import FakeFfmpeg

    from grillmaster.telop.colours import Colour
    from grillmaster.telop.scan import Box

WHITE: Colour = (255, 255, 255)
BLACK: Colour = (0, 0, 0)
BLUE: Colour = (0, 60, 200)
GREEN: Colour = (0, 210, 110)
RED: Colour = (240, 20, 30)
YELLOW: Colour = (251, 227, 8)
CREAM: Colour = (248, 216, 144)
NAVY: Colour = (0, 0, 120)
PLAIN = r"{\1c&H000000&\3c&HFFFFFF&}"
IN_BLUE = r"{\1c&HFFFFFF&\3c&HC83C00&}"
IN_GREEN = r"{\1c&HFFFFFF&\3c&H6ED200&}"
IN_RED = r"{\1c&H1E14F0&\3c&HFFFFFF&}"
IN_YELLOW = r"{\1c&H08E3FB&\3c&H000000&}"
IN_BLACK = r"{\1c&HFFFFFF&\3c&H000000&}"
ROWS: list[Box] = [
    (0.3, 0.5, 0.6, 0.56),
    (0.3, 0.57, 0.6, 0.63),
    (0.3, 0.64, 0.7, 0.72),
]


type Letters = dict[str, list[tuple[Colour, Colour | None]]]


def words(*runs: tuple[str, Colour, Colour | None]) -> Letters:
    """A line of the card, by its text: what each letter is read in."""
    text = "".join(run for run, _, _ in runs)
    return {text: [(colour, outline) for run, colour, outline in runs for _ in run]}


def drawn(
    fake_ffmpeg: FakeFfmpeg,
    zh: str,
    letters: Letters,
    *,
    boxes: Sequence[Box] | None = None,
    accents: Sequence[tuple[str, str]] = (),
    around: Sequence[Box] = (),
) -> list[str]:
    """The text of each event of a translation of the lines read as `letters`."""
    item = TelopSubtitle(
        id=1,
        start=10.0,
        end=15.0,
        ja=" / ".join(letters),
        zh=zh,
        boxes=list(boxes or ROWS[: len(letters)]),
        beside=[],
        accents=[Accent(ja=ja, zh=words) for ja, words in accents],
    )
    texts = [ScreenText(TimeRange(10.0, 15.0), box, "ほか") for box in around]
    screen = Screen(texts, fake_ffmpeg, Path("video.mp4"), FakeColours(letters))
    script = render_telop_ass(TelopSubtitles(items=[item]), screen=screen)
    return [
        re.sub(r"\{\\(?:an|pos|fs)[^}]*\}", "", line.split(",", 9)[9])
        for line in script.splitlines()
        if line.startswith("Dialogue:")
    ]


def test_each_line_has_the_colours_of_its_own(fake_ffmpeg: FakeFfmpeg):
    # M-1 2026, the interviews after it, 4:56: the entry in blue, the names in green.
    plate = (
        words(("初進出", WHITE, BLUE))
        | words(("アインシュタイン", WHITE, GREEN))
        | words(("河井ゆずる", WHITE, GREEN))
    )

    assert drawn(fake_ffmpeg, "首度打進決賽\n愛因斯坦\n河井讓", plate) == [
        rf"{IN_BLUE}首度打進決賽\N{IN_GREEN}愛因斯坦\N河井讓"
    ]


def test_lines_told_otherwise_have_the_colours_of_the_biggest(fake_ffmpeg: FakeFfmpeg):
    plate = words(("初進出", WHITE, BLUE)) | words(("河井ゆずる", WHITE, GREEN))

    (text,) = drawn(
        fake_ffmpeg, "首度打進決賽的河井讓", plate, boxes=[ROWS[0], ROWS[2]]
    )

    assert text == f"{IN_GREEN}首度打進決賽的河井讓"


def test_words_that_stand_out_do_in_the_translation(fake_ffmpeg: FakeFfmpeg):
    card = words(("2杯目", RED, None), ("をどうぞ!!", BLACK, None))

    assert drawn(fake_ffmpeg, "請喝第2杯！！", card, accents=[("2杯目", "第2杯")]) == [
        f"請喝{IN_RED}第2杯{PLAIN}！！"
    ]


def test_a_line_mostly_in_colour_is_black_where_its_words_are_told_apart(
    fake_ffmpeg: FakeFfmpeg,
):
    # かまいたちの掟 2026-12, 0:23: all in pink but for the particles.
    card = words(("元バイト先", RED, None), ("の", BLACK, None), ("近く", RED, None))
    zh = "以前打工地點附近"

    told = drawn(fake_ffmpeg, zh, card, accents=[("元バイト先", "以前打工地點")])
    assert told == [f"{IN_RED}以前打工地點{PLAIN}附近"]
    # Without them it is in the colour most of it has.
    assert drawn(fake_ffmpeg, zh, card) == [f"{IN_RED}{zh}"]


def test_words_that_stand_out_twice_do_so_twice(fake_ffmpeg: FakeFfmpeg):
    # かまいたちの掟 2026-12, 2:25.
    card = words(("白髪D", RED, None), ("を撮る", BLACK, None), ("白髪D", RED, None))

    assert drawn(
        fake_ffmpeg, "拍白髮D的白髮D", card, accents=[("白髪D", "白髮D")] * 2
    ) == [f"拍{IN_RED}白髮D{PLAIN}的{IN_RED}白髮D"]


def test_words_stand_out_only_in_the_line_they_do_in(fake_ffmpeg: FakeFfmpeg):
    card = words(("山内の家", BLACK, None)) | words(
        ("山内", RED, None), ("が来た", BLACK, None)
    )

    assert drawn(
        fake_ffmpeg, "山內的家\n山內來了", card, accents=[("山内", "山內")]
    ) == [rf"山內的家\N{IN_RED}山內{PLAIN}來了"]


def test_an_accent_read_nowhere_changes_nothing(fake_ffmpeg: FakeFfmpeg):
    card = words(("をどうぞ!!", BLACK, None))

    # A hand edit: neither the card nor the translation says these.
    accents = [("3杯目", "請"), ("どうぞ", "第9杯")]
    assert drawn(fake_ffmpeg, "請喝", card, accents=accents) == ["請喝"]


def test_words_keep_their_colour_over_a_break(fake_ffmpeg: FakeFfmpeg):
    card = words(("長い" * 9, BLACK, None), ("赤い" * 9, RED, None))
    red = "紅" * 50
    zh = "黑" * 20 + " " + red

    (text,) = drawn(fake_ffmpeg, zh, card, accents=[("赤い", red)])

    first, second = text.split(r"\N")
    assert IN_RED in first
    assert "{" not in second
    assert set(second) == {"紅"}


def test_a_column_is_painted_too(fake_ffmpeg: FakeFfmpeg):
    card = words(("全員", BLACK, None), ("集合", RED, None))

    (text,) = drawn(
        fake_ffmpeg,
        "全員（集合）",
        card,
        boxes=[(0.5, 0.2, 0.54, 0.6)],
        accents=[("集合", "（集合）")],
    )

    # The marks in their vertical forms are the same letters.
    assert text == f"全員{IN_RED}︵集合︶"


@pytest.mark.parametrize("zh", ["甲\n乙", "甲\n乙\n丙"])
def test_notes_are_painted_line_by_line(fake_ffmpeg: FakeFfmpeg, zh: str):
    # Two lines far apart are notes, each by its own; one more than there are share one.
    card = words(("上の段", WHITE, BLUE)) | words(("下の段", WHITE, GREEN))
    apart: list[Box] = [(0.1, 0.1, 0.3, 0.15), (0.6, 0.8, 0.8, 0.85)]

    texts = drawn(fake_ffmpeg, zh, card, boxes=apart)

    if zh == "甲\n乙":
        assert texts == [f"{IN_BLUE}甲", f"{IN_GREEN}乙"]
    else:
        (text,) = texts
        assert text.replace("\u3000", "").endswith("甲乙丙")


@pytest.mark.parametrize(
    ("plain", "colour", "drawn_in"),
    [
        ((WHITE, BLACK), (YELLOW, BLACK), IN_BLACK),
        # Nearly black, next to light yellow in olive.
        ((WHITE, (24, 20, 30)), ((238, 227, 154), (78, 67, 21)), IN_BLACK),
        # A colour in a light outline: white in black would be the odd one out.
        ((WHITE, BLACK), (RED, CREAM), ""),
        # Black on the card is black.
        ((BLACK, WHITE), (YELLOW, NAVY), ""),
    ],
    ids=["dark outline", "nearly black", "light outline", "black on the card"],
)
def test_white_in_black_stays_next_to_a_colour_in_a_dark_outline(
    fake_ffmpeg: FakeFfmpeg,
    plain: tuple[Colour, Colour],
    colour: tuple[Colour, Colour],
    drawn_in: str,
):
    # Owner, 2026-12-23: 誰能晉級冠軍決戰？ was black in white, then yellow in black.
    card = words(("決勝に", *plain), ("進むのは", *colour))

    (text,) = drawn(
        fake_ffmpeg, "誰能晉級冠軍", card, accents=[("進むのは", "晉級冠軍")]
    )

    assert text.startswith(f"{drawn_in}誰能{{")


def test_a_line_of_white_in_black_goes_with_the_others(fake_ffmpeg: FakeFfmpeg):
    caption = words(("模倣の鬼才", WHITE, None))

    # The name under it in yellow in black.
    card = caption | words(("岡下", YELLOW, BLACK))
    assert drawn(fake_ffmpeg, "模仿鬼才\n岡下", card) == [
        rf"{IN_BLACK}模仿鬼才\N{IN_YELLOW}岡下"
    ]
    # By itself it is not to be taken for the dialogue.
    assert drawn(fake_ffmpeg, "模仿鬼才", caption) == ["模仿鬼才"]


def test_a_line_with_colours_of_its_own_goes_by_those(fake_ffmpeg: FakeFfmpeg):
    # かまいたちの掟 2026-12, 0:48.
    card = words(("心を掴む", WHITE, BLACK), ("演技", YELLOW, BLACK)) | words(
        ("決めポーズ", RED, CREAM), ("とは", WHITE, BLACK)
    )
    accents = [("演技", "表演"), ("決めポーズ", "招牌姿勢")]
    in_cream = r"{\1c&H1E14F0&\3c&H90D8F8&}"

    assert drawn(
        fake_ffmpeg, "抓住人心的表演\n招牌姿勢是？", card, accents=accents
    ) == [rf"{IN_BLACK}抓住人心的{IN_YELLOW}表演\N{in_cream}招牌姿勢{PLAIN}是？"]
