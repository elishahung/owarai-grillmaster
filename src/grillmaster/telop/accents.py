"""Words set in another colour than the rest of their line (a punch line in red, whose
turn it is): found before the selection, so that the selector can say which words of its
translation stand for them. It is told where they are, not what they are in: which words
belong together is for it, the colours are read again when the layer is drawn."""

from __future__ import annotations

from typing import TYPE_CHECKING

from grillmaster.telop.placement import faded_in

if TYPE_CHECKING:
    from collections.abc import Sequence

    from grillmaster.telop.scan import CardLine, TelopCard
    from grillmaster.telop.screen import Screen


def find_accents(cards: Sequence[TelopCard], screen: Screen) -> None:
    """Fill in the `accents` of the lines of `cards`."""
    colours = screen.colours(
        [
            [
                (faded_in(card.start, card.end), line.box, line.text)
                for line in card.lines
            ]
            for card in cards
        ]
    )
    for card, found in zip(cards, colours, strict=True):
        for line, each in zip(card.lines, found, strict=True):
            line.accents = each.accents


def marked(line: CardLine) -> str:
    """The text of a `line` with its accents in « »."""
    text, rest = "", line.text
    for words in line.accents:
        before, _, rest = rest.partition(words)
        text += f"{before}«{words}»"
    return text + rest
