"""The deliverable titles: `<program>:<content> <YYMMDD>`, kept within a length.

A title is composed here rather than by an agent: only here is the nickname
known, and with it the room its content has. The listing itself
(`EpisodeInfo`) keeps the official title in full.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from grillmaster.core.air_date import AIR_DATE_FORMAT

if TYPE_CHECKING:
    from datetime import date

    from grillmaster.core.briefing import EpisodeInfo

# Characters in a whole deliverable title: program, content and date.
TITLE_MAX_LENGTH = 80
_ELLIPSIS = "…"
# A tag, or one written right after another; `#380：…` and `段子集 #8` count
# episodes.
_LAST_HASHTAG = re.compile(r"(?:\s+|(?<=\w))[#＃](?!\d)\w+\s*$")  # noqa: RUF001
_OPENING = "「『【《〈（([“"
_CLOSING = "」』】》〉）)]”"
_SENTENCE_END = "！？!?。…"
_SEPARATORS = " \u3000、，・×＆&／｜"  # noqa: RUF001 - full-width marks on purpose


def deliverable_titles(
    episode: EpisodeInfo, *, nickname: str | None, aired: date | None
) -> list[dict[str, str]]:
    """The title candidates, the full translation then the project (none
    without one). `nickname` replaces the program's name; an undated
    deliverable drops the date. Only `title` is shortened, not `content`."""
    lead = f"{nickname or episode.program}:"
    date_part = "" if aired is None else f" {aired:{AIR_DATE_FORMAT}}"
    room = TITLE_MAX_LENGTH - len(lead) - len(date_part)
    candidates = [("完整翻譯", episode.title), ("企劃", episode.project)]
    return [
        {
            "kind": kind,
            "title": f"{lead}{fit_content(content, room)}{date_part}",
            "content": content,
        }
        for kind, content in candidates
        if content is not None
    ]


def fit_content(content: str, room: int) -> str:
    """`content` in at most `room` characters: its trailing hashtags go
    first, last one first, then its end, cut between phrases and marked with
    an ellipsis."""
    while len(content) > room and (tag := _LAST_HASHTAG.search(content)):
        content = content[: tag.start()]
    if len(content) <= room:
        return content
    end = _phrase_end(content, max(room - len(_ELLIPSIS), 0))
    return content[:end].rstrip(_SEPARATORS + _ELLIPSIS) + _ELLIPSIS


def _phrase_end(text: str, limit: int) -> int:
    """The last place up to `limit`, past its middle, where `text` can stop
    between phrases; else `limit` itself."""
    for index in range(limit, limit // 2, -1):
        if _is_break(*text[index - 1 : index + 2]):
            return index
    return limit


def _is_break(before: str, after: str, following: str) -> bool:
    """Whether a title can stop between `before` and `after`."""
    if after in _SENTENCE_END + _CLOSING:
        return False
    # A space inside a Latin name is not a phrase boundary.
    if (
        after == " "
        and before.isascii()
        and following.isascii()
        and following.isalnum()
    ):
        return False
    return after in _SEPARATORS + _OPENING or before in _SENTENCE_END
