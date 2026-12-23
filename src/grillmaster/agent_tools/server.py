"""Builds the FastMCP server for one tool session.

Only the tools in `session.allowed` are registered; a session with no tool
configs yields a server that lists nothing. Tool descriptions carry the
session's limits so the agent sees them in the tool listing. `watch_clip`
asks `speech` and `model`, by default Scribe's hearing (none with the
manifest's `speech` off) and the configured Muse model
(`watch_clip.build_speech`, `watch_clip.build_model`).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from grillmaster.agent_tools import srt_check
from grillmaster.agent_tools.frames import FrameGrabber
from grillmaster.agent_tools.preview_board import BoardPreviewer
from grillmaster.agent_tools.watch_clip import ClipWatcher, build_model, build_speech
from grillmaster.core.tool_session import ToolName
from grillmaster.media.ffmpeg import SubprocessFfmpegRunner
from grillmaster.telop.colour_model import preload

if TYPE_CHECKING:
    from collections.abc import Callable

    from grillmaster.agent_tools.meta import VideoModel
    from grillmaster.asr.model import ClipHearing
    from grillmaster.core.tool_session import ToolSession
    from grillmaster.media.ffmpeg import FfmpegRunner

SERVER_NAME = "grill"
# Claude's CLI runs a turn's calls to an MCP tool one by one unless the tool is
# marked read-only; `watch_clip` keeps to its own records, and its calls take
# tens of seconds each.
_ANNOTATIONS = {ToolName.WATCH_CLIP: ToolAnnotations(readOnlyHint=True)}


def build_server(
    session: ToolSession,
    runner: FfmpegRunner | None = None,
    model: VideoModel | None = None,
    speech: ClipHearing | None = None,
) -> FastMCP:
    server = FastMCP(SERVER_NAME, log_level="WARNING")
    for name in sorted(session.allowed):
        handler, description = _tool(session, name, runner, model, speech)
        server.add_tool(
            handler,
            name=name,
            description=description,
            annotations=_ANNOTATIONS.get(name),
            structured_output=False,
        )
    return server


def _tool(
    session: ToolSession,
    name: ToolName,
    runner: FfmpegRunner | None,
    model: VideoModel | None,
    speech: ClipHearing | None,
) -> tuple[Callable[..., Any], str]:
    """The handler and description of one allowed tool."""
    match name:
        case ToolName.GET_FRAMES if session.frames is not None:
            grabber = FrameGrabber(
                session.frames,
                runner or SubprocessFfmpegRunner(),
                session.pending_frames,
            )
            return grabber.get_frames, grabber.describe()
        case ToolName.CHECK_SRT if session.check_srt is not None:
            checker = srt_check.SrtChecker(session.check_srt)
            return checker.check_srt, srt_check.DESCRIPTION
        case ToolName.WATCH_CLIP if session.watch_clip is not None:
            watcher = ClipWatcher(
                session.watch_clip,
                runner or SubprocessFfmpegRunner(),
                model or build_model(session.watch_clip),
                speech or build_speech(session.watch_clip),
            )
            return watcher.call, watcher.describe()
        case ToolName.PREVIEW_BOARD if session.preview_board is not None:
            preload()
            previewer = BoardPreviewer(
                session.preview_board,
                runner or SubprocessFfmpegRunner(),
                session.pending_frames,
            )
            return previewer.preview_board, previewer.describe()
    raise AssertionError(f"{name} is allowed but has no config")  # pragma: no cover
