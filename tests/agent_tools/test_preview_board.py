from __future__ import annotations

from typing import TYPE_CHECKING

import anyio
import pytest
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import ImageContent, TextContent

from grillmaster.agent_tools.preview_board import MAX_PREVIEWS, BoardPreviewer
from grillmaster.agent_tools.server import build_server
from grillmaster.core.json_artifact import read_model, write_model
from grillmaster.core.srt import write_srt_file
from grillmaster.core.tool_session import PreviewBoardTool, take_pending_frames
from grillmaster.media.frames import Keyframes
from grillmaster.telop import screen as screen_module
from grillmaster.telop.scan import (
    CardKind,
    CardLine,
    TelopCard,
    TelopCards,
    TelopScan,
    TextRead,
)
from grillmaster.telop.select import KeptTelop

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from tests.fakes import FakeFfmpeg

    from grillmaster.core.srt import SrtBlock
    from grillmaster.core.tool_session import ToolSession
    from grillmaster.telop.scan import Box

NAMES = (
    "カナメストーン",
    "ヒコロヒー",
    "ななまがり",
    "エバース",
    "たくろう",
    "ヤッホイ",
)
ROWS: list[Box] = [(0.2, 0.15 + n * 0.12, 0.5, 0.22 + n * 0.12) for n in range(6)]
BIG: Box = (0.55, 0.3, 0.95, 0.5)
ZH = ("Kaname Stone", "Hiccorohee", "七曲", "Evers", "Takuro", "Yahhoi")


@pytest.fixture
def config(
    tmp_path: Path,
    reference_blocks: list[SrtBlock],
    monkeypatch: pytest.MonkeyPatch,
) -> PreviewBoardTool:
    """A ranking of six names up from 10 to 18 s, on a white picture, and a
    caption on its own at 40 s."""
    caption: Box = (0.2, 0.7, 0.8, 0.8)
    ranking = [
        TelopCard(
            id=n,
            start=10.0,
            end=18.0,
            kind=CardKind.CANDIDATE,
            lines=[CardLine(text=name, box=box)],
        )
        for n, (name, box) in enumerate(zip(NAMES, ROWS, strict=True), 1)
    ]
    alone = TelopCard(
        id=9,
        start=40.0,
        end=44.0,
        kind=CardKind.CANDIDATE,
        lines=[CardLine(text="なんだそれ", box=caption)],
    )
    # Up with the ranking, over twice as high as its rows.
    big = TelopCard(
        id=8,
        start=10.0,
        end=18.0,
        kind=CardKind.CANDIDATE,
        lines=[CardLine(text="一位決定戦", box=BIG)],
    )
    reads = [
        TextRead(box=box, text=name, score=1.0)
        for name, box in zip((*NAMES, "一位決定戦"), (*ROWS, BIG), strict=True)
    ]
    frames = [reads if 20 <= n < 36 else [] for n in range(100)]
    write_model(tmp_path / "cards.json", TelopCards(cards=[*ranking, big, alone]))
    write_model(tmp_path / "scan.json", TelopScan(fps=2, frames=frames))
    write_srt_file(tmp_path / "video.cht.srt", reference_blocks)
    width, height = screen_module._STILL  # pyright: ignore[reportPrivateUsage]
    white = bytes([255]) * (width * height * 3)
    monkeypatch.setattr(screen_module, "read_frame", lambda *_, **__: white)
    keys = Keyframes([], 0.0, (320, 180), b"")
    monkeypatch.setattr(screen_module, "read_keyframes", lambda *_, **__: keys)
    return PreviewBoardTool(
        video=tmp_path / "video.mp4",
        cards=tmp_path / "cards.json",
        scan=tmp_path / "scan.json",
        dialogue=tmp_path / "video.cht.srt",
        previews_dir=tmp_path / "previews",
        max_side=1280,
    )


def entries(zh: Sequence[str] = ZH) -> list[KeptTelop]:
    return [KeptTelop(id=n, lines=[1], zh=text) for n, text in enumerate(zh, 1)]


def test_a_draft_comes_back_as_a_still_drawn_like_the_final_layer(
    config: PreviewBoardTool, fake_ffmpeg: FakeFfmpeg
):
    text, image = BoardPreviewer(config, fake_ffmpeg, None).preview_board(entries())

    assert isinstance(text, TextContent)
    assert isinstance(image, ImageContent)
    assert "every entry is drawn over its text" in text.text
    (script,) = config.previews_dir.glob("*.ass")
    drawn = script.read_text(encoding="utf-8")
    assert all(name in drawn for name in ZH)
    assert drawn.count("\\p1}") == len(ZH)
    # The still is cut where the events say, as an input seek starts at zero.
    (call,) = [call for call in fake_ffmpeg.calls if call[0] == "ffmpeg"]
    assert call[call.index("-ss") + 1] == "11.500"
    assert f"+11.500/TB,subtitles={script.name}" in call[call.index("-vf") + 1]


def test_it_says_what_is_still_in_japanese_and_what_is_squeezed(
    config: PreviewBoardTool, fake_ffmpeg: FakeFfmpeg
):
    long = "翻得實在太長了" * 14

    text, _ = BoardPreviewer(config, fake_ffmpeg, None).preview_board(
        entries([long, *ZH[1:5]])
    )

    assert isinstance(text, TextContent)
    assert "Still in Japanese: [6.1] ヤッホイ" in text.text
    assert 'id 1 "カナメストーン"' in text.text
    assert "a shorter translation would be bigger" in text.text


@pytest.mark.parametrize(
    ("zh", "note"),
    [
        ("翻" * 200, "too long for its text: say it shorter"),
        ("卡那梅\n石頭", "do not pair with the rows of the text"),
    ],
)
def test_it_says_what_the_wording_can_change(
    config: PreviewBoardTool, fake_ffmpeg: FakeFfmpeg, zh: str, note: str
):
    text, _ = BoardPreviewer(config, fake_ffmpeg, None).preview_board(
        entries([zh, *ZH[1:]])
    )

    assert isinstance(text, TextContent)
    assert note in text.text


def test_it_names_a_rank_the_translation_covers(
    config: PreviewBoardTool, fake_ffmpeg: FakeFfmpeg
):
    cards = read_model(config.cards, TelopCards)
    cards.cards[0].lines[0].text = "14" + NAMES[0]
    write_model(config.cards, cards)

    missing, _ = BoardPreviewer(config, fake_ffmpeg, None).preview_board(entries())
    kept, _ = BoardPreviewer(config, fake_ffmpeg, None).preview_board(
        entries([f"14 {ZH[0]}", *ZH[1:]])
    )

    assert isinstance(missing, TextContent)
    assert isinstance(kept, TextContent)
    assert "covers the 14 its text begins with" in missing.text
    assert "covers the" not in kept.text


def test_too_few_entries_to_be_a_board_are_fine_beside_their_cards(
    config: PreviewBoardTool, fake_ffmpeg: FakeFfmpeg
):
    text, _ = BoardPreviewer(config, fake_ffmpeg, None).preview_board(entries(ZH[:2]))

    assert isinstance(text, TextContent)
    assert "a few entries on their own are, which is fine" in text.text
    assert "no wording changes" not in text.text


def test_a_big_caption_up_with_a_board_is_fine_beside_its_card(
    config: PreviewBoardTool, fake_ffmpeg: FakeFfmpeg
):
    text, _ = BoardPreviewer(config, fake_ffmpeg, None).preview_board(
        [*entries(), KeptTelop(id=8, lines=[1], zh="冠軍爭奪戰")]
    )

    assert isinstance(text, TextContent)
    assert "captions much bigger" in text.text
    assert "on their own" not in text.text


@pytest.mark.parametrize(
    ("draft", "problem"),
    [
        ([], "entries of one board"),
        ([KeptTelop(id=9, lines=[1], zh="那是什麼")], "entries of one board"),
        ([KeptTelop(id=1, lines=[2], zh="七曲")], "has only lines 1-1"),
    ],
    ids=["empty", "a card of its own", "a line it does not have"],
)
def test_a_draft_that_is_no_board_s_is_refused(
    config: PreviewBoardTool,
    fake_ffmpeg: FakeFfmpeg,
    draft: list[KeptTelop],
    problem: str,
):
    with pytest.raises(ToolError, match=problem):
        BoardPreviewer(config, fake_ffmpeg, None).preview_board(draft)


def test_a_board_is_drawn_a_few_times_only(
    config: PreviewBoardTool, fake_ffmpeg: FakeFfmpeg
):
    previewer = BoardPreviewer(config, fake_ffmpeg, None)
    for _ in range(MAX_PREVIEWS):
        previewer.preview_board(entries())

    with pytest.raises(ToolError, match="already"):
        previewer.preview_board(entries())


def test_a_backend_without_images_in_results_gets_the_still_next(
    config: PreviewBoardTool, fake_ffmpeg: FakeFfmpeg, tmp_path: Path
):
    pending = tmp_path / "frames_pending.txt"

    (text,) = BoardPreviewer(config, fake_ffmpeg, pending).preview_board(entries())

    assert isinstance(text, TextContent)
    assert "attached to the next message" in text.text
    assert take_pending_frames(pending) == tuple(config.previews_dir.glob("*.jpg"))


def test_the_server_takes_entries_as_the_answer_writes_them(
    session: ToolSession, config: PreviewBoardTool, fake_ffmpeg: FakeFfmpeg
):
    server = build_server(
        session.model_copy(update={"preview_board": config}), fake_ffmpeg
    )

    async def call() -> object:
        names = {tool.name for tool in await server.list_tools()}
        assert "preview_board" in names
        draft = [entry.model_dump() for entry in entries()]
        return await server.call_tool("preview_board", {"entries": draft})

    assert "every entry is drawn" in str(anyio.run(call))
