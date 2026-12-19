from __future__ import annotations

from typing import TYPE_CHECKING

from grillmaster.telop.boards import find_boards, render_board
from grillmaster.telop.scan import CardKind, CardLine, TelopCard, TelopCards

if TYPE_CHECKING:
    from grillmaster.telop.scan import Box


def card(
    number: int,
    *lines: tuple[str, Box],
    kind: CardKind = CardKind.CANDIDATE,
    start: float = 10.0,
    end: float = 20.0,
    echoes: tuple[int, ...] = (),
) -> TelopCard:
    return TelopCard(
        id=number,
        start=start,
        end=end,
        kind=kind,
        lines=[
            CardLine(text=text, box=box, echoes_speech=n in echoes)
            for n, (text, box) in enumerate(lines, 1)
        ],
    )


# 芸人総選挙2026 part 1, 34:56, its first rows: one card of two columns of
# names and scores (a bigger one, so laid out line by line), the score of a
# row as a card without Japanese, a name seen all episode, and the heading.
HEADING = card(
    1,
    ("2026タレント番組出演本数ランキング", (0.05, 0.16, 0.75, 0.25)),
    kind=CardKind.RECURRING,
)
COLUMNS = card(
    2,
    ("設楽統(バナナマン)", (0.08, 0.27, 0.33, 0.34)),
    ("556", (0.36, 0.27, 0.43, 0.34)),
    ("博多大吉(博多華丸・大吉)", (0.56, 0.27, 0.81, 0.34)),
    ("澤部佑(ハライチ)", (0.08, 0.36, 0.33, 0.43)),
    ("527", (0.36, 0.36, 0.43, 0.43)),
    ("春日俊彰(オードリー)", (0.56, 0.36, 0.81, 0.43)),
    echoes=(4,),
)
SCORE = card(3, ("362", (0.84, 0.27, 0.91, 0.34)))
KAWASHIMA = card(
    4, ("川島明(麒麟)", (0.08, 0.45, 0.30, 0.52)), kind=CardKind.RECURRING, start=10.4
)
HIRAKO = card(
    5,
    ("アルコ&ピース", (0.56, 0.44, 0.70, 0.47)),
    ("平子祐希", (0.56, 0.47, 0.75, 0.52)),
    start=10.9,
)


def test_what_comes_up_together_is_laid_out_as_on_screen():
    later = card(6, ("今年は二人とも", (0.2, 0.8, 0.8, 0.9)), start=14.0)

    (board,) = find_boards(
        TelopCards(cards=[HEADING, COLUMNS, SCORE, KAWASHIMA, HIRAKO, later])
    )

    assert render_board(board).splitlines() == [
        "### 10.0-20.0",
        "[1.1*] 2026タレント番組出演本数ランキング",
        "[2.1] 設楽統(バナナマン) | [2.2] 556 | [2.3] 博多大吉(博多華丸・大吉) | 362",
        '[2.4"] 澤部佑(ハライチ) | [2.5] 527 | [2.6] 春日俊彰(オードリー)',
        "[4.1*] 川島明(麒麟) | [5.1] アルコ&ピース / [5.2] 平子祐希",
    ]
    # The score is there to be read only.
    assert [each.id for each in board.answerable] == [1, 2, 4, 5]


def test_a_corner_title_that_stays_after_the_board_is_only_read():
    # 4,066 s was the longest one among the boards of 361 episodes.
    title = card(
        7,
        ("失敗人生から学ぼう", (0.7, 0.02, 0.95, 0.08)),
        kind=CardKind.RECURRING,
        end=900.0,
    )

    (board,) = find_boards(TelopCards(cards=[COLUMNS, HIRAKO, title]))

    assert board.end == 20.0
    assert [each.id for each in board.answerable] == [2, 5]
    assert "\n失敗人生から学ぼう\n" in render_board(board)


def test_a_label_copied_into_a_card_is_shown_once():
    label = ("熊元MEMO", (0.1, 0.1, 0.2, 0.13))
    memos = [
        card(n, label, (f"メモその{n}", (0.1 * n, 0.15, 0.1 * n + 0.08, 0.2)))
        for n in range(1, 7)
    ]
    fixture = card(9, label, kind=CardKind.RECURRING)

    (board,) = find_boards(TelopCards(cards=[*memos, fixture]))

    assert "[9.1" not in render_board(board)


def test_a_few_cards_or_mostly_recurring_text_are_no_board():
    logos = [
        card(n, (f"ロゴ{n}番", (0.1 * n, 0.1, 0.1 * n + 0.08, 0.2)), kind=kind)
        for n, kind in enumerate([CardKind.RECURRING] * 6 + [CardKind.CANDIDATE] * 2)
    ]

    assert find_boards(TelopCards(cards=[COLUMNS, SCORE])) == []
    assert find_boards(TelopCards(cards=logos)) == []
