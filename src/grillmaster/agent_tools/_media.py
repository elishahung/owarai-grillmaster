"""Media helpers the tools share: a file's length, and how stills reach the
model: in the tool's result or, with the session's `pending_frames`, left for
the runner to attach to the next message."""

from __future__ import annotations

from typing import TYPE_CHECKING

from mcp.server.fastmcp.exceptions import ToolError
from mcp.server.fastmcp.utilities.types import Image
from mcp.types import ImageContent, TextContent

from grillmaster.core.tool_session import leave_pending_frames
from grillmaster.media import probe
from grillmaster.media.errors import MediaError

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from grillmaster.media.ffmpeg import FfmpegRunner


# The reply's tail when the stills are left for the next message.
PENDING_NOTE = (
    "The images are not in this result: they are attached to the next "
    "message. End this turn now with a short note and continue once they "
    "arrive."
)


def with_stills(
    text: str, stills: Sequence[Path], pending: Path | None
) -> list[TextContent | ImageContent]:
    """A tool's result: `text`, then the `stills` in order."""
    if pending is not None:
        leave_pending_frames(pending, stills)
        return [TextContent(type="text", text=f"{text}\n{PENDING_NOTE}")]
    images = [Image(path=path).to_image_content() for path in stills]
    return [TextContent(type="text", text=text), *images]


def media_duration(runner: FfmpegRunner, path: Path) -> float:
    """`path`'s duration in seconds; a failed probe is a `ToolError`."""
    try:
        return probe.duration(runner, path)
    except MediaError as error:
        raise ToolError(str(error)) from error
