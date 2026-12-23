from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from loguru import logger
from tests.fakes import FakeColours, FakeFfmpeg, RecordingSink
from tests.sources.fakes import FakeJsonHttp, FakeYtDlp

from grillmaster.agent_tools import server
from grillmaster.core.process import ABORT
from grillmaster.core.source_id import Platform, SourceId
from grillmaster.events.context import add_sink
from grillmaster.project.state import ProjectState
from grillmaster.stages import telop
from grillmaster.stages.base import Externals
from grillmaster.telop import screen

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from grillmaster.asr.mai import AzureSpeech, EpisodeTranscriber, MaiClientFactory


@pytest.fixture(autouse=True)
def _isolated_environment(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Run every test in `tmp_path` with no `GRILL_HOME` and no speech
    keys, so the developer's own `grill.toml` and `.env` are never found; and,
    but for the live tests that need them, with `tmp_path` as home, so neither
    are the developer's agent logins."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GRILL_HOME", raising=False)
    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
    monkeypatch.delenv("AZURE_SPEECH_KEY", raising=False)
    monkeypatch.delenv("AZURE_SPEECH_ENDPOINT", raising=False)
    if request.node.get_closest_marker("live") is None:
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.setenv("USERPROFILE", str(tmp_path))


@pytest.fixture(autouse=True)
def _no_colour_model(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test loads the model that reads the colours of telops: with it every text is
    black in white."""
    monkeypatch.setattr(screen, "ColourModel", FakeColours)
    monkeypatch.setattr(telop, "require_model", lambda: None)
    monkeypatch.setattr(server, "preload", lambda: None)


@pytest.fixture(autouse=True)
def _reset_abort_latch() -> Iterator[None]:
    """A test may abort (`kill_all`, an interrupted `run_jobs`); the
    process-wide latch must not leak into the next test."""
    yield
    ABORT.clear()


@pytest.fixture
def warnings() -> Iterator[list[str]]:
    """The messages logged at WARNING or above while the test runs."""
    messages: list[str] = []
    handler = add_sink(
        lambda message: messages.append(message.record["message"]), level="WARNING"
    )
    yield messages
    logger.remove(handler)


@pytest.fixture
def fake_ffmpeg() -> FakeFfmpeg:
    return FakeFfmpeg()


@pytest.fixture
def ytdlp() -> FakeYtDlp:
    return FakeYtDlp()


@pytest.fixture
def http() -> FakeJsonHttp:
    return FakeJsonHttp()


def _no_mai(_credentials: AzureSpeech) -> EpisodeTranscriber:
    raise AssertionError("this test reaches no ASR")


@pytest.fixture
def mai() -> MaiClientFactory:
    return _no_mai


@pytest.fixture
def externals(
    fake_ffmpeg: FakeFfmpeg,
    ytdlp: FakeYtDlp,
    http: FakeJsonHttp,
    mai: MaiClientFactory,
) -> Externals:
    """Fake process seams; override `fake_ffmpeg`, `ytdlp`, `http` or `mai`
    to change one."""
    return Externals(
        ffmpeg=fake_ffmpeg,
        ytdlp=ytdlp,
        http=http,
        mai=mai,
    )


@pytest.fixture
def recording_sink() -> RecordingSink:
    return RecordingSink()


@pytest.fixture
def models() -> dict[str, str]:
    """A valid `[agents.models]` table."""
    return {
        "prepass": "agy/gemini-3.1-pro/high",
        "chunk": "agy/gemini-3.1-pro",
        "repair": "codex/gpt-5.5/medium",
        "reveals": "codex/gpt-5.6-sol/medium",
        "refine": "codex/gpt-5.6-sol/medium",
        "glossary": "codex/gpt-5.6-sol/medium",
        "proofread": "claude/claude-opus-5-5/high",
        "telop": "codex/gpt-5.5/medium",
        "notes": "claude/claude-opus-5-5/high",
        "date_research": "codex/gpt-5.5/medium",
        "chat_translate": "codex/gpt-5.5/low",
        "cover": "codex/gpt-5.5/high",
    }


@pytest.fixture
def models_toml(models: dict[str, str]) -> str:
    """`[agents.models]` text equal to the `models` fixture."""
    lines = [f'{role} = "{spec}"' for role, spec in models.items()]
    return "\n".join(["[agents.models]", *lines]) + "\n"


@pytest.fixture
def state() -> ProjectState:
    """A fresh TVer project, `epabc123`."""
    return ProjectState.create(SourceId(Platform.TVER, "epabc123"))
