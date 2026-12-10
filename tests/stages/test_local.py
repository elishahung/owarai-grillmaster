"""The local-video branches of the metadata and download stages, and the
date research a local video without a platform never runs."""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Any

import pytest
from tests.fakes import FAKE_JPEG, FakeFfmpeg, stream_json

from grillmaster.core.source_id import Platform, SourceId
from grillmaster.core.stage_key import SideTaskKey, StageKey
from grillmaster.core.talent import Talent
from grillmaster.media.errors import MediaError
from grillmaster.project.state import LocalVideo, ProjectState, SourceInfo
from grillmaster.project.store import load_state
from grillmaster.sources.local import LocalVideoError
from grillmaster.stages import date_research, download, metadata

if TYPE_CHECKING:
    from pathlib import Path

    from tests.stages.conftest import MakeContext

    from grillmaster.config.load import LoadedConfig
    from grillmaster.project.layout import ProjectLayout

TITLE = "M-1グランプリ 2026 決勝戦進出者発表会見"
GRILL_TOML = '[agents.models]\nprepass = "agy/gemini-3.1-pro/high"\n'


@pytest.fixture
def config_sections(tmp_path: Path) -> dict[str, Any]:
    (tmp_path / "grill.toml").write_text(GRILL_TOML, encoding="utf-8")
    return {}


@pytest.fixture
def video(tmp_path: Path) -> Path:
    path = tmp_path / "downloads" / "final.ts"
    path.parent.mkdir()
    path.write_bytes(b"recording")
    return path


@pytest.fixture
def local(video: Path) -> LocalVideo:
    return LocalVideo(
        video=video,
        title=TITLE,
        description="9組のファイナリスト",
        series="M-1グランプリ 2026",
        channel="ABCテレビ",
        broadcast_date=date(2026, 12, 3),
        talents=["令和ロマン"],
    )


@pytest.fixture
def state(local: LocalVideo) -> ProjectState:
    return ProjectState.create(SourceId(Platform.TVER, "lekqzsodzu"), local=local)


def test_metadata_records_the_manifest_and_asks_no_platform(
    make_context: MakeContext, layout: ProjectLayout
):
    # The default fakes would answer; a platform request must not happen.
    metadata.STAGE.run(make_context(StageKey.METADATA, ytdlp=None, http=None))

    state = load_state(layout)
    assert state.name == "M_1グランプリ_2026_決勝戦進出者発表会見"
    assert state.broadcast_date == date(2026, 12, 3)
    assert state.source == SourceInfo(
        title=TITLE,
        description="9組のファイナリスト",
        series="M-1グランプリ 2026",
        channel="ABCテレビ",
        talents=[Talent(id="令和ロマン", name="令和ロマン")],
    )
    assert not layout.metadata_info.exists()


def test_download_remuxes_the_video_and_takes_a_poster_frame(
    make_context: MakeContext, layout: ProjectLayout, loaded: LoadedConfig, video: Path
):
    ffmpeg = FakeFfmpeg(duration=600.0)
    ctx = make_context(StageKey.DOWNLOAD, ffmpeg=ffmpeg, ytdlp=None)
    ctx.state.source = SourceInfo(series="M-1グランプリ 2026")

    download.STAGE.run(ctx)

    assert layout.full_video.read_bytes() == FAKE_JPEG
    assert video.read_bytes() == b"recording"
    assert layout.poster.read_bytes() == FAKE_JPEG
    probe, remux, gaps, length, frame = ffmpeg.calls
    assert probe[-1] == str(video)
    assert remux[remux.index("-i") + 1] == str(video)
    assert gaps[-1] == length[-1] == str(layout.full_video)
    assert frame[frame.index("-ss") + 1] == "60.000"
    assert frame[frame.index("-i") + 1] == str(layout.full_video)
    assert '[programs.series."M-1グランプリ 2026"]' in loaded.path.read_text(
        encoding="utf-8"
    )


def test_the_manifest_poster_becomes_a_jpeg(
    make_context: MakeContext,
    state: ProjectState,
    layout: ProjectLayout,
    tmp_path: Path,
):
    poster = tmp_path / "downloads" / "poster.webp"
    poster.write_bytes(b"webp")
    assert state.local is not None
    state.local = state.local.model_copy(update={"poster": poster})
    ffmpeg = FakeFfmpeg()

    download.STAGE.run(make_context(StageKey.DOWNLOAD, ffmpeg=ffmpeg))

    *_, frame = ffmpeg.calls
    assert frame[frame.index("-ss") + 1] == "0.000"
    assert frame[frame.index("-i") + 1] == str(poster)
    assert layout.poster.read_bytes() == FAKE_JPEG


def test_an_existing_full_video_is_the_finished_import(
    make_context: MakeContext, layout: ProjectLayout, video: Path
):
    layout.full_video.parent.mkdir(parents=True)
    layout.full_video.write_bytes(b"imported")
    video.unlink()  # the manifest's file may be gone by then
    ffmpeg = FakeFfmpeg(duration=600.0)

    download.STAGE.run(make_context(StageKey.DOWNLOAD, ffmpeg=ffmpeg))

    assert layout.full_video.read_bytes() == b"imported"
    assert [call[0] for call in ffmpeg.calls] == ["ffprobe", "ffmpeg"]


def test_an_existing_poster_ends_the_import(
    make_context: MakeContext, layout: ProjectLayout
):
    layout.full_video.parent.mkdir(parents=True)
    layout.full_video.write_bytes(b"imported")
    layout.poster.write_bytes(b"poster")
    ffmpeg = FakeFfmpeg()

    download.STAGE.run(make_context(StageKey.DOWNLOAD, ffmpeg=ffmpeg))

    assert ffmpeg.calls == []
    assert layout.poster.read_bytes() == b"poster"


def test_a_missing_video_fails_the_download(make_context: MakeContext, video: Path):
    video.unlink()

    with pytest.raises(LocalVideoError, match="missing"):
        download.STAGE.run(make_context(StageKey.DOWNLOAD, ffmpeg=FakeFfmpeg()))


def test_a_video_without_sound_fails_the_download(
    make_context: MakeContext, layout: ProjectLayout
):
    ffmpeg = FakeFfmpeg(streams=lambda _path: stream_json(audio=False))

    with pytest.raises(MediaError, match="without sound"):
        download.STAGE.run(make_context(StageKey.DOWNLOAD, ffmpeg=ffmpeg))
    assert not layout.full_video.exists()


def test_a_video_with_audio_gaps_fails_the_download(
    make_context: MakeContext, layout: ProjectLayout, video: Path
):
    ffmpeg = FakeFfmpeg(stdout="0.000\n0.021\n5.000\n")

    with pytest.raises(LocalVideoError, match=r"final\.ts is missing audio at 0\.02s"):
        download.STAGE.run(make_context(StageKey.DOWNLOAD, ffmpeg=ffmpeg))
    assert not layout.full_video.exists()  # the next run imports it again
    assert video.exists()


def test_date_research_applies_only_with_a_platform_source(
    make_context: MakeContext, state: ProjectState
):
    applies = date_research.TASK.applies
    assert applies is not None

    assert applies(make_context(SideTaskKey.DATE_RESEARCH))
    state.platform = Platform.LOCAL
    assert not applies(make_context(SideTaskKey.DATE_RESEARCH))
