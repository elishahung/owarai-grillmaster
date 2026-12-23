from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING

import anyio
import pytest
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import TextContent
from tests.fakes import FakeAgentRunner

from grillmaster.agent_tools.server import build_server
from grillmaster.agent_tools.watch_clip import ClipWatcher
from grillmaster.agent_tools.watch_report import (
    Caption,
    ClipReport,
    SpokenLine,
    WatchCounts,
    WatchRecord,
    watch_counts,
)
from grillmaster.agents.adapters.base import Media, MediaKind
from grillmaster.agents.errors import AgentTransientError
from grillmaster.core.json_artifact import read_model
from grillmaster.core.model_spec import ModelSpec, Role
from grillmaster.core.tool_session import TelopSpan, ToolSession, WatchClipTool
from grillmaster.media.errors import MediaError

if TYPE_CHECKING:
    from pathlib import Path

    from tests.fakes import FakeFfmpeg

    from grillmaster.agents.task import AgentTask

SPAN_DIR = "0010.000-0040.500"
TASK = f"watch_clip/{SPAN_DIR}"
REPORT = ClipReport(
    speech=[
        SpokenLine(time=1.5, speaker="石塚英彦", text="64歳でした。"),
        SpokenLine(time=3.25, speaker="話者1", text="えー。"),
    ],
    captions=[Caption(time=0.0, text="石塚英彦(64)")],
    scene="楽屋。",
    answer=None,
)
ANSWERED = REPORT.model_copy(update={"answer": "13.0秒に水をかけた。"})
HEADER = "Clip 10.000s-40.500s (times are video seconds):\n"
SPEECH = "## 発話\n\n[11.5] 石塚英彦: 64歳でした。\n[13.2] 話者1: えー。"
SCENE = "## 場面\n\n楽屋。"
TELOPS = (
    TelopSpan(start=2.0, end=10.0, text="ends as the span starts"),
    TelopSpan(start=8.0, end=12.5, text="石塚英彦 / ホンジャマカ"),
    TelopSpan(start=30.0, end=31.0, text="まいう〜"),
    TelopSpan(start=40.5, end=45.0, text="starts as the span ends"),
)
OCR = "## テロップ（OCR）\n\n[8.0-12.5] 石塚英彦 / ホンジャマカ\n[30.0-31.0] まいう〜"


@pytest.fixture
def config(tmp_path: Path) -> WatchClipTool:
    """Spans of up to 60 s anywhere in the 100 s video, without telop cards."""
    return WatchClipTool(
        video=tmp_path / "video.mp4",
        clips_dir=tmp_path / "work" / "13_proofread" / "watch_clip",
        model=ModelSpec.parse("agy/gemini-helium/medium"),
        timeout_s=60.0,
        max_span_s=60.0,
    )


@pytest.fixture
def agents() -> FakeAgentRunner:
    """Reports the span at 10.0-40.5 s as `REPORT`."""
    return FakeAgentRunner({TASK: REPORT})


@pytest.fixture
def watcher(
    config: WatchClipTool, fake_ffmpeg: FakeFfmpeg, agents: FakeAgentRunner
) -> ClipWatcher:
    return ClipWatcher(config, fake_ffmpeg, agents)


@pytest.fixture
def ocr_watcher(
    config: WatchClipTool, fake_ffmpeg: FakeFfmpeg, agents: FakeAgentRunner
) -> ClipWatcher:
    """`watcher` on a project with telop cards."""
    config = config.model_copy(update={"telops": TELOPS})
    return ClipWatcher(config, fake_ffmpeg, agents)


def test_a_span_is_watched_once_and_its_report_kept(
    watcher: ClipWatcher,
    config: WatchClipTool,
    agents: FakeAgentRunner,
    fake_ffmpeg: FakeFfmpeg,
):
    text = watcher.watch(10.0, 40.5)

    captions = "## テロップ\n\n[10.0] 石塚英彦(64)"
    assert text == f"{HEADER}{SPEECH}\n\n{captions}\n\n{SCENE}"
    clip_dir = config.clips_dir / SPAN_DIR
    (task,) = agents.tasks
    assert task.role is Role.WATCH_CLIP
    assert task.media == (Media(MediaKind.VIDEO, clip_dir / "clip.mp4", 30.5),)
    assert task.session_dir == clip_dir / "session-1"
    # Inside the sealed projects root, so no agent file above it is loaded.
    assert task.workdir == clip_dir / "work"
    # The report on disk is in video seconds, as the proofread cites it.
    record = read_model(clip_dir / "watch-1.json", WatchRecord)
    assert record.question is None
    assert record.report is not None
    assert [line.time for line in record.report.speech] == [11.5, 13.25]
    # Asked again, it answers without a new session or cut.
    calls = len(fake_ffmpeg.calls)
    assert watcher.watch(10.0, 40.5) == text
    assert len(agents.tasks) == 1
    assert len(fake_ffmpeg.calls) == calls


def test_with_ocr_cards_the_captions_are_the_cards(
    watcher: ClipWatcher, ocr_watcher: ClipWatcher, agents: FakeAgentRunner
):
    assert ocr_watcher.watch(10.0, 40.5) == f"{HEADER}{SPEECH}\n\n{OCR}\n\n{SCENE}"
    assert "`captions`: leave the list empty." in agents.tasks[0].instructions
    assert "テロップ（OCR）" in ocr_watcher.describe()
    assert "テロップ（OCR）" not in watcher.describe()


def test_a_silent_span_without_cards_says_so(
    config: WatchClipTool, fake_ffmpeg: FakeFfmpeg
):
    silent = REPORT.model_copy(update={"speech": [], "captions": []})
    watcher = ClipWatcher(
        config.model_copy(update={"telops": ()}),
        fake_ffmpeg,
        FakeAgentRunner({TASK: silent}),
    )
    assert watcher.watch(10.0, 40.5) == (
        f"{HEADER}## 発話\n\n（発話なし）\n\n## テロップ（OCR）\n\n（なし）\n\n{SCENE}"
    )


def test_a_question_is_asked_anew_and_told_where_the_clip_starts(
    ocr_watcher: ClipWatcher, config: WatchClipTool, agents: FakeAgentRunner
):
    ocr_watcher.watch(10.0, 40.5)
    agents.script[TASK] = ANSWERED

    for _ in range(2):
        text = ocr_watcher.watch(10.0, 40.5, "  12秒に誰が水をかけた？ ")
        assert text.endswith(f"{SCENE}\n\n## 回答\n\n13.0秒に水をかけた。")

    plain, asked, _ = agents.tasks
    assert "nothing is asked" in plain.instructions
    assert "Question: 12秒に誰が水をかけた？\n" in asked.instructions
    assert "runs from 10.0 to 40.5" in asked.instructions
    clip_dir = config.clips_dir / SPAN_DIR
    record = read_model(clip_dir / "watch-3.json", WatchRecord)
    assert record.question == "12秒に誰が水をかけた？"
    # The kept report answers a plain call, without the question's answer.
    assert "## 回答" not in ocr_watcher.watch(10.0, 40.5)
    assert len(agents.tasks) == 3


def test_a_span_first_seen_with_a_question_keeps_its_report(
    ocr_watcher: ClipWatcher, agents: FakeAgentRunner
):
    agents.script[TASK] = ANSWERED
    ocr_watcher.watch(10.0, 40.5, "誰？")
    assert ocr_watcher.watch(10.0, 40.5) == f"{HEADER}{SPEECH}\n\n{OCR}\n\n{SCENE}"
    assert len(agents.tasks) == 1


@pytest.mark.parametrize(
    ("report", "question"),
    [
        # A time in video seconds, or before the clip.
        (REPORT.model_copy(update={"captions": [Caption(time=33.0, text="")]}), ""),
        (
            REPORT.model_copy(
                update={"speech": [SpokenLine(time=-1, speaker="", text="")]}
            ),
            "",
        ),
        (REPORT, "誰？"),
    ],
    ids=["past the end", "before the start", "no answer"],
)
def test_an_unusable_report_is_refused(
    watcher: ClipWatcher, agents: FakeAgentRunner, report: ClipReport, question: str
):
    agents.script[TASK] = report
    with pytest.raises(ToolError, match="watching the clip failed"):
        watcher.watch(10.0, 40.5, question)


def test_a_failed_watch_is_a_tool_error_counted_and_tried_again(
    watcher: ClipWatcher, config: WatchClipTool, agents: FakeAgentRunner
):
    agents.script[TASK] = AgentTransientError("agy crashed")
    with pytest.raises(ToolError, match="watching the clip failed: agy crashed"):
        watcher.watch(10.0, 40.5)
    record = read_model(config.clips_dir / SPAN_DIR / "watch-1.json", WatchRecord)
    assert (record.report, record.error) == (None, "agy crashed")

    agents.script[TASK] = REPORT
    assert watcher.watch(10.0, 40.5).startswith(f"{HEADER}{SPEECH}")
    assert agents.tasks[-1].session_dir.name == "session-2"
    assert watch_counts(config.clips_dir) == WatchCounts(calls=2, failed=1)


def test_a_failed_cut_and_a_failed_question_count_too(
    watcher: ClipWatcher,
    config: WatchClipTool,
    agents: FakeAgentRunner,
    fake_ffmpeg: FakeFfmpeg,
):
    assert watch_counts(config.clips_dir) == WatchCounts(calls=0, failed=0)
    watcher.watch(10.0, 40.5)
    fake_ffmpeg.fail_with = MediaError("no space left")
    with pytest.raises(ToolError, match="watching the clip failed: no space left"):
        watcher.watch(50.0, 60.0)
    assert len(agents.tasks) == 1
    fake_ffmpeg.fail_with = None
    agents.script[TASK] = AgentTransientError("agy crashed")
    with pytest.raises(ToolError):
        watcher.watch(10.0, 40.5, "誰？")
    assert watch_counts(config.clips_dir) == WatchCounts(calls=3, failed=2)


def test_a_corrupt_record_is_a_failed_call_and_the_span_watched_again(
    watcher: ClipWatcher, config: WatchClipTool, agents: FakeAgentRunner
):
    watcher.watch(10.0, 40.5)
    (config.clips_dir / SPAN_DIR / "watch-1.json").write_text("{", encoding="utf-8")
    assert watcher.watch(10.0, 40.5).startswith(f"{HEADER}{SPEECH}")
    assert len(agents.tasks) == 2
    assert watch_counts(config.clips_dir) == WatchCounts(calls=2, failed=1)


@pytest.mark.parametrize(
    ("start", "end", "message"),
    [
        (20.0, 20.0, "end must be after start"),
        (10.0001, 10.0004, "end must be after start"),
        (-1.0, 30.0, "outside the video"),
        (90.0, 101.0, "outside the video"),
        (10.0, 80.0, "at most 60s per call"),
        (float("nan"), 80.0, "must be numbers"),
    ],
)
def test_bad_spans_are_tool_errors(
    watcher: ClipWatcher,
    agents: FakeAgentRunner,
    start: float,
    end: float,
    message: str,
):
    with pytest.raises(ToolError, match=message):
        watcher.watch(start, end)
    assert agents.tasks == []


def test_the_server_serves_watch_clip_with_its_question(
    session: ToolSession,
    config: WatchClipTool,
    fake_ffmpeg: FakeFfmpeg,
    agents: FakeAgentRunner,
):
    agents.script[TASK] = ANSWERED
    server = build_server(
        session.model_copy(update={"watch_clip": config}), fake_ffmpeg, agents
    )

    async def call() -> tuple[dict[str, dict[str, object]], list[str]]:
        schemas = {tool.name: tool.inputSchema for tool in await server.list_tools()}
        content = await server.call_tool(
            "watch_clip", {"start": 10.0, "end": 40.5, "question": "誰？"}
        )
        texts = [item.text for item in content if isinstance(item, TextContent)]
        return schemas, texts

    schemas, (text,) = anyio.run(call)
    assert set(schemas) == {"get_frames", "check_srt", "watch_clip"}
    assert schemas["watch_clip"]["required"] == ["start", "end"]
    assert text.startswith(f"{HEADER}{SPEECH}")
    assert "Question: 誰？" in agents.tasks[0].instructions


def test_only_watch_clip_is_marked_read_only_so_its_calls_overlap(
    session: ToolSession,
    config: WatchClipTool,
    fake_ffmpeg: FakeFfmpeg,
    agents: FakeAgentRunner,
):
    server = build_server(
        session.model_copy(update={"watch_clip": config}), fake_ffmpeg, agents
    )

    tools = anyio.run(server.list_tools)
    marked = {
        tool.name
        for tool in tools
        if tool.annotations and tool.annotations.readOnlyHint
    }
    assert marked == {"watch_clip"}


def test_a_repeated_span_waits_for_the_first_report(
    watcher: ClipWatcher, agents: FakeAgentRunner
):
    started = threading.Event()
    release = threading.Event()

    def slow(_task: AgentTask[ClipReport]) -> ClipReport:
        started.set()
        assert release.wait(5)
        return REPORT

    agents.script[TASK] = slow
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(watcher.watch, 10.0, 40.5)
        assert started.wait(5)
        second = pool.submit(watcher.watch, 10.0, 40.5)
        release.set()
        assert first.result(5) == second.result(5)
    assert len(agents.tasks) == 1
