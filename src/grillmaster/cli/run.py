"""`grill run <src> [HINT]` (also plain `grill <src> [HINT]`), and the run
options `grill serial` shares."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Annotated

import typer
from loguru import logger

from grillmaster.cli.args import (
    DEFAULT_POOL,
    parse_section_time,
    reject_directory_source,
)
from grillmaster.cli.common import fail, load_or_exit, pipeline_from
from grillmaster.cli.live import run_or_exit
from grillmaster.cli.parent import ParentOption, PickParentOption, resolve_parent
from grillmaster.core.stage_key import StageKey
from grillmaster.live_chat.layout import DEFAULT_CHAT_LAYOUT, ChatLayout

if TYPE_CHECKING:
    from grillmaster.config.load import LoadedConfig
    from grillmaster.pipeline.split import SplitPlan
    from grillmaster.stages.base import RunOptions

CoverOption = Annotated[
    bool, typer.Option("--cover", help="Generate a cover image this run.")
]
DateResearchOption = Annotated[
    bool,
    typer.Option(
        "--date-research",
        help="Research the broadcast date with an agent when metadata has none.",
    ),
]
ProofreadOption = Annotated[
    bool,
    typer.Option(
        "--proofread",
        help=(
            "Run the final proofread stage after the glossary check (model "
            "[agents.models] proofread)."
        ),
    ),
]
TelopOption = Annotated[
    bool | None,
    typer.Option(
        "--telop/--no-telop",
        help=(
            "OCR the on-screen text cards on the GPU and burn the worthwhile "
            "ones in, translated, beside each card (needs `uv sync --extra "
            "telop`); --no-telop skips them and leaves existing ones out of "
            "the burn-in. Either overrides [features] telop and the program's "
            "telop."
        ),
        show_default=False,
    ),
]
TelopPlatesOption = Annotated[
    bool | None,
    typer.Option(
        "--telop-plates/--no-telop-plates",
        help=(
            "Set telop translations over their own text where the picture "
            "allows it, or always beside their cards; nothing is selected "
            "again. Either overrides [telop] plates and the program's "
            "telop_plates."
        ),
        show_default=False,
    ),
]
NotesOption = Annotated[
    bool | None,
    typer.Option(
        "--notes/--no-notes",
        help=(
            "Add translator's notes at the top of the picture, explaining the "
            "references a Taiwanese viewer would miss (model [agents.models] "
            "notes); --no-notes skips them and leaves existing ones out "
            "of the burn-in. Either overrides [features] notes and the "
            "program's notes."
        ),
        show_default=False,
    ),
]
ChatOption = Annotated[
    bool,
    typer.Option(
        "--chat",
        help=(
            "Also fetch and translate the YouTube live-chat replay and burn it "
            "in as a scrolling panel when packaging (see --chat-layout)."
        ),
    ),
]
ChatLayoutOption = Annotated[
    ChatLayout,
    typer.Option(
        "--chat-layout",
        help=(
            "'side': 16:9 picture on the left, chat in a right column, "
            "dialogue in the bottom bar; 'overlay': translucent panel over "
            "the full frame; 'none': leave the chat out."
        ),
        case_sensitive=False,
    ),
]
RemixOption = Annotated[
    str | None,
    typer.Option(
        "--remix",
        help=(
            "Package as remix with this noise pool; a bare --remix uses "
            "package.remix_pool. Overrides the program's remix."
        ),
        show_default=False,
    ),
]
NoRemixOption = Annotated[
    bool,
    typer.Option(
        "--no-remix",
        help="Package as a plain burn-in, whatever the program's remix says.",
    ),
]
NoTrimOption = Annotated[
    bool,
    typer.Option(
        "--no-trim",
        help="Keep the source's first 3 seconds, which the package drops by default.",
    ),
]


def resolve_remix(value: str | None, *, no_remix: bool) -> str | bool | None:
    """What `--remix` / `--no-remix` ask for: the pool named, `True` for a bare
    `--remix`, `False` for `--no-remix`, `None` with neither."""
    if no_remix:
        if value is not None:
            fail("--remix and --no-remix cannot be combined")
        return False
    return True if value == DEFAULT_POOL else value


def run_command(
    ctx: typer.Context,
    source: Annotated[
        str,
        typer.Argument(
            help=(
                "Video ID or URL (e.g. 'BV1ZArvBaEqL', 'https://youtu.be/dQw4w9WgXcQ', "
                "'v=dQw4w9WgXcQ'), or a manifest (*.json): a compilation (its "
                "'entries', see 'grill plan') or a video file already on disk (its "
                "'video', plus 'title' and 'id' or a platform 'source'; optional "
                "'poster', 'description', 'series', 'channel', 'broadcast_date', "
                "'talents'). A local directory is not a source; use 'grill "
                "package <dir>'."
            ),
            show_default=False,
        ),
    ],
    hint: Annotated[
        str | None,
        typer.Argument(
            help=(
                "Translation hint given to the pre-pass alongside the source "
                "title and description. On an existing project it applies only "
                "while the pre-pass has not run."
            ),
            show_default=False,
        ),
    ] = None,
    *,
    break_after: Annotated[
        StageKey | None,
        typer.Option(
            "--break-after",
            help=(
                "Stop after this stage. Side tasks (cover, date research, telop "
                "scan) and delivery are skipped entirely."
            ),
            show_default=False,
        ),
    ] = None,
    parent: ParentOption = None,
    pick_parent: PickParentOption = False,
    cover: CoverOption = False,
    date_research: DateResearchOption = False,
    proofread: ProofreadOption = False,
    telop: TelopOption = None,
    telop_plates: TelopPlatesOption = None,
    notes: NotesOption = None,
    chat: ChatOption = False,
    chat_layout: ChatLayoutOption = DEFAULT_CHAT_LAYOUT,
    remix: RemixOption = None,
    no_remix: NoRemixOption = False,
    no_trim: NoTrimOption = False,
    start: Annotated[
        str | None,
        typer.Option(
            "--start",
            help=(
                "Process only from this time on ('90', '1:30', '0:01:30'). The "
                "full video is still downloaded and kept; video.mp4 is cut locally."
            ),
            show_default=False,
        ),
    ] = None,
    to: Annotated[
        str | None,
        typer.Option(
            "--to",
            help="Process only up to this time ('600', '10:00'); see --start.",
            show_default=False,
        ),
    ] = None,
    parts: Annotated[
        int | None,
        typer.Option(
            "--parts",
            help=(
                "Split a long video into this many equal parts after the download "
                "and translate them as a serial chain of projects <id>p1, <id>p2, "
                "...; the source project is removed once they exist. Re-run the "
                "same command to resume."
            ),
            show_default=False,
        ),
    ] = None,
    split_at: Annotated[
        str | None,
        typer.Option(
            "--split-at",
            help=(
                "Like --parts, but cut at these times of the downloaded video "
                "('47:12', or several: '47:12,1:20:00')."
            ),
            show_default=False,
        ),
    ] = None,
) -> None:
    """Download, transcribe and translate one video, resuming where it stopped."""
    from grillmaster.core.source_id import parse_source
    from grillmaster.pipeline.compilation import manifest_compilation, manifest_source
    from grillmaster.pipeline.runner import ProjectRun
    from grillmaster.project.state import LocalVideo, Section
    from grillmaster.sources.compilation import is_manifest_path
    from grillmaster.sources.errors import SourceError
    from grillmaster.sources.local import LocalManifest
    from grillmaster.sources.manifest import load_run_manifest
    from grillmaster.stages.base import RunOptions

    loaded = load_or_exit()
    parent = resolve_parent(parent, pick=pick_parent, loaded=loaded)
    compilation = None
    local = None
    try:
        reject_directory_source(source)
        if is_manifest_path(source):
            manifest = load_run_manifest(Path(source))
            if isinstance(manifest, LocalManifest):
                source_id = manifest.run_source
                local = LocalVideo.model_validate(
                    manifest.model_dump(exclude={"id", "source"})
                )
            else:
                source_id = manifest_source(manifest)
                compilation = manifest_compilation(manifest)
        else:
            source_id = parse_source(source)
        section = Section(
            start=parse_section_time(start) if start else None,
            end=parse_section_time(to) if to else None,
        )
        plan = _split_plan(parts, split_at)
    except (ValueError, SourceError) as error:
        fail(str(error))
    options = RunOptions(
        source=source_id,
        hint=hint,
        parent=parent,
        break_after=break_after,
        cover=cover,
        date_research=date_research,
        proofread=proofread,
        telop=telop,
        telop_plates=telop_plates,
        notes=notes,
        chat=chat,
        chat_layout=chat_layout,
        remix=resolve_remix(remix, no_remix=no_remix),
        trim=not no_trim,
        section=section,
        compilation=compilation,
        local=local,
    )
    if plan is not None:
        _run_split(ctx, options, plan, loaded)
        return
    # The dashboard's retry after a failure past the archive move only
    # re-delivers the archived project (see `ProjectRun`).
    run = ProjectRun(loaded, options, pipeline_from(ctx))
    final = run_or_exit(run.run, failure=f"Failed to process {source}")
    logger.success(f"Finished {source}: {final.root}")


def _split_plan(parts: int | None, split_at: str | None) -> SplitPlan | None:
    """The split `--parts` or `--split-at` asks for; `None` with neither."""
    from grillmaster.pipeline.split import SplitPlan

    if split_at is None:
        return None if parts is None else SplitPlan.even(parts)
    if parts is not None:
        raise ValueError("--parts and --split-at cannot be combined")
    return SplitPlan.at([parse_section_time(time) for time in split_at.split(",")])


def _run_split(
    ctx: typer.Context, options: RunOptions, plan: SplitPlan, loaded: LoadedConfig
) -> None:
    from grillmaster.pipeline.split import SplitRun

    try:
        split = SplitRun(options, plan)
    except ValueError as error:
        fail(str(error))
    pipeline = pipeline_from(ctx)
    final = run_or_exit(
        lambda sinks, stage_retry: split.run(
            loaded, sinks=sinks, pipeline=pipeline, stage_retry=stage_retry
        ),
        failure=f"Failed to process {options.source} in {plan.parts} parts",
    )
    logger.success(
        f"Finished {options.source} in {plan.parts} parts: "
        f"{final.root if final else '-'}"
    )
