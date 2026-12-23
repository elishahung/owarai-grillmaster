"""Which colours a translation is drawn in, letter by letter: each line in those of the
line of the card it stands for, and the words standing for some that are in another
colour there (`Accent`) in that one."""

from __future__ import annotations

from typing import TYPE_CHECKING

from grillmaster.telop.colours import PLAIN, places_of, runs

if TYPE_CHECKING:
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


def _looks(each: Placed) -> list[list[Look]]:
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
    return looks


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
