"""Download stage: the whole video, platform captions and the poster.

yt-dlp writes parts and raw captions to `.work/02_download/parts/`; checked
for audio gaps (before ASR spends money on drifting timestamps), the parts
are joined into `.work/02_download/full.mp4`, the thumbnail goes to the root
`poster.jpg`. New series/channel names are then registered in `grill.toml`
as empty program entries, the one write outside the project directory any
stage makes.

A compilation downloads each entry into `parts/<NN>/` (no captions; the
first entry's thumbnail is the poster), records where each will lie on
`full.mp4` (`state.segments`, from the parts' lengths and the titles the
metadata stage kept) and only then joins them, re-encoding when their
formats differ. An existing `full.mp4` is the finished download, so the
segments it was joined from are already recorded.

A local video (`state.local`) is remuxed to `full.mp4` instead, its file
left in place (one without sound or with audio gaps fails); its poster is the manifest's image
or a frame of the video.
"""

from __future__ import annotations

import shutil
from typing import TYPE_CHECKING

from loguru import logger

from grillmaster.config.programs import register_program
from grillmaster.core.json_artifact import read_model
from grillmaster.core.stage_key import StageKey
from grillmaster.media.audio import find_audio_gaps
from grillmaster.media.frames import extract_frames
from grillmaster.media.probe import duration
from grillmaster.media.video import join_parts, remux
from grillmaster.package.render import render_progress
from grillmaster.project.state import Segment
from grillmaster.sources.local import LocalVideoError
from grillmaster.sources.ytdlp import (
    VideoInfo,
    download_entries,
    download_full_video,
)
from grillmaster.stages._common import source_request, tool_params
from grillmaster.stages.base import StageDef, require

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from grillmaster.project.layout import ProjectLayout
    from grillmaster.project.state import LocalVideo, ProjectState
    from grillmaster.stages.base import StageContext

_JOIN_SCOPE = "download:join"
# A local video's poster, longest side: TVer's and YouTube's thumbnail size.
_POSTER_MAX_SIDE = 1280


def _run(ctx: StageContext) -> None:
    if ctx.state.compilation is not None:
        _download_compilation(ctx)
    elif ctx.state.local is not None:
        _import_local(ctx, ctx.state.local)
    else:
        _download_video(ctx)
    source = ctx.state.source
    if source.series or source.channel:
        register_program(ctx.config_file, series=source.series, channel=source.channel)


def _download_video(ctx: StageContext) -> None:
    request = source_request(ctx)
    request.platform.before_download()
    download_full_video(
        ctx.ytdlp,
        ctx.ffmpeg,
        request.url,
        parts_dir=ctx.layout.download_parts_dir,
        output=ctx.layout.full_video,
        poster=ctx.layout.poster,
        options=request.options,
        captions=ctx.config.features.official_subtitles,
        events=ctx.events,
    )


def _import_local(ctx: StageContext, local: LocalVideo) -> None:
    """The local video remuxed to `full.mp4` (the file stays where it is),
    and the poster: the manifest's image, else a frame at a tenth of the
    video, as a JPEG either way."""
    layout = ctx.layout
    if not layout.full_video.exists():
        if not local.video.is_file():
            raise LocalVideoError(f"The local video is missing: {local.video}")
        remux(ctx.ffmpeg, local.video, layout.full_video)
        # Like a download's parts: a gap would drift every ASR timestamp after it.
        if gaps := find_audio_gaps(ctx.ffmpeg, layout.full_video):
            layout.full_video.unlink()
            spans = ", ".join(f"{gap.start:.2f}s→{gap.end:.2f}s" for gap in gaps)
            raise LocalVideoError(f"{local.video} is missing audio at {spans}")
    if layout.poster.exists():  # written last: an earlier attempt finished
        return
    if local.poster is None:
        image, time = layout.full_video, duration(ctx.ffmpeg, layout.full_video) / 10
    else:
        image, time = local.poster, 0.0
    (still,) = extract_frames(
        ctx.ffmpeg, image, [time], ctx.workdir / "poster", _POSTER_MAX_SIDE
    )
    shutil.copyfile(still, layout.poster)


def _download_compilation(ctx: StageContext) -> None:
    layout = ctx.layout
    if layout.full_video.exists():
        logger.info(f"Reusing the downloaded video {layout.full_video}")
        return
    request = source_request(ctx)
    request.platform.before_download()
    sources = ctx.state.entry_sources
    numbers = range(1, len(sources) + 1)
    titles = [
        read_model(
            require(layout.metadata_entry_info(number), StageKey.METADATA), VideoInfo
        ).title
        for number in numbers
    ]
    entries = download_entries(
        ctx.ytdlp,
        ctx.ffmpeg,
        [request.platform.url(source.video_id) for source in sources],
        titles=titles,
        entry_dirs=[layout.download_entry_dir(number) for number in numbers],
        poster=layout.poster,
        options=request.options,
        events=ctx.events,
    )
    segments: list[Segment] = []
    start = 0.0
    for title, parts in zip(titles, entries, strict=True):
        end = start + sum(duration(ctx.ffmpeg, part) for part in parts)
        segments.append(Segment(title=title, start=start, end=end))
        start = end

    def record(state: ProjectState) -> None:
        state.segments = segments

    ctx.update(record)
    with render_progress(ctx.events, _JOIN_SCOPE, "Joining videos", start) as bar:
        progress = bar.track(start)
        join_parts(
            ctx.ffmpeg,
            [part for parts in entries for part in parts],
            layout.full_video,
            on_progress=progress,
        )
        progress.complete()


def _outputs(layout: ProjectLayout) -> Sequence[Path]:
    return (layout.poster,)


def _clear_state(state: ProjectState) -> None:
    state.segments = []


STAGE = StageDef(
    key=StageKey.DOWNLOAD,
    label="Download video",
    weight=4,
    run=_run,
    outputs=_outputs,
    params=tool_params("yt-dlp"),
    clear_state=_clear_state,
)
