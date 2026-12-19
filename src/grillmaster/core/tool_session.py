"""The MCP tool-session manifest (`tools.json`): agents write it, tools read it.

Each agent call gets one manifest in its session directory. The tool server
finds it through `--session <path>` or the `GRILL_TOOL_SESSION` environment
variable and exposes only the tools whose sub-config is present, scoped to
that config's window and reference files. A server without a readable
manifest is a hard error, so `load` raises instead of treating a missing file
as a miss.
"""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import model_validator

from grillmaster.core.json_artifact import read_model, write_model
from grillmaster.core.models import FrozenModel

if TYPE_CHECKING:
    from collections.abc import Iterable

SESSION_ENV_VAR = "GRILL_TOOL_SESSION"
# Meta's Muse models `watch_clip` takes, each priced in `agent_tools.meta.PRICES`.
MuseModel = Literal["muse-spark-1.3-contributor", "muse-spark-1.3"]
# Muse's reasoning efforts besides `none` (refused); contributor models have no `max`.
MuseEffort = Literal["minimal", "low", "medium", "high", "xhigh"]
# A `watch_clip` span's clip in `<clips_dir>/<start>-<end>/` (`WatchClipTool`).
WATCH_CLIP_FILE = "clip.mp4"
# Its audio, cut for the speech service beside the clip.
WATCH_AUDIO_FILE = "audio.flac"
# A span's media, which nothing reads once its records are kept.
WATCH_MEDIA_FILES = (WATCH_CLIP_FILE, WATCH_AUDIO_FILE)


class ToolName(StrEnum):
    GET_FRAMES = "get_frames"
    CHECK_SRT = "check_srt"
    WATCH_CLIP = "watch_clip"
    PREVIEW_BOARD = "preview_board"


class FramesTool(FrozenModel):
    """`get_frames`: stills from `video`, cached under `frames_dir`."""

    video: Path
    frames_dir: Path
    # Seconds; `None` as the end means "to the end of the video".
    window: tuple[float, float | None]
    max_side: int

    @model_validator(mode="after")
    def _check_ranges(self) -> FramesTool:
        start, end = self.window
        if start < 0 or (end is not None and end < start):
            raise ValueError(f"Invalid tool window: {self.window}")
        if self.max_side <= 0:
            raise ValueError(f"max_side must be positive: {self.max_side}")
        return self


def leave_pending_frames(path: Path, frames: Iterable[Path]) -> None:
    """Add `frames` to the pending list at `path` (`ToolSession.pending_frames`)."""
    with path.open("a", encoding="utf-8") as handle:
        handle.writelines(f"{frame}\n" for frame in frames)


def take_pending_frames(path: Path) -> tuple[Path, ...]:
    """The frames pending at `path`, once each; the list is removed so a
    frame is delivered once. Empty when nothing is pending."""
    if not path.is_file():
        return ()
    lines = path.read_text(encoding="utf-8").splitlines()
    path.unlink()
    return tuple(dict.fromkeys(Path(line) for line in lines if line.strip()))


class SrtCheckTool(FrozenModel):
    """`check_srt`: the candidate must keep the reference's block count,
    indexes and timecodes."""

    reference_srt: Path


class TelopSpan(FrozenModel):
    """One OCR'd on-screen text card, on screen from `start` to `end` (video
    seconds); its lines top to bottom, joined with ` / `."""

    start: float
    end: float
    text: str


class WatchClipTool(FrozenModel):
    """`watch_clip`: a span of `video` heard by ElevenLabs Scribe v3 when
    `speech` (a different recognizer from `ja.srt`'s; off for no 発話) and
    watched by Meta's `model` at `effort`.

    With `telops` (the project's OCR'd cards) a span's captions are those
    cards, and Muse describes only the scene; without them Muse reads the
    captions too. The tool server calls the APIs itself (no agent session),
    with the keys read from `env_file`, each request bounded by `timeout_s`; a
    span's clip, audio and records go to `<clips_dir>/<start>-<end>/`, and
    existing records are returned again without a new request (an answer to
    a question is always asked anew)."""

    video: Path
    clips_dir: Path
    model: MuseModel
    effort: MuseEffort
    speech: bool
    # The `.env` holding `META_API_KEY` and `ELEVENLABS_API_KEY`; no key
    # ever enters a manifest.
    env_file: Path
    timeout_s: float
    # The longest span one call takes, anywhere in the video.
    max_span_s: float
    # The project's OCR'd cards; `None` when it has none (Muse reads them).
    telops: tuple[TelopSpan, ...] | None = None

    @model_validator(mode="after")
    def _check_limits(self) -> WatchClipTool:
        if self.max_span_s <= 0 or self.timeout_s <= 0:
            raise ValueError(
                f"max_span_s and timeout_s must be positive: "
                f"{self.max_span_s}, {self.timeout_s}"
            )
        return self


class PreviewBoardTool(FrozenModel):
    """`preview_board`: a draft of one board's telop translations drawn on
    `video`. `cards` is the project's `cards.json`, `scan` its OCR scan,
    `dialogue` the final subtitles; stills (longest side `max_side`) go to
    `previews_dir`."""

    video: Path
    cards: Path
    scan: Path
    dialogue: Path
    previews_dir: Path
    max_side: int


class ToolSession(FrozenModel):
    """With `pending_frames` (set by the agent runner for a backend whose tool
    results cannot carry images) the tools that show stills return text only
    and append each still's path to that file, one per line; the runner
    attaches them to the session's next message."""

    project_root: Path
    frames: FramesTool | None
    check_srt: SrtCheckTool | None
    watch_clip: WatchClipTool | None
    preview_board: PreviewBoardTool | None = None
    pending_frames: Path | None = None

    @property
    def shows_stills(self) -> bool:
        return self.frames is not None or self.preview_board is not None

    @property
    def allowed(self) -> frozenset[ToolName]:
        """The tools this session exposes: those with a sub-config."""
        tools = {
            ToolName.GET_FRAMES: self.frames,
            ToolName.CHECK_SRT: self.check_srt,
            ToolName.WATCH_CLIP: self.watch_clip,
            ToolName.PREVIEW_BOARD: self.preview_board,
        }
        return frozenset(name for name, config in tools.items() if config is not None)

    def write(self, path: Path) -> None:
        write_model(path, self)

    @classmethod
    def load(cls, path: Path) -> ToolSession:
        """Read a manifest; raises on a missing or invalid file."""
        return read_model(path, cls)
