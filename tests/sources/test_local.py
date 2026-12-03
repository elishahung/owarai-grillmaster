from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest

from grillmaster.core.source_id import Platform, SourceId
from grillmaster.sources.compilation import CompilationManifest
from grillmaster.sources.local import LocalManifest
from grillmaster.sources.manifest import ManifestError, load_run_manifest

if TYPE_CHECKING:
    from pathlib import Path

LOCAL: dict[str, Any] = {
    "source": "https://tver.jp/live/special/lekqzsodzu",
    "video": "video.mp4",
    "title": "M-1グランプリ 2026 決勝戦進出者発表会見",
}
COMPILATION = {"id": "m1r3e01", "title": "M-1 #1", "entries": ["v=aaa", "v=bbb"]}


def write(path: Path, data: object, *, encoding: str = "utf-8") -> Path:
    path.write_text(json.dumps(data, ensure_ascii=False), encoding=encoding)
    return path


def test_a_source_names_the_platform_identity():
    manifest = LocalManifest.model_validate(LOCAL)

    assert manifest.run_source == SourceId(Platform.TVER, "lekqzsodzu")


def test_an_id_names_a_local_project():
    data = {**LOCAL, "id": "m1final"}
    del data["source"]

    assert LocalManifest.model_validate(data).run_source == SourceId(
        Platform.LOCAL, "m1final"
    )


@pytest.mark.parametrize(
    "change",
    [
        pytest.param({"id": "m1final"}, id="id and source"),
        pytest.param({"source": None}, id="neither"),
        pytest.param({"source": "https://example.com/v/1"}, id="unknown source"),
        pytest.param({"id": "m1-final", "source": None}, id="id not alphanumeric"),
        pytest.param({"title": ""}, id="empty title"),
        pytest.param({"cover": "a.jpg"}, id="unknown key"),
        pytest.param({"entries": ["v=aaa", "v=bbb"]}, id="entries too"),
    ],
)
def test_an_invalid_local_manifest_is_refused(change: dict[str, Any], tmp_path: Path):
    path = write(tmp_path / "bad.json", {**LOCAL, **change})

    with pytest.raises(ManifestError, match=r"Invalid manifest .*bad\.json"):
        load_run_manifest(path)


def test_relative_paths_resolve_against_the_manifest(tmp_path: Path):
    plans = tmp_path / "plans"
    plans.mkdir()
    absolute = tmp_path / "elsewhere" / "poster.webp"
    path = write(plans / "m1.json", {**LOCAL, "poster": str(absolute)})

    manifest = load_run_manifest(path)

    assert isinstance(manifest, LocalManifest)
    assert manifest.video == plans / "video.mp4"
    assert manifest.poster == absolute


def test_a_run_manifest_is_local_when_it_names_a_video(tmp_path: Path):
    local = write(tmp_path / "local.json", LOCAL)
    compilation = write(tmp_path / "compilation.json", COMPILATION)

    assert isinstance(load_run_manifest(local), LocalManifest)
    assert isinstance(load_run_manifest(compilation), CompilationManifest)


def test_a_misspelled_video_still_reads_as_a_local_manifest(tmp_path: Path):
    data = {**LOCAL, "vidoe": LOCAL["video"]}
    del data["video"]
    path = write(tmp_path / "typo.json", data)

    with pytest.raises(ManifestError, match=r"(?s)video\n  Field required"):
        load_run_manifest(path)


def test_a_run_manifest_may_start_with_a_bom(tmp_path: Path):
    path = write(tmp_path / "notepad.json", COMPILATION, encoding="utf-8-sig")

    assert isinstance(load_run_manifest(path), CompilationManifest)


def test_an_unreadable_run_manifest_is_refused(tmp_path: Path):
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")

    with pytest.raises(ManifestError, match="Cannot read"):
        load_run_manifest(tmp_path / "missing.json")
    with pytest.raises(ManifestError, match="Invalid manifest"):
        load_run_manifest(broken)
