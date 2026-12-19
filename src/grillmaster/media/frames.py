"""JPEG stills at given timestamps, cached by file name, and a whole video
sampled at a fixed rate (`sample_frames`, the telop scan's input).

A frame is named `frame_<seconds:010.3f>_<max_side>.jpg`; an existing file is
a hit and is never re-extracted. Each still is written to a dot-prefixed temp
name first, so an interrupted run never leaves a truncated frame behind under
the cached name. Missing stills are extracted concurrently, a few ffmpeg
runs at a time.
"""

from __future__ import annotations

import os
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING

from grillmaster.media.errors import MediaError
from grillmaster.media.ffmpeg import ffmpeg

if TYPE_CHECKING:
    from collections.abc import Iterable

    from grillmaster.media.ffmpeg import FfmpegRunner

_FRAME_TIMEOUT_S = 120.0
_JPEG_QUALITY = "2"  # mjpeg qscale: 2 is near-lossless
_JPEG = ("-f", "image2", "-update", "1", "-c:v", "mjpeg", "-q:v", _JPEG_QUALITY)
_MAX_WORKERS = 4


def frame_path(out_dir: Path, time: float, max_side: int) -> Path:
    return out_dir / f"frame_{time:010.3f}_{max_side}.jpg"


def extract_frames(
    runner: FfmpegRunner,
    video: Path,
    times: Iterable[float],
    out_dir: Path,
    max_side: int,
) -> list[Path]:
    """One still per timestamp, longest side scaled to `max_side`, in input order.

    Raises `MediaError` when a frame cannot be extracted (for example a
    timestamp past the last frame).
    """
    if max_side <= 0:
        raise ValueError(f"max_side must be positive: {max_side}")
    out_dir.mkdir(parents=True, exist_ok=True)
    timestamps = list(times)
    paths = [frame_path(out_dir, time, max_side) for time in timestamps]
    # Keyed by path: a repeated timestamp is extracted once.
    missing = {
        path: time
        for time, path in zip(timestamps, paths, strict=True)
        if not path.exists()
    }
    if missing:
        with ThreadPoolExecutor(max_workers=min(_MAX_WORKERS, len(missing))) as pool:
            futures = [
                pool.submit(_extract_one, runner, video, time, path, max_side)
                for path, time in missing.items()
            ]
            for future in futures:
                future.result()
    return paths


def _extract_one(
    runner: FfmpegRunner, video: Path, time: float, path: Path, max_side: int
) -> None:
    # Unique per worker: parallel tool calls may extract the same timestamp.
    partial = path.with_name(f".{path.name}.{os.getpid()}-{threading.get_ident()}.tmp")
    _write_frame(
        runner, video, time, partial, filters=_fitted(max_side), encoding=_JPEG
    )
    partial.replace(path)


def read_frame(
    runner: FfmpegRunner,
    video: Path,
    time: float,
    size: tuple[int, int],
    *,
    filters: str | None = None,
) -> bytes:
    """The frame at `time`, through `filters` when given, scaled to `size` as
    packed 8-bit RGB, row by row. Raises `MediaError` like `extract_frames`."""
    width, height = size
    rgb = ("-pix_fmt", "rgb24", "-f", "rawvideo")
    with tempfile.TemporaryDirectory(prefix="grill-frame-") as folder:
        out = Path(folder) / "frame.rgb"
        scale = f"scale={width}:{height}"
        if filters is not None:
            scale = f"{filters},{scale}"
        _write_frame(runner, video, time, out, filters=scale, encoding=rgb)
        return out.read_bytes()


def burned_frame(
    runner: FfmpegRunner,
    video: Path,
    time: float,
    out: Path,
    *,
    subtitles: Path,
    max_side: int,
) -> None:
    """The frame at `time` as a JPEG of `max_side`, with the ASS file
    `subtitles` (a plain name: ffmpeg's filter syntax) burned in."""
    burn = f"setpts=PTS-STARTPTS+{time:.3f}/TB,subtitles={subtitles.name}"
    _write_frame(
        runner,
        video.resolve(),
        time,
        out.resolve(),
        filters=f"{burn},{_fitted(max_side)}",
        encoding=_JPEG,
        cwd=subtitles.parent,
    )


def _fitted(max_side: int) -> str:
    landscape = "gte(iw,ih)"
    return f"scale='if({landscape},{max_side},-2)':'if({landscape},-2,{max_side})'"


def _write_frame(
    runner: FfmpegRunner,
    video: Path,
    time: float,
    out: Path,
    *,
    filters: str,
    encoding: tuple[str, ...],
    cwd: Path | None = None,
) -> None:
    """Writes the frame at `time` to `out`, or raises leaving nothing there."""
    runner.run(
        ffmpeg(
            "-ss",
            f"{time:.3f}",
            "-i",
            str(video),
            "-frames:v",
            "1",
            "-vf",
            filters,
            *encoding,
            str(out),
        ),
        timeout=_FRAME_TIMEOUT_S,
        cwd=cwd,
    )
    # A seek past the last frame exits 0 without writing anything.
    if not out.exists() or out.stat().st_size == 0:
        out.unlink(missing_ok=True)
        raise MediaError(f"No frame extracted at {time:.3f}s from {video}")


def sample_frames(
    runner: FfmpegRunner,
    video: Path,
    out_dir: Path,
    *,
    fps: float,
    size: tuple[int, int],
) -> list[Path]:
    """Every `1/fps` seconds of `video` as a JPEG of exactly `size` in the
    existing, empty `out_dir`, in time order: `00001.jpg` is the last video
    frame before `0.5 / fps` (the fps filter rounds to the nearest slot)."""
    width, height = size
    runner.run(
        ffmpeg(
            "-hwaccel",
            "auto",
            "-i",
            str(video),
            "-map",
            "0:v:0",
            "-vf",
            f"fps={fps:g},scale={width}:{height}",
            "-q:v",
            _JPEG_QUALITY,
            str(out_dir / "%05d.jpg"),
        ),
    )
    frames = sorted(out_dir.glob("*.jpg"))
    if not frames:
        raise MediaError(f"No frames sampled from {video}")
    return frames
