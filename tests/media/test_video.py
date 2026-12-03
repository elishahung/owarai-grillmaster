from __future__ import annotations

import shutil
import threading
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from tests.fakes import FAKE_JPEG, FakeFfmpeg, stream_json

from grillmaster.core.timecode import TimeRange
from grillmaster.media.errors import MediaError
from grillmaster.media.ffmpeg import SubprocessFfmpegRunner
from grillmaster.media.probe import duration
from grillmaster.media.video import (
    concat_copy,
    concat_list_text,
    cut,
    join_parts,
    remux,
    slice_preview,
)

if TYPE_CHECKING:
    from collections.abc import Sequence


def make_parts(directory: Path, count: int) -> list[Path]:
    directory.mkdir(parents=True, exist_ok=True)
    parts = [directory / f"{index}.mp4" for index in range(count)]
    for part in parts:
        part.write_bytes(part.name.encode())
    return parts


def option(argv: list[str], flag: str) -> str:
    return argv[argv.index(flag) + 1]


def test_a_single_part_is_moved_into_place(tmp_path: Path, fake_ffmpeg: FakeFfmpeg):
    (part,) = make_parts(tmp_path / "parts", 1)
    output = tmp_path / "video.mp4"

    join_parts(fake_ffmpeg, [part], output)

    assert fake_ffmpeg.calls == []
    assert output.read_bytes() == b"0.mp4"
    assert not part.exists()


def test_several_parts_are_concatenated_and_consumed(
    tmp_path: Path, fake_ffmpeg: FakeFfmpeg
):
    parts = make_parts(tmp_path / "parts", 2)
    output = tmp_path / "out" / "video.mp4"

    join_parts(fake_ffmpeg, parts, output)

    *probes, argv = fake_ffmpeg.calls
    assert [probe[-1] for probe in probes] == [str(part) for part in parts]
    assert option(argv, "-f") == "concat"
    assert option(argv, "-safe") == "0"
    assert option(argv, "-c") == "copy"
    assert option(argv, "-map") == "0"
    assert option(argv, "-movflags") == "faststart"
    # Written under a temporary name with the muxer named, then renamed.
    assert argv[-3:] == ["-f", "mp4", str(output.with_name(".video.mp4.partial"))]
    assert output.read_bytes() == FAKE_JPEG
    assert not any(part.exists() for part in parts)
    assert [path.name for path in output.parent.iterdir()] == ["video.mp4"]


def test_parts_of_different_formats_are_re_encoded_into_one(tmp_path: Path):
    parts = make_parts(tmp_path / "parts", 2)
    formats = {
        "0.mp4": stream_json(codec="av1", fps="30000/1001"),
        "1.mp4": stream_json(codec="vp9", width=1280, height=720, fps="30/1"),
    }
    ffmpeg = FakeFfmpeg(streams=lambda path: formats[Path(path).name])
    output = tmp_path / "video.mp4"

    join_parts(ffmpeg, parts, output)

    *_probes, argv = ffmpeg.calls
    assert [argv[i + 1] for i, arg in enumerate(argv) if arg == "-i"] == [
        str(part) for part in parts
    ]
    graph = option(argv, "-filter_complex")
    # The largest size, the highest frame rate, each part letterboxed into it.
    assert "[1:v:0]scale=1920:1080:force_original_aspect_ratio=decrease" in graph
    assert "fps=30," in graph
    assert "fps=30000/1001" not in graph
    assert graph.endswith("[v0][a0][v1][a1]concat=n=2:v=1:a=1[v][a]")
    assert option(argv, "-c:v") == "hevc_nvenc"
    assert argv[-1] == str(output.with_name(".video.mp4.partial"))
    assert output.read_bytes() == FAKE_JPEG
    assert not any(part.exists() for part in parts)


def test_a_part_without_sound_is_never_re_encoded(tmp_path: Path):
    parts = make_parts(tmp_path / "parts", 2)
    silent = stream_json(codec="vp9", audio=False)
    ffmpeg = FakeFfmpeg(
        streams=lambda path: silent if path.endswith("1.mp4") else stream_json()
    )

    with pytest.raises(MediaError, match=r"without sound .*1\.mp4"):
        join_parts(ffmpeg, parts, tmp_path / "video.mp4")
    assert all(part.exists() for part in parts)


class TruncatingFfmpeg:
    """Writes half an output, then dies like an interrupted ffmpeg."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def run(self, argv: Sequence[str], **_kwargs: object) -> str:
        self.calls.append(list(argv))
        Path(argv[-1]).write_bytes(b"trunc")
        raise MediaError("ffmpeg was killed")


def test_an_interrupted_join_leaves_no_output_and_keeps_the_parts(tmp_path: Path):
    parts = make_parts(tmp_path / "parts", 2)
    output = tmp_path / "full.mp4"

    with pytest.raises(MediaError):
        join_parts(TruncatingFfmpeg(), parts, output)

    assert not output.exists()
    assert list(tmp_path.glob(".*partial")) == []
    assert all(part.exists() for part in parts)


def test_an_interrupted_cut_keeps_the_previous_output(tmp_path: Path):
    output = tmp_path / "video.mp4"
    output.write_bytes(b"previous")

    with pytest.raises(MediaError):
        cut(TruncatingFfmpeg(), tmp_path / "full.mp4", output, start=1.0)

    assert output.read_bytes() == b"previous"
    assert list(tmp_path.glob(".*partial")) == []


def test_failed_concat_keeps_the_parts(tmp_path: Path, fake_ffmpeg: FakeFfmpeg):
    parts = make_parts(tmp_path / "parts", 2)
    fake_ffmpeg.fail_with = RuntimeError("ffmpeg failed")

    with pytest.raises(RuntimeError):
        join_parts(fake_ffmpeg, parts, tmp_path / "video.mp4")

    assert all(part.exists() for part in parts)


def test_combining_nothing_fails(tmp_path: Path, fake_ffmpeg: FakeFfmpeg):
    with pytest.raises(ValueError, match="No video parts"):
        join_parts(fake_ffmpeg, [], tmp_path / "video.mp4")


def test_concat_list_uses_forward_slashes_and_escapes_quotes():
    text = concat_list_text([Path("C:/shows/0.mp4"), Path("C:/it's/1.mp4")])

    assert text == "file 'C:/shows/0.mp4'\nfile 'C:/it'\\''s/1.mp4'\n"


@pytest.mark.parametrize(
    ("bounds", "seek", "length"),
    [
        ((90.0, 600.0), "90.0", "510.0"),
        ((90.0, None), "90.0", None),
        ((None, 600.0), None, "600.0"),
    ],
)
def test_cut_seeks_before_the_input_and_limits_the_output(
    tmp_path: Path,
    fake_ffmpeg: FakeFfmpeg,
    bounds: tuple[float | None, float | None],
    seek: str | None,
    length: str | None,
):
    start, end = bounds
    source, output = tmp_path / "full.mp4", tmp_path / "video.mp4"

    cut(fake_ffmpeg, source, output, start=start, end=end)

    (argv,) = fake_ffmpeg.calls
    input_at = argv.index("-i")
    assert argv[input_at + 1] == str(source)
    assert (option(argv, "-ss") if "-ss" in argv else None) == seek
    if seek is not None:
        assert argv.index("-ss") < input_at
    assert (option(argv, "-t") if "-t" in argv else None) == length
    assert option(argv, "-c") == "copy"
    assert option(argv, "-avoid_negative_ts") == "make_zero"
    assert argv[-1] == str(output.with_name(".video.mp4.partial"))
    assert output.read_bytes() == FAKE_JPEG


@pytest.mark.parametrize(
    ("start", "end", "message"),
    [
        (None, None, "start or an end"),
        (60.0, 60.0, "not after"),
        (None, 0.0, "not after"),
    ],
)
def test_cut_rejects_an_empty_range(
    tmp_path: Path,
    fake_ffmpeg: FakeFfmpeg,
    start: float | None,
    end: float | None,
    message: str,
):
    with pytest.raises(ValueError, match=message):
        cut(fake_ffmpeg, tmp_path / "a.mp4", tmp_path / "b.mp4", start=start, end=end)
    assert fake_ffmpeg.calls == []


def test_remux_copies_the_video_and_every_audio_stream_into_an_mp4(
    tmp_path: Path, fake_ffmpeg: FakeFfmpeg
):
    source, output = tmp_path / "in" / "final.ts", tmp_path / "out" / "full.mp4"
    source.parent.mkdir()
    source.write_bytes(b"recording")

    remux(fake_ffmpeg, source, output)

    probe, argv = fake_ffmpeg.calls
    assert probe[-1] == str(source)
    assert argv[argv.index("-i") + 1] == str(source)
    maps = [argv[i + 1] for i, arg in enumerate(argv) if arg == "-map"]
    assert maps == ["0:v:0", "0:a"]
    assert option(argv, "-c") == "copy"
    assert option(argv, "-f") == "mp4"
    assert output.read_bytes() == FAKE_JPEG
    assert source.read_bytes() == b"recording"


def test_remux_refuses_a_video_without_sound(tmp_path: Path):
    ffmpeg = FakeFfmpeg(streams=lambda _path: stream_json(audio=False))
    output = tmp_path / "full.mp4"

    with pytest.raises(MediaError, match="without sound"):
        remux(ffmpeg, tmp_path / "final.ts", output)
    assert len(ffmpeg.calls) == 1
    assert not output.exists()


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_combine_and_cut_with_real_ffmpeg(tmp_path: Path, media_fixture: Path):
    runner = SubprocessFfmpegRunner()
    parts = [tmp_path / "parts" / f"{index}.mp4" for index in range(2)]
    parts[0].parent.mkdir()
    for part in parts:
        shutil.copyfile(media_fixture, part)
    full, video = tmp_path / "full.mp4", tmp_path / "video.mp4"

    join_parts(runner, parts, full)
    cut(runner, full, video, start=1.0, end=3.0)

    assert duration(runner, full) == pytest.approx(4.0, abs=0.2)
    # Stream copy snaps to keyframes, so the cut may run a little long.
    assert 1.5 <= duration(runner, video) <= 3.5


class ListReadingFfmpeg:
    """Records each argv with the concat list's text, read while it exists."""

    def __init__(self) -> None:
        self.runs: list[tuple[list[str], str, dict[str, object]]] = []

    def run(self, argv: Sequence[str], **options: object) -> str:
        listing = Path(option(list(argv), "-i")).read_text(encoding="utf-8")
        self.runs.append((list(argv), listing, options))
        return ""


def test_concat_copy_puts_extra_args_between_the_list_and_the_output(tmp_path: Path):
    inputs = [tmp_path / "a.mp4", tmp_path / "b.mp4"]
    output = tmp_path / "out.mp4"
    runner = ListReadingFfmpeg()

    concat_copy(runner, inputs, output, "-i", "audio.m4a", "-c", "copy")

    ((argv, listing, options),) = runner.runs
    concat_at = argv.index("concat")
    assert argv[concat_at - 1 : concat_at + 4] == ["-f", "concat", "-safe", "0", "-i"]
    assert argv[concat_at + 5 :] == ["-i", "audio.m4a", "-c", "copy", str(output)]
    assert listing == concat_list_text(inputs)
    assert not Path(argv[concat_at + 4]).exists()
    assert options["timeout"] is None


def test_concat_copy_passes_progress_and_abort_to_the_runner(tmp_path: Path):
    runner = ListReadingFfmpeg()
    abort = threading.Event()

    def on_progress(_seconds: float) -> None:
        pass

    concat_copy(
        runner,
        [tmp_path / "a.mp4"],
        tmp_path / "out.mp4",
        on_progress=on_progress,
        abort=abort,
    )

    ((_, _, options),) = runner.runs
    assert options["on_progress"] is on_progress
    assert options["abort"] is abort


def test_concat_copy_needs_an_input(tmp_path: Path):
    with pytest.raises(ValueError, match="at least one input"):
        concat_copy(ListReadingFfmpeg(), [], tmp_path / "out.mp4")


def test_a_preview_is_a_small_clip_cut_once(tmp_path: Path, fake_ffmpeg: FakeFfmpeg):
    output = tmp_path / "watch_clip" / "clip.mp4"

    slice_preview(fake_ffmpeg, tmp_path / "video.mp4", output, TimeRange(10.0, 40.5))
    slice_preview(fake_ffmpeg, tmp_path / "video.mp4", output, TimeRange(10.0, 40.5))

    (argv,) = fake_ffmpeg.calls
    assert (option(argv, "-ss"), option(argv, "-t")) == ("10.000", "30.500")
    assert option(argv, "-vf") == "fps=5,scale=-2:480"
    assert option(argv, "-ac") == "1"
    assert output.is_file()
