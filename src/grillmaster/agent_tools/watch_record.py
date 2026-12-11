"""`watch_clip`'s billed requests, as records the proofread stage prices.

Every billed request leaves one record in its span's directory: the speech
as `speech.json` (`SpeechRecord`, the speech provider's, priced by audio
length), Muse's watch of the span as `watch.json` (`WatchRecord`), its
answer to a question as `question-<n>.json` (`QuestionRecord`), or a Muse
request billed without a usable answer as `failed-<n>.json` (`FailedWatch`),
so its spend is counted too. The first two are also the span's cache; a
question is asked anew each time. Kept apart from `watch_clip.py` so the
grill process prices the spans without importing the tool server's MCP stack.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from grillmaster.agent_tools.meta import Usage
from grillmaster.asr.model import Phrase
from grillmaster.core.json_artifact import read_model
from grillmaster.core.models import FrozenModel
from grillmaster.core.tool_session import MuseEffort, MuseModel

if TYPE_CHECKING:
    from pathlib import Path

SPEECH_FILE = "speech.json"
RECORD_FILE = "watch.json"
QUESTION_PREFIX = "question-"
FAILED_PREFIX = "failed-"


class BilledRequest(FrozenModel):
    cost_usd: float


class SpeechRecord(BilledRequest):
    """One span's speech as the speech provider (`model`) heard it, its
    phrases timed in video seconds (`speaker` numbers are per span)."""

    model: str
    audio_s: float
    phrases: list[Phrase]


class MuseRequest(BilledRequest):
    model: MuseModel
    effort: MuseEffort
    usage: Usage


class WatchRecord(MuseRequest):
    """One span's scene (and its captions, when Muse read them), times
    already shifted to the video's."""

    text: str


class QuestionRecord(MuseRequest):
    """Muse's answer (`text`, the `## 回答` section) to `question` about the
    span."""

    question: str
    text: str


class FailedWatch(MuseRequest):
    """A billed Muse request that ended without an answer."""

    error: str


def question_path(clip_dir: Path) -> Path:
    """The next free `question-<n>.json` in `clip_dir`."""
    return _next_path(clip_dir, QUESTION_PREFIX)


def failed_path(clip_dir: Path) -> Path:
    """The next free `failed-<n>.json` in `clip_dir`."""
    return _next_path(clip_dir, FAILED_PREFIX)


def billed_records(clips_dir: Path) -> frozenset[str]:
    """Every billed request's record under `clips_dir`, as `<span>/<file>`."""
    paths = [
        path
        for pattern in (
            SPEECH_FILE,
            RECORD_FILE,
            f"{QUESTION_PREFIX}*.json",
            f"{FAILED_PREFIX}*.json",
        )
        for path in clips_dir.glob(f"*/{pattern}")
    ]
    return frozenset(path.relative_to(clips_dir).as_posix() for path in paths)


def cost_since(clips_dir: Path, seen: frozenset[str]) -> tuple[int, float]:
    """How many requests were billed under `clips_dir` beyond `seen`, and
    their USD cost."""
    new = sorted(billed_records(clips_dir) - seen)
    cost = 0.0
    for name in new:
        cost += read_model(clips_dir / name, _record_model(name)).cost_usd
    return len(new), cost


def _record_model(name: str) -> type[BilledRequest]:
    """The model of the record `<span>/<file>`."""
    file = name.rsplit("/", 1)[-1]
    if file == SPEECH_FILE:
        return SpeechRecord
    if file == RECORD_FILE:
        return WatchRecord
    if file.startswith(QUESTION_PREFIX):
        return QuestionRecord
    return FailedWatch


def _next_path(clip_dir: Path, prefix: str) -> Path:
    count = len(list(clip_dir.glob(f"{prefix}*.json")))
    return clip_dir / f"{prefix}{count + 1}.json"
