"""The selector: one agent call keeps the cards worth translating and
translates them.

It runs once the dialogue subtitles are final and gets the offered cards
as a table (lines numbered, those repeating the speech marked), those that
come up together as boards laid out as on screen (`boards.py`), the
dialogue as Japanese beside the final Chinese subtitles (to recognise cards
that only repeat the speech, and to word the cards like the subtitles), and
the effective briefing; it may look at any card with `get_frames`. Its
answer lists only the kept cards, each with the lines its translation
covers (a name plate the rules joined to a caption that repeats the speech
is translated alone, beside the plate; a ranking's rows are translated one
by one, so a card may come back several times); Python checks every id names
a card, with a translation and valid lines, none twice, then writes
`TelopSubtitles`: the deliverable packaging burns in, readable and editable
by hand (delete an entry or change its `zh`, then `grill package`).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from pydantic import Field

from grillmaster.agents.errors import ValidationFailure
from grillmaster.agents.task import AgentTask, SchemaOutput
from grillmaster.core.id_coverage import id_coverage
from grillmaster.core.model_spec import Role
from grillmaster.core.models import StrictModel
from grillmaster.core.prompts import (
    frames_guidance,
    join_sections,
    load_prompt,
    name_span_rules,
    render_program_instruction,
)
from grillmaster.telop.boards import find_boards, render_board
from grillmaster.telop.scan import Box, normalize

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from grillmaster.core.briefing import Briefing
    from grillmaster.core.srt import SrtBlock
    from grillmaster.core.tool_session import ToolSession
    from grillmaster.telop.scan import CardLine, TelopCard, TelopCards

TASK_NAME = "telop"


class KeptTelop(StrictModel):
    """`lines`: the card's lines (numbered from 1) the translation covers;
    it is placed beside or on them. A card of separate entries is kept once
    per entry, each with its own lines."""

    id: int
    lines: list[int]
    zh: str


class TelopSelection(StrictModel):
    """The selector's answer: the kept cards only."""

    kept: list[KeptTelop]


class TelopSubtitle(StrictModel):
    """One translation: on screen from `start` to `end` (seconds); boxes are
    fractions of the frame, one per line: `boxes` the translated lines it
    sits beside, `beside` the card's lines nothing translates, which it only
    avoids. Entries of one card share its `id`."""

    id: int
    start: float
    end: float
    ja: str
    zh: str
    boxes: list[Box] = Field(min_length=1)
    beside: list[Box]


class TelopSubtitles(StrictModel):
    """`.subs/telop.cht.json`, in time order."""

    items: list[TelopSubtitle] = Field(default_factory=list[TelopSubtitle])


@dataclass(frozen=True, slots=True)
class SelectInputs:
    """`transcript` is `ja.srt`, `subtitles` the final Chinese subtitles of
    the same blocks (`video.cht.srt`)."""

    cards: TelopCards
    transcript: Sequence[SrtBlock]
    subtitles: Sequence[SrtBlock]
    briefing: Briefing
    program_instruction: str


def _position(box: Box) -> str:
    x = (box[0] + box[2]) / 2
    y = (box[1] + box[3]) / 2
    row = "top" if y < 1 / 3 else "middle" if y < 2 / 3 else "bottom"
    column = "left" if x < 1 / 3 else "center" if x < 2 / 3 else "right"
    return f"{row}-{column}"


def render_cards(cards: Sequence[TelopCard]) -> str:
    """The card table; times in seconds, as `get_frames` takes them, lines
    numbered, `echoes_speech` the numbers of the lines that repeat the speech."""
    rows = [
        f"{card.id}\t{card.start:.1f}-{card.end:.1f}\t{_position(card.box)}"
        f"{' vertical' if card.vertical else ''}\t"
        + ",".join(
            str(number)
            for number, line in enumerate(card.lines, 1)
            if line.echoes_speech
        )
        + "\t"
        + " / ".join(
            f"[{number}] {line.text}" for number, line in enumerate(card.lines, 1)
        )
        for card in cards
    ]
    return "id\tseconds\tposition\techoes_speech\ttext\n" + "\n".join(rows)


def flat(text: str) -> str:
    """A block's lines on one row, ` / ` between them."""
    return " / ".join(line.strip() for line in text.splitlines() if line.strip())


def render_dialogue(
    transcript: Sequence[SrtBlock], subtitles: Sequence[SrtBlock]
) -> str:
    """Each block's start, Japanese and final Chinese, paired by index."""
    zh = {block.index: block.text for block in subtitles}
    rows = [
        f"{block.time_range.start:.1f}\t{flat(block.text)}\t"
        f"{flat(zh.get(block.index, ''))}"
        for block in transcript
    ]
    return "seconds\tja\tzh\n" + "\n".join(rows)


def build_select_task(
    inputs: SelectInputs, *, session_dir: Path, tools: ToolSession
) -> AgentTask[TelopSelection]:
    boards = find_boards(inputs.cards)
    on_boards = {card.id for board in boards for card in board.cards}
    single = [card for card in inputs.cards.offered if card.id not in on_boards]
    prompt = join_sections(
        f"## Cards ({len(single)})\n\n```tsv\n{render_cards(single)}\n```",
        f"## Boards ({len(boards)})\n\n"
        + "\n\n".join(render_board(board) for board in boards)
        if boards
        else None,
        "## Dialogue (Japanese ASR beside the final Chinese subtitles)\n\n"
        f"```tsv\n{render_dialogue(inputs.transcript, inputs.subtitles)}\n```",
        f"## Briefing\n\n```json\n{inputs.briefing.render_for_prompt()}\n```",
        frames_guidance(),
    )
    return AgentTask(
        name=TASK_NAME,
        role=Role.TELOP,
        instructions=join_sections(
            load_prompt(__package__, "select.md"),
            load_prompt(__package__, "preview.md") if tools.preview_board else None,
            name_span_rules(),
            render_program_instruction(inputs.program_instruction),
        ),
        prompt=prompt,
        session_dir=session_dir,
        workdir=None,
        output=SchemaOutput(TelopSelection),
        tools=tools,
        validate=make_validator(
            {
                card.id: len(card.lines)
                for card in (
                    *single,
                    *(card for board in boards for card in board.answerable),
                )
            }
        ),
    )


def make_validator(line_counts: dict[int, int]) -> Callable[[TelopSelection], None]:
    """`ValidationFailure` for an id that names no card, for an empty
    translation, for `lines` that are empty or name one the card does not
    have (`line_counts`: lines per card id), and for a line translated twice,
    by one entry or by two of the same card."""

    def validate(answer: TelopSelection) -> None:
        coverage = id_coverage(
            set(line_counts),
            ((kept.id, kept.zh.strip()) for kept in answer.kept),
            require_all=False,
        )
        problems = [
            *(f"id {i} is not a card you were shown" for i in coverage.unknown),
            *(f"id {i} has an empty zh" for i in coverage.empty),
        ]
        translated: dict[int, set[int]] = {}
        for kept in answer.kept:
            count = line_counts.get(kept.id)
            if count is None:
                continue
            if not kept.lines:
                problems.append(f"id {kept.id} lists no lines")
            elif len(set(kept.lines)) != len(kept.lines):
                problems.append(f"id {kept.id} lists a line more than once")
            elif not all(1 <= number <= count for number in kept.lines):
                problems.append(f"id {kept.id} has only lines 1-{count}")
            before = translated.setdefault(kept.id, set())
            if again := before & set(kept.lines):
                numbers = ", ".join(map(str, sorted(again)))
                problems.append(
                    f"id {kept.id} is kept more than once with line {numbers}"
                )
            before |= set(kept.lines)
        if problems:
            raise ValidationFailure.from_problems(
                "Fix these kept cards and return the whole list again:", problems
            )

    return validate


def to_subtitles(
    cards: Sequence[TelopCard], selection: TelopSelection
) -> TelopSubtitles:
    """The kept cards with their translations, in time order, each with the
    text and boxes of the lines it covers, and the boxes of the card's lines
    no entry covers; a translation that reads exactly like its lines (a place
    name in kanji) tells the viewer nothing and is dropped."""
    by_id = {card.id: card for card in cards}
    entries: list[tuple[TelopCard, str, list[CardLine]]] = []
    translated: dict[int, set[int]] = {}
    for kept in selection.kept:
        card = by_id[kept.id]
        covered = [line for n, line in enumerate(card.lines, 1) if n in kept.lines]
        if normalize(kept.zh) == normalize("".join(line.text for line in covered)):
            continue
        entries.append((card, kept.zh.strip(), covered))
        translated.setdefault(card.id, set()).update(kept.lines)
    items = [
        TelopSubtitle(
            id=card.id,
            start=card.start,
            end=card.end,
            ja=card.model_copy(update={"lines": covered}).text,
            zh=zh,
            boxes=[line.box for line in covered],
            beside=[
                line.box
                for n, line in enumerate(card.lines, 1)
                if n not in translated[card.id]
            ],
        )
        for card, zh, covered in entries
    ]
    return TelopSubtitles(items=sorted(items, key=lambda item: (item.start, item.id)))
