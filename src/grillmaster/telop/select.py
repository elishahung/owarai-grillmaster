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

from dataclasses import dataclass, replace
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
from grillmaster.telop.accents import marked
from grillmaster.telop.boards import find_boards, render_board
from grillmaster.telop.returning import returning
from grillmaster.telop.scan import Box, normalize

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Sequence
    from pathlib import Path

    from grillmaster.core.briefing import Briefing
    from grillmaster.core.srt import SrtBlock
    from grillmaster.core.tool_session import ToolSession
    from grillmaster.telop.boards import Board
    from grillmaster.telop.returning import Returning
    from grillmaster.telop.scan import CardLine, TelopCard, TelopCards

TASK_NAME = "telop"


class Accent(StrictModel):
    """Words set in another colour on the card, `ja` as it writes them, and the words of
    the translation that stand for them, `zh`: they are drawn in that colour."""

    ja: str
    zh: str


class KeptTelop(StrictModel):
    """`lines`: the card's lines (numbered from 1) the translation covers;
    it is placed beside them, or
    as a small note against them. A card of separate entries is kept once
    per entry, each with its own lines."""

    id: int
    lines: list[int]
    zh: str
    accents: list[Accent] = Field(default_factory=list[Accent])

    def covered(self, card: TelopCard) -> list[CardLine]:
        """The `lines` of its `card`."""
        return [line for n, line in enumerate(card.lines, 1) if n in self.lines]


class TelopSelection(StrictModel):
    """The selector's answer: the kept cards only."""

    kept: list[KeptTelop]


class TelopSubtitle(StrictModel):
    """One translation: on screen from `start` to `end` (seconds); boxes are
    fractions of the frame, one per line: `boxes` the translated lines it
    sits beside, `beside` the card's lines nothing translates, which it only
    avoids. Entries of one card share its `id`. A `returning` one stands for a
    text that stays or comes back: it is drawn where it is in nobody's way, or not
    at all."""

    id: int
    start: float
    end: float
    ja: str
    zh: str
    boxes: list[Box] = Field(min_length=1)
    beside: list[Box]
    returning: bool = False
    accents: list[Accent] = Field(default_factory=list[Accent])


class TelopSubtitles(StrictModel):
    """`.subs/telop.cht.json`, in time order."""

    items: list[TelopSubtitle] = Field(default_factory=list[TelopSubtitle])


@dataclass(frozen=True, slots=True)
class Offer:
    """What the selector picks from: `single` cards, `boards`, and `staying`, the
    texts that stay or come back on neither."""

    single: list[TelopCard]
    boards: list[Board]
    staying: list[Returning]

    @classmethod
    def of(cls, cards: TelopCards) -> Offer:
        boards = find_boards(cards)
        on_boards = {card.id for board in boards for card in board.cards}
        single = [card for card in cards.offered if card.id not in on_boards]
        offer = cls(single, boards, [])
        return replace(offer, staying=returning(cards, offer.answerable))

    @property
    def answerable(self) -> list[TelopCard]:
        """Every card that may be kept."""
        return [
            *self.single,
            *(card for board in self.boards for card in board.answerable),
            *(each.card for each in self.staying),
        ]


@dataclass(frozen=True, slots=True)
class SelectInputs:
    """`transcript` is `ja.srt`, `subtitles` the final Chinese subtitles of
    the same blocks (`video.cht.srt`)."""

    offer: Offer
    transcript: Sequence[SrtBlock]
    subtitles: Sequence[SrtBlock]
    briefing: Briefing
    program_instruction: str


def _position(card: TelopCard) -> str:
    x = (card.box[0] + card.box[2]) / 2
    y = (card.box[1] + card.box[3]) / 2
    row = "top" if y < 1 / 3 else "middle" if y < 2 / 3 else "bottom"
    column = "left" if x < 1 / 3 else "center" if x < 2 / 3 else "right"
    return f"{row}-{column}{' vertical' if card.vertical else ''}"


def render_cards(cards: Sequence[TelopCard]) -> str:
    """The card table; times in seconds, as `get_frames` takes them, lines
    numbered, `echoes_speech` the numbers of the lines that repeat the speech."""
    rows = [
        f"{card.id}\t{card.start:.1f}-{card.end:.1f}\t{_position(card)}\t"
        + ",".join(
            str(number)
            for number, line in enumerate(card.lines, 1)
            if line.echoes_speech
        )
        + "\t"
        + _numbered(card)
        for card in cards
    ]
    return "id\tseconds\tposition\techoes_speech\ttext\n" + "\n".join(rows)


def render_returning(texts: Sequence[Returning]) -> str:
    """The texts that stay or come back, each with its first showing."""
    rows = [
        f"{each.card.id}\t{each.showings}\t{each.seconds:.0f}\t"
        f"{each.card.start:.1f}-{each.card.end:.1f}\t{_position(each.card)}\t"
        f"{_numbered(each.card)}"
        for each in texts
    ]
    return "id\tshowings\ttotal\tfirst\tposition\ttext\n" + "\n".join(rows)


def _numbered(card: TelopCard) -> str:
    return " / ".join(
        f"[{number}] {marked(line)}" for number, line in enumerate(card.lines, 1)
    )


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
    offer = inputs.offer
    prompt = join_sections(
        f"## Cards ({len(offer.single)})\n\n```tsv\n{render_cards(offer.single)}\n```",
        f"## Boards ({len(offer.boards)})\n\n"
        + "\n\n".join(render_board(board) for board in offer.boards)
        if offer.boards
        else None,
        f"## Texts that stay or come back ({len(offer.staying)})\n\n"
        f"```tsv\n{render_returning(offer.staying)}\n```"
        if offer.staying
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
        validate=make_validator(offer.answerable),
    )


def make_validator(cards: Iterable[TelopCard]) -> Callable[[TelopSelection], None]:
    """`ValidationFailure` for an id that names none of the `cards`, for an empty
    translation, for `lines` that are empty or name one the card does not
    have, for a line translated twice, by one entry or by two of the same card, and for
    `accents` that are not words of those lines and of the translation."""
    by_id = {card.id: card for card in cards}

    def validate(answer: TelopSelection) -> None:
        coverage = id_coverage(
            set(by_id),
            ((kept.id, kept.zh.strip()) for kept in answer.kept),
            require_all=False,
        )
        problems = [
            *(f"id {i} is not a card you were shown" for i in coverage.unknown),
            *(f"id {i} has an empty zh" for i in coverage.empty),
        ]
        translated: dict[int, set[int]] = {}
        for kept in answer.kept:
            card = by_id.get(kept.id)
            if card is None:
                continue
            count = len(card.lines)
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
            problems += _accent_problems(kept, card)
        if problems:
            raise ValidationFailure.from_problems(
                "Fix these kept cards and return the whole list again:", problems
            )

    return validate


def _accent_problems(kept: KeptTelop, card: TelopCard) -> list[str]:
    texts = [line.text for line in kept.covered(card)]
    problems: list[str] = []
    for accent in kept.accents:
        if not accent.ja or not any(accent.ja in text for text in texts):
            problems.append(
                f'id {kept.id}: the accent ja "{accent.ja}" is not on the lines it '
                "translates"
            )
        if not accent.zh or not any(accent.zh in row for row in kept.zh.splitlines()):
            problems.append(
                f'id {kept.id}: the accent zh "{accent.zh}" is not in one row of its zh'
            )
    return problems


def to_subtitles(
    cards: Sequence[TelopCard],
    selection: TelopSelection,
    *,
    staying: Collection[int] = (),
) -> TelopSubtitles:
    """The kept cards with their translations, in time order, each with the
    text and boxes of the lines it covers, and the boxes of the card's lines
    no entry covers; a translation that reads exactly like its lines (a place
    name in kanji) tells the viewer nothing and is dropped. `staying` are the ids
    of the cards offered as texts that stay or come back."""
    by_id = {card.id: card for card in cards}
    entries: list[tuple[TelopCard, KeptTelop, list[CardLine]]] = []
    translated: dict[int, set[int]] = {}
    for kept in selection.kept:
        card = by_id[kept.id]
        covered = kept.covered(card)
        if normalize(kept.zh) == normalize("".join(line.text for line in covered)):
            continue
        entries.append((card, kept, covered))
        translated.setdefault(card.id, set()).update(kept.lines)
    items = [
        TelopSubtitle(
            id=card.id,
            start=card.start,
            end=card.end,
            ja=card.model_copy(update={"lines": covered}).text,
            zh=kept.zh.strip(),
            boxes=[line.box for line in covered],
            beside=[
                line.box
                for n, line in enumerate(card.lines, 1)
                if n not in translated[card.id]
            ],
            returning=card.id in staying,
            accents=kept.accents,
        )
        for card, kept, covered in entries
    ]
    return TelopSubtitles(items=sorted(items, key=lambda item: (item.start, item.id)))
