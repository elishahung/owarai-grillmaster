from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest

from grillmaster.telop import ocr
from grillmaster.telop.errors import TelopError
from grillmaster.telop.ocr import read_frames
from grillmaster.telop.scan import SAMPLE_FPS, TelopScan, TextRead

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


class CutShortError(Exception):
    pass


def frames(count: int, root: Path) -> list[Path]:
    return [root / f"{index + 1:05d}.jpg" for index in range(count)]


def read_of(frame: Path) -> list[TextRead]:
    return [TextRead(box=(0.1, 0.1, 0.2, 0.2), text=frame.stem, score=0.9)]


class Engine:
    """Reads each frame's name; raises once `fail_at` frames are read."""

    def __init__(self, fail_at: int | None = None) -> None:
        self.fail_at = fail_at
        self.seen: list[str] = []

    def __call__(self, frame: Path) -> list[TextRead]:
        if len(self.seen) == self.fail_at:
            raise CutShortError
        self.seen.append(frame.stem)
        return read_of(frame)


@pytest.fixture(autouse=True)
def small_batches(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ocr, "BATCH_FRAMES", 3)


def cache_in(root: Path) -> Callable[[int], Path]:
    return lambda index: root / f"batch_{index}.json"


def test_reads_every_frame_and_keeps_full_batches(tmp_path: Path):
    batches = tmp_path / "batches"
    sampled = frames(7, tmp_path)
    steps: list[float] = []

    scan = read_frames(Engine(), sampled, cache_in(batches), advance=steps.append)

    assert scan == TelopScan(fps=SAMPLE_FPS, frames=[read_of(f) for f in sampled])
    assert steps == [1] * 7
    assert sorted(path.name for path in batches.iterdir()) == [
        "batch_0.json",
        "batch_1.json",
    ]


def test_resumes_after_the_last_saved_batch(tmp_path: Path):
    cache = cache_in(tmp_path / "batches")
    sampled = frames(8, tmp_path)
    with pytest.raises(CutShortError):
        read_frames(Engine(fail_at=7), sampled, cache, advance=lambda _: None)
    engine = Engine()
    steps: list[float] = []

    scan = read_frames(engine, sampled, cache, advance=steps.append)

    # Frames 1-6 were saved in two batches; the 7th was read but not saved.
    assert engine.seen == ["00007", "00008"]
    assert steps == [6, 1, 1]
    assert scan.frames == [read_of(f) for f in sampled]


def test_batches_saved_under_another_size_keep_their_length(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    cache = cache_in(tmp_path / "batches")
    sampled = frames(9, tmp_path)
    with pytest.raises(CutShortError):
        read_frames(Engine(fail_at=7), sampled, cache, advance=lambda _: None)
    monkeypatch.setattr(ocr, "BATCH_FRAMES", 2)
    engine = Engine()

    scan = read_frames(engine, sampled, cache, advance=lambda _: None)

    assert engine.seen == ["00007", "00008", "00009"]
    assert scan.frames == [read_of(f) for f in sampled]
    assert read_frames(Engine(), sampled, cache, advance=lambda _: None) == scan


def test_an_unreadable_batch_is_read_again(tmp_path: Path):
    cache = cache_in(tmp_path / "batches")
    sampled = frames(9, tmp_path)
    read_frames(Engine(), sampled, cache, advance=lambda _: None)
    cache(1).write_text("{", encoding="utf-8")
    engine = Engine()

    scan = read_frames(engine, sampled, cache, advance=lambda _: None)

    assert engine.seen == ["00004", "00005", "00006", "00007", "00008", "00009"]
    assert scan.frames == [read_of(f) for f in sampled]


def test_a_session_cuda_refuses_is_an_error_and_not_one_on_the_cpu(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    def session(*_: Any, enable_fallback: bool = True, **__: Any) -> str:
        if enable_fallback:
            return "on the CPU"
        raise RuntimeError("CUDA failure 2: out of memory")

    runtime = SimpleNamespace(SessionOptions=SimpleNamespace, InferenceSession=session)
    monkeypatch.setattr(ocr, "load_onnxruntime", lambda: runtime)

    with pytest.raises(TelopError, match=r"model\.onnx: CUDA failure 2"):
        ocr.cuda_session(tmp_path / "model.onnx")
