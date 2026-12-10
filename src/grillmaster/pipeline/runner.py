"""Run one project through the stages, side tasks, archive and delivery.

Per stage, in registry order: skip it when disabled for this run, skip it
(running `on_skip`) when the ledger already has it, otherwise run it as a
step and record it in the ledger with an atomic save. The run stops after the
`--break-after` stage whether that stage ran, was already complete or was
disabled; the stages after it are reported skipped (`breakpoint`). Once the
metadata stage has named the program, every later stage and side task that
is off (for this run, or for this project by `applies`) is reported disabled
at once rather than at its turn, so no sink shows it pending meanwhile. Side
tasks start as the loop passes their stage and are joined when the loop
ends, however it ends; a stage failing while some still run can be retried
in place meanwhile (`core.stage_retry`). Then the archive move (when one is
wired) relocates the project, its logs and its state store, and the
delivery steps run on the project where it now lives.

`run_project` is the `grill run` entry (archive wired from `[paths] archive`);
`deliver_project` runs only the delivery steps on an existing project
(`grill package`); `ProjectRun` is `run_project` made retryable (the
dashboard's `r`).
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from loguru import logger

from grillmaster.agents.adapters import AdapterRegistry
from grillmaster.agents.runner import AgentRunner
from grillmaster.agents.workspace import seal_workspace_root
from grillmaster.asr.mai import connect_mai
from grillmaster.core.stage_key import StageKey
from grillmaster.events.bus import EventBus
from grillmaster.events.context import stage_scope
from grillmaster.events.types import (
    PlanKind,
    RunFinished,
    RunOutcome,
    RunStarted,
    SkipReason,
    StageRetryOffered,
    StepSkipped,
)
from grillmaster.media.ffmpeg import SubprocessFfmpegRunner
from grillmaster.pipeline.delivery import run_archive, run_delivery
from grillmaster.pipeline.logs import ProjectLogs
from grillmaster.pipeline.projects import find_project, open_project
from grillmaster.pipeline.registry import PIPELINE, Pipeline
from grillmaster.pipeline.side_tasks import SideTaskManager
from grillmaster.pipeline.state_store import StateStore
from grillmaster.pipeline.steps import UsageCollector, execute_step
from grillmaster.project.state import now as local_now
from grillmaster.project.store import archive_project, load_state, project_lock
from grillmaster.sources.http import UrllibJsonHttp
from grillmaster.sources.ytdlp import YtDlpLibrary
from grillmaster.stages.base import NO_SIDE_TASKS, Externals, StageContext

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from datetime import datetime
    from pathlib import Path

    from grillmaster.config.load import LoadedConfig
    from grillmaster.core.stage_retry import StageRetry
    from grillmaster.events.bus import EventSink
    from grillmaster.pipeline.delivery import Archive
    from grillmaster.project.layout import ProjectLayout
    from grillmaster.project.state import ProjectState
    from grillmaster.stages.base import (
        RunOptions,
        SideTaskWaiter,
        StageDef,
        StepOutcome,
    )


def run_project(
    loaded: LoadedConfig,
    options: RunOptions,
    *,
    sinks: Sequence[EventSink],
    pipeline: Pipeline = PIPELINE,
    stage_retry: StageRetry | None = None,
) -> ProjectLayout:
    """Check the run, open (or create) the project and run it; returns the
    project's final layout.

    The whole run, archive move and delivery included, holds the project's
    run lock (`project_lock`, taken first: a project another grill process
    holds raises `ProjectBusyError` before anything is read). An archived
    source (`ArchivedProjectError`) or a rejected run (`Pipeline.check`,
    against the existing state if any) creates no project; the archive
    lookup comes first. The agent runner is built from `[agents]`, the
    processes and services by `real_externals`; events go to `sinks` (plus
    the project's JSONL log). With `[paths] archive` set, a complete run
    moves the project there once the stages finish, and packages it there.
    """
    archive_root = loaded.config.paths.archive
    with project_lock(loaded.projects_root, options.source.video_id):
        existing = find_project(
            loaded.projects_root, options, archive_root=archive_root
        )
        pipeline.check(
            options,
            loaded.config,
            loaded.secrets,
            state=existing[1] if existing is not None else None,
        )
        layout, state = open_project(loaded.projects_root, options, existing)
        events = EventBus(sinks)
        if archive_root is None:
            logger.info("[paths] archive is not set; the project stays in place")
            archive = None
        else:
            archive = archive_to(
                archive_root, infuse_metadata=loaded.config.features.infuse_metadata
            )
        return run_pipeline(
            layout,
            state,
            loaded=loaded,
            options=options,
            agents=_agent_runner(loaded, events),
            externals=real_externals(),
            events=events,
            pipeline=pipeline,
            archive=archive,
            stage_retry=stage_retry,
        )


def deliver_project(
    loaded: LoadedConfig,
    layout: ProjectLayout,
    options: RunOptions,
    *,
    sinks: Sequence[EventSink],
    pipeline: Pipeline = PIPELINE,
) -> ProjectLayout:
    """Run only `pipeline`'s delivery steps on the existing project at
    `layout`, local or archived; no stage, side task or archive move runs.

    Holds the run lock of `options.source` (`project_lock`, keyed by ID
    under the local projects root, so an archived copy is covered too) and
    reads the state under it."""
    with project_lock(loaded.projects_root, options.source.video_id):
        events = EventBus(sinks)
        return run_pipeline(
            layout,
            load_state(layout),
            loaded=loaded,
            options=options,
            agents=_agent_runner(loaded, events),
            externals=real_externals(),
            events=events,
            pipeline=Pipeline((), delivery=pipeline.delivery),
        )


def archive_to(archived_root: Path, *, infuse_metadata: bool) -> Archive:
    """The archive move into `archived_root` (`project.store.archive_project`).

    The state is read back from `project.json` at move time, so the
    destination name and the Infuse sidecar reflect everything the run
    recorded.
    """

    def move(layout: ProjectLayout) -> ProjectLayout:
        return archive_project(
            layout,
            load_state(layout),
            archived_root,
            infuse_metadata=infuse_metadata,
        )

    return move


class ArchivedDeliveryError(RuntimeError):
    """A delivery step failed after the archive move: the project no longer
    resolves by ID, so the message names `grill package <archived dir>`."""

    def __init__(self, archived: ProjectLayout, error: Exception) -> None:
        super().__init__(
            f"{error} (the project is already archived; resume with the original "
            f'packaging flags plus: grill package "{archived.root}")'
        )
        self.archived = archived


@dataclass(slots=True)
class ProjectRun:
    """`run_project` for one source, retryable; also each item of a
    `SerialRun`.

    Stateful on purpose: once a run failed after its archive move
    (`ArchivedDeliveryError`, recorded as `archived`), the source resolves
    only to the archive and re-running it is refused, so every further `run`
    (the dashboard's retry) runs only the delivery on the archived project.
    `run`'s `stage_retry` (none: off) lets the dashboard retry a failed stage
    in place while side tasks still run (`core.stage_retry`).
    """

    loaded: LoadedConfig
    options: RunOptions
    pipeline: Pipeline = PIPELINE
    archived: ProjectLayout | None = None

    def run(
        self, sinks: Sequence[EventSink], stage_retry: StageRetry | None = None
    ) -> ProjectLayout:
        if self.archived is not None:
            return self._deliver(self.archived, sinks)
        try:
            return run_project(
                self.loaded,
                self.options,
                sinks=sinks,
                pipeline=self.pipeline,
                stage_retry=stage_retry,
            )
        except ArchivedDeliveryError as error:
            self.archived = error.archived
            raise

    def _deliver(
        self, archived: ProjectLayout, sinks: Sequence[EventSink]
    ) -> ProjectLayout:
        try:
            return deliver_project(
                self.loaded,
                archived,
                self.options,
                sinks=sinks,
                pipeline=self.pipeline,
            )
        except Exception as error:
            raise ArchivedDeliveryError(archived, error) from error


def real_externals() -> Externals:
    """The real ffmpeg, yt-dlp, platform HTTP and Azure Speech seams; each
    loads its heavy library only on first use."""
    return Externals(
        ffmpeg=SubprocessFfmpegRunner(),
        ytdlp=YtDlpLibrary(),
        http=UrllibJsonHttp(),
        mai=connect_mai,
    )


def _agent_runner(loaded: LoadedConfig, events: EventBus) -> AgentRunner:
    # Stage and side-task workdirs live under the projects root. An archived
    # project (`grill package`) or a temp workdir is outside it and unsealed.
    seal_workspace_root(loaded.projects_root)
    settings = loaded.config.agents
    return AgentRunner(
        settings.models.specs(),
        AdapterRegistry(),
        max_concurrent=settings.max_concurrent,
        timeout_s=settings.timeout_s,
        events=events,
    )


def run_pipeline(
    layout: ProjectLayout,
    state: ProjectState,
    *,
    loaded: LoadedConfig,
    options: RunOptions,
    agents: AgentRunner,
    externals: Externals,
    events: EventBus,
    pipeline: Pipeline = PIPELINE,
    archive: Archive | None = None,
    stage_retry: StageRetry | None = None,
    clock: Callable[[], float] = time.monotonic,
    started_at: datetime | None = None,
) -> ProjectLayout:
    """Run an opened project; returns its final layout (moved by `archive`).

    `archive` moves the project directory and returns its new layout; it is
    planned and run only when given, right after the stages, so delivery
    reads the moved project. `stage_retry` is the dashboard's in-run retry
    of a failed stage (`core.stage_retry`). Raises whatever a stage, the
    archive or a delivery step raised (a delivery failure after a move as
    `ArchivedDeliveryError`), after the side tasks are joined and
    `RunFinished(failed)` is emitted.
    """
    pipeline.check(options, loaded.config, loaded.secrets, state=state)
    run = _Run(
        pipeline=pipeline,
        store=StateStore(layout, state),
        loaded=loaded,
        options=options,
        agents=agents,
        externals=externals,
        events=events,
        archive=archive,
        stage_retry=stage_retry,
        clock=clock,
    )
    return run.execute(started_at or local_now())


class _Run:
    def __init__(
        self,
        *,
        pipeline: Pipeline,
        store: StateStore,
        loaded: LoadedConfig,
        options: RunOptions,
        agents: AgentRunner,
        externals: Externals,
        events: EventBus,
        archive: Archive | None,
        stage_retry: StageRetry | None,
        clock: Callable[[], float],
    ) -> None:
        self._pipeline = pipeline
        self._store = store
        self._loaded = loaded
        self._options = options
        self._agents = agents
        self._externals = externals
        self._events = events
        self._archive = archive
        self._stage_retry = stage_retry
        self._clock = clock
        self._usage = UsageCollector()
        # Stages already reported disabled (`_announce_off` reports early).
        self._reported_off: set[StageKey] = set()

    def execute(self, started_at: datetime) -> ProjectLayout:
        state = self._store.state
        logs = ProjectLogs(self._events, self._store.layout, started_at)
        self._events.subscribe(self._usage)
        try:
            plan = self._pipeline.plan(
                self._options, self._loaded.config, archive=self._archive is not None
            )
            self._events.emit(RunStarted(state.id, plan))
            try:
                layout = self._steps(logs)
            except BaseException as error:
                self._events.emit(RunFinished(RunOutcome.FAILED, str(error)))
                raise
            self._events.emit(RunFinished(RunOutcome.COMPLETED))
            return layout
        finally:
            self._events.unsubscribe(self._usage)
            logs.close()

    def _steps(self, logs: ProjectLogs) -> ProjectLayout:
        self._stages()
        state = self._store.state
        logger.info(
            f"Project {state.id} total ASR cost: ${state.asr_cost_usd:.4f}, "
            f"watch_clip cost: ${state.watch_clip_cost_usd:.4f}"
        )
        local = self._store.layout
        if self._archive is not None:
            moved = run_archive(
                self._archive,
                local,
                logs=logs,
                options=self._options,
                events=self._events,
                clock=self._clock,
                usage=self._usage,
            )
            self._store.relocate(moved)
        try:
            run_delivery(
                self._pipeline.delivery,
                layout=self._store.layout,
                context=self._context,
                options=self._options,
                config=self._loaded.config,
                events=self._events,
                clock=self._clock,
                usage=self._usage,
            )
        except Exception as error:
            if self._store.layout == local:
                raise
            raise ArchivedDeliveryError(self._store.layout, error) from error
        return self._store.layout

    def _stages(self) -> None:
        with SideTaskManager(
            self._pipeline.side_tasks,
            context=lambda task: self._context(self._store.layout.side_dir(task.key)),
            options=self._options,
            config=self._loaded.config,
            events=self._events,
            usage=self._usage,
            clock=self._clock,
        ) as side_tasks:
            stages = self._pipeline.stages
            for index, stage in enumerate(stages):
                self._run_stage_offering_retry(stage, side_tasks)
                side_tasks.stage_passed(stage.key)
                if stage.key == StageKey.METADATA:
                    self._announce_off(stages[index + 1 :])
                    side_tasks.announce_off()
                if self._options.break_after == stage.key:
                    logger.warning(
                        f"Breakpoint reached after {stage.key}; stopping "
                        f"{self._store.state.id}"
                    )
                    self._skip_after_break(stages[index + 1 :])
                    return

    def _skip_after_break(self, stages: Sequence[StageDef]) -> None:
        """Report the stages a `--break-after` run never reaches, so no sink
        leaves them pending; disabled and already complete ones keep the
        reason a full run would give them."""
        for stage in stages:
            if self._disabled(
                stage, self._context(self._store.layout.work_dir(stage.key))
            ):
                self._report_off(stage)
                continue
            if self._store.state.is_done(stage.key):
                reason = SkipReason.ALREADY_COMPLETE
            else:
                reason = SkipReason.BREAKPOINT
            self._events.emit(StepSkipped(stage.key, PlanKind.STAGE, reason))

    def _announce_off(self, stages: Sequence[StageDef]) -> None:
        """Report the later stages that are off, now that the program is
        known: the plan could not tell those its program switches off."""
        for stage in stages:
            if self._disabled(
                stage, self._context(self._store.layout.work_dir(stage.key))
            ):
                self._report_off(stage)

    def _report_off(self, stage: StageDef) -> None:
        """Report `stage` disabled, once per run."""
        if stage.key not in self._reported_off:
            self._reported_off.add(stage.key)
            self._events.emit(
                StepSkipped(stage.key, PlanKind.STAGE, SkipReason.DISABLED)
            )

    def _disabled(self, stage: StageDef, ctx: StageContext) -> bool:
        """Off for this run (`enabled`) or for this project (`applies`)."""
        return not stage.enabled(self._options, self._loaded.config) or (
            stage.applies is not None and not stage.applies(ctx)
        )

    def _run_stage_offering_retry(
        self, stage: StageDef, side_tasks: SideTaskManager
    ) -> None:
        """`_run_stage`; after a failure, while side tasks still run, offer the
        stage again and run it again in place when a retry is requested."""
        while True:
            try:
                self._run_stage(stage, side_tasks)
            except Exception:
                if not self._retry_requested(stage.key, side_tasks):
                    raise
                logger.info(f"Retrying {stage.key} in place")
            else:
                return

    def _retry_requested(self, key: StageKey, side_tasks: SideTaskManager) -> bool:
        """Offer failed stage `key` again while side tasks still run; whether
        a retry was requested before they finished."""
        if self._stage_retry is None or not (waiting := side_tasks.running()):
            return False
        return self._stage_retry.offer(
            lambda: self._events.emit(StageRetryOffered(key, waiting)),
            over=lambda: not side_tasks.running(),
        )

    def _run_stage(self, stage: StageDef, side_tasks: SideTaskWaiter) -> None:
        key = stage.key
        ctx = self._context(self._store.layout.work_dir(key), side_tasks)
        if self._disabled(stage, ctx):
            self._report_off(stage)
            return
        if self._store.state.is_done(key):
            with stage_scope(key):
                if stage.on_skip is not None:
                    stage.on_skip(ctx)
                self._events.emit(
                    StepSkipped(key, PlanKind.STAGE, SkipReason.ALREADY_COMPLETE)
                )
            return

        def record(outcome: StepOutcome[str | None]) -> str | None:
            params = stage.params(self._loaded.config)
            self._store.update(
                lambda state: state.mark_done(
                    key,
                    elapsed_s=outcome.elapsed,
                    params=params,
                    agent_usage=outcome.usage,
                )
            )
            return outcome.value

        execute_step(
            key,
            PlanKind.STAGE,
            lambda: stage.run(ctx),
            events=self._events,
            clock=self._clock,
            usage=self._usage,
            finish=record,
        )

    def _context(
        self, workdir: Path, side_tasks: SideTaskWaiter = NO_SIDE_TASKS
    ) -> StageContext:
        return StageContext(
            layout=self._store.layout,
            store=self._store,
            loaded=self._loaded,
            options=self._options,
            agents=self._agents,
            events=self._events,
            externals=self._externals,
            workdir=workdir,
            side_tasks=side_tasks,
        )
