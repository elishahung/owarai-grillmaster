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


@dataclass(slots=True)
class Timeline(Screen):
    """A screen where `TEXT` is on a colour from each time on (`None`: no text, the
    last colour all over), on a strip or on the `picture`; keyframes every 2 s."""

    shown: Mapping[float, tuple[Colour, bool]] = field(
        default_factory=dict["float", "tuple[Colour, bool]"]
    )
    picture: bool = False

    def _at(self, time: float) -> tuple[Colour, bool]:
        return self.shown[max(start for start in self.shown if start <= time)]

    def share(self, time: float, box: Box, colour: Colour) -> float:
        on, text = self._at(time)
        return 0.0 if on != colour else 0.5 if text else 1.0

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
    shown: Mapping[float, tuple[Colour, bool]],
    *,
    picture: bool = False,
    seen_at: float = 1.0,
) -> Surface:
    screen = Timeline([], FakeFfmpeg(), Path("v.mp4"), shown=shown, picture=picture)
    ground = Ground(WHITE, BLACK, 0.5, sure=not picture)
    return Surface(screen, [Spot(TEXT, TEXT, ground, vertical=False)], seen_at)


def test_a_surface_that_stays_is_one_look():
    looks = surface({0.0: (WHITE, True)}).over([TimeRange(0, 12), TimeRange(20, 26)])

    assert looks is not None
    assert [(look.time.start, look.time.end) for look in looks] == [(0, 12), (20, 26)]


def test_a_row_lit_up_changes_the_box_at_that_moment():
    # かまいたちの知らんけど 2026-12-19, 8:49: the answers of a table, yellow in turn.
    looks = surface(
        {0.0: (WHITE, True), 6.3: (YELLOW, True), 10.0: (WHITE, True)}
    ).over([TimeRange(0, 16)])

    assert looks is not None
    assert [look.grounds[0].plate for look in looks] == [WHITE, YELLOW, WHITE]
    assert [look.time.end for look in looks[:2]] == pytest.approx([6.3, 10.0], abs=0.2)


@pytest.mark.parametrize("showings", [1, 2])
def test_nothing_goes_over_a_picture_that_changes(showings: int):
    # M-1グランプリ2025, 43:34: a duo's name in the corner of the film about them.
    shown = {0.0: (WHITE, True), 4.0: (VIOLET, True), 8.0: (BLACK, True)}
    times = [TimeRange(0, 12)] if showings == 1 else [TimeRange(0, 4), TimeRange(4, 12)]

    assert surface(shown, picture=True).over(times) is None


def test_a_text_the_scan_missed_is_there_while_its_letters_are():
    # The same, 43:50: one year's result read four seconds after the others.
    shown = {0.0: (WHITE, False), 5.2: (WHITE, True), 15.0: (WHITE, False)}
    seen = surface(shown, seen_at=10.0)

    reached = seen.reaching(TimeRange(9.0, 12.0), 5.0)

    assert (reached.start, reached.end) == pytest.approx((5.2, 15.0), abs=0.6)
    assert seen.there_between(6.0, 9.0)
    assert not seen.there_between(1.0, 5.0)


def test_a_text_there_to_the_end_of_the_video_is_not_looked_for_past_it():
    seen = surface({0.0: (WHITE, True)})

    reached = seen.reaching(TimeRange(2.0, 36.0), 5.0)

    assert reached.start >= 0
    assert 38.0 <= reached.end < 39.0


def test_a_colour_that_never_showed_is_not_there_all_the_time():
    # A row's borrowed colour that nothing in its box has.
    screen = Timeline([], FakeFfmpeg(), Path("v.mp4"), shown={0.0: (VIOLET, True)})
    borrowed = Ground(WHITE, BLACK, 0.5, sure=False)
    spot = Spot(TEXT, TEXT, borrowed, vertical=False)

    assert Surface(screen, [spot], 1.0).over([TimeRange(0, 12)]) is None
