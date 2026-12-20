"""What a text is set on through all of its time (`surface.py`)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from tests.fakes import FakeFfmpeg

from grillmaster.core.timecode import TimeRange
from grillmaster.media.frames import Keyframes
from grillmaster.telop.ground import Ground
from grillmaster.telop.screen import Screen
from grillmaster.telop.surface import Spot, Surface

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping

    from grillmaster.telop.ground import Colour
    from grillmaster.telop.scan import Box

WHITE: Colour = (253, 253, 253)
YELLOW: Colour = (252, 221, 0)
VIOLET: Colour = (200, 120, 220)
BLACK: Colour = (16, 16, 16)
TEXT: Box = (0.1, 0.1, 0.2, 0.15)
# Where the colour shows in the box: around letters, all over, on one half of it.
LETTERS = [True, False, True, False]
BARE = [True, True, True, True]
HALF = [True, True, False, False]


@dataclass(slots=True)
class Timeline(Screen):
    """A screen where the box of `TEXT` has a colour from each time on, and where in
    it, on a strip or on the `picture`; keyframes every 2 s."""

    shown: Mapping[float, tuple[Colour, list[bool]]] = field(
        default_factory=dict["float", "tuple[Colour, list[bool]]"]
    )
    picture: bool = False

    def _at(self, time: float) -> tuple[Colour, list[bool]]:
        return self.shown[max(start for start in self.shown if start <= time)]

    def where(self, time: float, box: Box, colour: Colour) -> list[bool]:
        on, places = self._at(time)
        return places if on == colour else [False] * len(places)

    def main_colour(self, time: float, box: Box) -> Colour | None:
        return self._at(time)[0]

    def ground(
        self, time: float, box: Box, among: Collection[Colour] = ()
    ) -> Ground | None:
        return Ground(self._at(time)[0], BLACK, 0.5, sure=not self.picture)

    def on_strip(
        self, time: float, text: Box, outer: Box, plate: Colour, *, vertical: bool
    ) -> bool:
        return not self.picture

    @property
    def keyframes(self) -> Keyframes:
        return Keyframes([n * 2.0 for n in range(20)], 39.0, (1, 1), b"")


def surface(
    shown: Mapping[float, tuple[Colour, list[bool]]],
    *,
    picture: bool = False,
    seen_at: float = 1.0,
) -> Surface:
    screen = Timeline([], FakeFfmpeg(), Path("v.mp4"), shown=shown, picture=picture)
    ground = Ground(WHITE, BLACK, 0.5, sure=not picture)
    return Surface(screen, [Spot(TEXT, TEXT, ground, vertical=False)], seen_at)


def test_a_surface_that_stays_is_one_look():
    looks = surface({0.0: (WHITE, LETTERS)}).over([TimeRange(0, 12), TimeRange(20, 26)])

    assert looks is not None
    assert [(look.time.start, look.time.end) for look in looks] == [(0, 12), (20, 26)]


def test_a_row_lit_up_changes_the_box_at_that_moment():
    # かまいたちの知らんけど 2026-12-19, 8:49: the answers of a table, yellow in turn.
    looks = surface(
        {0.0: (WHITE, LETTERS), 6.3: (YELLOW, LETTERS), 10.0: (WHITE, LETTERS)}
    ).over([TimeRange(0, 16)])

    assert looks is not None
    assert [look.grounds[0].plate for look in looks] == [WHITE, YELLOW, WHITE]
    assert [look.time.end for look in looks[:2]] == pytest.approx([6.3, 10.0], abs=0.2)


@pytest.mark.parametrize("showings", [1, 2])
def test_nothing_goes_over_a_picture_that_changes(showings: int):
    # M-1グランプリ2025, 43:34: a duo's name in the corner of the film about them.
    shown = {0.0: (WHITE, LETTERS), 4.0: (VIOLET, LETTERS), 8.0: (BLACK, LETTERS)}
    times = [TimeRange(0, 12)] if showings == 1 else [TimeRange(0, 4), TimeRange(4, 12)]

    assert surface(shown, picture=True).over(times) is None


def test_a_showing_on_another_surface_does_not_take_the_colour_of_the_rest():
    # チャンスの時間 #390, 38:51: a name plate, pink there and grey in its other five
    # showings, with a keyframe in each; the pink one passed for a moment missed.
    shown = {0.0: (WHITE, LETTERS), 10.0: (VIOLET, LETTERS), 12.0: (WHITE, LETTERS)}
    others = [TimeRange(n, n + 2) for n in (0, 4, 14, 18, 22)]
    showings = sorted([*others, TimeRange(10, 12)], key=lambda time: time.start)

    looks = surface(shown, picture=True).over(showings)

    assert looks is not None
    assert [look.time for look in looks] == others
    # The translation's own showing is not left out: nothing goes over it at all.
    assert surface(shown, picture=True, seen_at=11.0).over(showings) is None


def test_a_showing_mostly_on_another_surface_is_left_out():
    shown = {0.0: (WHITE, LETTERS), 31.0: (VIOLET, LETTERS)}
    first, other = TimeRange(0, 26), TimeRange(29, 37)

    looks = surface(shown, picture=True).over([first, other])

    assert looks is not None
    assert [look.time for look in looks] == [first]


def test_a_text_the_scan_missed_is_there_while_its_letters_are():
    # The same, 43:50: one year's result read four seconds after the others.
    shown = {0.0: (WHITE, BARE), 5.2: (WHITE, LETTERS), 15.0: (WHITE, BARE)}
    seen = surface(shown, seen_at=10.0)

    reached = seen.reaching(TimeRange(9.0, 12.0), 5.0)

    assert (reached.start, reached.end) == pytest.approx((5.2, 15.0), abs=0.6)
    assert seen.there_between(6.0, 9.0)
    assert not seen.there_between(1.0, 5.0)


def test_as_much_of_the_colour_in_other_places_is_not_the_text():
    # チャンスの時間 #390, 4:50: the table is cut away from, and a white shirt fills
    # as much of three of its rows as their white did.
    seen = surface({0.0: (WHITE, LETTERS), 10.4: (WHITE, HALF)})

    assert seen.reaching(TimeRange(0.5, 10.4), 5.0).end == 10.4
    assert not seen.there_between(10.4, 15.0)


def test_a_text_too_faint_to_show_in_its_box_is_not_known_to_be_there():
    # 水曜日のダウンタウン 2025-12-24, 1:02:46: faint handwriting on a whiteboard.
    seen = surface({0.0: (WHITE, BARE)})

    assert not seen.there_between(5.0, 9.0)


def test_a_text_there_to_the_end_of_the_video_is_not_looked_for_past_it():
    seen = surface({0.0: (WHITE, LETTERS)})

    reached = seen.reaching(TimeRange(2.0, 36.0), 5.0)

    assert reached.start >= 0
    assert 38.0 <= reached.end < 39.0


def test_a_colour_that_never_showed_is_not_there_all_the_time():
    # A row's borrowed colour that nothing in its box has.
    screen = Timeline([], FakeFfmpeg(), Path("v.mp4"), shown={0.0: (VIOLET, LETTERS)})
    borrowed = Ground(WHITE, BLACK, 0.5, sure=False)
    spot = Spot(TEXT, TEXT, borrowed, vertical=False)

    assert Surface(screen, [spot], 1.0).over([TimeRange(0, 12)]) is None
