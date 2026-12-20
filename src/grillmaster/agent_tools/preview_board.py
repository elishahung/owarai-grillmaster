"""`preview_board`: a draft of one board's on-screen text translations, drawn
over the picture by the code that draws the final ones (`telop.preview`).

Stills and scripts are kept under the manifest's `previews_dir` for auditing.
"""

from __future__ import annotations

from collections import Counter
from functools import cached_property
from typing import TYPE_CHECKING

from mcp.server.fastmcp.exceptions import ToolError

# At runtime: the tool's schema is built from the handler's annotations.
from mcp.types import ImageContent, TextContent  # noqa: TC002

from grillmaster.agent_tools._media import with_stills
from grillmaster.agents.errors import ValidationFailure
from grillmaster.core.fs import atomic_write_text
from grillmaster.core.json_artifact import read_model
from grillmaster.core.srt import read_srt_file
from grillmaster.media.errors import MediaError
from grillmaster.media.frames import burned_frame
from grillmaster.telop.boards import find_boards
from grillmaster.telop.errors import TelopError
from grillmaster.telop.preview import board_of, preview_board
from grillmaster.telop.scan import TelopCards, TelopScan
from grillmaster.telop.screen import Screen, screen_texts

# At runtime: the tool's schema is built from the handler's annotations.
from grillmaster.telop.select import KeptTelop  # noqa: TC001

if TYPE_CHECKING:
    from pathlib import Path

    from grillmaster.core.srt import SrtBlock
    from grillmaster.core.tool_session import PreviewBoardTool
    from grillmaster.media.ffmpeg import FfmpegRunner
    from grillmaster.telop.boards import Board

# Drafts of one board a session may look at: a fix or two, each looked at again.
MAX_PREVIEWS = 5


class BoardPreviewer:
    """Serves `preview_board` for one session; reads the project's cards, scan
    and subtitles once, on the first call."""

    def __init__(
        self, config: PreviewBoardTool, runner: FfmpegRunner, pending: Path | None
    ) -> None:
        self._config = config
        self._runner = runner
        self._pending = pending
        # Drafts drawn of each board, by its start.
        self._drawn: Counter[float] = Counter()

    def describe(self) -> str:
        return (
            "Draw a draft of ONE board's translations on the video, as viewers "
            "will see them. `entries` are all of that board's entries, exactly "
            "as you would return them. Returns a still and a list of what is "
            f"wrong. At most {MAX_PREVIEWS} drafts per board. It records nothing: "
            "your final answer must still list every entry."
        )

    def preview_board(
        self, entries: list[KeptTelop]
    ) -> list[TextContent | ImageContent]:
        try:
            board = board_of(entries, self._boards)
            if self._drawn[board.start] >= MAX_PREVIEWS:
                raise ToolError(
                    f"This board was drawn {MAX_PREVIEWS} times already; settle "
                    "it with what you know"
                )
            preview = preview_board(
                entries, board, screen=self._screen, dialogue=self._dialogue
            )
            self._drawn[board.start] += 1
            name = f"board_{board.start:010.3f}_{self._drawn[board.start]}"
            script = self._config.previews_dir / f"{name}.ass"
            atomic_write_text(script, preview.script)
            still = script.with_suffix(".jpg")
            burned_frame(
                self._runner,
                self._config.video,
                preview.at,
                still,
                subtitles=script,
                max_side=self._config.max_side,
            )
        except (TelopError, MediaError, ValidationFailure) as error:
            raise ToolError(str(error)) from error
        notes = preview.notes or ["every entry is drawn over its text"]
        listed = "\n".join(f"- {note}" for note in notes)
        text = f"The board at {preview.at:.1f}s with your draft: {still}\n{listed}"
        return with_stills(text, [still], self._pending)

    @cached_property
    def _boards(self) -> list[Board]:
        return find_boards(read_model(self._config.cards, TelopCards))

    @cached_property
    def _screen(self) -> Screen:
        scan = read_model(self._config.scan, TelopScan)
        return Screen(screen_texts(scan), self._runner, self._config.video)

    @cached_property
    def _dialogue(self) -> list[SrtBlock]:
        return read_srt_file(self._config.dialogue)
