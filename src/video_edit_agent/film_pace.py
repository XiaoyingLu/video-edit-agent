"""Decide how long each Clip of a draft is, so that the film has the right pace and length."""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from .moments import SHORTEST_MOMENT_SECONDS, Stretch, best_window

# When a project doesn't say how long its film should be.
USUAL_FILM_SECONDS = 75.0
# Two Clips of one Scene are at least this far apart. A smaller jump looks like a fault.
_APART_SECONDS = 2.0


@dataclass(frozen=True)
class Pace:
    """How long the Clips of a film are, in seconds."""

    shortest: float
    longest: float
    # Whether a later Story beat enters with a dissolve.
    dissolves: bool = True

    @property
    def usual(self) -> float:
        return (self.shortest + self.longest) / 2


SLOW = Pace(4.0, 8.0)
MODERATE = Pace(2.5, 5.0)
FAST = Pace(1.0, 3.5, dissolves=False)

_SLOW_WORDS = (
    "slow|slowly|slower|calm|calming|relaxed|relaxing|peaceful|gentle|dreamy|quiet|serene|"
    "tranquil|leisurely|unhurried|meditative|contemplative|breathe|linger|lingering"
)
_FAST_WORDS = (
    "fast|faster|quick|quickly|rapid|energetic|energy|upbeat|snappy|punchy|lively|dynamic|"
    "exciting|action|hectic|frantic"
)
_PACED = re.compile(
    rf"\b(?:(?P<slow>{_SLOW_WORDS})|(?P<fast>{_FAST_WORDS}))\b"
    r"(?P<film>[ -](?:pace|paced|pacing|tempo|film|movie|video|edit|editing|cuts|cutting)\b)?"
)
_NOT = re.compile(r"(?:\b(?:not|no|never|without|less|isn't|don't|shouldn't|avoid)\b)[ \w']{0,14}$")
_IN_ORDER = re.compile(
    r"\bchronolog\w+|\b(?:filming|time|original|right|same) order\b"
    r"|\border (?:in which )?(?:it|they|things|we|everything)\b|\bas (?:it|things) happened\b"
    r"|\b(?:start|beginning) to (?:finish|end)\b|\bmorning (?:to|till|until) (?:night|evening)\b"
)


def pace_of(description: str) -> Pace:
    """Return the pace that a description asks for.

    What it says about the film itself counts most: in "a slow film about a fast car", that is
    slow. Otherwise the pace with the most words wins.
    """
    text = description.lower().replace("’", "'")
    text = re.sub(r"\bslow[ -]?mo(?:tion)?\b", "", text)  # This is about the footage.
    about_film, words = [], []
    for found in _PACED.finditer(text):
        if _NOT.search(text[: found.start()]):
            continue
        pace = SLOW if found["slow"] else FAST
        words.append(pace)
        if found["film"]:
            about_film.append(pace)
    votes = about_film or words
    slow, fast = votes.count(SLOW), votes.count(FAST)
    return MODERATE if slow == fast else SLOW if slow > fast else FAST


def asks_for_filming_order(description: str) -> bool:
    """Return whether a description asks for the order in which things happened."""
    return _IN_ORDER.search(" ".join(description.lower().split())) is not None


def _seconds_in(length: str) -> list[float]:
    """Return the numbers in a length such as "2–3 minutes", in seconds."""
    unit = 60 if "min" in length.lower() else 1
    return [float(number) * unit for number in re.findall(r"[0-9]+(?:\.[0-9]+)?", length)][:2]


def seconds_asked(length: str) -> float:
    """Return the target for a length such as "60–90 seconds": its middle."""
    asked = _seconds_in(length)
    return max(1.0, sum(asked) / len(asked)) if asked else USUAL_FILM_SECONDS


def least_seconds_asked(length: str) -> float:
    """Return the shortest film that a length such as "60–90 seconds" allows."""
    return min(_seconds_in(length), default=0.0)


def share(seconds: float, limits: Sequence[tuple[float, float]]) -> list[float]:
    """Share out time equally, between the least and the most that each one can take."""
    level = _level(seconds, limits)
    return [min(max(level, least), most) for least, most in limits]


def _level(seconds: float, limits: Sequence[tuple[float, float]]) -> float:
    """Return the equal part at which the parts, each kept in its limits, add up to the time."""

    def total(level: float) -> float:
        return sum(min(max(level, least), most) for least, most in limits)

    steps = sorted({0.0, *(limit for pair in limits for limit in pair)})
    for low, high in zip(steps, steps[1:], strict=False):
        if total(high) >= seconds:
            growing = sum(least <= low and most >= high for least, most in limits)
            return low + max(0.0, seconds - total(low)) / growing if growing else low
    return steps[-1]


@dataclass
class _Part:
    """A good part of a Scene, and how many Clips it gives."""

    scene_id: str
    measured: dict[str, Any] | None
    start: float
    end: float
    clips: int = 0

    def length_of(self, clips: int) -> float:
        """Return the length of each of this many Clips if they use the whole part."""
        return (self.end - self.start - (clips - 1) * _APART_SECONDS) / clips

    def cut(self, seconds: float) -> list[Stretch]:
        """Spread the Clips over the part, and take the best moment around each place."""
        room = self.length_of(self.clips)
        places = [self.start + index * (room + _APART_SECONDS) for index in range(self.clips)]
        return [
            best_window(self.measured, first, min(first + room, self.end), seconds)
            for first in places
        ]


class Footage:
    """The good parts of some Scenes, those to use first at the start."""

    def __init__(
        self, scenes: Iterable[tuple[str, dict[str, Any] | None, list[Stretch]]], pace: Pace
    ) -> None:
        self._scenes = [(scene_id, measured, parts) for scene_id, measured, parts in scenes]
        self._pace = pace

    def most_seconds(self) -> float:
        """Return the longest film that this makes at this pace."""
        return sum(self._most(part) * part.clips for part in self._choose(math.inf))

    def cut(self, seconds: float) -> dict[str, list[Stretch]]:
        """Return the Clips that fill this time, by their Scene's id.

        Each Scene gives one Clip before any gives a second. If there is little time, the last
        Scenes give none.
        """
        parts = self._choose(seconds)
        most = [self._most(part) for part in parts for _ in range(part.clips)]
        length = max(SHORTEST_MOMENT_SECONDS, _level(seconds, [(0.0, limit) for limit in most]))
        clips: dict[str, list[Stretch]] = {}
        for part in parts:
            clips.setdefault(part.scene_id, []).extend(part.cut(length))
        return {scene_id: sorted(cuts) for scene_id, cuts in clips.items()}

    def _most(self, part: _Part) -> float:
        return min(self._pace.longest, part.length_of(part.clips))

    def _choose(self, seconds: float) -> list[_Part]:
        """Return the parts to use, with enough Clips to fill this time if there are."""
        pace = self._pace
        parts = [
            _Part(scene_id, measured, *part)
            for scene_id, measured, good in self._scenes
            for part in good
        ]
        order = {scene_id: index for index, (scene_id, _, _) in enumerate(self._scenes)}
        given = dict.fromkeys(order, 0)
        count = 0
        while True:
            open_parts = [
                part
                for part in parts
                if part.clips == 0 or part.length_of(part.clips + 1) >= pace.usual
            ]
            filled = sum(self._most(part) * part.clips for part in parts if part.clips)
            # Showing every Scene is worth Clips that are shorter than usual.
            all_scenes = count < len(order) and (count + 1) * pace.shortest <= seconds
            enough = count and count >= seconds / pace.usual - 0.5 and filled >= seconds
            if not open_parts or (enough and not all_scenes):
                return [part for part in parts if part.clips]
            part = min(
                open_parts,
                key=lambda part: (
                    given[part.scene_id],
                    order[part.scene_id],
                    -part.length_of(part.clips + 1),
                ),
            )
            part.clips += 1
            given[part.scene_id] += 1
            count += 1
