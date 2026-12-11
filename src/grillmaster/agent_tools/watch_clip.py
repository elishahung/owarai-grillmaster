"""`watch_clip`: what a span of the show says and shows.

A text-only agent (the proofread on claude or codex) cannot watch the show,
so an ASR-suspect line it would fix stays unresolved. This tool cuts the
span from `video.mp4` as a small preview clip (picture and sound) and as
FLAC audio, then reports it in sections, no agent session:

- 発話 from ElevenLabs Scribe v3 (`asr.scribe.ScribeClipHearing`), a
  different recognizer from `ja.srt`'s MAI-Transcribe-2: diarized phrases.
  It keeps the speech and its times; names and homophones may carry the
  wrong kanji. With the manifest's `speech` off the section is left out.
- テロップ（OCR）: with the manifest's `telops` (the project's OCR'd cards),
  the cards on screen during the span, no request. Without them Muse reads
  the captions (`watch_captions.md` within `watch_clip.md`); it misreads
  names and key words and now and then reports a card that is not there
  (docs/reports/2026-12-12_watch-clip-gpt-63-astra.md), so it is not asked
  when OCR has them.
- 場面 from Meta's Muse (`meta.MetaVideoModel`, `watch_clip.md`). Muse's own
  speech was poor (it dropped most lines and copied captions), and gemini,
  tried in its place, heard well but timed its captions tens of seconds off.
- 回答, with the agent's `question`: Muse's answer to it, a request of its
  own (`watch_question.md`).

Muse counts from the clip's start; the tool shifts its times to the video's
so the agent can match `ja.srt`. A span's clip, audio and records
(`watch_record`: `speech.json`, `watch.json`, `question-<n>.json`, plus any
Muse request billed without an answer) live in `<clips_dir>/<start>-<end>/`;
an existing speech or watch record is reused without a new request (a
question is asked anew), and the proofread stage adds the cost of each
record new since its start to the project's spend
(`watch_record.cost_since`). Each section stands on its own: a failed
request leaves its section naming the failure, the others still answer,
and only the failed one is asked again next time. The handler is
async and runs the requests on a worker thread, so parallel calls overlap
(Claude's CLI sends them together only because the server marks the tool
read-only), at most `MAX_CONCURRENT_REQUESTS` Muse requests at once.
"""

from __future__ import annotations

import math
import re
import threading
from functools import cached_property
from typing import TYPE_CHECKING

import anyio.to_thread
from mcp.server.fastmcp.exceptions import ToolError

from grillmaster.agent_tools._media import media_duration
from grillmaster.agent_tools.meta import (
    PRICES,
    MetaError,
    MetaVideoModel,
    VideoModel,
    read_api_key,
)
from grillmaster.agent_tools.watch_record import (
    RECORD_FILE,
    SPEECH_FILE,
    FailedWatch,
    QuestionRecord,
    SpeechRecord,
    WatchRecord,
    failed_path,
    question_path,
)
from grillmaster.asr import scribe
from grillmaster.asr.errors import AsrError
from grillmaster.core.json_artifact import read_model, write_model
from grillmaster.core.prompts import join_sections, load_prompt, render_template
from grillmaster.core.timecode import TimeRange
from grillmaster.core.tool_session import WATCH_AUDIO_FILE, WATCH_CLIP_FILE
from grillmaster.media.audio import slice_audio
from grillmaster.media.errors import MediaError
from grillmaster.media.video import slice_preview

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from grillmaster.agent_tools.meta import Usage
    from grillmaster.asr.model import ClipHearing
    from grillmaster.core.tool_session import TelopSpan, WatchClipTool
    from grillmaster.media.ffmpeg import FfmpegRunner

PROMPTS = "grillmaster.agent_tools"
# Muse requests one tool server sends at once (the contributor key allows 150
# RPM); the speech requests are seconds long and run unthrottled.
MAX_CONCURRENT_REQUESTS = 8
# A time at the start of an answer line, in clip time: `[12.3]` as asked,
# or the `[12.3s]`, `[0:12.3]` and `- [12.3]` forms a model may slip into.
_LINE_TIME = re.compile(
    r"^(?P<lead>[ \t]*(?:[-*・][ \t]*)?)\[(?:(?P<minutes>\d+):)?(?P<seconds>\d+(?:\.\d+)?)s?\]",
    re.MULTILINE,
)


def build_model(config: WatchClipTool) -> VideoModel:
    """The configured Muse model; raises `MetaError` without a key."""
    return MetaVideoModel(
        config.model, config.effort, read_api_key(config.env_file), config.timeout_s
    )


def build_speech(config: WatchClipTool) -> ClipHearing | None:
    """Scribe's hearing, `None` with `speech` off; raises `AsrError` without
    its key."""
    if not config.speech:
        return None
    return scribe.clip_hearing(config.env_file, config.timeout_s)


def span_name(span: TimeRange) -> str:
    """The span's directory name under `clips_dir`, e.g. `0812.000-0845.500`."""
    return f"{span.start:08.3f}-{span.end:08.3f}"


def shift_times(text: str, offset_s: float) -> str:
    """Each line's leading time moved from clip time to video time, as `[t]`."""

    def shift(match: re.Match[str]) -> str:
        seconds = int(match["minutes"] or 0) * 60 + float(match["seconds"])
        return f"{match['lead']}[{seconds + offset_s:.1f}]"

    return _LINE_TIME.sub(shift, text)


def render_speech(record: SpeechRecord) -> str:
    """The `## 発話` section: `[t] 話者N: text` per phrase."""
    lines = [
        f"[{line.start_s:.1f}] "
        + (f"話者{line.speaker}: " if line.speaker is not None else "")
        + line.text
        for line in record.phrases
    ]
    return "## 発話\n\n" + ("\n".join(lines) or "（発話なし）")


def render_telops(telops: Sequence[TelopSpan], span: TimeRange) -> str:
    """The `## テロップ（OCR）` section: `[start-end] text` per card on
    screen during `span`."""
    lines = [
        f"[{card.start:.1f}-{card.end:.1f}] {card.text}"
        for card in telops
        if span.overlaps(TimeRange(card.start, card.end))
    ]
    return "## テロップ（OCR）\n\n" + ("\n".join(lines) or "（なし）")


class ClipWatcher:
    """Serves `watch_clip` for one session; probes the video duration once."""

    def __init__(
        self,
        config: WatchClipTool,
        runner: FfmpegRunner,
        model: VideoModel,
        speech: ClipHearing | None,
    ) -> None:
        self._config = config
        self._runner = runner
        self._model = model
        self._speech = speech
        self._requests = threading.Semaphore(MAX_CONCURRENT_REQUESTS)
        # One lock per span: a repeated span waits for the first records
        # instead of cutting and requesting into the same directory. A
        # question's request runs outside it (it is never cached), taking it
        # again only to number its record.
        self._span_locks: dict[str, threading.RLock] = {}
        self._locks_guard = threading.Lock()
        # Muse reads the captions only when no OCR'd cards supply them.
        muse_captions = config.telops is None
        self._watch_prompt = render_template(
            PROMPTS,
            "watch_clip.md",
            headings="exactly these two headings" if muse_captions else "this heading",
            captions=load_prompt(PROMPTS, "watch_captions.md") + "\n\n"
            if muse_captions
            else "",
        )
        self._watch_heading = "テロップ" if muse_captions else "場面"

    def describe(self) -> str:
        """Tool description with this session's span limit."""
        speech = (
            "発話 (another speech recognizer's verbatim phrases, "
            "`[t] 話者N: text`, times in video seconds; 話者 numbers only mark "
            "a change of speaker within this span), "
            if self._speech is not None
            else ""
        )
        captions = (
            "テロップ（OCR） (the OCR'd text cards on screen during the span, "
            "as in the on-screen text table)"
            if self._config.telops is not None
            else "テロップ (every on-screen caption, name card and label, "
            "verbatim, read by a video model, with its time)"
        )
        return (
            "Hear and watch the show between `start` and `end` (seconds) "
            f"independently of ja.srt, in Japanese: {speech}{captions}, 場面 "
            "(what happens on screen, from a video model) and, with "
            "`question`, 回答 (its answer to that one short question about "
            "the picture: who does what, a reaction, a gesture). It takes tens "
            "of seconds. The span must lie inside the video and last at most "
            f"{self._config.max_span_s:g}s."
        )

    async def call(self, start: float, end: float, question: str = "") -> str:
        return await anyio.to_thread.run_sync(self.watch, start, end, question)

    def watch(self, start: float, end: float, question: str = "") -> str:
        span = self._validate(start, end)
        question = question.strip()
        name = span_name(span)
        clip_dir = self._config.clips_dir / name
        with self._locks_guard:
            lock = self._span_locks.setdefault(name, threading.RLock())
        with lock:
            speech = None
            if self._speech is not None:
                try:
                    record = self._speech_record(self._speech, span, clip_dir)
                    speech = render_speech(record)
                except (MediaError, AsrError) as error:
                    speech = (
                        f"## 発話\n\n（取得できず: hearing the clip failed: {error}）"
                    )
            telops = self._config.telops
            captions = None if telops is None else render_telops(telops, span)
            try:
                picture = self._watch_record(span, clip_dir, lock).text
            except (MediaError, MetaError) as error:
                picture = (
                    f"## {self._watch_heading}\n\n"
                    f"（取得できず: watching the clip failed: {error}）"
                )
        answer = None
        if question:
            try:
                answer = self._question_record(span, clip_dir, lock, question).text
            except (MediaError, MetaError) as error:
                answer = f"## 回答\n\n（取得できず: asking the clip failed: {error}）"
        return (
            f"Clip {span.start:.3f}s-{span.end:.3f}s (times are video seconds):\n"
            + join_sections(speech, captions, picture, answer)
        )

    def _speech_record(
        self, speech: ClipHearing, span: TimeRange, clip_dir: Path
    ) -> SpeechRecord:
        """The kept record, else `speech`'s hearing; raises `MediaError` or
        `AsrError`."""
        path = clip_dir / SPEECH_FILE
        if path.is_file():
            return read_model(path, SpeechRecord)
        audio = clip_dir / WATCH_AUDIO_FILE
        slice_audio(self._runner, self._config.video, audio, span)
        hearing = speech.hear(audio)
        record = SpeechRecord(
            model=hearing.model,
            audio_s=hearing.cost.audio_duration_s,
            cost_usd=hearing.cost.total_usd,
            phrases=[
                phrase.model_copy(
                    update={"start_s": round(span.start + phrase.start_s, 3)}
                )
                for phrase in hearing.phrases
            ],
        )
        write_model(path, record)
        return record

    def _watch_record(
        self, span: TimeRange, clip_dir: Path, lock: threading.RLock
    ) -> WatchRecord:
        """The kept record, else Muse's watch; raises `MediaError` or
        `MetaError` (a billed one leaves a `FailedWatch`)."""
        path = clip_dir / RECORD_FILE
        if path.is_file():
            return read_model(path, WatchRecord)
        text, usage = self._ask(self._watch_prompt, span, clip_dir, lock)
        record = WatchRecord(
            model=self._config.model,
            effort=self._config.effort,
            usage=usage,
            cost_usd=self._cost(usage),
            text=text,
        )
        write_model(path, record)
        return record

    def _question_record(
        self, span: TimeRange, clip_dir: Path, lock: threading.RLock, question: str
    ) -> QuestionRecord:
        """Muse's answer to `question`, asked anew and kept under the next
        `question-<n>.json`; raises like `_watch_record`."""
        prompt = render_template(PROMPTS, "watch_question.md", question=question)
        text, usage = self._ask(prompt, span, clip_dir, lock)
        record = QuestionRecord(
            model=self._config.model,
            effort=self._config.effort,
            usage=usage,
            cost_usd=self._cost(usage),
            question=question,
            text=text,
        )
        with lock:
            write_model(question_path(clip_dir), record)
        return record

    def _ask(
        self, prompt: str, span: TimeRange, clip_dir: Path, lock: threading.RLock
    ) -> tuple[str, Usage]:
        """Muse's answer about the span's clip, its times shifted to the
        video's; the clip is cut under `lock`, the request runs outside any
        lock the caller does not hold. A billed failure leaves a
        `FailedWatch` and raises `MetaError`."""
        clip = clip_dir / WATCH_CLIP_FILE
        with lock:
            slice_preview(self._runner, self._config.video, clip, span)
        try:
            with self._requests:
                answer = self._model.ask(prompt, clip)
        except MetaError as error:
            if error.usage is not None:
                failed = FailedWatch(
                    model=self._config.model,
                    effort=self._config.effort,
                    usage=error.usage,
                    cost_usd=self._cost(error.usage),
                    error=str(error),
                )
                with lock:
                    write_model(failed_path(clip_dir), failed)
            raise
        return shift_times(answer.text, span.start), answer.usage

    def _cost(self, usage: Usage) -> float:
        return usage.cost_usd(PRICES[self._config.model])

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
