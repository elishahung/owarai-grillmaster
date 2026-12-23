from __future__ import annotations

import pytest

from grillmaster.core.srt import SrtBlock
from grillmaster.core.timecode import format_timecode_line
from grillmaster.telop.scan import (
    CardKind,
    TelopScan,
    TextRead,
    build_cards,
    set_vertically,
    track_lines,
)

# A memo card: a label above its text, bottom left (fractions of the frame).
LABEL = (0.02, 0.76, 0.20, 0.84)
MEMO = (0.25, 0.84, 0.75, 0.96)
CORNER = (0.01, 0.01, 0.17, 0.08)


def read(box: tuple[float, float, float, float], text: str, score: float = 0.99):
    return TextRead(box=box, text=text, score=score)


def up_elsewhere(label: TextRead, *card: TextRead) -> list[list[TextRead]]:
    """`label` on screen for over a minute across the picture (same text and
    size), then on `card` for 2 s. A long-running label does not label where
    it rarely labels a card; the real labels these stand for label 0.29-1.0
    of their time at their place (measured 2026-11-03)."""
    x0, y0, x1, y1 = label.box
    away = label.model_copy(update={"box": (1 - x1, y0, 1 - x0, y1)})
    return [[away] for _ in range(130)] + [[label, *card]] * 4


def scan_of(*frames: list[TextRead]) -> TelopScan:
    return TelopScan(fps=2.0, frames=list(frames))


def cue(index: int, start: float, end: float, text: str) -> SrtBlock:
    return SrtBlock(index, format_timecode_line(start, end), text)


def test_a_track_keeps_its_most_trusted_reading_across_a_fade_in():
    scan = scan_of(
        [read(MEMO, "るみたいだ", 0.7)],
        [read(MEMO, "ゴミ焼いてるみたいだ")],
        [read(MEMO, "ゴミ焼いてるみたいだ")],
        [],
    )

    (line,) = track_lines(scan)

    assert line.text == "ゴミ焼いてるみたいだ"
    assert (line.first, line.last) == (0, 2)


def test_a_line_is_where_its_whole_text_was_last_read():
    # 漫才Lovers 2026-11-01, 21:52: the last frame has the card half wiped off.
    whole = (0.435, 0.169, 0.624, 0.245)
    scan = scan_of(
        [read(whole, "サウナの受付")],
        [read(whole, "サウナの受付")],
        [read((0.435, 0.170, 0.574, 0.245), "サウナの")],
    )

    (line,) = track_lines(scan)

    assert (line.box, line.last) == (whole, 2)


def test_a_line_is_where_it_stood_before_it_flew_off():
    # かまいたちの知らんけど 2026-12-19, 24:39: a row of the score table grows
    # into the title of the next round, still read whole.
    row = (0.053, 0.531, 0.242, 0.636)
    scan = scan_of(
        [read((0.054, 0.532, 0.242, 0.636), "3ゲーム目")],
        [read(row, "3ゲーム目")],
        [read((0.0, 0.521, 0.335, 0.661), "3ゲーム目")],
    )

    (line,) = track_lines(scan)

    assert (line.box, line.last) == (row, 2)


def test_a_track_bridges_a_short_gap_but_not_a_long_one():
    present = [read(MEMO, "ゴミ焼いてる")]
    bridged = scan_of(present, [], [], present)
    split = scan_of(present, [], [], [], present)

    assert len(track_lines(bridged)) == 1
    assert len(track_lines(split)) == 2


def test_the_next_card_in_the_same_place_starts_a_new_line():
    first = [read(MEMO, "唸り声かと思ったら痰絡んだだけか")]
    second = [read(MEMO, "2人とも気まずそうで申し訳ない")]

    lines = track_lines(scan_of(first, first, second, second))

    assert [(line.text, line.first, line.last) for line in lines] == [
        ("唸り声かと思ったら痰絡んだだけか", 0, 1),
        ("2人とも気まずそうで申し訳ない", 2, 3),
    ]


def test_lines_that_differ_in_a_number_are_two():
    # M-1グランプリ2025, 5:27: the years of two duos in one place. A countdown and
    # a misread letter are one line.
    def reads(*texts: str) -> TelopScan:
        box = (0.117, 0.917, 0.242, 0.973)
        return scan_of(*([TextRead(text=text, box=box, score=1.0)] for text in texts))

    years = track_lines(reads(*["(結成2年)"] * 4, *["(結成4年)"] * 4))
    assert [(line.text, line.first, line.last) for line in years] == [
        ("(結成2年)", 0, 3),
        ("(結成4年)", 4, 7),
    ]
    assert len(track_lines(reads(*(f"残り{9 - n // 2}秒" for n in range(8))))) == 1
    assert (
        len(
            track_lines(
                reads(
                    *["1回戦ではここで敗退した"] * 4, *["7回戦てはここで敗退した"] * 4
                )
            )
        )
        == 1
    )


def test_a_memo_label_and_its_text_form_one_candidate_card():
    frames = [[read(LABEL, "有吉MEMO"), read(MEMO, "ゴミ焼いてるみたいだ")]] * 4

    (card,) = build_cards(scan_of(*frames), [], []).cards

    assert card.kind is CardKind.CANDIDATE
    assert card.text == "有吉MEMO / ゴミ焼いてるみたいだ"
    # From its first frame's moment to its last one's (frame `i` is up at
    # `(i + 0.5) / fps`), widened by `_CARD_EDGE_S` each side.
    assert (card.start, card.end) == (0.15, 1.85)


def test_noise_is_dropped_before_any_card():
    frames = [
        [read(MEMO, "ALPHARD")],  # one frame only
        [read(LABEL, "李")],
        [read(LABEL, "李")],
        [read(LABEL, "李")],  # a single character
    ]
    assert build_cards(scan_of(*frames), [], []).cards == []


def test_a_card_without_japanese_is_kept_but_not_offered():
    frames = [
        [
            read(CORNER, "REPLAY"),
            read((0.80, 0.40, 0.95, 0.48), "0:00:10"),
            read((0.80, 0.60, 0.95, 0.68), "★・★"),
            read(MEMO, "ゴミ焼いてる"),
            read((0.02, 0.40, 0.20, 0.48), "ｻﾝｷｭｰ"),
        ]
    ] * 4

    cards = build_cards(scan_of(*frames), [], [])

    assert sorted(card.text for card in cards.cards) == [
        "0:00:10",
        "REPLAY",
        "★・★",
        "ゴミ焼いてる",
        "ｻﾝｷｭｰ",
    ]
    assert sorted(card.text for card in cards.offered) == ["ゴミ焼いてる", "ｻﾝｷｭｰ"]


def test_a_card_repeating_the_speech_is_speech():
    frames = [[read(MEMO, "次回からは恋愛続けます!!")]] * 4
    transcript = [cue(1, 0.5, 2.0, "次回からはまたちょっと恋愛続けますか？")]

    (card,) = build_cards(scan_of(*frames), transcript, []).cards

    assert card.kind is CardKind.SPEECH


def test_recurring_text_does_not_swallow_a_label():
    # The corner logo stays for 70 s; a memo card with a label shows twice.
    frames: list[list[TextRead]] = []
    for second in range(140):
        reads = [read(CORNER, "有吉クイズ")]
        if second in range(10, 14) or second in range(30, 34):
            reads += [read(LABEL, "有吉MEMO"), read(MEMO, f"メモ{second // 10}")]
        frames.append(reads)

    cards = build_cards(scan_of(*frames), [], []).cards

    assert [card.text for card in cards if card.kind is CardKind.RECURRING] == [
        "有吉クイズ"
    ]
    memos = [card.text for card in cards if card.kind is CardKind.CANDIDATE]
    assert memos == ["有吉MEMO / メモ1", "有吉MEMO / メモ3"]


def test_a_short_recurring_phrase_does_not_make_a_longer_card_recurring():
    phrase = (0.3, 0.4, 0.5, 0.45)
    frames = [[read(phrase, "夏の思い出")] for _ in range(130)]
    frames += [[read(MEMO, "井口さん「夏の思い出」って言葉好きやなぁ")]] * 4

    cards = build_cards(scan_of(*frames), [], []).cards

    assert [(card.kind, card.text) for card in cards] == [
        (CardKind.RECURRING, "夏の思い出"),
        (CardKind.CANDIDATE, "井口さん「夏の思い出」って言葉好きやなぁ"),
    ]


def test_a_new_name_in_a_label_s_place_starts_a_new_line():
    first = [read(LABEL, "熊元MEMO")]
    second = [read(LABEL, "小橋MEMO")]

    lines = track_lines(scan_of(first, first, second, second))

    assert [line.text for line in lines] == ["熊元MEMO", "小橋MEMO"]


def test_memos_side_by_side_stay_apart_each_with_its_label():
    frames = [
        [
            read((0.02, 0.76, 0.20, 0.83), "左MEMO"),
            read((0.03, 0.84, 0.48, 0.96), "左のメモです"),
            read((0.51, 0.76, 0.76, 0.83), "右MEMO"),
            read((0.52, 0.84, 0.97, 0.96), "右のメモです"),
        ]
    ] * 4

    cards = build_cards(scan_of(*frames), [], []).cards

    assert sorted(card.text for card in cards) == [
        "右MEMO / 右のメモです",
        "左MEMO / 左のメモです",
    ]


def test_a_label_kept_up_across_two_memos_labels_each():
    # The label is a fixture (shown for over a minute in all); it stays up
    # while the memo under it changes.
    frames = [[read(LABEL, "熊元MEMO")] for _ in range(130)]
    frames += [[]] * 4
    frames += [[read(LABEL, "熊元MEMO"), read(MEMO, "山添さん嬉しい")]] * 6
    frames += [[read(LABEL, "熊元MEMO"), read(MEMO, "お腹空きすぎた")]] * 6

    cards = build_cards(scan_of(*frames), [], []).offered

    assert [(card.text, card.start, card.end) for card in cards] == [
        ("熊元MEMO / 山添さん嬉しい", 67.15, 69.85),
        ("熊元MEMO / お腹空きすぎた", 70.15, 72.85),
    ]


def test_a_fixture_does_not_chain_cards_together():
    logo = (0.2, 0.75, 0.8, 0.95)
    plates = [
        [read((0.1, 0.6, 0.3, 0.67), "せいや"), read((0.7, 0.6, 0.9, 0.67), "有吉弘行")]
    ]
    frames = [[read(logo, "有吉クイズ")] for _ in range(130)]
    frames += [[*plate, read(logo, "有吉クイズ")] for plate in plates * 4]

    cards = build_cards(scan_of(*frames), [], []).offered

    assert sorted(card.text for card in cards) == ["せいや", "有吉弘行"]


def test_lines_of_a_card_read_row_by_row_left_to_right():
    group = (0.16, 0.932, 0.21, 0.971)
    name = (0.205, 0.922, 0.29, 0.975)
    frames = [[read(name, "兼近(35)"), read(group, "EXIT")]] * 4

    (card,) = build_cards(scan_of(*frames), [], []).cards

    assert card.text == "EXIT / 兼近(35)"


def test_simultaneous_texts_apart_on_screen_stay_separate_cards():
    shirt = (0.6, 0.3, 0.8, 0.4)
    frames = [[read(MEMO, "相変わらず何も知らない"), read(shirt, "LAUGHING")]] * 4

    cards = build_cards(scan_of(*frames), [], []).cards

    assert sorted(card.text for card in cards) == ["LAUGHING", "相変わらず何も知らない"]


# Grouping cases from reviewed episodes, with their real boxes. A grouping
# rule must keep every one of them; a known gap is a strict xfail, so fixing
# it fails the run until the marker goes.


def test_a_caption_in_two_sizes_stays_one_card():
    # A small lead-in over a big full-width line: the same shape as a name
    # plate over a caption, so size and gap alone cannot split the latter.
    frames = [
        [
            read((0.139, 0.691, 0.565, 0.787), "テレビを愛するからこそ出た"),
            read((0.117, 0.744, 0.885, 0.999), "渾身の本音が炸裂!"),
        ]
    ] * 4

    (card,) = build_cards(scan_of(*frames), [], []).cards

    assert {line.text for line in card.lines} == {
        "テレビを愛するからこそ出た",
        "渾身の本音が炸裂!",
    }


def test_a_quote_keeps_its_small_attribution():
    frames = [
        [
            read(
                (0.131, 0.812, 0.969, 0.942), "コントは面白いが本人の顔の印象が薄い。"
            ),
            read((0.027, 0.931, 0.121, 0.977), "49歳·男性"),
        ]
    ] * 4

    (card,) = build_cards(scan_of(*frames), [], []).cards

    assert card.text == "コントは面白いが本人の顔の印象が薄い。 / 49歳·男性"


def test_a_caption_stays_one_card_when_the_speech_repeats_one_line():
    frames = [
        [
            read((0.431, 0.816, 0.759, 0.896), "前回出演のスパイ企画で"),
            read((0.433, 0.888, 0.970, 0.971), "奇天烈な行動を起こし現場を混乱させた"),
        ]
    ] * 4
    transcript = [cue(1, 0.0, 2.0, "前回出演のスパイ企画でね")]

    (card,) = build_cards(scan_of(*frames), transcript, []).cards

    assert card.text == "前回出演のスパイ企画で / 奇天烈な行動を起こし現場を混乱させた"


def test_a_name_plate_stays_one_card_when_its_name_is_spoken():
    frames = [
        [
            read((0.835, 0.449, 0.931, 0.524), "ラランド"),
            read((0.829, 0.493, 0.945, 0.596), "サーヤ"),
        ]
    ] * 4
    transcript = [cue(1, 0.0, 2.0, "サーヤ、どうですか")]

    (card,) = build_cards(scan_of(*frames), transcript, []).cards

    assert card.text == "ラランド / サーヤ"


def test_a_label_shown_again_on_a_later_memo_still_joins_it():
    frames: list[list[TextRead]] = []
    for frame in range(100):
        reads: list[TextRead] = []
        if frame in range(2, 6):
            reads = [read(LABEL, "あいなぷうMEMO"), read(MEMO, "知らない人だ")]
        elif frame in range(90, 94):
            reads = [read(LABEL, "あいなぷうMEMO"), read(MEMO, "井口さん嬉しい")]
        frames.append(reads)

    cards = build_cards(scan_of(*frames), [], []).offered

    assert [card.text for card in cards] == [
        "あいなぷうMEMO / 知らない人だ",
        "あいなぷうMEMO / 井口さん嬉しい",
    ]


# A name plate or photo label beside a big caption is its own card (owner's
# call, 2026-10-28): the label says who, the caption is what is said.
_PLATE_AND_CAPTION = {
    "plate over a full-width caption": [
        read((0.832, 0.577, 0.928, 0.652), "ラランド"),
        read((0.826, 0.622, 0.943, 0.724), "サーヤ"),
        read((0.003, 0.731, 0.996, 0.999), "最後の大根痺れました"),
    ],
    "recommender plate over a caption": [
        read((0.697, 0.503, 0.764, 0.558), "推薦人"),
        read((0.758, 0.557, 0.901, 0.627), "屋敷裕政"),
        read((0.770, 0.629, 0.890, 0.669), "ニューヨーク"),
        read((0.163, 0.686, 0.809, 0.856), "やってる事カリスマ性"),
    ],
    "photo label overlapping a caption": [
        read((0.766, 0.656, 0.960, 0.726), "中学時代津田"),
        read((0.110, 0.702, 0.895, 0.999), "そんな訳ない!!"),
    ],
}


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            "plate over a full-width caption",
            marks=pytest.mark.xfail(
                strict=True,
                reason="known gap: a plate as big as a lead-in joins the caption",
            ),
        ),
        "recommender plate over a caption",
        "photo label overlapping a caption",
    ],
)
def test_a_name_plate_and_the_caption_beside_it_are_two_cards(case: str):
    reads = _PLATE_AND_CAPTION[case]
    *plate, caption = reads

    cards = build_cards(scan_of(*[reads] * 4), [], []).cards

    assert sorted(card.text for card in cards) == sorted(
        [" / ".join(line.text for line in plate), caption.text]
    )


def test_a_big_caption_does_not_join_a_small_line_it_shares_a_row_with():
    # 背徳フライデー 0:29: the caption's box reaches up into the row of the
    # small English tagline under a name plate, so the two read as one row;
    # their characters differ 3.8-4.7 times, so the caption is its own card.
    plate = [
        read((0.709, 0.482, 0.929, 0.569), "体重約190kg"),
        read((0.704, 0.554, 0.935, 0.664), "大鶴肥満"),
        read((0.747, 0.648, 0.893, 0.713), "ママタルト"),
        read((0.595, 0.722, 0.696, 0.776), "Haitoku"),
        read((0.698, 0.720, 0.785, 0.777), "Secret"),
        read((0.783, 0.719, 0.881, 0.786), "Society"),
    ]
    caption = read((0.084, 0.746, 0.889, 0.999), "背徳秘密結社HSS")

    cards = build_cards(scan_of(*[[*plate, caption]] * 4), [], []).cards

    assert sorted(card.text for card in cards) == sorted(
        [" / ".join(line.text for line in plate), caption.text]
    )


def test_a_footnote_under_a_big_title_is_its_own_card():
    frames = [
        [
            read(
                (0.127, 0.020, 0.975, 0.148), "芸人1000人が選ぶ今年面白かった芸人TOP10"
            ),
            read((0.719, 0.153, 0.974, 0.183), "2025年12月20日に放送されたものです"),
        ]
    ] * 4

    cards = build_cards(scan_of(*frames), [], []).cards

    assert sorted(card.text for card in cards) == [
        "2025年12月20日に放送されたものです",
        "芸人1000人が選ぶ今年面白かった芸人TOP10",
    ]


# Vertical and horizontal lines (owner's calls, 2026-10-28): they share a card
# only as a short, smaller label and its text, whichever way each is set.
_LABEL_AND_TEXT = {
    "vertical label before a caption": [
        read((0.020, 0.801, 0.056, 0.974), "このあと"),
        read((0.057, 0.799, 0.199, 0.881), "2025年"),
        read((0.046, 0.855, 0.473, 0.990), "一番面白かった芸人を発表"),
    ],
    "vertical label inside a caption panel": [
        read((0.158, 0.740, 0.181, 0.952), "私の好きは"),
        read((0.141, 0.596, 0.900, 0.999), "ロバート"),
    ],
    "vertical tag beside a reason": [
        read((0.029, 0.692, 0.315, 0.756), "ケツナダル(ワースト2)"),
        read((0.033, 0.777, 0.086, 0.956), "理由"),
        read((0.078, 0.770, 0.958, 0.970), "誕生日を理由に仕事を断る。"),
    ],
    "vertical name beside an answer": [
        read((0.353, 0.664, 0.395, 0.796), "大吉"),
        read((0.395, 0.669, 0.649, 0.793), "うさぎとかめ"),
    ],
}


@pytest.mark.parametrize("case", list(_LABEL_AND_TEXT))
def test_a_label_set_the_other_way_stays_with_its_text(case: str):
    reads = _LABEL_AND_TEXT[case]

    (card,) = build_cards(scan_of(*[reads] * 4), [], []).cards

    assert {line.text for line in card.lines} == {read.text for read in reads}


_SET_APART = {
    "speech bubble beside a vertical caption": (
        [
            read((0.839, 0.000, 0.999, 0.829), "食べたくて"),
            read((0.721, 0.019, 0.903, 0.999), "座る前に注文"),
        ],
        [read((0.268, 0.450, 0.752, 0.755), "親子丼!!")],
    ),
    "vertical poster name beside a caption": (
        [read((0.655, 0.000, 0.760, 0.853), "三遊亭鳳月")],
        [read((0.040, 0.852, 0.497, 0.964), "落語家さんは歯が命!!")],
    ),
    "long small caption under a vertical place sign": (
        [read((0.424, 0.167, 0.450, 0.280), "公園")],
        [read((0.455, 0.276, 0.517, 0.298), "空気が普通です")],
    ),
}


@pytest.mark.parametrize("case", list(_SET_APART))
def test_vertical_and_horizontal_text_are_two_cards(case: str):
    vertical, horizontal = _SET_APART[case]

    cards = build_cards(scan_of(*[[*vertical, *horizontal]] * 4), [], []).cards

    assert sorted(card.text for card in cards) == sorted(
        [" / ".join(line.text for line in vertical), horizontal[0].text]
    )
    assert [card.vertical for card in cards if card.text == horizontal[0].text] == [
        False
    ]


@pytest.mark.parametrize(
    ("boxes", "vertical"),
    [
        # A name plate of 座王: a line on the player, the duo, the name, and 後攻 in the
        # biggest letters, in a column at its end.
        (
            [
                (0.547, 0.757, 0.654, 0.820),
                (0.537, 0.829, 0.654, 0.879),
                (0.523, 0.873, 0.665, 0.980),
                (0.452, 0.797, 0.533, 0.996),
            ],
            False,
        ),
        # A picture of a magazine's cover, half its lines in columns: the biggest tells.
        (
            [
                (0.936, 0.663, 0.970, 0.864),
                (0.662, 0.851, 0.712, 0.923),
                (0.815, 0.789, 0.832, 0.896),
                (0.877, 0.864, 0.956, 0.898),
                (0.897, 0.825, 0.935, 0.868),
            ],
            False,
        ),
        # A column with a small label in a row.
        ([(0.721, 0.200, 0.803, 0.999), (0.700, 0.120, 0.820, 0.170)], True),
    ],
    ids=["name plate", "half and half", "label"],
)
def test_a_card_is_set_as_its_biggest_letters_unless_most_of_it_is_not(
    boxes: list[tuple[float, float, float, float]], vertical: bool
):
    assert set_vertically(boxes) == vertical


def test_a_vertical_card_reads_its_columns_right_to_left():
    frames = [
        [
            read((0.721, 0.019, 0.903, 0.999), "座る前に注文"),
            read((0.839, 0.000, 0.999, 0.829), "食べたくて"),
        ]
    ] * 4

    (card,) = build_cards(scan_of(*frames), [], []).cards

    assert card.vertical
    assert card.text == "食べたくて / 座る前に注文"


def test_a_long_running_title_does_not_label_a_vertical_caption():
    # The segment title stays up for minutes; it sits flush on a vertical
    # caption, which it would otherwise label (unrounded boxes: they sit just
    # within a touch of each other).
    title = read(
        (0.53542, 0.02315, 0.97552, 0.0713),
        "数多の賞レースを制した極み人COWCOW多田健二",
    )
    caption = read((0.45573, 0.09537, 0.54896, 0.81389), "へぼを見せてらう")
    frames = [[title] for _ in range(130)] + [[title, caption]] * 4

    cards = build_cards(scan_of(*frames), [], []).offered

    assert [card.text for card in cards] == ["へぼを見せてらう"]


def test_a_long_running_title_does_not_label_a_vertical_caption_through_a_tag():
    # A short horizontal tag beside the caption joins it as a label; the
    # title, set the tag's way, still does not label the caption.
    title = read(
        (0.53542, 0.02315, 0.97552, 0.0713),
        "数多の賞レースを制した極み人COWCOW多田健二",
    )
    caption = read((0.45573, 0.09537, 0.54896, 0.81389), "へぼを見せてらう")
    tag = read((0.550, 0.400, 0.600, 0.440), "えっ")
    frames = [[title] for _ in range(130)] + [[title, caption, tag]] * 4

    (card,) = build_cards(scan_of(*frames), [], []).offered

    assert {line.text for line in card.lines} == {"へぼを見せてらう", "えっ"}


def test_a_long_running_group_name_labels_the_vertical_name_plate_it_heads():
    # Columns side by side are measured like stacked rows, so the group name
    # (on screen all episode elsewhere) is the plate's label, read first.
    group = read((0.871, 0.056, 0.918, 0.380), "かまいたち")
    name = read((0.821, 0.053, 0.884, 0.393), "濱家隆")
    frames = up_elsewhere(group, name)

    (card,) = build_cards(scan_of(*frames), [], []).offered

    assert card.vertical
    assert card.text == "かまいたち / 濱家隆"


def test_vertical_captions_a_column_apart_are_two_cards():
    # No reviewed episode had one yet: the caption's real box, and a second
    # one a column's width to its left (a column-length share let them join).
    right = read((0.45573, 0.09537, 0.54896, 0.81389), "へぼを見せてらう")
    left = read((0.27, 0.09537, 0.36323, 0.81389), "まだまだ")
    frames = [[right, left]] * 4

    cards = build_cards(scan_of(*frames), [], []).cards

    assert sorted(card.text for card in cards) == ["へぼを見せてらう", "まだまだ"]


def test_a_plate_split_by_a_long_running_column_is_one_card():
    # Its middle column's text is also the corner title, so it is recurring
    # and the plate's other columns sit a column apart (real boxes).
    name = read((0.931, 0.326, 0.972, 0.971), "パンサーオガタタカヒロ")
    event = read((0.887, 0.331, 0.928, 0.910), "足つぼルームランナー")
    title = read((0.849, 0.548, 0.892, 0.977), "世界記録保持者")
    frames = up_elsewhere(event, name, title)

    (card,) = build_cards(scan_of(*frames), [], []).offered

    assert card.text == "パンサーオガタタカヒロ / 足つぼルームランナー / 世界記録保持者"


def test_a_long_running_score_between_two_plates_does_not_join_them():
    # Only Japanese text bridges: a score readout between two contestants'
    # plates (real boxes) leaves them two cards.
    score = read((0.066, 0.081, 0.183, 0.243), "1 pt")
    upper = read((0.089, 0.029, 0.155, 0.102), "津田")
    lower = read((0.089, 0.270, 0.156, 0.344), "石井")
    frames = up_elsewhere(score, upper, lower)

    cards = build_cards(scan_of(*frames), [], []).offered

    assert sorted(card.text for card in cards) == ["1 pt / 石井", "津田 / 1 pt"]


def test_a_long_running_vertical_tag_still_labels_the_text_beside_it():
    tag = read((0.033, 0.777, 0.086, 0.956), "理由")
    who = read((0.029, 0.692, 0.315, 0.756), "ケツナダル(ワースト2)")
    reason = read((0.078, 0.770, 0.958, 0.970), "誕生日を理由に仕事を断る。")
    frames = up_elsewhere(tag, who, reason)

    (card,) = build_cards(scan_of(*frames), [], []).offered

    assert card.text == "ケツナダル(ワースト2) / 理由 / 誕生日を理由に仕事を断る。"


# Recurring text filmed in the scene (a shirt print) or edited in (a label),
# with real boxes and times as `telop_probe.py lines` prints them.

type Shown = tuple[float, float, tuple[float, float, float, float], str]


def shown(*lines: Shown) -> TelopScan:
    """Each text read at its box from its first to its last frame's moment."""
    frames: list[list[TextRead]] = [
        [] for _ in range(round(max(end for _, end, _, _ in lines) * 2 + 0.5))
    ]
    for start, end, box, text in lines:
        for frame in range(round(start * 2 - 0.5), round(end * 2 - 0.5) + 1):
            frames[frame].append(read(box, text))
    return scan_of(*frames)


# A shirt print, filmed all through the location: over a minute in all, but
# moving and rescaling with the shot.
_SHIRT: list[Shown] = [
    (start, end, box, "ENTRY.")
    for start, end, box in [
        (6.25, 8.25, (0.526, 0.439, 0.573, 0.468)),
        (8.75, 13.75, (0.594, 0.643, 0.680, 0.699)),
        (18.25, 23.25, (0.593, 0.610, 0.691, 0.669)),
        (37.75, 38.75, (0.455, 0.251, 0.489, 0.277)),
        (39.25, 41.25, (0.433, 0.274, 0.470, 0.306)),
        (41.75, 44.75, (0.554, 0.590, 0.652, 0.657)),
        (57.75, 58.75, (0.588, 0.629, 0.677, 0.688)),
        (59.25, 73.25, (0.593, 0.562, 0.673, 0.640)),
        (78.25, 78.75, (0.602, 0.426, 0.642, 0.465)),
        (80.25, 80.75, (0.546, 0.440, 0.585, 0.479)),
        (86.75, 87.75, (0.759, 0.587, 0.849, 0.640)),
        (102.25, 102.75, (0.590, 0.525, 0.668, 0.581)),
        (139.75, 141.25, (0.591, 0.668, 0.690, 0.731)),
        (147.25, 147.75, (0.618, 0.493, 0.676, 0.528)),
        (148.25, 149.75, (0.611, 0.446, 0.668, 0.487)),
        (150.25, 151.25, (0.664, 0.461, 0.724, 0.500)),
        (151.75, 154.25, (0.646, 0.500, 0.715, 0.542)),
        (174.25, 178.25, (0.584, 0.461, 0.642, 0.500)),
        (179.25, 180.75, (0.579, 0.509, 0.638, 0.554)),
        (181.75, 183.75, (0.614, 0.488, 0.679, 0.537)),
        (188.25, 189.25, (0.559, 0.524, 0.624, 0.572)),
    ]
]


def test_a_shirt_print_does_not_label_the_name_plate_under_it():
    # The plate's group name is also the corner title, so it labels the
    # plate; the print over the plate, shown as long, does not.
    plate: list[Shown] = [
        (1.25, 5.75, (0.608, 0.707, 0.714, 0.800), "ENTRY."),
        (1.75, 5.75, (0.654, 0.782, 0.740, 0.830), "のリーダー"),
        (1.75, 5.75, (0.577, 0.826, 0.673, 0.867), "かまいたち"),
        (1.75, 5.75, (0.599, 0.861, 0.778, 0.946), "濱家隆一"),
    ]
    title: Shown = (7.75, 89.75, (0.017, 0.013, 0.168, 0.078), "かまいたちの掟")

    cards = build_cards(shown(*plate, *_SHIRT, title), [], []).offered

    assert cards[0].text == "のリーダー / かまいたち / 濱家隆一"


# A corner title, shown again as two vertical name plates come up, so it
# starts with them.
_PLATES_TITLE: list[Shown] = [
    (15.75, 73.75, (0.183, 0.003, 0.344, 0.134), "仕掛十人"),
    (81.75, 86.75, (0.184, 0.006, 0.343, 0.123), "仕掛人"),
    (154.25, 192.75, (0.184, 0.004, 0.342, 0.123), "仕掛十人"),
]

# A corner title shown again as a vertical card comes up sits diagonally off
# the card's top, further sideways than the card's characters are big.
_CORNER_TITLE_OFF_A_VERTICAL_CARD: dict[str, list[Shown]] = {
    "name plate across the picture": [
        *_PLATES_TITLE,
        (81.25, 84.75, (0.738, 0.106, 0.966, 0.999), "町田和樹"),
    ],
    "caption in the middle": [
        (1674.75, 1750.75, (0.036, 0.047, 0.170, 0.099), "相席食堂"),
        (1753.25, 1800.25, (0.036, 0.047, 0.170, 0.099), "相席食堂"),
        (1754.25, 1758.25, (0.456, 0.095, 0.549, 0.814), "へぼを見せてらう"),
    ],
}


@pytest.mark.parametrize("case", list(_CORNER_TITLE_OFF_A_VERTICAL_CARD))
def test_a_corner_title_does_not_label_a_vertical_card_off_to_one_side(case: str):
    lines = _CORNER_TITLE_OFF_A_VERTICAL_CARD[case]

    cards = build_cards(shown(*lines), [], []).offered

    assert [card.text for card in cards] == [lines[-1][3]]


def test_a_corner_title_does_not_label_the_vertical_name_plate_under_it():
    # The other plate sits flush under the title.
    plate: Shown = (81.25, 84.75, (0.039, 0.106, 0.261, 0.892), "佐木隆史")

    cards = build_cards(shown(*_PLATES_TITLE, plate), [], []).offered

    assert [card.text for card in cards] == ["佐木隆史"]


def test_a_tag_kept_up_through_each_run_labels_the_card_it_comes_up_with():
    # The timing tag stays up through each run and labels the run's opening
    # card, ~7 % of its time there: just above `_LABELLING`.
    tag: list[Shown] = [
        (start, end, (0.721, 0.885, 0.887, 0.967), "タイム計測中")
        for start, end in [
            (551.75, 565.75),
            (570.75, 590.25),
            (671.75, 702.75),
            (709.25, 763.75),
            (962.25, 981.25),
            (986.75, 1072.75),
            (1080.25, 1132.25),
            (1342.25, 1383.75),
            (1390.25, 1437.25),
        ]
    ]
    runs: list[Shown] = [
        line
        for start, end in [(671.75, 679.75), (962.25, 969.75), (1342.25, 1349.75)]
        for line in (
            (start, end, (0.718, 0.701, 0.862, 0.765), "20秒後から"),
            (start, end, (0.716, 0.778, 0.890, 0.879), "徐々にスピードUP"),
        )
    ]

    cards = build_cards(shown(*tag, *runs), [], []).offered

    assert [card.text for card in cards] == [
        "20秒後から / 徐々にスピードUP / タイム計測中"
    ] * 3


def test_a_label_set_at_one_size_labels_its_plate_wherever_the_plate_is():
    # Each recommender's plate sits elsewhere; its label keeps its size.
    labels: list[Shown] = [
        (start, end, box, "推薦人")
        for start, end, box in [
            (80.75, 92.75, (0.106, 0.576, 0.176, 0.633)),
            (106.25, 114.25, (0.682, 0.457, 0.757, 0.519)),
            (132.25, 142.25, (0.134, 0.536, 0.209, 0.597)),
            (193.75, 201.75, (0.706, 0.606, 0.786, 0.670)),
            (251.25, 269.75, (0.682, 0.414, 0.758, 0.474)),
            (281.25, 289.25, (0.026, 0.577, 0.094, 0.632)),
            (356.75, 365.75, (0.107, 0.592, 0.176, 0.647)),
            (457.25, 471.75, (0.114, 0.533, 0.181, 0.586)),
        ]
    ]
    plate: list[Shown] = [
        (80.75, 92.75, (0.151, 0.631, 0.330, 0.703), "浦井のりひろ"),
        (80.75, 92.75, (0.182, 0.701, 0.298, 0.742), "男性ブランコ"),
    ]

    cards = build_cards(shown(*labels, *plate), [], []).offered

    assert cards[0].text == "推薦人 / 浦井のりひろ / 男性ブランコ"


# A board whose wording is afterwards kept up as the corner title, so it is
# recurring text row by row; only its date is fresh. The first row sits
# flush under the date and labels the card, and the second row touches rows
# only. (Times moved 1570 s earlier.)
_BOARD: list[Shown] = [
    (10.25, 15.75, (0.027, 0.705, 0.273, 0.763), "2024年4月3日0A"),
    (10.25, 15.75, (0.154, 0.769, 0.415, 0.865), "心霊スポト"),
    (10.25, 15.75, (0.151, 0.856, 0.795, 0.960), "怒った管理人が出てくる方が怖い"),
    (
        30.25,
        571.75,
        (0.018, 0.018, 0.727, 0.093),
        "心霊スポット幽霊が出てくるより怒った管理人が出てくる方が怖い",
    ),
]
_BOARD_HALF_ROW = ((0.402, 0.772, 0.783, 0.864), "幽霊が出てくるより")


def test_a_board_kept_up_afterwards_as_the_corner_title_keeps_all_its_rows():
    # The first row's right half fades in 1.5 s after the board.
    half_row: Shown = (11.75, 15.75, *_BOARD_HALF_ROW)

    cards = build_cards(shown(*_BOARD, half_row), [], []).offered

    assert [card.text for card in cards] == [
        "2024年4月3日0A / 心霊スポト / 幽霊が出てくるより / 怒った管理人が出てくる方が怖い"
    ]


def test_a_recurring_line_up_for_under_half_a_card_s_time_is_not_its_row():
    # The same line read for the board's last 2.5 s only (an invented time),
    # as a logo, a print or a whiteboard line is read for a moment by a card.
    read_late: Shown = (13.75, 15.75, *_BOARD_HALF_ROW)

    cards = build_cards(shown(*_BOARD, read_late), [], []).offered

    assert [card.text for card in cards] == [
        "2024年4月3日0A / 心霊スポト / 怒った管理人が出てくる方が怖い"
    ]


# A debate's topic, first shown full screen and then kept up as the corner
# title; the guests' stands on the set carry its two sides in small type.
_TOPIC_CARD: list[Shown] = [
    (59.75, 62.25, (0.153, 0.127, 0.845, 0.388), "M-1グランプリ"),
    (59.75, 62.25, (0.543, 0.394, 0.964, 0.665), "大人数で"),
    (59.75, 62.25, (0.052, 0.412, 0.444, 0.657), "ひとりで"),
    (59.75, 62.25, (0.447, 0.543, 0.552, 0.688), "or"),
    (59.75, 62.25, (0.614, 0.619, 0.889, 0.817), "観たい"),
    (59.75, 62.25, (0.107, 0.619, 0.379, 0.814), "観たい"),
]
_TOPIC_TITLE: Shown = (
    62.75,
    317.75,
    (0.572, 0.043, 0.958, 0.084),
    "徹底討論「M-1グランプリ大人数で観たいorひとりで観たい」",
)
_STANDS: list[Shown] = [
    line
    for start, end in [(98.25, 109.25), (114.25, 120.25)]
    for line in (
        (start, end, (0.536, 0.813, 0.626, 0.870), "ひとりで"),
        (start, end, (0.341, 0.815, 0.438, 0.872), "大人数で"),
        (start, end, (0.552, 0.857, 0.606, 0.899), "観たい"),
        (start, end, (0.360, 0.861, 0.415, 0.900), "観たい"),
    )
]


def test_a_full_screen_card_in_the_corner_title_s_words_is_offered():
    # Every line's words recur in the corner title and on the stands, but
    # the card is shown in its place once.
    cards = build_cards(shown(*_TOPIC_CARD, _TOPIC_TITLE, *_STANDS), [], []).offered

    assert [card.text for card in cards] == [
        "M-1グランプリ / ひとりで / or / 大人数で / 観たい / 観たい"
    ]


def test_a_segment_logo_shown_again_in_its_place_is_not_offered():
    # The segment's logo opens each debate full screen; the set's screen
    # shows it all through.
    screen: list[Shown] = [
        (start, end, (0.288, 0.118, 0.883, 0.467), "クライシス討論")
        for start, end in [
            (0.25, 7.25),
            (46.25, 55.25),
            (98.25, 109.25),
            (114.25, 120.25),
            (199.25, 209.75),
            (238.25, 250.25),
            (265.75, 285.25),
        ]
    ]
    logo: list[Shown] = [
        (55.75, 58.75, (0.222, 0.267, 0.961, 0.738), "クライシス討論"),
        (318.25, 321.75, (0.189, 0.268, 0.961, 0.738), "クライシス討論"),
    ]

    assert build_cards(shown(*screen, *logo), [], []).offered == []


# A guest's plate (her stance, name and job), re-shown each time she speaks
# through two debates: over a minute in all, each stance also in its
# debate's corner title.
_GUEST_PLATES: list[Shown] = [
    *(
        line
        for start, end, stance in [
            (92.75, 97.75, "ひとりで観たい"),
            (120.75, 134.25, "ひとりで観たい"),
            (156.25, 163.25, "ひとりで観たい"),
            (187.25, 198.75, "ひとりで観たい"),
            (354.75, 359.75, "自分もかまれる"),
            (375.75, 377.75, "自分もかまれる"),
            (385.25, 390.25, "自分もかまれる"),
            (407.25, 413.25, "自分もかまれる"),
            (425.25, 429.25, "自分もかまれる"),
            (463.25, 467.25, "自分もかまれる"),
            (495.75, 499.25, "自分もかまれる"),
        ]
        for line in (
            (start, end, (0.510, 0.759, 0.646, 0.825), stance),
            (start, end, (0.434, 0.830, 0.566, 0.913), "木島望"),
            (start, end, (0.470, 0.907, 0.533, 0.944), "トリマー"),
        )
    ),
    _TOPIC_TITLE,
    (
        326.25,
        639.75,
        (0.571, 0.039, 0.960, 0.086),
        "徹底討論「親友がゾンビになったら自分もかまれるor逃げる」",
    ),
]


def test_a_cast_member_s_plate_re_shown_through_the_episode_is_offered():
    cards = build_cards(shown(*_GUEST_PLATES), [], cast=["木島 望"]).offered

    assert [card.text for card in cards] == [
        *["ひとりで観たい / 木島望 / トリマー"] * 4,
        *["自分もかまれる / 木島望 / トリマー"] * 7,
    ]


def test_a_re_shown_plate_without_a_cast_name_stays_recurring():
    assert build_cards(shown(*_GUEST_PLATES), [], []).offered == []


def test_a_logo_naming_the_host_is_not_a_plate():
    # The show's corner logo, re-shown after each cut all through the
    # episode (real boxes, times invented): its name is up far longer than
    # a plate's.
    logo: list[Shown] = [
        line
        for start in range(0, 600, 20)
        for line in (
            (start + 2.25, start + 14.25, (0.814, 0.810, 0.896, 0.890), "大悟"),
            (start + 2.25, start + 14.25, (0.752, 0.868, 0.979, 0.987), "芸人領収書"),
        )
    ]

    assert build_cards(shown(*logo), [], cast=["大悟"]).offered == []


def test_a_title_card_s_rows_copied_into_a_card_are_not_offered_again():
    # A 説 card whose wording is then the corner title; OCR misreads that
    # title's カラオケ as 力うオケ, so that row is fresh and the card is built
    # around it with every other row copied in. The title card rule must not
    # offer those rows a second time.
    title = (
        "平原綾香の「Jupiter」力うオケで歌うとき冒頭の「Everyday」を"
        "地声より高く入ったら一巻の終わり"
    )
    lines: list[Shown] = [
        (89.75, 98.75, (0.190, 0.141, 0.795, 0.366), "平原綾香の[Jupiter]"),
        (89.75, 98.75, (0.216, 0.322, 0.782, 0.522), "カラオケで歌うとき"),
        (
            89.75,
            98.75,
            (0.009, 0.472, 0.991, 0.732),
            "冒頭の「Every day」を地声より高く入つたら",
        ),
        (89.75, 98.75, (0.230, 0.652, 0.754, 0.880), "一巻の終わり説"),
        (99.75, 292.75, (0.021, 0.020, 0.757, 0.090), title),
        (297.75, 339.25, (0.021, 0.027, 0.878, 0.084), title),
    ]

    cards = build_cards(shown(*lines), [], []).offered

    assert [card.text for card in cards] == [
        (
            "平原綾香の[Jupiter] / カラオケで歌うとき / "
            "冒頭の「Every day」を地声より高く入つたら / 一巻の終わり説"
        )
    ]


def test_a_recurring_row_two_cards_could_claim_joins_neither():
    # A wall of titles: two fresh lines, each over a recurring row of its
    # own, and one more recurring row under both.
    fresh = [read((0.1, 0.5, 0.3, 0.56), "あさ"), read((0.5, 0.5, 0.7, 0.56), "よる")]
    fixtures = [
        read((0.1, 0.57, 0.3, 0.63), "その一"),
        read((0.5, 0.57, 0.7, 0.63), "その二"),
        read((0.1, 0.64, 0.7, 0.70), "共通の行"),
    ]
    away = [
        line.model_copy(
            update={
                "box": (line.box[0], line.box[1] - 0.4, line.box[2], line.box[3] - 0.4)
            }
        )
        for line in fixtures
    ]
    frames = [away] * 130 + [[]] * 4 + [[*fresh, *fixtures]] * 4

    cards = build_cards(scan_of(*frames), [], []).offered

    assert sorted(card.text for card in cards) == ["あさ / その一", "よる / その二"]
