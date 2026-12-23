"""The colours of a text on the picture, which its translation is set in: of its letters
and of what is right around them (their outline, or the plate they are on).

What each letter is in is told by a model (`colour_model.py`); here it becomes the look
of a line, and of the words in it that stand out in another colour.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import groupby, pairwise
from statistics import median
from typing import TYPE_CHECKING

from grillmaster.subtitles.ass import OPENING

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence

type Colour = tuple[int, int, int]


@dataclass(frozen=True, slots=True)
class Look:
    """The colour of a translation's letters and of the outline they read on."""

    letters: Colour
    outline: Colour

    @property
    def dark(self) -> bool:
        """Whether the letters are in a dark outline."""
        return _lightness(self.outline) < _DIM


_BLACK: Colour = (0, 0, 0)
_WHITE: Colour = (255, 255, 255)
# The two looks without a colour; `paint.py` has which of them a translation is in.
PLAIN = Look(_BLACK, _WHITE)
WHITE_IN_BLACK = Look(_WHITE, _BLACK)
UNCOLOURED = (PLAIN, WHITE_IN_BLACK)
_GREYS = (_BLACK, _WHITE)
# A colour is grey when its channels are less than this far apart; one lighter than
# `_LIGHT` is then white, unless what it is on tells.
_TINT = 50
_LIGHT = 127
# How light a colour looks, 0 to 100 (CIE L*). Letters darker than `_DULL` (a red, a blue)
# read only on something lighter than they are, any only on something `_APART` from them.
_DULL = 60
_APART = 20
# An outline darker than this is as good as black; a grey between it and `_FAINT` is
# neither black nor white.
_DARK = 20
_FAINT = 70
# One is dark or light on either side of this.
_DIM = 50
# Two letters are in different colours when these are this far apart in one channel (a
# gradient, or two shades of a glow, is not), and one letter alone when they are this far.
_OTHER = 95
_OTHER_ALONE = 150
# Letters this near the outline of the rest are the rest, read inside out.
_INSIDE_OUT = 60
# This share of the letters with an outline gives them all one; on the picture, where
# there is nothing else to read, fewer do.
_OUTLINED = 0.5
_OUTLINED_ON_PICTURE = 0.25


# Letters of a text that are in one look.
type Run = tuple[str, Look]


def runs(text: str, looks: Sequence[Look]) -> list[Run]:
    """The stretches of a `text` in one look, given that of each of its letters."""
    return [
        ("".join(letter for letter, _ in run), look)
        for look, run in groupby(zip(text, looks, strict=True), key=lambda one: one[1])
    ]


def places_of(words: str, text: str) -> Iterator[int]:
    """Where a `text` says the `words`, none for no words."""
    at = text.find(words) if words else -1
    while at >= 0:
        yield at
        at = text.find(words, at + len(words))


@dataclass(frozen=True, slots=True)
class Letter:
    """One letter of a text: its colour and that of its outline, if it has one."""

    letter: str
    colour: Colour
    outline: Colour | None

    @property
    def tells(self) -> bool:
        """Whether its colour is to be believed: too little of a mark is seen."""
        return self.letter.isalnum()


@dataclass(frozen=True, slots=True)
class Reading:
    """What was read of a line: its `letters`, and the one colour they are on, `None`
    when that is the picture."""

    letters: Sequence[Letter]
    ground: Colour | None


@dataclass(frozen=True, slots=True)
class LineColours:
    """A line of `text`: the `look` most of it has, and that of each of its letters."""

    text: str
    look: Look
    looks: tuple[Look, ...]

    @property
    def rest(self) -> Look:
        """What the words that do not stand out are in: the black or white ones, however
        few (a sentence in pink with its particles in black is black with pink words),
        else those most of the line is."""
        grey = (look for look in (self.look, *self.looks) if look.letters in _GREYS)
        return next(grey, self.look)

    @property
    def accents(self) -> list[str]:
        """The words that stand out in another colour than the rest."""
        words = [
            run.strip()
            for run, look in runs(self.text, self.looks)
            if look != self.rest
        ]
        return [word for word in words if word]

    def look_of(self, words: str) -> Look | None:
        """The look of the `words` where they stand out from the rest, `None` when they
        do nowhere: the text may say them plainly as well."""
        for at in places_of(words, self.text):
            looks = self.looks[at : at + len(words)]
            look = max(looks, key=looks.count)
            if look != self.rest:
                return look
        return None


def colours_of(read: Reading) -> LineColours:
    """The colours of a line, from what was `read` of it."""
    letters = read.letters
    text = "".join(each.letter for each in letters)
    groups = _groups(letters)
    if not groups:
        return LineColours(text, PLAIN, (PLAIN,) * len(text))
    looks = [_look([letters[n] for n in group], read.ground) for group in groups]
    # Black and white do not stand out from each other: the biggest group tells for all.
    plain = next((look for look in looks if look in UNCOLOURED), PLAIN)
    looks = [plain if look in UNCOLOURED else look for look in looks]
    of = {n: look for group, look in zip(groups, looks, strict=True) for n in group}
    # A mark goes with the letter before it, one that opens with the letter after it.
    for n in range(len(letters)):
        if letters[n].letter not in OPENING:
            of.setdefault(n, of.get(n - 1, looks[0]))
    for n in reversed(range(len(letters))):
        of.setdefault(n, of.get(n + 1, looks[0]))
    return LineColours(text, looks[0], tuple(of[n] for n in range(len(letters))))


def _groups(letters: Sequence[Letter]) -> list[list[int]]:
    """The letters that tell by colour, as indexes into them, the biggest group first."""
    told = [n for n, each in enumerate(letters) if each.tells]
    groups: list[list[int]] = []
    for n in told:
        colour = letters[n].colour
        near = min(groups, key=lambda g: _apart(colour, _of(letters, g)), default=None)
        if near is None or _apart(colour, _of(letters, near)) >= _OTHER:
            groups.append([n])
        else:
            near.append(n)
    if not groups:
        return []
    # The first letter in another colour than the second is read wrong four times out of
    # five: it goes with that one.
    first = groups[0]
    if len(told) > 1 and told[1] not in first:
        first.remove(told[0])
        next(group for group in groups if told[1] in group).append(told[0])
        groups = [group for group in groups if group]
    most = max(groups, key=len)
    main, outline = _of(letters, most), _outline([letters[n] for n in most], _OUTLINED)
    found = [most]
    for group in groups:
        if group is most:
            continue
        colour = _of(letters, group)
        alone = not _in_a_row(group, told) and _apart(colour, main) < _OTHER_ALONE
        if alone or (
            outline is not None
            and (
                _apart(colour, outline) < _INSIDE_OUT
                or _missing([letters[n] for n in group], colour)
            )
        ):
            most.extend(group)
        else:
            found.append(group)
    return found


def _missing(group: Sequence[Letter], colour: Colour) -> bool:
    """Whether a `group` is not on the picture yet, as the end of a text that comes up a
    letter at a time: read as a dull grey without the outline the others have."""
    grey = max(colour) - min(colour) < _TINT and _DARK < _lightness(colour) < _FAINT
    return grey and _outline(group, _OUTLINED) is None


def _in_a_row(group: Sequence[int], told: Sequence[int]) -> bool:
    """Whether two letters of a `group` are next to each other among those `told`."""
    inside = set(group)
    return any(one in inside and other in inside for one, other in pairwise(told))


def _outline(letters: Sequence[Letter], share: float) -> Colour | None:
    """The outline of `letters`, `None` when less than this `share` of them has one."""
    outlines = [each.outline for each in letters if each.outline is not None]
    if not outlines or len(outlines) < share * len(letters):
        return None
    return _middle(outlines)


def _look(letters: Sequence[Letter], ground: Colour | None) -> Look:
    """The look of letters in one colour: greys as pure black or white, and an outline
    they would not read on as the one of these they do."""
    colour = _middle(each.colour for each in letters)
    around = (
        _outline(letters, _OUTLINED)
        or ground
        or _outline(letters, _OUTLINED_ON_PICTURE)
    )
    if around is None:
        pure = _pure(colour, _LIGHT)
        return Look(pure, _readable(pure))
    # A grey is white when it is lighter than what it is on, however dark the picture.
    pure = _pure(colour, min(max(_luma(around), 40), 235))
    outline = _pure(around, _LIGHT)
    apart = _lightness(outline) - _lightness(pure)
    if abs(apart) < _APART or (apart < 0 and _lightness(pure) < _DULL):
        outline = _readable(pure)
    # As good as black is black.
    white = pure == _WHITE and _lightness(outline) < _DARK
    return WHITE_IN_BLACK if white else Look(pure, outline)


def _readable(letters: Colour) -> Colour:
    return _BLACK if _lightness(letters) >= _DULL else _WHITE


def _pure(colour: Colour, dark: float) -> Colour:
    """A grey as white when it is lighter than `dark`, else as black."""
    if max(colour) - min(colour) >= _TINT:
        return colour
    return _WHITE if _luma(colour) > dark else _BLACK


def _luma(colour: Colour) -> float:
    red, green, blue = colour
    return 0.3 * red + 0.59 * green + 0.11 * blue


def _lightness(colour: Colour) -> float:
    linear = [
        value / 3294.6 if value <= 10 else ((value / 255 + 0.055) / 1.055) ** 2.4  # noqa: PLR2004 - sRGB
        for value in colour
    ]
    light = 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]
    return 116 * light ** (1 / 3) - 16 if light > 0.008856 else 903.3 * light  # noqa: PLR2004 - CIE L*


def _apart(one: Colour, other: Colour) -> int:
    return max(abs(a - b) for a, b in zip(one, other, strict=True))


def _of(letters: Sequence[Letter], group: Iterable[int]) -> Colour:
    return _middle(letters[n].colour for n in group)


def _middle(shades: Iterable[Colour]) -> Colour:
    red, green, blue = (round(median(each)) for each in zip(*shades, strict=True))
    return (red, green, blue)
