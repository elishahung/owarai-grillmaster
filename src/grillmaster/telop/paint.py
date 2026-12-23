"""Which colours a translation is drawn in, letter by letter: each line in those of the
line of the card it stands for, and the words standing for some that are in another
colour there (`Accent`) in that one.

White in black is drawn as `PLAIN`, black in white: it is how the dialogue is set, and the
two are not to be taken for each other. Only next to colours in dark outlines it stays,
as it would be the one light outline among them (owner, 2026-12-23)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from grillmaster.telop.colours import PLAIN, UNCOLOURED, WHITE_IN_BLACK, places_of, runs

if TYPE_CHECKING:
    from collections.abc import Sequence

    from grillmaster.telop.colours import Look, Run
    from grillmaster.telop.placement import Placed


def painted(each: Placed) -> list[list[Run]]:
    """The rows (or columns) a translation is drawn in, in the order of its notes or its
    layout, as runs of one look."""
    # Setting a line in rows changes nothing but its spaces, and a letter of a column at
    # most its form (`set_upright`): the letters keep their order.
    letters = iter(
        [
            look
            for line, looks in zip(each.card.lines, _looks(each), strict=True)
            for letter, look in zip(line, looks, strict=True)
            if not letter.isspace()
        ]
    )
    rows: list[list[Run]] = []
    now = PLAIN
    for row in [note.line for note in each.notes] or each.layout.lines:
        looks: list[Look] = []
        for letter in row:
            if not letter.isspace():
                now = next(letters)
            looks.append(now)
        rows.append(runs(row, looks))
    return rows


def _looks(each: Placed) -> Sequence[Sequence[Look]]:
    """The look of every letter of the card's translated lines. With as many lines as it
    translates each has its own line's; else which stands for which is not known, and all
    have that of the biggest."""
    card, colours = each.card, each.colours
    if not colours:
        return [[PLAIN] * len(line) for line in card.lines]
    own = (
        colours
        if len(colours) == len(card.lines)
        else [colours[card.own.index(card.main)]] * len(card.lines)
    )
    looks: list[list[Look]] = []
    for line, read, spots in zip(card.lines, own, _spots(each), strict=True):
        painted_line = [read.rest if spots else read.look] * len(line)
        for at, length, look in spots:
            painted_line[at : at + length] = [look] * length
        looks.append(painted_line)
    return [_drawn(line, looks) for line in looks]


def _drawn(line: Sequence[Look], lines: Sequence[Sequence[Look]]) -> Sequence[Look]:
    """The looks of a `line` of a translation as it is drawn: white in black as `PLAIN`,
    unless the colours next to it are all in a dark outline, those in the line or, when
    it has none, in the other `lines`."""
    colours = [look for look in line if look not in UNCOLOURED] or [
        look for each in lines for look in each if look not in UNCOLOURED
    ]
    if colours and all(look.dark for look in colours):
        return line
    return [PLAIN if look == WHITE_IN_BLACK else look for look in line]


def _spots(each: Placed) -> list[list[tuple[int, int, Look]]]:
    """Where the accents are in each of the card's translated lines: from which letter,
    how many, and in what look. Each accent is one place, the first left that says it,
    sooner in the line that stands for the card's own than in another."""
    lines, colours = each.card.lines, each.colours
    spots: list[list[tuple[int, int, Look]]] = [[] for _ in lines]
    taken: set[tuple[int, int]] = set()
    for accent in each.card.item.accents:
        found = {
            n: look
            for n, line in enumerate(colours)
            if (look := line.look_of(accent.ja)) is not None
        }
        if not found:  # It is not told apart in the colours read now.
            continue
        paired = len(lines) == len(colours)
        order = sorted(range(len(lines)), key=lambda n: paired and n not in found)
        places = [(n, at) for n in order for at in places_of(accent.zh, lines[n])]
        spot = next((place for place in places if place not in taken), None)
        if spot is None:
            continue
        taken.add(spot)
        n, at = spot
        look = found.get(n, next(iter(found.values())))
        spots[n].append((at, len(accent.zh), look))
    return spots
