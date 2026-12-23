"""`watch_clip`: what a span of the show says and shows.

A text-only agent (the proofread on claude or codex) cannot watch the show,
so an ASR-suspect line it would fix stays unresolved. This tool cuts the
span from `video.mp4` as a small preview clip (picture and sound) and has a
model that takes video watch it, in one agent session of its own (role
`watch_clip`). The report (`watch_report.ClipReport`) comes back in sections:

- 発話: the lines it heard, a second hearing beside `ja.srt`. It sees the
  captions while it listens, so names come out right, and a line a caption
  words may be the caption's wording.
- テロップ（OCR）: with the manifest's `telops` (the project's OCR'd cards),
  the cards on screen during the span. Without them the model reads the
  captions itself, as テロップ.
- 場面: who does what, and how they react.
- 回答, with the agent's `question`, which counts in video seconds; the
  prompt says where in the show the clip starts.

The model counts from the clip's start; the tool checks its times against
the clip's length and shifts them to the video's, so the agent can match
`ja.srt`.

The tool server is a separate process, so it builds its own `AgentRunner`
for that one role; its CLI children stay inside the calling agent's process
tree, so an abort still kills them. A span's clip, sessions and records live
in `<clips_dir>/<start>-<end>/`; a kept report is returned again without a new
session, a question is asked anew. The handler is async and runs the session
on a worker thread, so parallel calls overlap (Claude's CLI sends them
together only because the server marks the tool read-only), at most
`MAX_CONCURRENT_SESSIONS` at once.
"""

from __future__ import annotations

import math
import threading
from functools import cached_property
from typing import TYPE_CHECKING

import anyio.to_thread
from mcp.server.fastmcp.exceptions import ToolError

from grillmaster.agent_tools._media import media_duration
from grillmaster.agent_tools.watch_report import (
    ClipReport,
    WatchRecord,
    kept_report,
    next_number,
    record_path,
)
from grillmaster.agents.adapters import AdapterRegistry
from grillmaster.agents.adapters.base import Media, MediaKind
from grillmaster.agents.errors import AgentError, ValidationFailure
from grillmaster.agents.runner import AgentRunner
from grillmaster.agents.task import AgentTask, SchemaOutput
from grillmaster.core.json_artifact import write_model
from grillmaster.core.model_spec import Role
from grillmaster.core.prompts import join_sections, load_prompt, render_template
from grillmaster.core.timecode import TimeRange
from grillmaster.core.tool_session import WATCH_CLIP_FILE
from grillmaster.events.bus import EventBus
from grillmaster.media.errors import MediaError
from grillmaster.media.video import slice_preview

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from grillmaster.core.tool_session import TelopSpan, WatchClipTool
    from grillmaster.media.ffmpeg import FfmpegRunner

PROMPTS = "grillmaster.agent_tools"
# Sessions one tool server runs at once; the others wait for a slot.
MAX_CONCURRENT_SESSIONS = 8
# How long a call keeps retrying a server out of capacity: shorter than the
# runner's default, since the calling proofread does without a report sooner
# than it waits.
UNAVAILABLE_BUDGET_S = 120.0
# How far past the clip's end a reported time may lie.
_TIME_SLACK_S = 1.0


def build_agents(config: WatchClipTool) -> AgentRunner:
    """An `AgentRunner` that knows only the `watch_clip` role. Its events go
    nowhere (the session records keep the trace), and its slots are its own:
    the calling grill process's `max_concurrent` does not reach this one."""
    return AgentRunner(
        {Role.WATCH_CLIP: config.model},
        AdapterRegistry(),
        max_concurrent=MAX_CONCURRENT_SESSIONS,
        timeout_s=config.timeout_s,
        unavailable_budget_s=UNAVAILABLE_BUDGET_S,
        events=EventBus(),
    )


def span_name(span: TimeRange) -> str:
    """The span's directory name under `clips_dir`, e.g. `0812.000-0845.500`."""
    return f"{span.start:08.3f}-{span.end:08.3f}"


def render_report(
    report: ClipReport, span: TimeRange, telops: Sequence[TelopSpan] | None
) -> str:
    """The report's sections, its captions from `telops` when given."""
    speech = [
        f"[{line.time:.1f}] {line.speaker}: {line.text}" for line in report.speech
    ]
    if telops is None:
        title = "テロップ"
        captions = [f"[{line.time:.1f}] {line.text}" for line in report.captions]
    else:
        title = "テロップ（OCR）"
        captions = [
            f"[{card.start:.1f}-{card.end:.1f}] {card.text}"
            for card in telops
            if span.overlaps(TimeRange(card.start, card.end))
        ]
    return join_sections(
        "## 発話\n\n" + ("\n".join(speech) or "（発話なし）"),
        f"## {title}\n\n" + ("\n".join(captions) or "（なし）"),
        f"## 場面\n\n{report.scene}",
        f"## 回答\n\n{report.answer}" if report.answer else None,
    )


class ClipWatcher:
    """Serves `watch_clip` for one session; probes the video duration once."""

    def __init__(
        self, config: WatchClipTool, runner: FfmpegRunner, agents: AgentRunner
    ) -> None:
        self._config = config
        self._runner = runner
        self._agents = agents
        # One lock per span: a repeated span waits for the first report
        # instead of cutting and watching into the same directory.
        self._span_locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()

    def describe(self) -> str:
        """Tool description with this session's span limit."""
        captions = (
            "テロップ（OCR） (the OCR'd text cards on screen during the span, "
            "as in the on-screen text table)"
            if self._config.telops is not None
            else "テロップ (every on-screen caption, name card and label, "
            "verbatim, with its time)"
        )
        return (
            "Have a video model hear and watch the show between `start` and "
            "`end` (seconds) and report it in Japanese, independently of "
            "ja.srt: 発話 (its verbatim lines, `[t] speaker: text`, times in "
            "video seconds; 話者N only marks a change of voice within this "
            f"span), {captions}, 場面 (what happens on screen) and, with "
            "`question`, 回答 (its answer to that one short question about "
            "the picture: who does what, a reaction, a gesture; name times in "
            "video seconds). It takes tens of seconds. The span must lie "
            "inside the video and last at most "
            f"{self._config.max_span_s:g}s."
        )

    async def call(self, start: float, end: float, question: str = "") -> str:
        return await anyio.to_thread.run_sync(self.watch, start, end, question)

    def watch(self, start: float, end: float, question: str = "") -> str:
        span = self._validate(start, end)
        name = span_name(span)
        with self._locks_guard:
            lock = self._span_locks.setdefault(name, threading.Lock())
        with lock:
            report = self._report(
                span, self._config.clips_dir / name, question.strip() or None
            )
        return (
            f"Clip {span.start:.3f}s-{span.end:.3f}s (times are video seconds):\n"
            + render_report(report, span, self._config.telops)
        )

    def _report(
        self, span: TimeRange, clip_dir: Path, question: str | None
    ) -> ClipReport:
        """The span's kept report, or a new session's (always with a
        `question`), its times in video seconds."""
        if question is None and (kept := kept_report(clip_dir)):
            return kept
        number = next_number(clip_dir)
        path = record_path(clip_dir, number)
        try:
            slice_preview(
                self._runner, self._config.video, clip_dir / WATCH_CLIP_FILE, span
            )
            task = self._task(span, clip_dir, number, question)
            report = self._agents.run(task).output.shifted(span.start)
        except (MediaError, AgentError) as error:
            write_model(
                path, WatchRecord(question=question, report=None, error=str(error))
            )
            raise ToolError(f"watching the clip failed: {error}") from error
        write_model(path, WatchRecord(question=question, report=report, error=None))
        return report

    def _task(
        self, span: TimeRange, clip_dir: Path, number: int, question: str | None
    ) -> AgentTask[ClipReport]:
        return AgentTask(
            name=f"watch_clip/{span_name(span)}",
            role=Role.WATCH_CLIP,
            instructions=render_template(
                PROMPTS,
                "watch_clip.md",
                captions=(
                    load_prompt(PROMPTS, "watch_captions.md")
                    if self._config.telops is None
                    else "leave the list empty."
                ),
                answer=(
                    "`null`; nothing is asked."
                    if question is None
                    else render_template(
                        PROMPTS,
                        "watch_question.md",
                        question=question,
                        start=f"{span.start:.1f}",
                        end=f"{span.end:.1f}",
                    )
                ),
            ),
            prompt=f"The clip is {span.duration:.1f} seconds long.",
            session_dir=clip_dir / f"session-{number}",
            # Under the sealed projects root, unlike a temp dir: agy loads the
            # agent files of every directory above its cwd up to a `.git`.
            workdir=clip_dir / "work",
            output=SchemaOutput(ClipReport),
            media=(
                Media(
                    MediaKind.VIDEO,
                    clip_dir / WATCH_CLIP_FILE,
                    duration_s=span.duration,
                ),
            ),
            validate=_validator(span.duration, asked=question is not None),
            max_repairs=1,
        )

    def _validate(self, start: float, end: float) -> TimeRange:
        stop = self._video_duration
        if not (math.isfinite(start) and math.isfinite(end)):
            raise ToolError(f"start and end must be numbers: {start:g}-{end:g}")
        # Clip names and the cut are at millisecond precision.
        start, end = round(start, 3), round(end, 3)
        if end <= start:
            raise ToolError(f"end must be after start: {start:g}-{end:g}")
        if start < 0 or end > stop:
            raise ToolError(
                f"span {start:g}-{end:g} lies outside the video (0-{stop:.3f}s)"
            )
        if end - start > self._config.max_span_s:
            raise ToolError(
                f"span {start:g}-{end:g} lasts {end - start:g}s; "
                f"at most {self._config.max_span_s:g}s per call"
            )
        return TimeRange(start, end)

    @cached_property
    def _video_duration(self) -> float:
        """Probed on first use; a failed probe is retried on the next call."""
        return media_duration(self._runner, self._config.video)


def _validator(duration_s: float, *, asked: bool) -> Callable[[ClipReport], None]:
    """Refuses times outside the clip and a question left unanswered."""

    def validate(report: ClipReport) -> None:
        outside = [
            time for time in report.times if not 0 <= time <= duration_s + _TIME_SLACK_S
        ]
        if outside:
            raise ValidationFailure(
                f"時間要從片段開頭算起，落在 0 到 {duration_s:.1f} 秒之間；超出範圍："
                f"{'、'.join(f'{time:g}' for time in outside)}"
            )
        if asked and not (report.answer or "").strip():
            raise ValidationFailure("`answer` 是空的：請回答問題。")

    return validate
