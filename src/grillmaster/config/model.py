"""`AppConfig`: the typed shape of `grill.toml`.

Every section forbids unknown keys so a typo fails at load time instead of
being silently ignored. Relative paths resolve against the directory holding
`grill.toml`, passed in as validation context by `validate_config`.
`grill.schema.json` is generated from these models (`config.schema`), so the
field descriptions double as the IDE's completion docs.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationInfo,
    model_validator,
)

from grillmaster.core.model_spec import ModelSpec, ModelSpecField, Role
from grillmaster.core.stage_key import StageKey
from grillmaster.core.tool_session import MuseEffort, MuseModel

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

_ROOT_CONTEXT_KEY = "root"


def _resolve_path(value: Path, info: ValidationInfo) -> Path:
    value = value.expanduser()
    if value.is_absolute():
        return value
    root = (info.context or {}).get(_ROOT_CONTEXT_KEY)
    if root is None:
        raise ValueError(f"relative path {value} needs the grill.toml directory")
    return Path(root) / value


# Absolute (`~` expands), or relative to the directory holding `grill.toml`.
ConfigPath = Annotated[Path, AfterValidator(_resolve_path)]

# A single Windows-safe file or directory name (pool folders, insert stems).
FileName = Annotated[str, StringConstraints(min_length=1, pattern=r'^[^\\/:*?"<>|]+$')]

_STRICT = ConfigDict(extra="forbid")


class PathsConfig(BaseModel):
    model_config = _STRICT

    archive: ConfigPath | None = Field(
        default=None,
        description="Finished projects move here once the stages finish, before packaging; unset keeps them in projects/.",
    )
    package: ConfigPath | None = Field(
        default=None,
        description="Deliverable root: burned-in video, cover and titles per project; also holds pools/.",
    )
    cookies: ConfigPath | None = Field(
        default=None,
        description="cookies.txt handed to yt-dlp for downloads.",
    )


class AgentModels(BaseModel):
    """Model per agent step (one field per `Role`), as
    backend/model[/effort][/fast]; all required."""

    model_config = _STRICT

    prepass: ModelSpecField = Field(description="Whole-film pre-pass analysis.")
    chunk: ModelSpecField = Field(description="Concurrent chunk translation.")
    repair: ModelSpecField = Field(
        description="The no-audio fix of a pre-pass or chunk output that failed validation."
    )
    reveals: ModelSpecField = Field(
        description="Reveal finding before the Japanese SRT is built ([features] reveals)."
    )
    refine: ModelSpecField = Field(description="Whole-film subtitle refine.")
    glossary: ModelSpecField = Field(description="Glossary check after the refine.")
    proofread: ModelSpecField = Field(
        description="Final proofread after the glossary check (--proofread)."
    )
    telop: ModelSpecField = Field(
        description="Telop selection and translation (--telop)."
    )
    notes: ModelSpecField = Field(
        description="Translator's notes and their probe (--notes)."
    )
    date_research: ModelSpecField = Field(
        description="Broadcast-date research; the backend must support web search."
    )
    chat_translate: ModelSpecField = Field(
        description="Live-chat replay translation (--chat)."
    )
    cover: ModelSpecField = Field(
        description="Cover generation; the backend must support image generation."
    )

    def spec(self, role: Role) -> ModelSpec:
        """The spec configured for `role`."""
        spec: ModelSpec = getattr(self, role)
        return spec

    def specs(self) -> dict[Role, ModelSpec]:
        """Every step's spec."""
        return {role: self.spec(role) for role in Role}


class FrameSides(BaseModel):
    """Longest side in pixels of the stills an agent gets (sampled frames, the frame
    tool), by backend (one field per `Backend`): each counts a still its own way."""

    model_config = _STRICT

    agy: int = Field(
        default=1920,
        ge=1,
        description="Gemini takes about 1,100 tokens a still of any size, so it gets the whole picture.",
    )
    gemini: int = Field(default=1920, ge=1, description="As agy.")
    codex: int = Field(
        default=768,
        ge=1,
        description="GPT pays by size (768: 404 tokens, 1280: 1,104), and passes that look at a hundred stills fill its context at 1280.",
    )
    claude: int = Field(
        default=1280,
        ge=1,
        description="Claude pays by size (1280: 1,196 tokens, 1920: 2,691) and looks at few stills.",
    )


class AgentsConfig(BaseModel):
    model_config = _STRICT

    timeout_minutes: int = Field(
        default=40,
        ge=1,
        description="Wall-clock limit for one agent turn (each repair round gets its own).",
    )
    max_concurrent: int = Field(
        default=10,
        ge=1,
        description="Agent processes one grill process runs at once across fan-out stages (chunks, chat batches); several grill processes each get this many.",
    )
    frame_max_side: FrameSides = Field(default_factory=FrameSides)
    models: AgentModels

    def frame_side(self, role: Role) -> int:
        """The longest side of the stills for the model of `role`."""
        return getattr(self.frame_max_side, self.models.spec(role).backend.value)

    @property
    def timeout_s(self) -> float:
        """`timeout_minutes` in seconds."""
        return self.timeout_minutes * 60.0


class WatchClipConfig(BaseModel):
    """The proofread's `watch_clip` tool: per span, ElevenLabs Scribe v3 for
    the speech (`ELEVENLABS_API_KEY`) and a Meta Muse call for the captions
    and scene (`META_API_KEY`), not `[agents.models]`."""

    model_config = _STRICT

    speech: bool = Field(
        default=True,
        description="Hear each span's 発話 with ElevenLabs Scribe v3, a second recognizer beside ja.srt's MAI-Transcribe-2 (ELEVENLABS_API_KEY); false for no 発話.",
    )

    model: MuseModel = Field(
        default="muse-spark-1.3-contributor",
        description="Meta Muse model that describes each span's scene and answers the proofread's question (and reads the captions when the project has no telop cards); the contributor tier is the cheap one (Meta may train on the clips).",
    )
    effort: MuseEffort = Field(
        default="high",
        description="Muse reasoning effort.",
    )


class TranslateConfig(BaseModel):
    model_config = _STRICT

    chunk_char_limit: int = Field(
        default=6000,
        ge=1,
        description="Target source characters per translation chunk (~5 min of a variety show).",
    )
    chunk_attempts: int = Field(
        default=3,
        ge=1,
        description="Fresh agent sessions per chunk on transient failures.",
    )
    prepass_frame_interval_s: int = Field(
        default=60, ge=1, description="Seconds of video per pre-pass frame."
    )
    chunk_frame_interval_s: int = Field(
        default=30, ge=1, description="Seconds of video per chunk-translation frame."
    )


class TelopConfig(BaseModel):
    model_config = _STRICT

    max_concurrent_scans: int = Field(
        default=4,
        ge=1,
        description="Telop scans (GPU OCR) running at once across all grill processes; the others wait for a slot. Each takes about 6 GB of VRAM, and scans that do not fit slow each other down.",
    )


class FeaturesConfig(BaseModel):
    model_config = _STRICT

    official_subtitles: bool = Field(
        default=True,
        description="Fetch platform closed captions as ground truth for translation.",
    )
    cover: bool = Field(
        default=False, description="Generate a stylized cover image (side task)."
    )
    date_research: bool = Field(
        default=False,
        description="Research the broadcast date with a web-searching agent when metadata has none.",
    )
    reveals: bool = Field(
        default=False,
        description="Before the Japanese SRT is built, let the reveals agent find where a subtitle would show a reveal (a result, a decision, a story's payoff) before it is said, and start a subtitle there.",
    )
    proofread: bool = Field(
        default=False,
        description="Run the final proofread stage after the glossary check (also --proofread).",
    )
    proofread_watch_clip: bool = Field(
        default=False,
        description="Give the proofread a watch_clip tool: ElevenLabs Scribe v3 hears a span of the video and Meta's Muse ([watch_clip]) watches it (captions from the telop cards when telops apply).",
    )
    telop: bool = Field(
        default=False,
        description="OCR the on-screen text cards (telops) on the GPU and burn the worthwhile ones in, translated (also --telop; a program's telop and --no-telop override it). Needs `uv sync --extra telop`.",
    )
    notes: bool = Field(
        default=False,
        description="Add translator's notes at the top of the picture, explaining references, current events and culture a Taiwanese viewer would miss (also --notes; a program's notes and --no-notes override it).",
    )
    infuse_metadata: bool = Field(
        default=False,
        description="Write an Infuse metadata sidecar (video.xml: title, description, broadcast date) beside each archived video.mp4.",
    )


# Stems of the deliverable's own entries (`package.assemble`): an insert
# output must not collide with them, nor with the all-digit remix parts.
RESERVED_INSERT_STEMS = frozenset(
    {"video", "cover", "info", "refine", "glossary_check", "proofread"}
)
# The deliverable's path reserve counts insert stems up to this length
# (`package.inserts.INSERT_OUTPUT_MAX_LENGTH`).
INSERT_OUTPUT_MAX_LENGTH = 24


def _check_insert_output(value: str) -> str:
    if value.casefold() in RESERVED_INSERT_STEMS:
        raise ValueError(
            f"'{value}' is a reserved deliverable name "
            f"({', '.join(sorted(RESERVED_INSERT_STEMS))}, or all digits)"
        )
    if value.isdigit():
        raise ValueError(f"'{value}' is all digits, like the remix parts")
    return value


class InsertRule(BaseModel):
    """Copy the next file of a media pool into the deliverable."""

    model_config = _STRICT

    pool: FileName = Field(description="Pool folder under <package>/pools/.")
    output: Annotated[
        FileName,
        StringConstraints(max_length=INSERT_OUTPUT_MAX_LENGTH),
        AfterValidator(_check_insert_output),
    ] = Field(
        description="Output file stem in the deliverable; programs reference inserts by it."
    )
    when: Literal["remix", "always"] = Field(
        default="remix",
        description="Copy only for remix deliverables, or for every deliverable.",
    )


class PackageConfig(BaseModel):
    model_config = _STRICT

    remix_pool: FileName = Field(
        default="default",
        description="Noise pool under <package>/pools/ used by a bare --remix or a remix program.",
    )
    inserts: list[InsertRule] = Field(
        default_factory=list,
        description="Pool files copied into deliverables. An insert some program lists applies only to the programs listing it; the rest apply to all.",
    )

    @model_validator(mode="after")
    def _unique_outputs(self) -> PackageConfig:
        outputs = [insert.output for insert in self.inserts]
        if duplicates := sorted({name for name in outputs if outputs.count(name) > 1}):
            raise ValueError(f"duplicate insert outputs: {', '.join(duplicates)}")
        return self


# Stages that accept program instructions, in prompt order. Field names of
# `ProgramInstruction` equal these stage keys.
INSTRUCTION_STAGES = (
    StageKey.PREPASS,
    StageKey.CHUNKS,
    StageKey.REFINE,
    StageKey.GLOSSARY,
    StageKey.PROOFREAD,
    StageKey.TELOP,
    StageKey.NOTES,
)


class ProgramInstruction(BaseModel):
    """Extra model instructions for one program, keyed by stage."""

    model_config = _STRICT

    common: str | None = Field(
        default=None,
        description="Added to every stage below, ahead of that stage's own text.",
    )
    prepass: str | None = Field(
        default=None,
        description="Whole-film analysis: cast, proper nouns, glossary, catchphrases, segment summaries.",
    )
    chunks: str | None = Field(
        default=None,
        description="Concurrent chunk translation into Traditional Chinese.",
    )
    refine: str | None = Field(
        default=None, description="Agent polish of the translated subtitles."
    )
    glossary: str | None = Field(
        default=None,
        description="Agent terminology/fact check against the fixed glossary.",
    )
    proofread: str | None = Field(
        default=None,
        description="Optional final proofread of the checked subtitles ([features] proofread).",
    )
    telop: str | None = Field(
        default=None,
        description="Telop selection and translation: which on-screen cards to keep and how to render them.",
    )
    notes: str | None = Field(
        default=None,
        description="Translator's notes: what this program's viewers need explained, and what not.",
    )

    def stage_text(self, stage: StageKey) -> str | None:
        """This program's own text for `stage` (without `common`)."""
        if stage not in INSTRUCTION_STAGES:
            raise ValueError(
                f"stage {stage} takes no program instructions; expected one of: "
                f"{', '.join(INSTRUCTION_STAGES)}"
            )
        text: str | None = getattr(self, stage)
        return text


class ProgramRule(BaseModel):
    """Rules for one series or channel name."""

    model_config = _STRICT

    nickname: str | None = Field(
        default=None,
        pattern=r"^\S(?:.*\S)?$",
        description="Short Chinese name that leads the deliverable titles ('<nickname>:<content> <YYMMDD>'); a series overrides its channel. Without one the titles lead with the program's full Chinese name.",
    )
    remix: bool | None = Field(
        default=None,
        description="Package this program as remix with package.remix_pool (true) or never (false); a series overrides its channel, --remix / --no-remix override both.",
    )
    inserts: list[str] = Field(
        default_factory=list,
        description="Outputs of [[package.inserts]] enabled for this program.",
    )
    telop: bool | None = Field(
        default=None,
        description="Translate this program's telops (true) or never (false), whatever [features] telop says; a series overrides its channel, --telop / --no-telop override both.",
    )
    notes: bool | None = Field(
        default=None,
        description="Add translator's notes to this program (true) or never (false), whatever [features] notes says; a series overrides its channel, --notes / --no-notes override both.",
    )
    instruction: ProgramInstruction = Field(
        default_factory=ProgramInstruction,
        description="Extra model instructions for this program.",
    )


ProgramSection = Literal["series", "channel"]


class ProgramsConfig(BaseModel):
    model_config = _STRICT

    series: dict[str, ProgramRule] = Field(
        default_factory=dict,
        description="Rules keyed by the source program (series) name.",
    )
    channel: dict[str, ProgramRule] = Field(
        default_factory=dict,
        description="Rules keyed by the broadcast station or uploader channel.",
    )

    def rules(self) -> Iterator[tuple[ProgramSection, str, ProgramRule]]:
        """Every rule as `(section, name, rule)`, channels first."""
        for name, rule in self.channel.items():
            yield "channel", name, rule
        for name, rule in self.series.items():
            yield "series", name, rule


class AppConfig(BaseModel):
    """Owarai GrillMaster settings and per-program rules."""

    model_config = ConfigDict(extra="forbid", title="GrillMaster grill.toml")

    paths: PathsConfig = Field(default_factory=PathsConfig)
    agents: AgentsConfig
    watch_clip: WatchClipConfig = Field(default_factory=WatchClipConfig)
    translate: TranslateConfig = Field(default_factory=TranslateConfig)
    telop: TelopConfig = Field(default_factory=TelopConfig)
    features: FeaturesConfig = Field(default_factory=FeaturesConfig)
    package: PackageConfig = Field(default_factory=PackageConfig)
    programs: ProgramsConfig = Field(default_factory=ProgramsConfig)

    @model_validator(mode="after")
    def _program_inserts_exist(self) -> AppConfig:
        declared = {insert.output for insert in self.package.inserts}
        for section, name, rule in self.programs.rules():
            if unknown := sorted(set(rule.inserts) - declared):
                raise ValueError(
                    f"programs {section} '{name}' lists undeclared inserts: "
                    f"{', '.join(unknown)}"
                    " (declare them under [[package.inserts]])"
                )
        return self


def validate_config(data: Mapping[str, Any], *, root: Path) -> AppConfig:
    """Validate parsed `grill.toml` data; relative paths resolve under `root`."""
    return AppConfig.model_validate(data, context={_ROOT_CONTEXT_KEY: root})
