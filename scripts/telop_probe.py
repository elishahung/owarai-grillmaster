"""Inspect telop cards when acting on feedback: `uv run python scripts/telop_probe.py <command> ...`.

A project is its directory, or its ID (local, else archived under `[paths]
archive`). Times are seconds or m:ss. Cards are rebuilt with the working
tree's `scan.py` from the kept scan and `ja.srt`, so a rule change shows at
once, without OCR or an agent run.

- `cards <project> <from> [<to>]`: the cards around a time (default ±15 s),
  with kind, whether they are offered, their box and the last selection's
  translation (`.subs/telop.cht.json`).
- `lines <project> <regex>`: tracked OCR lines whose raw text matches, with
  their box in pixels (a line's height, or a vertical line's width, is its
  character size).
- `plates <project> <from> [<to>]`: the last selection's translations around a
  time as they are placed now: over their text (`plate`: its box in pixels,
  the colours of the plate and the letters, the share of the box its letters
  take up, size, side, weight), beside it or left out, with the reason
  (`OffPlate`) when they are not over it.
- `frames <project> <time>...`: stills at those times, saved to a temp
  folder; their paths are printed.
- `diff <baseline scan.py> [<project>...]`: the offered cards a baseline
  `scan.py` (e.g. `git show HEAD:src/grillmaster/telop/scan.py > old.py`)
  and the working tree build differently, on every scanned project by
  default (local and archived), a process per core: about a minute over a
  hundred projects. Name a few projects of different kinds while shaping a
  rule (seconds), and measure it on all of them before keeping it.
- `review <baseline scan.py> [<project>...] [--out <dir>]`: the same
  changes as images to show the owner, one per moment: the still before
  (left) and after (right), each changed card boxed in a colour; it prints
  each image's path and the cards by colour.
- `placement <git ref> [<project>...] [--out <dir>]`: the kept translations
  the code at a ref (`HEAD`) places differently, on every project with a
  selection by default: one image per moment, the bare still (left) and the
  telops and the dialogue burned in as each places them, before (middle) and
  after (right). The ref's whole package places them (its own `place` command, so
  from 2026-12-20 on), whichever module changed. A selection the current
  schema cannot read fails the run.
- `place <dir> [<project>...]`: writes each project's telop layer as this
  code places it; `placement` runs it for both sides.

Output is UTF-8; in PowerShell set `[Console]::OutputEncoding =
[Text.Encoding]::UTF8` first.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from itertools import repeat
from pathlib import Path
from typing import TYPE_CHECKING

from grillmaster.cli.common import load_or_exit, locate_project_or_exit
from grillmaster.core.briefing import Briefing
from grillmaster.core.json_artifact import read_model
from grillmaster.core.srt import read_srt_file
from grillmaster.media.ffmpeg import SubprocessFfmpegRunner, ffmpeg
from grillmaster.media.frames import extract_frames
from grillmaster.package.render import SubtitleLayer
from grillmaster.project.layout import ProjectLayout
from grillmaster.project.naming import archived_dirs
from grillmaster.stages._telop import cast
from grillmaster.subtitles.finalize import write_ass
from grillmaster.telop import render, scan
from grillmaster.telop.screen import Screen, screen_texts
from grillmaster.telop.select import TelopSubtitles

if TYPE_CHECKING:
    from collections.abc import Iterator
    from types import ModuleType

    from grillmaster.telop.scan import TelopCards

_FRAME_W, _FRAME_H = 1920, 1080
_WINDOW_S = 15.0
# A kept translation belongs to a card starting within this of its time.
_SAME_START_S = 0.5
_FRAME_SIDE = 960


def _seconds(text: str) -> float:
    """Seconds from `s`, `m:ss` or an ASS `h:mm:ss.cc`."""
    value = 0.0
    for part in text.split(":"):
        value = value * 60 + float(part)
    return value


def _layout(project: str) -> ProjectLayout:
    location, _ = locate_project_or_exit(project, load_or_exit())
    return location.layout


def _cards(layout: ProjectLayout, module: ModuleType = scan) -> TelopCards:
    found = read_model(layout.telop_scan, module.TelopScan)
    return module.build_cards(
        found,
        read_srt_file(layout.ja_srt),
        cast(read_model(layout.effective_briefing(), Briefing)),
    )


def _kept(layout: ProjectLayout) -> list[tuple[float, str, str]]:
    """The last selection's translations: (start, card text, translation)."""
    if not layout.telop_cht_json.exists():
        return []
    items = json.loads(layout.telop_cht_json.read_text("utf-8"))["items"]
    return [(item["start"], item["ja"], item["zh"]) for item in items]


def _translation(
    kept: list[tuple[float, str, str]], start: float, text: str
) -> str | None:
    """The kept translation of the card with `text` starting at `start`."""
    return next(
        (zh for at, ja, zh in kept if ja == text and abs(at - start) <= _SAME_START_S),
        None,
    )


def _box(box: tuple[float, float, float, float]) -> str:
    return f"({box[0]:.3f},{box[1]:.3f})-({box[2]:.3f},{box[3]:.3f})"


def _window(start: str, end: str | None) -> tuple[float, float]:
    """From `start` to `end`, or around `start`."""
    if end:
        return _seconds(start), _seconds(end)
    return _seconds(start) - _WINDOW_S, _seconds(start) + _WINDOW_S


def cards_command(project: str, start: str, end: str | None) -> None:
    layout = _layout(project)
    lo, hi = _window(start, end)
    cards = _cards(layout)
    offered = {card.id for card in cards.offered}
    kept = _kept(layout)
    for card in cards.cards:
        if card.end < lo or card.start > hi:
            continue
        mark = "OFFER" if card.id in offered else "     "
        zh = _translation(kept, card.start, card.text)
        print(
            f"{card.id:5} {mark} {card.start:7.1f}-{card.end:7.1f} "
            f"{card.kind.value:9} {_box(card.box)} {card.text}"
            + (f"\n{'':20}=> {zh.replace(chr(10), ' | ')}" if zh else "")
        )


def lines_command(project: str, pattern: str) -> None:
    layout = _layout(project)
    found = read_model(layout.telop_scan, scan.TelopScan)
    wanted = re.compile(pattern)
    for line in scan.track_lines(found):
        if wanted.search(line.text):
            x0, y0, x1, y1 = line.box
            print(
                f"{(line.first + 0.5) / found.fps:7.1f}-"
                f"{(line.last + 0.5) / found.fps:7.1f} "
                f"w={(x1 - x0) * _FRAME_W:5.0f} h={(y1 - y0) * _FRAME_H:5.0f} "
                f"conf={line.confidence:.2f} {_box(line.box)} {line.text}"
            )


def frames_command(project: str, times: list[str]) -> None:
    layout = _layout(project)
    out_dir = Path(tempfile.gettempdir()) / "grill-telop-probe" / layout.root.name[:40]
    paths = extract_frames(
        SubprocessFfmpegRunner(),
        layout.video,
        [_seconds(time) for time in times],
        out_dir,
        _FRAME_SIDE,
    )
    for path in paths:
        print(path)


def _projects() -> Iterator[ProjectLayout]:
    """Every project, local and archived."""
    loaded = load_or_exit()
    roots = [*loaded.projects_root.iterdir()] if loaded.projects_root.is_dir() else []
    if loaded.config.paths.archive is not None:
        roots += archived_dirs(loaded.config.paths.archive)
    return (ProjectLayout(root) for root in roots)


def _scanned() -> Iterator[ProjectLayout]:
    for layout in _projects():
        if layout.telop_scan.exists() and layout.ja_srt.exists():
            yield layout


def _load_module(path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"baseline_{path.stem}", path)
    if spec is None or spec.loader is None:
        raise SystemExit(f"Cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look their module up
    spec.loader.exec_module(module)
    return module


type _Offered = set[tuple[float, str]]


def _offered(layout: ProjectLayout, baseline: Path) -> tuple[_Offered, _Offered]:
    """A project's offered cards as a baseline `scan.py` and as the working
    tree build them. Runs in a worker process, so it returns plain values:
    the baseline's card classes exist only where it was loaded."""
    old = _load_module(baseline)
    return (
        {(c.start, c.text) for c in _cards(layout, old).offered},
        {(c.start, c.text) for c in _cards(layout).offered},
    )


def diff_command(baseline: Path, projects: list[str]) -> None:
    _load_module(baseline)  # A baseline that does not load fails here, once.
    layouts = [_layout(project) for project in projects] or list(_scanned())
    # Building cards takes a second or two per project and rule set, on one
    # core: a process per project, as many at once as there are cores.
    with ProcessPoolExecutor() as pool:
        offered = pool.map(_offered, layouts, repeat(baseline))
        for layout, (before, after) in zip(layouts, offered, strict=True):
            print(f"=== {layout.root.name}: offered {len(before)} -> {len(after)}")
            for sign, changed in (("+", after - before), ("-", before - after)):
                for start, text in sorted(changed):
                    print(f"  {sign} {start:7.1f} {text}")


_SAME_MOMENT_S = 1.5
# Box colours, in card order, with the names `review` prints for them.
_COLOURS = (
    ("red", "0xE53935"),
    ("green", "0x2E9D3A"),
    ("blue", "0x2F5BE8"),
    ("orange", "0xF0A000"),
    ("purple", "0xB03AC8"),
    ("cyan", "0x00A5B5"),
)


def _video_id(layout: ProjectLayout) -> str:
    """The video ID in a project directory's name (`YYMMDD_<id>_<title>`)."""
    date, _, rest = layout.root.name.partition("_")
    if re.fullmatch(r"\d{6}", date) and "_" in rest:
        return rest.partition("_")[0]
    return layout.root.name


def _moments(
    before: list[scan.TelopCard], after: list[scan.TelopCard]
) -> list[tuple[list[scan.TelopCard], list[scan.TelopCard]]]:
    """Changed cards, before and after, grouped by when they appear."""
    tagged = sorted(
        [(card, False) for card in before] + [(card, True) for card in after],
        key=lambda pair: pair[0].start,
    )
    moments: list[tuple[list[scan.TelopCard], list[scan.TelopCard]]] = []
    last = -_SAME_MOMENT_S - 1
    for card, is_after in tagged:
        if card.start - last > _SAME_MOMENT_S:
            moments.append(([], []))
        moments[-1][is_after].append(card)
        last = card.start
    return moments


def _boxes(cards: list[scan.TelopCard]) -> str:
    """An ffmpeg filter drawing each card's box in its colour."""
    return (
        ",".join(
            f"drawbox=x=iw*{x0:.4f}:y=ih*{y0:.4f}:w=iw*{x1 - x0:.4f}:h=ih*{y1 - y0:.4f}"
            f":color={_COLOURS[n % len(_COLOURS)][1]}:t=4"
            for n, card in enumerate(cards)
            for x0, y0, x1, y1 in [card.box]
        )
        or "null"
    )


def review_command(baseline: Path, projects: list[str], out_dir: Path) -> None:
    old = _load_module(baseline)
    layouts = [_layout(project) for project in projects] or list(_scanned())
    out_dir.mkdir(parents=True, exist_ok=True)
    runner = SubprocessFfmpegRunner()
    for layout in layouts:
        before_cards = _cards(layout, old).offered
        after_cards = _cards(layout).offered
        before_keys = {(c.start, c.text) for c in before_cards}
        after_keys = {(c.start, c.text) for c in after_cards}
        gone = [c for c in before_cards if (c.start, c.text) not in after_keys]
        new = [c for c in after_cards if (c.start, c.text) not in before_keys]
        video_id = _video_id(layout)
        stills = Path(tempfile.gettempdir()) / "grill-telop-probe" / video_id
        for was, now in _moments(gone, new):
            shown = [*was, *now]
            latest = max(card.start for card in shown)
            # When every changed card is up, if they ever all are.
            time = max(latest, min(latest + 0.5, min(c.end for c in shown) - 0.1))
            (still,) = extract_frames(runner, layout.video, [time], stills, _FRAME_SIDE)
            minutes, seconds = divmod(int(min(card.start for card in shown)), 60)
            image = out_dir / f"{video_id}_{minutes}m{seconds:02d}s.jpg"
            runner.run(
                ffmpeg(
                    "-i",
                    str(still),
                    "-filter_complex",
                    f"[0]split[a][b];[a]{_boxes(was)},pad=iw+16:ih:0:0:white[l];"
                    f"[b]{_boxes(now)}[r];[l][r]hstack",
                    "-q:v",
                    "3",
                    str(image),
                )
            )
            print(f"{image}  (left: before, right: after)")
            for side, cards in (("before", was), ("after", now)):
                for n, card in enumerate(cards):
                    print(f"  {side:6} {_COLOURS[n % len(_COLOURS)][0]:6} {card.text}")


_EVENT_TIMES = re.compile(r"^Dialogue: 0,([^,]+),([^,]+),([^,]+),")
_TELOP_STYLES = frozenset(
    {
        render.STYLE_NAME,
        render.VERTICAL_STYLE_NAME,
        *render.PLATE_STYLE_NAMES.values(),
    }
)


def _telop_moments(ass: str) -> dict[float, list[str]]:
    """The telop events of a script with the dialogue, by start time."""
    moments: dict[float, list[str]] = {}
    for line in ass.splitlines():
        if (match := _EVENT_TIMES.match(line)) and match[3] in _TELOP_STYLES:
            moments.setdefault(_seconds(match[1]), []).append(line)
    return moments


def _selected(projects: list[str]) -> list[ProjectLayout]:
    return [_layout(project) for project in projects] or [
        layout for layout in _projects() if layout.telop_cht_json.exists()
    ]


def _screen(layout: ProjectLayout) -> Screen:
    found = read_model(layout.telop_scan, scan.TelopScan)
    return Screen(screen_texts(found), SubprocessFfmpegRunner(), layout.video)


def plates_command(project: str, start: str, end: str | None) -> None:
    layout = _layout(project)
    lo, hi = _window(start, end)
    placed = render.place(
        read_model(layout.telop_cht_json, TelopSubtitles),
        dialogue=read_srt_file(layout.cht_srt),
        screen=_screen(layout),
    )
    for each in placed:
        item = each.card.item
        if item.end < lo or item.start > hi:
            continue
        how = "out" if each.left_out else "plate" if each.plates else "beside"
        why = f" ({each.off.value})" if each.off else ""
        print(
            f"{item.start:7.1f}-{item.end:7.1f} {how}{why} {item.ja} => "
            f"{item.zh.replace(chr(10), ' | ')}"
        )
        for plate in each.plates or ():
            box, ground = plate.box, plate.ground
            print(
                f"{'':16}({box.x0:.0f},{box.y0:.0f})-({box.x1:.0f},{box.y1:.0f}) "
                f"plate {ground.plate} letters {ground.ink} "
                f"strokes {ground.strokes:.2f} {plate.font_size}px "
                f"x{plate.narrow:.2f} {plate.align.name.lower()}"
                f"{' bold' if each.bold else ''}"
            )


def _place(layout: ProjectLayout) -> str:
    """A project's telop layer; runs in a worker process."""
    return render.render_telop_ass(
        read_model(layout.telop_cht_json, TelopSubtitles),
        dialogue=read_srt_file(layout.cht_srt),
        screen=_screen(layout),
    )


def place_command(out_dir: Path, projects: list[str]) -> None:
    layouts = _selected(projects)
    out_dir.mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor() as pool:
        for layout, ass in zip(layouts, pool.map(_place, layouts), strict=True):
            (out_dir / f"{layout.root.name}.ass").write_text(ass, encoding="utf-8")


def _place_at(ref: str, out_dir: Path, projects: list[str]) -> None:
    """`place` as the code at a git `ref` does it, in a process of its own."""
    repo = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix="grill-telop-baseline-") as folder:
        archive = Path(folder) / "ref.zip"
        # Both the package and this script, so that each side calls its own.
        subprocess.run(  # noqa: TID251 - a dev tool, no tree to kill
            ["git", "archive", "-o", str(archive), ref, "src", "scripts"],
            cwd=repo,
            check=True,
        )
        shutil.unpack_archive(archive, folder)
        subprocess.run(  # noqa: TID251 - a dev tool, no tree to kill
            [
                sys.executable,
                str(Path(folder) / "scripts" / "telop_probe.py"),
                "place",
                str(out_dir.resolve()),
                *projects,
            ],
            cwd=repo,  # For `grill.toml`.
            env={**os.environ, "PYTHONPATH": str(Path(folder) / "src")},
            check=True,
        )


def placement_command(ref: str, projects: list[str], out_dir: Path) -> None:
    layouts = _selected(projects)
    placed = {side: out_dir / side for side in ("before", "after")}
    _place_at(ref, placed["before"], projects)
    place_command(placed["after"], projects)
    runner = SubprocessFfmpegRunner()
    for layout in layouts:
        scripts = [
            (folder / f"{layout.root.name}.ass").read_text("utf-8")
            for folder in placed.values()
        ]
        dialogue = read_srt_file(layout.cht_srt)
        before, after = (_telop_moments(script) for script in scripts)
        moved = sorted(
            start
            for start in before.keys() | after.keys()
            if before.get(start) != after.get(start)
        )
        print(f"=== {layout.root.name}: {len(moved)} of {len(before)} moments moved")
        if not moved:
            continue
        video_id = _video_id(layout)
        work = (
            Path(tempfile.gettempdir()) / "grill-telop-probe" / f"{video_id}-placement"
        )
        work.mkdir(parents=True, exist_ok=True)
        layers = (SubtitleLayer(work / "before.ass"), SubtitleLayer(work / "after.ass"))
        for layer, script in zip(layers, scripts, strict=True):
            layer.path.write_text(script, encoding="utf-8")
        lines = SubtitleLayer(work / "dialogue.ass")
        write_ass(dialogue, lines.path)
        for start in moved:
            ends = [
                _seconds(match[2])
                for line in [*before.get(start, []), *after.get(start, [])]
                if (match := _EVENT_TIMES.match(line))
            ]
            time = start + min(1.5, (min(ends) - start) / 2)
            # To the centisecond: two moments may start in one second.
            minutes, seconds = divmod(start, 60)
            image = out_dir / f"{video_id}_{minutes:.0f}m{seconds:05.2f}s_placement.jpg"
            scale, gap = f"scale={_FRAME_SIDE}:-2", "pad=iw+16:ih:0:0:white"
            runner.run(
                ffmpeg(
                    "-ss",
                    f"{time:.2f}",
                    "-copyts",
                    "-i",
                    str(layout.video),
                    "-filter_complex",
                    f"[0]split=3[o][a][b];[o]{scale},{gap}[l];"
                    f"[a]{layers[0].filter(work)},{lines.filter(work)},"
                    f"{scale},{gap}[m];"
                    f"[b]{layers[1].filter(work)},{lines.filter(work)},{scale}[r];"
                    "[l][m][r]hstack=inputs=3",
                    "-frames:v",
                    "1",
                    "-q:v",
                    "3",
                    str(image),
                ),
                cwd=work,
            )
            print(f"{image}  (original, before, after)")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # pyright: ignore[reportAttributeAccessIssue]
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    cards = commands.add_parser("cards")
    cards.add_argument("project")
    cards.add_argument("start")
    cards.add_argument("end", nargs="?")
    plates = commands.add_parser("plates")
    plates.add_argument("project")
    plates.add_argument("start")
    plates.add_argument("end", nargs="?")
    lines = commands.add_parser("lines")
    lines.add_argument("project")
    lines.add_argument("pattern")
    frames = commands.add_parser("frames")
    frames.add_argument("project")
    frames.add_argument("times", nargs="+")
    diff = commands.add_parser("diff")
    diff.add_argument("baseline", type=Path)
    diff.add_argument("projects", nargs="*")
    review = commands.add_parser("review")
    review.add_argument("baseline", type=Path)
    review.add_argument("projects", nargs="*")
    review.add_argument(
        "--out",
        type=Path,
        default=Path(tempfile.gettempdir()) / "grill-telop-probe" / "review",
    )
    placement = commands.add_parser("placement")
    placement.add_argument("ref")
    placement.add_argument("projects", nargs="*")
    placement.add_argument(
        "--out",
        type=Path,
        default=Path(tempfile.gettempdir()) / "grill-telop-probe" / "placement",
    )
    place = commands.add_parser("place")
    place.add_argument("out", type=Path)
    place.add_argument("projects", nargs="*")
    args = parser.parse_args()
    match args.command:
        case "cards":
            cards_command(args.project, args.start, args.end)
        case "plates":
            plates_command(args.project, args.start, args.end)
        case "lines":
            lines_command(args.project, args.pattern)
        case "frames":
            frames_command(args.project, args.times)
        case "review":
            review_command(args.baseline, args.projects, args.out)
        case "placement":
            placement_command(args.ref, args.projects, args.out)
        case "place":
            place_command(args.out, args.projects)
        case _:
            diff_command(args.baseline, args.projects)


if __name__ == "__main__":
    main()
