"""The reveals agent: one call over the whole draft transcript.

The draft is `ja.srt` as it is built without cuts, rendered with each block's
number, start, diarized voices and the pauses inside it. The agent quotes
where each reveal begins (a result, a decision, a story's payoff); Python
finds the quote among the block's ASR tokens and keeps the cut when the
block would show the answer at least `MIN_LEAD_S` before it is said.
`Reveals` is the stage's record, read back by the transcript stage.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from pydantic import Field

from grillmaster.agents.errors import ValidationFailure
from grillmaster.agents.task import AgentTask, SchemaOutput
from grillmaster.asr.errors import AsrError
from grillmaster.asr.srt_builder import build_srt_blocks, cut_token, join_token_texts
from grillmaster.core.model_spec import Role
from grillmaster.core.models import StrictModel
from grillmaster.core.prompts import frames_guidance, join_sections, load_prompt
from grillmaster.core.srt import voice_tag

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from pathlib import Path

    from grillmaster.asr.model import WordToken
    from grillmaster.core.tool_session import ToolSession

TASK_NAME = "reveals"

# A cut whose answer comes sooner than this after its block appears gains
# nothing worth a broken line (owner's call; 0.9 s punchlines were worth it:
# `docs/reports/2026-12-08_reveal-cuts.md`).
MIN_LEAD_S = 0.8
# A silence this long between one voice's words is marked in the draft.
PAUSE_MARK_S = 0.5

RevealKind = Literal["result", "punchline"]


class RevealCut(StrictModel):
    """`answer`: the words in block `block` where the reveal begins."""

    block: int
    answer: str
    kind: RevealKind
    reason: str


class RevealsAnswer(StrictModel):
    cuts: list[RevealCut]


class Reveal(StrictModel):
    """A kept cut: `time` is the start of its answer's first ASR token, `lead`
    how long its block is up before it (from the draft block's start or the
    cut before it in that block)."""

    block: int
    time: float
    lead: float
    answer: str
    kind: RevealKind
    reason: str


class Reveals(StrictModel):
    """`.work/NN_reveals/reveals.json`, in time order."""

    items: list[Reveal] = Field(default_factory=list[Reveal])

    @property
    def cuts(self) -> tuple[float, ...]:
        return tuple(item.time for item in self.items)


@dataclass(frozen=True, slots=True)
class DraftBlock:
    """A draft block, its run of ASR tokens and their voice numbers."""

    index: int
    start: float
    tokens: tuple[WordToken, ...]
    voices: Mapping[str, int]


@dataclass(frozen=True, slots=True)
class RevealsInputs:
    """What the agent is told about the show."""

    title: str | None
    description: str | None
    hint: str | None


def draft_blocks(tokens: Sequence[WordToken]) -> tuple[DraftBlock, ...]:
    """The blocks `tokens` build without cuts."""
    source = build_srt_blocks(tokens)
    return tuple(
        DraftBlock(block.index, block.time_range.start, run, source.voices)
        for block, run in zip(source.blocks, source.tokens, strict=True)
    )


def render_draft(blocks: Sequence[DraftBlock]) -> str:
    """One line per block: number, start (seconds) and its words, a voice tag
    where the voice changes and `[1.6s]` at a pause within one voice."""
    return "\n".join(
        f"{block.index}\t{block.start:.1f}\t{_render_tokens(block)}" for block in blocks
    )


def _render_tokens(block: DraftBlock) -> str:
    parts: list[str] = []
    run: list[WordToken] = []
    for token in block.tokens:
        previous = run[-1] if run else None
        if previous is None or token.speaker_id != previous.speaker_id:
            parts.append(join_token_texts(run))
            number = block.voices.get(token.speaker_id or "")
            parts.append(" " + voice_tag(number) if number is not None else " ")
            run = []
        elif token.start - previous.end >= PAUSE_MARK_S:
            parts.append(f"{join_token_texts(run)}[{token.start - previous.end:.1f}s]")
            run = []
        run.append(token)
    parts.append(join_token_texts(run))
    return "".join(parts).strip()


def build_task(
    inputs: RevealsInputs,
    blocks: Sequence[DraftBlock],
    *,
    session_dir: Path,
    tools: ToolSession,
) -> AgentTask[RevealsAnswer]:
    """The reveals call over the draft `blocks`."""
    return AgentTask(
        name=TASK_NAME,
        role=Role.POSTPROCESS,
        instructions=join_sections(
            load_prompt(__package__, "reveals.md"), frames_guidance()
        ),
        prompt=_prompt(inputs, blocks),
        session_dir=session_dir,
        workdir=None,
        output=SchemaOutput(RevealsAnswer),
        tools=tools,
        validate=make_validator({block.index: block for block in blocks}),
    )


def _prompt(inputs: RevealsInputs, blocks: Sequence[DraftBlock]) -> str:
    return join_sections(
        f"## Show\n\n{inputs.title or 'Untitled'}",
        f"## Description\n\n{inputs.description}" if inputs.description else None,
        f"## Owner's hint\n\n{inputs.hint}" if inputs.hint else None,
        f"## Transcript ({len(blocks)} blocks)\n\n"
        "One block per line: number, start (seconds), text. `[Vn]` marks a "
        "diarized voice, `[1.6s]` a pause inside the block.\n\n"
        f"```tsv\n{render_draft(blocks)}\n```",
    )


def make_validator(
    blocks: Mapping[int, DraftBlock],
) -> Callable[[RevealsAnswer], None]:
    """`ValidationFailure` for a cut whose quote is not anchored once."""

    def validate(answer: RevealsAnswer) -> None:
        problems: list[str] = []
        for cut in answer.cuts:
            try:
                _anchor(blocks, cut)
            except ValidationFailure as failure:
                problems.append(str(failure))
        if problems:
            raise ValidationFailure.from_problems(
                "Fix these cuts and return the whole list again:", problems
            )

    return validate


def to_reveals(answer: RevealsAnswer, blocks: Sequence[DraftBlock]) -> Reveals:
    """The validated cuts worth making, once per time, in time order: each
    at least `MIN_LEAD_S` after its block opens, the draft block's start or
    the cut kept before it in that block, so no cut leaves a flash behind."""
    by_index = {block.index: block for block in blocks}
    anchored = sorted(
        ((_anchor(by_index, cut).start, cut) for cut in answer.cuts),
        key=lambda pair: pair[0],
    )
    opens = {block.index: block.start for block in blocks}
    items: list[Reveal] = []
    for time, cut in anchored:
        lead = time - opens[cut.block]
        if lead < MIN_LEAD_S:
            continue
        opens[cut.block] = time
        items.append(
            Reveal(
                block=cut.block,
                time=time,
                lead=round(lead, 3),
                answer=cut.answer,
                kind=cut.kind,
                reason=cut.reason,
            )
        )
    return Reveals(items=items)


def _anchor(blocks: Mapping[int, DraftBlock], cut: RevealCut) -> WordToken:
    """The token where `cut.answer` begins; `ValidationFailure` naming what is
    wrong when the quote is not in its block exactly once."""
    block = blocks.get(cut.block)
    if block is None:
        raise ValidationFailure(f"block {cut.block} is not in the transcript")
    quote = _squash(cut.answer)
    if not quote:
        raise ValidationFailure(f"block {cut.block}: the answer is empty")
    plain = _squash("".join(token.text for token in block.tokens))
    count = plain.count(quote)
    if count != 1:
        where = "is not" if count == 0 else f"occurs {count} times"
        raise ValidationFailure(
            f"block {cut.block}: `{cut.answer}` {where} in its text `{plain}`; "
            "quote the words once, verbatim, without voice tags or pause marks"
        )
    offset = plain.index(quote)
    seen = 0
    for index, token in enumerate(block.tokens):
        seen += len(_squash(token.text))
        if seen > offset:
            # The transcript opens the block where `cut_token` says; a quote
            # starting on a mark or a bound kana has no such token.
            try:
                opens_here = cut_token(block.tokens, token.start) == index
            except AsrError:
                opens_here = False
            if not opens_here:
                raise ValidationFailure(
                    f"block {cut.block}: `{cut.answer}` does not start on a word "
                    "a subtitle can open with; begin the quote at the answer's "
                    "first word"
                )
            return token
    raise AssertionError("a found quote lies inside the block's tokens")


def _squash(text: str) -> str:
    return "".join(text.split())
