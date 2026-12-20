"""Glue several stages share: the program's rules, the yt-dlp request for the
source, the translation inputs, the frame tool, and definition helpers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from grillmaster.agents.adapters.base import Capability
from grillmaster.config.programs import resolve_program_rules
from grillmaster.core.briefing import Briefing
from grillmaster.core.json_artifact import read_model
from grillmaster.core.srt import read_srt_file, strip_voice_tags
from grillmaster.core.stage_key import StageKey
from grillmaster.core.timecode import TimeRange
from grillmaster.core.tool_session import FramesTool
from grillmaster.project.layout import ProjectLayout
from grillmaster.sources.registry import source_platform
from grillmaster.sources.ytdlp import shared_options
from grillmaster.stages.base import require
from grillmaster.translate.chunker import Chunk, split_into_chunks
from grillmaster.translate.errors import TranslateError
from grillmaster.translate.inputs import SourceContext, SourceSegment

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from grillmaster.agents.runner import AgentRunner
    from grillmaster.config.model import AppConfig
    from grillmaster.config.programs import ProgramRules
    from grillmaster.core.model_spec import Role
    from grillmaster.core.srt import SrtBlock
    from grillmaster.project.state import ProjectState, SourceInfo
    from grillmaster.sources.base import SourcePlatform
    from grillmaster.stages.base import RunOptions, StageContext

type ParamValue = str | Callable[[AppConfig], str]


# --- definition helpers -----------------------------------------------------


def role_params(
    role: Role, **extra: ParamValue
) -> Callable[[AppConfig], dict[str, str]]:
    """`params` naming `role`'s model, plus `extra` values (fixed text or
    read from the config)."""

    def params(config: AppConfig) -> dict[str, str]:
        return {
            "model": str(config.agents.models.spec(role)),
            **{
                key: value if isinstance(value, str) else value(config)
                for key, value in extra.items()
            },
        }

    return params


def tool_params(name: str) -> Callable[[AppConfig], dict[str, str]]:
    """`params` naming the external tool a stage drives."""

    def params(_config: AppConfig) -> dict[str, str]:
        return {"tool": name}

    return params


def flag_or_feature(
    name: Literal["cover", "date_research", "proofread"],
) -> Callable[[RunOptions, AppConfig], bool]:
    """`enabled` of an optional step: the run flag `name` or `[features] <name>`."""

    def enabled(options: RunOptions, config: AppConfig) -> bool:
        return bool(getattr(options, name)) or bool(getattr(config.features, name))

    return enabled


def switch_enabled(
    name: Literal["telop", "notes"],
) -> Callable[[RunOptions, AppConfig], bool]:
    """`enabled` of a step a program can switch: the run flag `name` when
    given (`--x` / `--no-x`), else `[features] <name>` or any program that
    switches it on (`enabled` sees no project; `switch_applies` decides)."""

    def enabled(options: RunOptions, config: AppConfig) -> bool:
        flag: bool | None = getattr(options, name)
        if flag is not None:
            return flag
        return bool(getattr(config.features, name)) or any(
            getattr(rule, name) is True for _, _, rule in config.programs.rules()
        )

    return enabled


def switch_applies(name: Literal["telop", "notes"]) -> Callable[[StageContext], bool]:
    """`applies` of a step a program can switch, for this project: the most
    specific explicit choice, the run flag, then its program's `name`
    (series over channel), then `[features] <name>`."""

    def applies(ctx: StageContext) -> bool:
        return switched(ctx, name, default=bool(getattr(ctx.config.features, name)))

    return applies


def switched(
    ctx: StageContext, name: Literal["telop", "telop_plates", "notes"], *, default: bool
) -> bool:
    """The most specific explicit choice for this project: the run flag `name`,
    then its program's (series over channel), then the `default`."""
    flag: bool | None = getattr(ctx.options, name)
    if flag is not None:
        return flag
    rule: bool | None = getattr(program_rules(ctx.config, ctx.state.source), name)
    return default if rule is None else rule


def chat_enabled(options: RunOptions, _config: AppConfig) -> bool:
    """`StageDef.enabled` of the `--chat` stages."""
    return options.chat


# --- project context --------------------------------------------------------


def program_rules(config: AppConfig, source: SourceInfo) -> ProgramRules:
    """The merged `[programs.*]` rules of `source`'s series and channel."""
    return resolve_program_rules(
        config.programs, config.package, series=source.series, channel=source.channel
    )


@dataclass(frozen=True, slots=True)
class SourceRequest:
    """How yt-dlp reaches this project's video: its platform, URL and the
    shared options (cookies per the platform's policy)."""

    platform: SourcePlatform
    url: str
    options: dict[str, Any]


def source_request(ctx: StageContext) -> SourceRequest:
    state = ctx.state
    platform = source_platform(state.platform)
    return SourceRequest(
        platform=platform,
        url=platform.url(state.origin_source.video_id),
        options=shared_options(platform, ctx.config.paths.cookies),
    )


def frames_tool(
    ctx: StageContext,
    frames_dir: Path,
    window: tuple[float, float | None] = (0.0, None),
) -> FramesTool:
    """`get_frames` over `video.mp4` within `window` (to the end by default),
    saving into `frames_dir`."""
    return FramesTool(
        video=ctx.layout.video,
        frames_dir=frames_dir,
        window=window,
        max_side=ctx.config.translate.frame_max_side,
    )


# --- translation inputs -----------------------------------------------------


def split_source(ctx: StageContext) -> tuple[tuple[SrtBlock, ...], tuple[Chunk, ...]]:
    """`.subs/ja.srt` and its chunks under `[translate] chunk_char_limit`."""
    blocks = tuple(read_srt_file(require(ctx.layout.ja_srt, StageKey.TRANSCRIPT)))
    if not blocks:
        raise TranslateError(f"No subtitle blocks to translate in {ctx.layout.ja_srt}")
    chunks = tuple(split_into_chunks(blocks, ctx.config.translate.chunk_char_limit))
    return blocks, chunks


def voiced_source(
    ctx: StageContext, blocks: Sequence[SrtBlock]
) -> tuple[SrtBlock, ...]:
    """`.subs/ja.voiced.srt`, checked to be `blocks` (the source `ja.srt`)
    with voice tags; a missing or diverging one fails loudly."""
    path = require(ctx.layout.ja_voiced_srt, StageKey.TRANSCRIPT)
    voiced = tuple(read_srt_file(path))
    matches = len(voiced) == len(blocks) and all(
        (tagged.index, tagged.timecode, strip_voice_tags(tagged.text))
        == (plain.index, plain.timecode, plain.text)
        for tagged, plain in zip(voiced, blocks, strict=True)
    )
    if not matches:
        raise TranslateError(
            f"{path} does not match {ctx.layout.ja_srt}; rebuild both with "
            f"`grill reset {ctx.state.id} --only transcript`"
        )
    return voiced


def source_context(
    ctx: StageContext, stage: StageKey, *, with_parent: bool
) -> SourceContext:
    """Program context for `stage`; the parent briefing only `with_parent`.

    A configured parent whose briefing is missing fails here, before any
    media or agent work.
    """
    state = ctx.state
    info = state.source
    official = ctx.layout.ja_official_srt
    return SourceContext(
        title=info.title,
        description=info.description,
        hint=state.translation_hint,
        talents=tuple(info.talents),
        program_instruction=program_rules(ctx.config, info).instruction_text(stage),
        official_subtitles=tuple(read_srt_file(official)) if official.exists() else (),
        parent_briefing=parent_briefing(state) if with_parent else None,
        segments=tuple(
            SourceSegment(segment.title, TimeRange(segment.start, segment.end))
            for segment in state.segments
        ),
    )


def parent_briefing(state: ProjectState) -> Briefing | None:
    """The parent project's effective briefing, or `None` without a parent; a
    configured parent whose briefing is missing fails."""
    if state.parent is None:
        return None
    return read_model(ProjectLayout(state.parent).effective_briefing(), Briefing)


def official_srt(layout: ProjectLayout) -> Path | None:
    """`.subs/ja.official.srt`, or `None` when the project has no CC."""
    official = layout.ja_official_srt
    return official if official.exists() else None


def accepts_audio(agents: AgentRunner, role: Role) -> bool:
    """Whether the backend configured for `role` takes audio input."""
    return Capability.AUDIO_INPUT in agents.capabilities(role)
