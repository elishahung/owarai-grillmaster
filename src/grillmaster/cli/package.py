"""`grill package <dir|id>`: package an existing project again."""

from __future__ import annotations

from typing import Annotated

import typer
from loguru import logger

from grillmaster.cli.common import (
    fail,
    load_or_exit,
    load_project_or_exit,
    pipeline_from,
)
from grillmaster.cli.live import run_or_exit
from grillmaster.cli.run import (
    NoRemixOption,
    NoTrimOption,
    RemixOption,
    TelopPlatesOption,
    resolve_remix,
)
from grillmaster.live_chat.layout import DEFAULT_CHAT_LAYOUT, ChatLayout


def package_command(
    ctx: typer.Context,
    project: Annotated[
        str,
        typer.Argument(
            help=(
                "Project ID, URL or directory; a directory also reaches archived "
                "projects."
            ),
            show_default=False,
        ),
    ],
    *,
    remix: RemixOption = None,
    no_remix: NoRemixOption = False,
    no_trim: NoTrimOption = False,
    chat_layout: Annotated[
        ChatLayout,
        typer.Option(
            "--chat-layout",
            help=(
                "Where a translated chat goes: 'side', 'overlay', or 'none' to "
                "leave it out."
            ),
            case_sensitive=False,
        ),
    ] = DEFAULT_CHAT_LAYOUT,
    no_telop: Annotated[
        bool,
        typer.Option(
            "--no-telop",
            help=(
                "Leave the translated telops out of the burn-in and "
                "video.cht.ass; .subs/telop.cht.json is kept."
            ),
        ),
    ] = False,
    telop_plates: TelopPlatesOption = None,
    no_notes: Annotated[
        bool,
        typer.Option(
            "--no-notes",
            help=(
                "Leave the translator's notes out of the burn-in and "
                "video.cht.ass; .subs/notes.cht.json is kept."
            ),
        ),
    ] = False,
    crop: Annotated[
        str | None,
        typer.Option(
            "--crop",
            metavar="WxH",
            help=(
                "Output a centre crop of the frame at this 16:9 size, e.g. "
                "1600x900: telops stay by their cards in the picture, the "
                "dialogue and notes sit where they always do on the crop. "
                "A translated chat needs --chat-layout overlay or none."
            ),
            show_default=False,
        ),
    ] = None,
) -> None:
    """Build the deliverable of a finished project without running any stage."""
    from grillmaster.package.render import FrameCrop
    from grillmaster.pipeline.runner import deliver_project
    from grillmaster.stages.base import RunOptions

    try:
        frame_crop = None if crop is None else FrameCrop.parse(crop)
    except ValueError as error:
        fail(str(error))
    loaded = load_or_exit()
    if loaded.config.paths.package is None:
        fail("[paths] package is not set in grill.toml; nowhere to package to")
    layout, state = load_project_or_exit(project)
    options = RunOptions(
        source=state.source_id,
        chat_layout=chat_layout,
        telop=False if no_telop else None,
        telop_plates=telop_plates,
        notes=False if no_notes else None,
        remix=resolve_remix(remix, no_remix=no_remix),
        trim=not no_trim,
        crop=frame_crop,
    )
    pipeline = pipeline_from(ctx)
    run_or_exit(
        lambda sinks, _: deliver_project(
            loaded, layout, options, sinks=sinks, pipeline=pipeline
        ),
        failure=f"Failed to package {layout.root}",
    )
    logger.success(f"Packaged {state.id}")
