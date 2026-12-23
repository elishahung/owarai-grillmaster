"""What `watch_clip` reports about a span, and the record each call leaves.

`ClipReport` is the watching model's schema answer. Every call that asked the
model leaves one `watch-<n>.json` (`WatchRecord`) in its span's directory, a
failed one too: only the calling agent sees a tool error, so the records are
how the grill process learns of it. Kept apart from `watch_clip.py` so that
process counts them without importing the tool server's MCP stack.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple

from grillmaster.core.json_artifact import load_model
from grillmaster.core.models import FrozenModel, StrictModel

if TYPE_CHECKING:
    from pathlib import Path

_RECORD_PATTERN = "watch-*.json"


class SpokenLine(StrictModel):
    time: float
    speaker: str
    text: str


class Caption(StrictModel):
    time: float
    text: str


class ClipReport(StrictModel):
    """One span as the model saw and heard it; times count from the clip's
    start until `shifted`."""

    speech: list[SpokenLine]
    # Empty when the captions come from the OCR'd cards.
    captions: list[Caption]
    scene: str
    # `None` without a question.
    answer: str | None

    @property
    def times(self) -> list[float]:
        return [line.time for line in (*self.speech, *self.captions)]

    def shifted(self, offset_s: float) -> ClipReport:
        """The report with its times `offset_s` later."""

        def shift[T: (SpokenLine, Caption)](lines: list[T]) -> list[T]:
            return [
                line.model_copy(update={"time": round(line.time + offset_s, 3)})
                for line in lines
            ]

        return self.model_copy(
            update={"speech": shift(self.speech), "captions": shift(self.captions)}
        )


class WatchRecord(FrozenModel):
    """One call's outcome: the report, in video seconds, or the error."""

    question: str | None
    report: ClipReport | None
    error: str | None


class WatchCounts(NamedTuple):
    calls: int
    failed: int


def record_path(clip_dir: Path, number: int) -> Path:
    return clip_dir / f"watch-{number}.json"


def next_number(clip_dir: Path) -> int:
    """The number of the span's next call."""
    return 1 + len(list(clip_dir.glob(_RECORD_PATTERN)))


def kept_report(clip_dir: Path) -> ClipReport | None:
    """A report kept for the span, without its answer to a question."""
    for path in sorted(clip_dir.glob(_RECORD_PATTERN)):
        record = load_model(path, WatchRecord)
        if record is not None and record.report is not None:
            return record.report.model_copy(update={"answer": None})
    return None


def watch_counts(clips_dir: Path) -> WatchCounts:
    """How many calls under `clips_dir` asked the model, and how many failed."""
    records = [
        load_model(path, WatchRecord) for path in clips_dir.glob(f"*/{_RECORD_PATTERN}")
    ]
    failed = sum(record is None or record.report is None for record in records)
    return WatchCounts(len(records), failed)
