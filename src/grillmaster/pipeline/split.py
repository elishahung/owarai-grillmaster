"""One long video as a chain of projects: `grill <src> --parts N`, or
`--split-at TIME[,TIME...]`.

The source project runs through the download, then `split_project` cuts its
`full.mp4` as the `SplitPlan` says (N equal sections, or at given times) and
seeds each section as its own project `<id>p<k>`. Metadata and download come
over from the source and combine is done (`video.mp4` and the shifted captions
are written here, `ProjectState.section` records the source timeline), so no
part keeps a copy of the whole video. Once every part exists the source
project is removed and `SerialRun` takes over, each part seeding the next.

Re-running the same command resumes: a part's `project.json` is written last,
so an interrupted split cuts only what is missing, and with every part in
place neither the download nor the cut runs again. Part IDs stay alphanumeric
because `SerialRun.resume_command` round-trips them through URLs.
"""

from __future__ import annotations

import shutil
import time
from dataclasses import dataclass, field, replace
from itertools import pairwise
from typing import TYPE_CHECKING, Self

from loguru import logger

from grillmaster.core.source_id import SourceId
from grillmaster.core.stage_key import StageKey
from grillmaster.core.timecode import format_clock
from grillmaster.media.ffmpeg import SubprocessFfmpegRunner
from grillmaster.media.probe import duration
from grillmaster.media.video import cut
from grillmaster.package.render import PACKAGE_LEAD_TRIM_SECONDS
from grillmaster.pipeline.registry import PIPELINE, Pipeline
from grillmaster.pipeline.runner import ProjectRun
from grillmaster.pipeline.serial import SerialRun
from grillmaster.project.layout import ProjectLayout
from grillmaster.project.state import PartOrigin, ProjectState, Section, SideTasks
from grillmaster.project.store import (
    load_state,
    locate_project,
    project_lock,
    remove_project,
    save_state,
)
from grillmaster.stages.base import require
from grillmaster.stages.combine import STAGE as COMBINE
from grillmaster.stages.combine import write_official_subtitles

if TYPE_CHECKING:
    from collections.abc import Sequence

    from grillmaster.config.load import LoadedConfig
    from grillmaster.core.stage_retry import StageRetry
    from grillmaster.events.bus import EventSink
    from grillmaster.media.ffmpeg import FfmpegRunner
    from grillmaster.stages.base import RunOptions

_MIN_PARTS = 2
_PART_NOTE = (
    "This is part {part} of {parts} of one continuous video, so it may start "
    "and end mid-conversation."
)


class SplitError(RuntimeError):
    """A video cannot be split as asked; nothing was changed."""


@dataclass(frozen=True, slots=True)
class SplitPlan:
    """How to cut a video: into `parts` equal parts, or at `cuts` (seconds on
    the source timeline), which make `parts` of them."""

    parts: int
    cuts: tuple[float, ...] | None = None

    @classmethod
    def even(cls, parts: int) -> Self:
        if parts < _MIN_PARTS:
            raise ValueError(f"--parts needs at least {_MIN_PARTS} parts")
        return cls(parts)

    @classmethod
    def at(cls, cuts: Sequence[float]) -> Self:
        # The package drops the source's lead-in: a first part within it would
        # have nothing left (and `--split-at 2` is a likely slip for `--parts 2`).
        bounds = (PACKAGE_LEAD_TRIM_SECONDS, *cuts)
        if not cuts or any(end <= start for start, end in pairwise(bounds)):
            raise ValueError(
                f"--split-at needs times after {PACKAGE_LEAD_TRIM_SECONDS:g}s, "
                "each later than the last"
            )
        return cls(len(cuts) + 1, tuple(cuts))

    def __str__(self) -> str:
        if self.cuts is None:
            return f"{self.parts}-part split"
        # `format_clock` drops the fraction, which tells two cuts apart.
        times = (f"{format_clock(cut)}{f'{cut % 1:g}'[1:]}" for cut in self.cuts)
        return f"split at {', '.join(times)}"

    def origin(self, source_id: str) -> PartOrigin:
        """What each part of `source_id` records; a part is this plan's only
        when its own record is equal."""
        return PartOrigin(id=source_id, parts=self.parts, cuts=self.cuts)

    def sections(self, total: float) -> tuple[Section, ...]:
        """The parts of a video of `total` seconds. The first has no start and
        the last no end, so container rounding cannot lose either edge of the
        video."""
        cuts = self.cuts
        if cuts is None:
            length = total / self.parts
            cuts = tuple(index * length for index in range(1, self.parts))
        elif cuts[-1] >= total:
            raise SplitError(f"No {self}: the video is only {format_clock(total)} long")
        return tuple(
            Section(start=start, end=end)
            for start, end in pairwise((None, *cuts, None))
        )


def part_source(source: SourceId, part: int) -> SourceId:
    return SourceId(source.platform, f"{source.video_id}p{part}")


def part_sources(source: SourceId, parts: int) -> tuple[SourceId, ...]:
    return tuple(part_source(source, part) for part in range(1, parts + 1))


def split_project(
    loaded: LoadedConfig, source: SourceId, plan: SplitPlan, *, ffmpeg: FfmpegRunner
) -> None:
    """Seed the parts of the downloaded project of `source` that do not exist yet."""
    layout = ProjectLayout.for_id(loaded.projects_root, source.video_id)
    state = load_state(layout)
    _refuse_past_download(state)
    full = require(layout.full_video, StageKey.DOWNLOAD)
    sections = plan.sections(duration(ffmpeg, full))
    for part, section in enumerate(sections, 1):
        seeded = _part_state(state, section, part, plan)
        target = ProjectLayout.for_id(loaded.projects_root, seeded.id)
        if target.project_json.exists():
            continue
        started = time.monotonic()
        target.root.mkdir(parents=True, exist_ok=True)
        write_official_subtitles(loaded.config, layout, target, section)
        cut(ffmpeg, full, target.video, start=section.start, end=section.end)
        if layout.poster.exists():
            shutil.copy2(layout.poster, target.poster)
        seeded.mark_done(
            StageKey.COMBINE,
            elapsed_s=time.monotonic() - started,
            params=COMBINE.params(loaded.config),
        )
        save_state(target, seeded)
        logger.info(f"Seeded part {part}/{plan.parts}: {target.root}")


def _refuse_manifest(state: ProjectState) -> None:
    """A manifest's identity (a compilation's segments, a local video's file)
    has no place in a part."""
    if state.compilation is not None:
        raise SplitError(f"{state.id} is a compilation and cannot be split")
    if state.local is not None:
        raise SplitError(f"{state.id} is a local video and cannot be split")


def _refuse_past_download(state: ProjectState) -> None:
    """A source project that went on has work a split would discard."""
    _refuse_manifest(state)
    if state.is_done(StageKey.COMBINE):
        raise SplitError(
            f"{state.id} is already past the download; run `grill reset {state.id} "
            "--from combine` first"
        )


def _part_state(
    state: ProjectState, section: Section, part: int, plan: SplitPlan
) -> ProjectState:
    note = _PART_NOTE.format(part=part, parts=plan.parts)
    hint = state.translation_hint
    title = state.source.title
    seeded = ProjectState.create(
        part_source(state.source_id, part),
        translation_hint=f"{hint}\n{note}" if hint else note,
    )
    seeded.name = f"{state.name}_{part}" if state.name else None
    seeded.broadcast_date = state.broadcast_date
    seeded.source = state.source.model_copy(
        update={"title": f"{title} Part {part}" if title else None}
    )
    seeded.section = section
    seeded.part_of = plan.origin(state.id)
    seeded.stages = {
        key: state.stages[key] for key in (StageKey.METADATA, StageKey.DOWNLOAD)
    }
    seeded.side_tasks = SideTasks(date_research=state.side_tasks.date_research)
    return seeded


@dataclass(slots=True)
class SplitRun:
    """`grill <src> --parts N` / `--split-at`: download, split by `plan`,
    then the chain of parts.

    Item options come from `template`; its hint goes to the source project
    and from there, with the part note, to each part. Stateful like
    `SerialRun`: after a failure, calling `run` again (the dashboard's retry)
    continues the chain from the failed part.
    """

    template: RunOptions
    plan: SplitPlan
    ffmpeg: FfmpegRunner = field(default_factory=SubprocessFfmpegRunner)
    serial: SerialRun | None = field(default=None, init=False)

    def __post_init__(self) -> None:
        if self.template.break_after is not None:
            raise ValueError("A split cannot stop at --break-after")
        if self.template.has_section:
            raise ValueError("A split cannot be combined with --start/--to")
        if self.template.compilation is not None:
            raise ValueError("A compilation cannot be split")
        if self.template.local is not None:
            raise ValueError("A local video cannot be split")

    def run(
        self,
        loaded: LoadedConfig,
        *,
        sinks: Sequence[EventSink],
        pipeline: Pipeline = PIPELINE,
        stage_retry: StageRetry | None = None,
    ) -> ProjectLayout | None:
        """Returns the last part's final layout; raises the failing step's error."""
        if self.serial is None:
            self._prepare(loaded, sinks, pipeline)
            self.serial = SerialRun(
                part_sources(self.template.source, self.plan.parts),
                replace(self.template, hint=None),
            )
        return self.serial.run(
            loaded, sinks=sinks, pipeline=pipeline, stage_retry=stage_retry
        )

    def _prepare(
        self, loaded: LoadedConfig, sinks: Sequence[EventSink], pipeline: Pipeline
    ) -> None:
        source = self.template.source
        root = loaded.projects_root
        layout = ProjectLayout.for_id(root, source.video_id)
        if layout.project_json.is_file():
            # Before the download: resumed by its ID, a manifest's project
            # reaches here.
            _refuse_manifest(load_state(layout))
        if not self._all_parts_exist(loaded):
            # The source run stops at the download, so its own check stops there
            # too; a run the parts could not finish fails before downloading.
            pipeline.check(self.template, loaded.config, loaded.secrets)
            ProjectRun(
                loaded, replace(self.template, break_after=StageKey.DOWNLOAD), pipeline
            ).run(sinks)
            with project_lock(root, source.video_id):
                split_project(loaded, source, self.plan, ffmpeg=self.ffmpeg)
        if layout.project_json.is_file():
            with project_lock(root, source.video_id):
                _refuse_past_download(load_state(layout))
                remove_project(layout)
            logger.info(f"Removed {layout.root}; its parts hold the video now")

    def _all_parts_exist(self, loaded: LoadedConfig) -> bool:
        """Whether every part exists, local or archived; a project under a part
        ID that is not from this split is refused. One ID past the last is
        checked too: it can only come from an earlier, larger split."""
        source = self.template.source
        expected = self.plan.origin(source.video_id)
        found = 0
        for candidate in part_sources(source, self.plan.parts + 1):
            location = locate_project(
                loaded.projects_root,
                candidate.video_id,
                archive_root=loaded.config.paths.archive,
            )
            if location is None:
                continue
            part_of = load_state(location.layout).part_of
            if part_of != expected:
                made_by = (
                    f"a {SplitPlan(part_of.parts, part_of.cuts)}"
                    if part_of is not None
                    else "no split"
                )
                raise SplitError(
                    f"{location.layout.root} comes from {made_by}, not from this "
                    f"{self.plan} of {source}; remove it to split differently"
                )
            found += 1
        return found == self.plan.parts
