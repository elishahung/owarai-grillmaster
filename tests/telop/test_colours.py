"""What the colours a model reads off a text make of it (`colours.py`), and how it is
asked (`colour_model.py`), on readings of real cards."""

from __future__ import annotations

import json
import weakref
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest

from grillmaster.telop import colour_model
from grillmaster.telop.colour_model import STILL, ColourModel
from grillmaster.telop.colours import (
    PLAIN,
    WHITE_IN_BLACK,
    Letter,
    Look,
    Reading,
    colours_of,
)
from grillmaster.telop.errors import TelopError

if TYPE_CHECKING:
    from pathlib import Path

    from grillmaster.telop.colours import Colour, LineColours

WHITE: Colour = (255, 255, 255)
BLACK: Colour = (0, 0, 0)
PINK: Colour = (254, 65, 109)


def read(
    *words: tuple[str, Colour, Colour | None], ground: Colour | None = None
) -> LineColours:
    """The colours of a line of `words`, each in one colour and outline."""
    letters = [
        Letter(each, colour, outline)
        for word, colour, outline in words
        for each in word
    ]
    return colours_of(Reading(letters, ground))


@pytest.mark.parametrize(
    ("letters", "outline", "ground", "look"),
    [
        ((115, 0, 207), None, (243, 117, 211), Look((115, 0, 207), (243, 117, 211))),
        ((239, 228, 40), BLACK, None, Look((239, 228, 40), BLACK)),
        (WHITE, None, (115, 0, 207), Look(WHITE, (115, 0, 207))),
        ((200, 20, 40), None, BLACK, Look((200, 20, 40), WHITE)),
        ((90, 90, 90), None, BLACK, WHITE_IN_BLACK),
        ((40, 40, 44), None, WHITE, PLAIN),
        ((230, 247, 251), (0, 211, 113), WHITE, Look(WHITE, (0, 211, 113))),
        (WHITE, None, None, WHITE_IN_BLACK),
        (WHITE, (68, 10, 8), None, WHITE_IN_BLACK),
        ((52, 200, 245), None, None, Look((52, 200, 245), BLACK)),
    ],
    ids=[
        "dark on a plate",
        "light in black",
        "white on a plate",
        "red on black does not read",
        "white fading in",
        "grey on white",
        "white in a green glow",
        "white on the picture",
        "white in nearly black",
        "light on the picture",
    ],
)
def test_a_translation_is_in_the_colours_of_its_text(
    letters: Colour, outline: Colour | None, ground: Colour | None, look: Look
):
    line = read(("言い過ぎ", letters, outline), ground=ground)

    assert line.look == look
    assert line.accents == []


def test_black_and_white_do_not_stand_out_from_each_other():
    line = read(
        ("津田さん", WHITE, BLACK), ("大丈夫", BLACK, WHITE), ("5人", PINK, None)
    )

    assert line.accents == ["5人"]
    assert set(line.looks) == {WHITE_IN_BLACK, Look(PINK, WHITE)}


def test_words_in_another_colour_are_told_from_the_rest():
    # かまいたちの掟 2026-12, 9:05.
    line = read(
        ("「飲む香水」", PINK, None),
        ("と称される", BLACK, None),
        ("高級茶", PINK, None),
        ground=(214, 213, 207),
    )

    # Mostly pink, but it is the pink that stands out of the black.
    assert line.look == Look(PINK, WHITE)
    assert line.rest == PLAIN
    assert line.accents == ["「飲む香水」", "高級茶"]
    assert line.look_of("称される") is None
    assert line.look_of("香水") == Look(PINK, WHITE)
    assert line.look_of("緑茶") is None


def test_words_said_plainly_first_are_found_where_they_stand_out():
    line = read(("ある意味", BLACK, None), ("ある", PINK, None), ground=WHITE)

    assert line.look_of("ある") == Look(PINK, WHITE)
    assert line.look_of("意味") is None


def test_brackets_go_with_the_words_in_them():
    # What the marks themselves are read in is not to be trusted.
    line = read(
        ("話題はまだまだ", BLACK, None),
        ("「", BLACK, None),
        ("白髪", PINK, None),
        ("」", BLACK, None),
        ground=WHITE,
    )

    assert line.accents == ["「白髪」"]


def test_one_letter_stands_out_only_when_its_colour_is_far_from_the_rest():
    cyan, orange = (19, 155, 207), (243, 150, 20)

    assert read(("お金", BLACK, None), ("5", cyan, None), ground=WHITE).accents == ["5"]
    shades = read(("選手", orange, None), ("の", (200, 90, 80), None), ground=WHITE)
    assert shades.accents == []


def test_the_first_letter_alone_is_not_believed():
    # 学歴不問大喜利 2026-12: the first letter of white on a blue brush was read as blue.
    line = read(("石", (36, 54, 201), (54, 48, 104)), ("田視点", WHITE, (8, 10, 21)))

    assert line.accents == []
    assert line.look == WHITE_IN_BLACK


def test_a_first_letter_read_wrong_goes_with_the_next():
    # 有吉クイズ 2026-11, 0:17.
    line = read(
        ("動", (199, 150, 7), (223, 218, 178)),
        ("物園で", (5, 160, 243), (253, 242, 153)),
        ("エサやり", (238, 121, 37), (244, 245, 173)),
    )

    assert line.accents == ["動物園で"]


def test_letters_not_on_the_picture_yet_do_not_stand_out():
    # 有吉クイズ 2026-11, 4:15: a text that comes up a letter at a time.
    line = read(
        ("魚介とかで使うなら", (244, 249, 247), (11, 145, 198)),
        ("肉・魚介担当に", (120, 124, 113), None),
    )

    assert line.accents == []


def test_letters_read_inside_out_are_the_same_text():
    # 有吉の夏休み 2026-11: small white letters in dark red, some read as dark in red.
    line = read(
        ("店内仕込みの手", (229, 230, 252), (76, 13, 4)),
        ("ごね", (40, 27, 36), (166, 97, 76)),
        ("パティ新鮮", (228, 232, 247), (77, 15, 4)),
    )

    assert line.accents == []


def test_an_outline_few_letters_show_counts_on_the_picture_only():
    glow, yellow = (206, 54, 30), (252, 210, 5)
    few = (("豪", yellow, glow), ("快", yellow, None), ("キ", yellow, None))

    assert read(*few).look == Look(yellow, glow)
    assert read(*few, ground=BLACK).look == Look(yellow, BLACK)


def test_a_text_of_marks_alone_is_plain():
    assert read(("……", PINK, None)).look == PLAIN
    assert colours_of(Reading((), None)).look == PLAIN


class FakeSession:
    """An onnxruntime session that says each token's number as a colour, and keeps what
    it was `asked`."""

    def __init__(self, asked: list[dict[str, Any]]) -> None:
        self.asked = asked

    def get_modelmeta(self) -> Any:
        known = {1: "<S>", 2: "<UNK>", 3: "<SP>", 200: "あ", 210: "5"}
        alphabet = [known.get(n, "") for n in range(211)]
        return SimpleNamespace(custom_metadata_map={"alphabet": json.dumps(alphabet)})

    def run(self, _names: None, given: dict[str, Any]) -> tuple[Any, Any]:
        np = pytest.importorskip("numpy")
        self.asked.append(given)
        tokens = given["tokens"]
        colours = np.zeros((*tokens.shape, 6), np.float32)
        # Each place tells of the letter after it: the start token of the first.
        colours[:, :-1, 0] = tokens[:, 1:] / 255
        return colours, np.full(tokens.shape, -1.0)


@pytest.fixture
def asked(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """What the sessions the model opens are asked."""
    pytest.importorskip("numpy")
    pytest.importorskip("cv2")
    asked: list[dict[str, Any]] = []
    monkeypatch.setattr(colour_model, "require_model", lambda: None)
    monkeypatch.setattr(colour_model, "cuda_session", lambda _: FakeSession(asked))
    return asked


def frame(np: Any, ground: Colour) -> bytes:
    width, height = STILL
    return np.full((height, width, 3), ground, np.uint8).tobytes()


def test_the_model_is_asked_about_the_known_text(asked: list[dict[str, Any]]):
    np = pytest.importorskip("numpy")
    model = ColourModel()
    still = frame(np, (10, 200, 90))
    row = model.strip(still, (0.1, 0.1, 0.3, 0.15))
    column = model.strip(still, (0.1, 0.1, 0.12, 0.6))

    # A row of letters, a column laid on its side, a text off the picture.
    off = model.strip(still, (1.0, 0.1, 1.0, 0.2))
    lines = model.read([(row, "あ５"), (column, "あ"), (off, "あ")])
    first, second, nothing = map(colours_of, lines)

    assert row.shape[0] == column.shape[0] == 48
    assert column.shape[1] > 48
    # A form the model has no letter for is asked by its plain one.
    (batch,) = asked
    assert batch["image"].shape[1:3] == (3, 48)
    assert batch["widths"].tolist() == [strip.shape[1] for strip in (column, row)]
    assert sorted(map(tuple, batch["tokens"].tolist())) == [(1, 200, 0), (1, 200, 210)]
    # Red letters on the green plate they were cut from.
    assert first.look == Look((205, 0, 0), (10, 200, 90))
    assert second.text == "あ"
    assert nothing.look == PLAIN


def test_wide_lines_are_read_fewer_at_once(asked: list[dict[str, Any]]):
    np = pytest.importorskip("numpy")
    widths = [100] * 40 + [3000] * 5 + [9000]
    lines = [(np.zeros((48, width, 3), np.uint8), "あ") for width in widths]

    found = ColourModel().read(lines)

    # The widest first, one past the limit by itself.
    batches = [batch["widths"].tolist() for batch in asked]
    assert batches[:4] == [[9000], [3000] * 2, [3000] * 2, [3000, 100]]
    assert [len(batch) for batch in batches[4:]] == [16, 16, 7]
    assert all(len(reading.letters) == 1 for reading in found)


def test_the_model_is_on_the_gpu_only_while_it_reads(
    asked: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
):
    np = pytest.importorskip("numpy")
    opened: list[weakref.ref[FakeSession]] = []

    def session(_: Path) -> FakeSession:
        made = FakeSession(asked)
        opened.append(weakref.ref(made))
        return made

    monkeypatch.setattr(colour_model, "cuda_session", session)
    model = ColourModel()

    model.read([(None, "あ"), (np.zeros((48, 90, 3), np.uint8), "")])
    assert not opened  # nothing to read

    model.read([(np.zeros((48, 90, 3), np.uint8), "あ")])
    (held,) = opened
    assert held() is None


def test_without_the_model_the_script_that_makes_it_is_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(colour_model, "MODEL", tmp_path / "telop-colours.onnx")

    with pytest.raises(TelopError, match=r"scripts/build_telop_colours\.py"):
        colour_model.require_model()
