from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from tests.fakes import FakeColours, make_briefing

from grillmaster.agents.errors import ValidationFailure
from grillmaster.core.prompts import name_span_rules
from grillmaster.core.srt import SrtBlock
from grillmaster.core.timecode import format_timecode_line
from grillmaster.core.tool_session import ToolSession
from grillmaster.telop.accents import find_accents, marked
from grillmaster.telop.scan import CardKind, CardLine, TelopCard, TelopCards
from grillmaster.telop.screen import Screen
from grillmaster.telop.select import (
    Accent,
    KeptTelop,
    Offer,
    SelectInputs,
    TelopSelection,
    build_select_task,
    make_validator,
    render_cards,
    to_subtitles,
)

if TYPE_CHECKING:
    from tests.fakes import FakeFfmpeg

    from grillmaster.telop.scan import Box

CARDS = [
    TelopCard(
        id=4,
        start=20.5,
        end=26.0,
        kind=CardKind.CANDIDATE,
        lines=[CardLine(text="相変わらず何も知らない", box=(0.03, 0.85, 0.56, 0.95))],
    ),
    TelopCard(
        id=9,
        start=1.0,
        end=80.0,
        kind=CardKind.SPEECH,
        lines=[
            CardLine(
                text="何度も転生?", box=(0.03, 0.03, 0.3, 0.06), echoes_speech=True
            ),
            CardLine(text="亀姫の前世", box=(0.03, 0.06, 0.3, 0.1), echoes_speech=True),
        ],
    ),
]
# A name plate the rules joined to the caption under it; the caption repeats
# the speech.
PLATE = TelopCard(
    id=15,
    start=2384.5,
    end=2388.0,
    kind=CardKind.CANDIDATE,
    lines=[
        CardLine(text="ラランド", box=(0.832, 0.577, 0.928, 0.652)),
        CardLine(text="サーヤ", box=(0.826, 0.622, 0.943, 0.724)),
        CardLine(
            text="最後の大根痺れました",
            box=(0.003, 0.731, 0.996, 0.999),
            echoes_speech=True,
        ),
    ],
)


# A ranking: six names coming up together, the first one seen all episode.
ROWS = [
    TelopCard(
        id=30 + n,
        start=300.0,
        end=310.0,
        kind=CardKind.RECURRING if n == 0 else CardKind.CANDIDATE,
        lines=[CardLine(text=name, box=(0.1, 0.2 + n * 0.1, 0.4, 0.26 + n * 0.1))],
    )
    for n, name in enumerate(
        ["みなみかわ", "ジェラードン", "エバース", "たくろう", "ヤッホイ", "しずる"]
    )
]


def test_the_card_table_numbers_lines_and_lists_the_speech_echoes():
    assert render_cards([*CARDS, PLATE]).splitlines() == [
        "id\tseconds\tposition\techoes_speech\ttext",
        "4\t20.5-26.0\tbottom-left\t\t[1] 相変わらず何も知らない",
        "9\t1.0-80.0\ttop-left\t1,2\t[1] 何度も転生? / [2] 亀姫の前世",
        (
            "15\t2384.5-2388.0\tbottom-center\t3\t"
            "[1] ラランド / [2] サーヤ / [3] 最後の大根痺れました"
        ),
    ]


def test_the_card_table_marks_a_vertical_card():
    caption = TelopCard(
        id=21,
        start=167.0,
        end=171.0,
        kind=CardKind.CANDIDATE,
        lines=[CardLine(text="恵那峡を散策", box=(0.4687, 0.2152, 0.5352, 0.7694))],
    )

    (_, row) = render_cards([caption]).splitlines()

    assert row == "21\t167.0-171.0\tmiddle-center vertical\t\t[1] 恵那峡を散策"


def test_the_task_carries_the_cards_dialogue_briefing_and_program_text(
    tmp_path: Path,
):
    timecode = format_timecode_line(19.0, 21.0)
    inputs = SelectInputs(
        offer=Offer.of(TelopCards(cards=[*CARDS, *ROWS])),
        transcript=[SrtBlock(1, timecode, "いや\n知らない")],
        subtitles=[SrtBlock(1, timecode, "不是\n我不知道")],
        briefing=make_briefing(names=("濱家",)),
        program_instruction="Keep every 説 card.",
    )
    tools = ToolSession(
        project_root=tmp_path, frames=None, check_srt=None, watch_clip=None
    )

    task = build_select_task(inputs, session_dir=tmp_path / "session", tools=tools)

    assert task.workdir is None
    assert "19.0\tいや / 知らない\t不是 / 我不知道" in task.prompt
    assert "相変わらず何も知らない" in task.prompt
    assert "濱家" in task.prompt
    assert "Keep every 説 card." in task.instructions
    # The ranking is a board, not rows of the table, and its recurring name
    # may be translated there.
    assert "## Cards (2)" in task.prompt
    assert "## Boards (1)\n\n### 300.0-310.0\n[30.1*] みなみかわ\n[31.1]" in task.prompt
    assert task.validate is not None
    task.validate(
        TelopSelection(kept=[KeptTelop(id=30, lines=[1], zh="南川")]),
    )
    assert name_span_rules() in task.instructions


def test_the_validator_rejects_unknown_repeated_and_empty_entries():
    validate = make_validator(CARDS)
    # A card of separate entries comes back once per entry.
    validate(
        TelopSelection(
            kept=[KeptTelop(id=9, lines=[n], zh=zh) for n, zh in ((1, "甲"), (2, "乙"))]
        )
    )
    validate(TelopSelection(kept=[KeptTelop(id=4, lines=[1], zh="還是什麼都不知道")]))
    validate(TelopSelection(kept=[]))

    answer = TelopSelection(
        kept=[
            KeptTelop(id=5, lines=[1], zh="x"),
            KeptTelop(id=4, lines=[1], zh="a"),
            KeptTelop(id=4, lines=[1], zh="b"),
            KeptTelop(id=9, lines=[1, 2], zh=" "),
        ]
    )
    with pytest.raises(ValidationFailure) as failure:
        validate(answer)
    message = str(failure.value)
    assert "id 5 is not a card" in message
    assert "id 4 is kept more than once with line 1" in message
    assert "id 9 has an empty zh" in message


def test_the_validator_rejects_missing_repeated_and_unknown_lines():
    validate = make_validator(CARDS)

    for lines, problem in [
        ([], "id 9 lists no lines"),
        ([1, 1], "id 9 lists a line more than once"),
        ([2, 3], "id 9 has only lines 1-2"),
    ]:
        with pytest.raises(ValidationFailure) as failure:
            validate(TelopSelection(kept=[KeptTelop(id=9, lines=lines, zh="轉生")]))
        assert problem in str(failure.value)


def test_kept_cards_become_subtitles_in_time_order():
    selection = TelopSelection(
        kept=[
            KeptTelop(id=4, lines=[1], zh=" 還是什麼都不知道 "),
            KeptTelop(id=9, lines=[1, 2], zh="轉生"),
        ]
    )

    subtitles = to_subtitles(CARDS, selection)

    assert [(item.id, item.start, item.zh) for item in subtitles.items] == [
        (9, 1.0, "轉生"),
        (4, 20.5, "還是什麼都不知道"),
    ]
    assert subtitles.items[0].ja == "何度も転生? / 亀姫の前世"
    assert subtitles.items[0].boxes == [(0.03, 0.03, 0.3, 0.06), (0.03, 0.06, 0.3, 0.1)]
    assert subtitles.items[0].beside == []


def test_a_translation_of_some_lines_sits_on_those_lines():
    selection = TelopSelection(
        kept=[KeptTelop(id=15, lines=[2, 1], zh="LaLaLand 紗彩")]
    )

    (item,) = to_subtitles([PLATE], selection).items

    assert item.ja == "ラランド / サーヤ"
    assert item.boxes == [(0.832, 0.577, 0.928, 0.652), (0.826, 0.622, 0.943, 0.724)]
    # The caption left out is still on screen: the translation avoids it.
    assert item.beside == [(0.003, 0.731, 0.996, 0.999)]


def test_the_line_of_a_dropped_entry_is_beside_the_others():
    selection = TelopSelection(
        kept=[
            KeptTelop(id=15, lines=[1], zh="ラランド"),
            KeptTelop(id=15, lines=[2], zh="紗彩"),
        ]
    )

    (name,) = to_subtitles([PLATE], selection).items

    assert PLATE.lines[0].box in name.beside


def test_entries_of_one_card_each_sit_on_their_own_lines():
    selection = TelopSelection(
        kept=[
            KeptTelop(id=15, lines=[1], zh="LaLaLand"),
            KeptTelop(id=15, lines=[2], zh="紗彩"),
        ]
    )

    group, name = to_subtitles([PLATE], selection).items

    assert (group.ja, group.zh) == ("ラランド", "LaLaLand")
    assert (name.ja, name.zh) == ("サーヤ", "紗彩")
    # Only the line neither translates is beside them.
    assert group.beside == name.beside == [(0.003, 0.731, 0.996, 0.999)]


def test_a_translation_reading_like_its_card_is_dropped():
    place = TelopCard(
        id=12,
        start=30.0,
        end=34.0,
        kind=CardKind.CANDIDATE,
        lines=[
            CardLine(text="東京都", box=(0.1, 0.7, 0.2, 0.75)),
            CardLine(text="六本木", box=(0.1, 0.76, 0.2, 0.8)),
        ],
    )
    selection = TelopSelection(
        kept=[
            KeptTelop(id=12, lines=[1, 2], zh="東京都\n六本木"),
            KeptTelop(id=4, lines=[1], zh="還是不知道"),
        ]
    )

    subtitles = to_subtitles([*CARDS, place], selection)

    assert [item.id for item in subtitles.items] == [4]


def test_a_text_that_comes_back_is_offered_once_when_it_is_first_up_long_enough():
    # M-1グランプリ2025: a judge's name in two places of the picture, misread once;
    # one seen a moment; and one a board offers.
    def card(n: int, start: float, end: float, text: str, box: Box) -> TelopCard:
        return TelopCard(
            id=n,
            start=start,
            end=end,
            kind=CardKind.RECURRING,
            lines=[CardLine(text=text, box=box)],
        )

    table: Box = (0.10, 0.50, 0.20, 0.55)
    corner: Box = (0.80, 0.90, 0.90, 0.95)
    cards = [
        card(1, 10.0, 14.0, "フット後藤", table),
        card(2, 40.0, 49.0, "フット後藤", (0.101, 0.501, 0.2, 0.55)),
        card(3, 70.0, 74.0, "フツト後膝", table),
        card(4, 70.0, 80.0, "フット後藤", corner),
        card(5, 90.0, 93.0, "ナイツ塙", corner),
    ]

    offer = Offer.of(TelopCards(cards=[*cards, *ROWS]))

    assert [(e.card.id, e.showings, e.seconds) for e in offer.staying] == [
        (2, 3, 17.0),
    ]
    assert {2, 30} <= {each.id for each in offer.answerable}
    kept = TelopSelection(kept=[KeptTelop(id=2, lines=[1], zh="Foot 後藤")])
    (item,) = to_subtitles(cards, kept, staying={2}).items
    assert item.returning


def test_words_in_another_colour_are_marked_for_the_selector():
    line = CardLine(
        text="「飲む香水」と称される高級茶",
        box=(0.1, 0.8, 0.9, 0.9),
        accents=["「飲む香水」", "高級茶"],
    )

    assert marked(line) == "«「飲む香水」»と称される«高級茶»"
    card = TelopCard(id=3, start=1.0, end=4.0, kind=CardKind.CANDIDATE, lines=[line])
    assert "[1] «「飲む香水」»と称される«高級茶»" in render_cards([card])


def test_the_accents_of_the_offered_cards_are_found(fake_ffmpeg: FakeFfmpeg):
    red, black = ((240, 20, 30), None), ((0, 0, 0), None)
    text = "2杯目をどうぞ"
    colours = FakeColours({text: [red] * 3 + [black] * 4})
    cards = TelopCards(
        cards=[
            TelopCard(
                id=n,
                start=1.0,
                end=4.0,
                kind=CardKind.CANDIDATE,
                lines=[CardLine(text=text, box=(0.1, 0.8, 0.9, 0.9))],
            )
            for n in (1, 2)
        ]
    )

    find_accents(cards.cards[1:], Screen([], fake_ffmpeg, Path("video.mp4"), colours))

    assert [card.lines[0].accents for card in cards.cards] == [[], ["2杯目"]]
    assert len(fake_ffmpeg.calls) == 1


def test_the_validator_rejects_accents_that_are_not_said():
    validate = make_validator(CARDS)

    def kept(ja: str, zh: str) -> TelopSelection:
        accents = [Accent(ja=ja, zh=zh)]
        return TelopSelection(
            kept=[KeptTelop(id=9, lines=[1], zh="轉生好幾次？", accents=accents)]
        )

    validate(kept("転生", "轉生"))
    for answer, problem in [
        (kept("亀姫", "轉生"), 'the accent ja "亀姫" is not on the lines'),
        (kept("転生", "重生"), 'the accent zh "重生" is not in one row'),
        (kept("", "轉生"), 'the accent ja ""'),
        (kept("転生", ""), 'the accent zh ""'),
    ]:
        with pytest.raises(ValidationFailure) as failure:
            validate(answer)
        assert problem in str(failure.value)


def test_accents_reach_the_subtitles():
    accents = [Accent(ja="転生", zh="轉生")]
    selection = TelopSelection(
        kept=[KeptTelop(id=9, lines=[1], zh="轉生？", accents=accents)]
    )

    assert to_subtitles(CARDS, selection).items[0].accents == accents
