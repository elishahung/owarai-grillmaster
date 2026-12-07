from __future__ import annotations

import pytest

from grillmaster.agents.errors import ValidationFailure
from grillmaster.asr.model import WordToken
from grillmaster.reveals.find import (
    MIN_LEAD_S,
    DraftBlock,
    RevealCut,
    RevealsAnswer,
    draft_blocks,
    make_validator,
    render_draft,
    to_reveals,
)


def chars(
    text: str, start: float, speaker: str | None = "speaker_0", step: float = 0.1
) -> list[WordToken]:
    """One token per character, `step` seconds each, from `start`."""
    return [
        WordToken(char, start + i * step, start + (i + 1) * step, speaker)
        for i, char in enumerate(text)
    ]


# Block 1: a setup, a held pause, the verdict; block 2: another voice later.
TOKENS = [
    *chars("まあこの書類、まあ、", 0.0),
    *chars("却下。", 2.0),
    *chars("うそ！", 5.0, "speaker_1"),
]


@pytest.fixture
def blocks() -> tuple[DraftBlock, ...]:
    return draft_blocks(TOKENS)


def cut(block: int, answer: str) -> RevealCut:
    return RevealCut(block=block, answer=answer, kind="result", reason="判定")


def test_the_draft_is_the_transcript_without_cuts(blocks: tuple[DraftBlock, ...]):
    assert [
        (block.index, block.start, "".join(token.text for token in block.tokens))
        for block in blocks
    ] == [(1, 0.0, "まあこの書類、まあ、却下。"), (2, 5.0, "うそ！")]


def test_the_draft_marks_voices_and_pauses(blocks: tuple[DraftBlock, ...]):
    assert render_draft(blocks) == (
        "1\t0.0\t[V1] まあこの書類、まあ、[1.0s]却下。\n2\t5.0\t[V2] うそ！"
    )


def test_a_cut_is_anchored_to_its_answers_first_token(
    blocks: tuple[DraftBlock, ...],
):
    reveals = to_reveals(RevealsAnswer(cuts=[cut(1, "却下")]), blocks)

    (item,) = reveals.items
    assert (item.block, item.time, item.lead, item.answer) == (1, 2.0, 2.0, "却下")
    assert reveals.cuts == (2.0,)


def test_a_cut_too_close_to_its_block_start_is_dropped():
    tokens = chars("ええ、却下。", 0.0)
    blocks = draft_blocks(tokens)
    assert tokens[3].start < MIN_LEAD_S

    assert to_reveals(RevealsAnswer(cuts=[cut(1, "却下")]), blocks).items == []


def test_the_draft_leaves_a_voiceless_token_untagged():
    tokens = [*chars("はい。", 0.0, "speaker_0"), *chars("どうも。", 0.3, None)]

    assert render_draft(draft_blocks(tokens)) == "1\t0.0\t[V1] はい。 どうも。"


def test_the_same_cut_is_kept_once(blocks: tuple[DraftBlock, ...]):
    answer = RevealsAnswer(cuts=[cut(1, "却下。"), cut(1, "却下")])

    assert to_reveals(answer, blocks).cuts == (2.0,)


@pytest.mark.parametrize(
    ("bad", "problem"),
    [
        (cut(3, "却下"), "block 3 is not in the transcript"),
        (cut(1, "承認"), "`承認` is not in its text"),
        (cut(1, "まあ"), "`まあ` occurs 2 times"),
        (cut(1, " "), "the answer is empty"),
    ],
)
def test_the_validator_asks_for_an_anchored_quote(
    blocks: tuple[DraftBlock, ...], bad: RevealCut, problem: str
):
    validate = make_validator({block.index: block for block in blocks})
    validate(RevealsAnswer(cuts=[cut(1, "却 下")]))

    with pytest.raises(ValidationFailure, match=problem):
        validate(RevealsAnswer(cuts=[cut(1, "却下"), bad]))


def test_a_cut_too_close_to_the_cut_before_it_is_dropped():
    # A ranking read out in one block: each kept cut opens a block, so a cut
    # 0.6 s after the one before it would leave a flash.
    blocks = draft_blocks(chars("一位はA、二位はB、三位はC。", 0.0, step=0.3))
    answer = RevealsAnswer(cuts=[cut(1, "三位はC"), cut(1, "二位はB"), cut(1, "B、")])

    reveals = to_reveals(answer, blocks)

    assert [(item.answer, item.lead) for item in reveals.items] == [
        ("二位はB", 1.5),
        ("B、", 0.9),
    ]


def test_a_quote_must_start_where_a_subtitle_can_open():
    blocks = draft_blocks(chars("優勝はリーさん。", 0.0))
    validate = make_validator({block.index: block for block in blocks})

    with pytest.raises(ValidationFailure, match="does not start on a word"):
        validate(RevealsAnswer(cuts=[cut(1, "ーさん")]))
