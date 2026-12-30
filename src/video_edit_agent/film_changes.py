"""Change a film as a note to the AI director asks, and say what really changed.

The director only lists the changes, in film_notes.py. The rules here make them, so the Story
beats that no change is about keep their Clips. Clips and Scenes are as they are saved in
edit.json and understanding.json.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, Field

from .film_draft import GIVEN_TRANSITION, Clip, Scene, cut_footage, film_seconds, new_clip
from .film_pace import MODERATE, Pace, share
from .moments import SHORTEST_MOMENT_SECONDS, Ratings

ChangeKind = Literal[
    "show more",
    "show less",
    "leave out",
    "show only",
    "begin with",
    "end with",
    "move part",
    "join parts",
    "slower",
    "faster",
    "shorter film",
    "longer film",
    "new words",
    "other",
]
# These are about something to see, so they need Scenes that show it.
ABOUT_FOOTAGE = frozenset(
    ("show more", "show less", "leave out", "show only", "begin with", "end with")
)
# How many Scenes one change adds, so that it doesn't take over the film.
_MOST_NEW_SCENES = 3
_FASTER, _SLOWER = 0.7, 1.5
_SHORTER, _LONGER = 0.7, 1.4
# A smaller difference in the length of the Clips or the film can't be noticed.
_NOTICED = 1.1

CANNOT = (
    "The AI director can change which Scenes are used, their order, the parts, the words, the "
    "pace and the film's length. It can't do anything else yet."
)
NO_DIFFERENCE = "That would leave the film as it is."


class Change(BaseModel):
    """One thing that a note asks for."""

    do: ChangeKind
    # What it is about, in the words of the note.
    what: str = ""
    # The numbers of the parts it is about, counted from 1. Empty for the whole film.
    parts: list[int] = Field(default_factory=list)
    # For "move part": the part that it comes after, or 0 for the start of the film.
    after: int = 0
    # The Scenes that show what it is about.
    scene_ids: list[str] = Field(default_factory=list)


@dataclass(eq=False)
class _Part:
    """A Story beat while the film is being changed."""

    number: int | None  # In the film before the note. A new part has none.
    name: str
    line: str
    clips: list[Clip]
    needs_words: bool = False
    # Whether the note asks for other words, and not only a change that needs some.
    is_reworded: bool = False

    def shown(self) -> list[Clip]:
        return [clip for clip in self.clips if clip["included"]]

    def seconds(self) -> float:
        return sum(map(_seconds, self.shown()))

    def usual_seconds(self) -> float:
        shown = self.shown()
        return self.seconds() / len(shown) if shown else 0.0


@dataclass
class ChangedPart:
    """A part of the changed film. Its words are missing if someone still has to write them."""

    name: str
    line: str
    scene_ids: list[str]
    needs_words: bool
    # Whether it was made for the note, and has its name from there.
    is_new: bool


@dataclass
class ChangedFilm:
    clips: list[Clip]
    parts: list[ChangedPart]
    # What changed, and why the rest of the note could not be followed, in whole sentences.
    done: list[str]
    not_done: list[str]
    # The Scenes that the note took out, so that later notes don't bring them back.
    left_out: list[str]


@dataclass
class _Film:
    parts: list[_Part]
    loose: list[Clip]  # Clips outside every part.
    scenes: list[Scene]
    ratings: Ratings
    scene_id_of: Callable[[Clip], str | None]
    done: list[tuple[Callable[[], bool], Callable[[], str]]] = field(default_factory=list)
    not_done: list[str] = field(default_factory=list)
    left_out: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        self.filmed = {scene["scene_id"]: index for index, scene in enumerate(self.scenes)}
        clips = [*self.loose, *(clip for part in self.parts for clip in part.clips)]
        self._last_number = max((_number(clip) for clip in clips), default=0)

    def all_clips(self) -> list[Clip]:
        return [clip for part in self.parts for clip in part.clips] + self.loose

    def shown(self) -> list[Clip]:
        return [clip for clip in self.all_clips() if clip["included"]]

    def shows(self, scene_ids: Iterable[str]) -> bool:
        wanted = set(scene_ids)
        return any(self.scene_id_of(clip) in wanted for clip in self.shown())

    def is_there(self, part: _Part) -> bool:
        return any(part is other for other in self.parts)

    def about(self, numbers: Iterable[int]) -> list[_Part]:
        wanted = set(numbers)
        return [part for part in self.parts if not wanted or part.number in wanted]

    def add(self, scene_id: str, seconds: float) -> Clip | None:
        """Return a Clip of a Scene that isn't in the film: one that was left out, or a new one."""
        for clips in (self.loose, *(part.clips for part in self.parts)):
            for clip in clips:
                if not clip["included"] and self.scene_id_of(clip) == scene_id:
                    clips.remove(clip)
                    return {**clip, "included": True}
        scene = self.scenes[self.filmed[scene_id]]
        pace = Pace(seconds * 0.6, seconds)
        moments = cut_footage([scene], self.ratings, pace, seconds, self.shown())
        for moment in moments.get(scene_id, [])[:1]:
            self._last_number += 1
            return new_clip(self._last_number, scene, moment)
        return None

    def recut(self, part: _Part, pace: Pace, seconds: float) -> None:
        """Cut the Clips of a part again, with every Scene that still gets one."""
        old: dict[str, list[Clip]] = {}
        for clip in part.shown():
            scene_id = self.scene_id_of(clip)
            if scene_id is not None:  # Nothing is known about the others.
                old.setdefault(scene_id, []).append(clip)
        if not old:
            return
        mine = {clip["clip_id"] for clips in old.values() for clip in clips}
        others = [clip for clip in self.shown() if clip["clip_id"] not in mine]
        scenes = [self.scenes[self.filmed[scene_id]] for scene_id in old]
        cuts = cut_footage(scenes, self.ratings, pace, seconds, others)
        if not cuts:
            return
        clips: list[Clip] = []
        done: set[str] = set()
        for clip in part.clips:
            scene_id = self.scene_id_of(clip)
            if clip["clip_id"] not in mine:
                clips.append(clip)
                continue
            if scene_id in done or scene_id is None:
                continue
            done.add(scene_id)
            before = old[scene_id]
            for place, moment in enumerate(cuts.get(scene_id, [])):
                if place < len(before):
                    start, end = moment
                    clips.append({**before[place], "start_seconds": start, "end_seconds": end})
                else:
                    self._last_number += 1
                    scene = self.scenes[self.filmed[scene_id]]
                    clips.append(new_clip(self._last_number, scene, moment))
            clips += [{**clip, "included": False} for clip in before[len(cuts.get(scene_id, [])) :]]
        part.clips = clips

    def drop_empty(self, there: list[_Part], *, says_so: bool) -> None:
        """Take out the parts that a change left without Clips in the film."""
        gone: list[_Part] = []
        for part in there:
            if self.is_there(part) and not part.shown():
                self.parts = [other for other in self.parts if other is not part]
                self.loose += part.clips
                gone.append(part)
        if gone and says_so:
            self.done.append(
                (
                    lambda: not any(self.is_there(part) for part in gone),
                    lambda: (
                        f"{_names(gone)} {'is' if len(gone) == 1 else 'are'} no longer in the film."
                    ),
                )
            )


def change_film(
    clips: list[Clip],
    beats: list[dict[str, Any]],
    changes: list[Change],
    *,
    note: str,
    scenes: list[Scene],
    ratings: Ratings,
    scene_of: Callable[[Clip], Scene | None],
    left_out_before: Iterable[str] = (),
    words: list[dict[str, str]] | None = None,
) -> ChangedFilm:
    """Return the film with the changes made to it. The Clips given are not touched.

    The words are the name and line of each part that needs them, in playing order.
    """
    parts = [_Part(number, b["name"], b["line"], []) for number, b in enumerate(beats, start=1)]
    loose = []
    for clip in clips:
        beat = clip.get("beat")
        inside = beat is not None and beat < len(parts)
        (parts[beat].clips if inside else loose).append(dict(clip))
    known = {scene["scene_id"] for scene in scenes}

    def scene_id_of(clip: Clip) -> str | None:
        scene = scene_of(clip)
        return scene["scene_id"] if scene and scene["scene_id"] in known else None

    film = _Film(parts, loose, scenes, ratings, scene_id_of)
    shown_before = {scene_id_of(clip) for clip in film.shown()}
    starts = {part.shown()[0]["clip_id"]: part.shown()[0] for part in parts if part.shown()}
    was = _content(film)
    only = {i for change in changes if change.do == "show only" for i in change.scene_ids}
    left_out_before = set(left_out_before)
    for change in changes:
        there = [part for part in film.parts if part.shown()]
        _make(film, change, note, only, left_out_before)
        # Without Scenes, the change was about whole parts, and says so itself.
        film.drop_empty(there, says_so=bool(change.scene_ids))
    if words:
        rewritten = []
        for part, given in zip([p for p in film.parts if p.needs_words], words, strict=False):
            if part.is_reworded and (part.name, part.line) != (given["name"], given["line"]):
                rewritten.append(part)
            part.name, part.line = given["name"], given["line"]
        if rewritten:
            film.done.append((lambda: True, lambda: f"Wrote new words for {_names(rewritten)}."))
    _give_dissolves(film, starts)
    changed = _content(film) != was
    waits_for_words = not words and any(part.needs_words for part in film.parts)
    if not changed and not film.not_done and not waits_for_words:
        film.not_done.append(NO_DIFFERENCE)
    result = [
        {**{key: value for key, value in clip.items() if key != "beat"}, **place}
        for place, group in [
            *(({"beat": index}, part.clips) for index, part in enumerate(film.parts)),
            ({}, film.loose),
        ]
        for clip in group
    ]
    return ChangedFilm(
        clips=result,
        parts=[
            ChangedPart(
                part.name,
                part.line,
                list(dict.fromkeys(i for clip in part.shown() if (i := scene_id_of(clip)))),
                part.needs_words,
                is_new=part.number is None,
            )
            for part in film.parts
        ],
        # Only say what is true of the film as it is now.
        done=[say() for is_true, say in film.done if changed and is_true()],
        not_done=list(dict.fromkeys(film.not_done)),
        left_out=sorted(i for i in film.left_out & shown_before if not film.shows([i])),
    )


def _make(
    film: _Film, change: Change, note: str, only: set[str], left_out_before: set[str]
) -> None:
    """Make one change, and note what to say about it."""
    do, what = change.do, change.what.strip()
    found = [scene_id for scene_id in change.scene_ids if scene_id in film.filmed]
    if do in ABOUT_FOOTAGE and not found:
        whole = film.about(change.parts) if change.parts else []
        if do in ("show less", "leave out") and whole:
            _leave_out_parts(film, whole)
        else:
            film.not_done.append(f"No Scene shows {_quoted(what)}.")
    elif do == "show more":
        _show_more(film, what, found, left_out_before)
    elif do in ("show less", "leave out"):
        _show_less(film, change, set(found))
    elif do == "show only":
        _show_only(film, what, found, only)
    elif do in ("begin with", "end with"):
        _put_at_edge(film, what, found, at_start=do == "begin with")
    elif do == "move part":
        _move(film, change)
    elif do == "join parts":
        _join(film, change)
    elif do in ("slower", "faster"):
        for part in film.about(change.parts):
            _change_pace(film, part, slower=do == "slower")
    elif do in ("shorter film", "longer film"):
        _change_length(film, change, note, shorter=do == "shorter film")
    elif do == "new words":
        for part in film.about(change.parts):
            part.needs_words = part.is_reworded = True
    else:
        film.not_done.append(CANNOT)


def _show_more(film: _Film, what: str, found: list[str], left_out_before: set[str]) -> None:
    new = [scene_id for scene_id in found if not film.shows([scene_id])]
    if not new:
        film.not_done.append(f"Every Scene that shows {_quoted(what)} is already in the film.")
        return
    # An earlier note still counts, unless this one asks for exactly what it took out.
    new = [scene_id for scene_id in new if scene_id not in left_out_before] or new
    if len(new) > _MOST_NEW_SCENES:
        step = (len(new) - 1) / (_MOST_NEW_SCENES - 1)
        new = [new[round(index * step)] for index in range(_MOST_NEW_SCENES)]
    added = []
    for scene_id in new:
        place = film.filmed[scene_id]
        there = [part for part in film.parts if part.shown()]
        alike = [p for p in there if any(film.scene_id_of(c) in found for c in p.shown())]

        def distance(part: _Part, place: int = place) -> int:
            ids = [film.scene_id_of(clip) for clip in part.shown()]
            return min((abs(film.filmed[i] - place) for i in ids if i), default=len(film.filmed))

        part = min(alike or there, key=distance, default=None)
        if part is None:
            continue
        clip = film.add(scene_id, part.usual_seconds())
        if clip is None:
            continue
        later = [
            index
            for index, other in enumerate(part.clips)
            if (i := film.scene_id_of(other)) and film.filmed[i] > place
        ]
        part.clips.insert(later[0] if later else len(part.clips), clip)
        added.append((scene_id, part))
    if not added:
        film.not_done.append(f"No good moment is left that shows {_quoted(what)}.")
        return
    parts = _unique(part for _, part in added)
    film.done.append(
        (
            lambda: all(film.shows([scene_id]) for scene_id, _ in added),
            lambda: f"Added {_count(len(added), 'Scene')} with {_quoted(what)} to {_names(parts)}.",
        )
    )


def _switch_off(film: _Film, clips: list[Clip]) -> None:
    for clip in clips:
        clip["included"] = False


def _show_less(film: _Film, change: Change, found: set[str]) -> None:
    what = change.what.strip()
    named = film.about(change.parts) if change.parts else []

    def clips_in(parts: list[_Part]) -> list[Clip]:
        return [c for part in parts for c in part.shown() if film.scene_id_of(c) in found]

    clips = clips_in(named) or [c for c in film.shown() if film.scene_id_of(c) in found]
    if not clips:
        film.not_done.append(f"{_quoted(what)} isn't in the film.")
        return
    scene_ids = list(dict.fromkeys(film.scene_id_of(clip) for clip in clips))
    if change.do == "show less":
        # Every other Scene goes. If there is only one, some of its Clips do.
        if len(scene_ids) > 1:
            scene_ids = scene_ids[::2]
            clips = [clip for clip in clips if film.scene_id_of(clip) in scene_ids]
        elif len(clips) > 1:
            clips = clips[1::2]
    if len(clips) == len(film.shown()):
        film.not_done.append(f"Without {_quoted(what)}, nothing would be left of the film.")
        return
    _switch_off(film, clips)
    film.left_out |= {scene_id for scene_id in scene_ids if scene_id}
    gone = {clip["clip_id"] for clip in clips}
    film.done.append(
        (
            lambda: not gone & {clip["clip_id"] for clip in film.shown()},
            lambda: f"Left out {_count(len(gone), 'Clip')} with {_quoted(what)}.",
        )
    )


def _leave_out_parts(film: _Film, parts: list[_Part]) -> None:
    clips = [clip for part in parts for clip in part.shown()]
    if len(clips) == len(film.shown()):
        film.not_done.append("Without that, nothing would be left of the film.")
        return
    film.left_out |= {i for clip in clips if (i := film.scene_id_of(clip))}
    names = _names(parts)
    _switch_off(film, clips)
    film.done.append(
        (lambda: not any(film.is_there(part) for part in parts), lambda: f"Left out {names}.")
    )


def _show_only(film: _Film, what: str, found: list[str], only: set[str]) -> None:
    if not film.shows(found):
        _add_part(film, what, found[:_MOST_NEW_SCENES], len(film.parts))
    others = [clip for clip in film.shown() if film.scene_id_of(clip) not in only]
    if not film.shows(only):
        film.not_done.append(f"No good moment is left that shows {_quoted(what)}.")
        return
    film.left_out |= {i for clip in others if (i := film.scene_id_of(clip))}
    _switch_off(film, others)
    film.done.append(
        (
            lambda: film.shows(found) and all(film.scene_id_of(c) in only for c in film.shown()),
            lambda: f"Kept the Clips with {_quoted(what)}.",
        )
    )


def _add_part(film: _Film, what: str, scene_ids: list[str], place: int) -> _Part | None:
    usual = _usual_seconds(film)
    clips = [clip for scene_id in scene_ids if (clip := film.add(scene_id, usual))]
    if not clips:
        return None
    part = _Part(None, _as_name(what), "", clips, needs_words=True)
    film.parts.insert(place, part)
    return part


def _put_at_edge(film: _Film, what: str, found: list[str], *, at_start: bool) -> None:
    there = [part for part in film.parts if part.shown()]
    matching = [p for p in there if all(film.scene_id_of(c) in found for c in p.shown())]
    edge: Callable[[], _Part] = lambda: film.parts[0 if at_start else -1]  # noqa: E731
    if there and any(part is there[0 if at_start else -1] for part in matching):
        where = "begins" if at_start else "ends"
        film.not_done.append(f"The film already {where} with {_quoted(what)}.")
        return
    if matching:
        # The nearest one, so that as little as possible moves.
        moved = matching[0 if at_start else -1]
        film.parts = [part for part in film.parts if part is not moved]
        film.parts.insert(0 if at_start else len(film.parts), moved)
    else:
        clips = [clip for clip in film.shown() if film.scene_id_of(clip) in found]
        scene_ids = list(dict.fromkeys(film.scene_id_of(clip) for clip in clips))
        few = _MOST_NEW_SCENES
        scene_ids = scene_ids[:few] if at_start else scene_ids[-few:]
        place = 0 if at_start else len(film.parts)
        if scene_ids:
            taken = [clip for clip in clips if film.scene_id_of(clip) in scene_ids]
            ids = {clip["clip_id"] for clip in taken}
            for part in film.parts:
                part.clips = [clip for clip in part.clips if clip["clip_id"] not in ids]
            film.loose = [clip for clip in film.loose if clip["clip_id"] not in ids]
            moved = _Part(None, _as_name(what), "", taken, needs_words=True)
            film.parts.insert(place, moved)
        else:
            new = found[:few] if at_start else found[-few:]
            added = _add_part(film, what, new, place)
            if added is None:
                film.not_done.append(f"No good moment is left that shows {_quoted(what)}.")
                return
            moved = added
    film.done.append(
        (
            lambda: edge() is moved,
            lambda: f"The film now {'begins' if at_start else 'ends'} with “{moved.name}”.",
        )
    )


def _move(film: _Film, change: Change) -> None:
    moving = film.about(change.parts) if change.parts else []
    if not moving or change.after in change.parts:
        if not moving:
            film.not_done.append("It isn't clear which part to move.")
        return
    before = film.parts
    rest = [part for part in film.parts if not any(part is other for other in moving)]
    place = next((i + 1 for i, part in enumerate(rest) if part.number == change.after), 0)
    film.parts = [*rest[:place], *moving, *rest[place:]]
    if all(old is new for old, new in zip(before, film.parts, strict=True)):
        return
    order = film.parts
    after = rest[place - 1] if place else None
    verb = "comes" if len(moving) == 1 else "come"

    def is_true() -> bool:
        at = next((i for i, part in enumerate(film.parts) if part is order[place]), -1)
        return at >= 0 and (film.parts[at - 1] is after if after else at == 0)

    film.done.append(
        (
            is_true,
            lambda: (
                f"{_names(moving)} now {verb} after “{after.name}”."
                if after
                else f"{_names(moving)} now {verb} first."
            ),
        )
    )


def _join(film: _Film, change: Change) -> None:
    joined = film.about(change.parts) if len(change.parts) > 1 else []
    if len(joined) < 2:
        film.not_done.append("It isn't clear which parts to join.")
        return
    first, *others = joined
    names = _names(joined)
    first.clips = [clip for part in joined for clip in part.clips]
    first.line = " ".join(part.line.strip() for part in joined if part.line.strip())[:300]
    first.needs_words = True
    film.parts = [part for part in film.parts if not any(part is other for other in others)]
    film.done.append((lambda: film.is_there(first), lambda: f"Joined {names} into one part."))


def _change_pace(film: _Film, part: _Part, *, slower: bool) -> None:
    usual, seconds = part.usual_seconds(), part.seconds()
    if not usual:
        return
    clips = part.clips
    if slower:
        film.recut(part, Pace(usual * 1.2, usual * 2), seconds * _SLOWER)
    else:
        film.recut(part, Pace(usual * 0.5, usual * _FASTER), seconds * _FASTER)
    now = part.usual_seconds()
    if (now < usual * _NOTICED) if slower else (now * _NOTICED > usual):
        part.clips = clips
        limit = "no more footage for longer Clips" if slower else "no Clips to make shorter"
        film.not_done.append(f"There is {limit} in “{part.name}”.")
        return

    def is_true() -> bool:
        there = film.is_there(part)
        return there and (part.usual_seconds() > usual) is slower

    film.done.append(
        (
            is_true,
            lambda: (
                f"The Clips in “{part.name}” are {'longer' if slower else 'shorter'}, about "
                f"{part.usual_seconds():.1f} seconds instead of {usual:.1f}."
            ),
        )
    )


def _change_length(film: _Film, change: Change, note: str, *, shorter: bool) -> None:
    all_parts = [part for part in film.parts if part.shown()]
    parts = [part for part in film.about(change.parts) if part.shown()] or all_parts
    whole = len(parts) == len(all_parts)
    before = film_seconds(film.shown())
    now = sum(part.seconds() for part in parts)
    overlaps = now - before if whole else 0.0
    wanted, is_exact = _asked_seconds(note, before if whole else now, shorter=shorter)
    wanted += overlaps
    if is_exact:  # The number counts, whichever way the director took it.
        shorter = wanted < now
    if (wanted >= now) if shorter else (wanted <= now):
        film.not_done.append(f"The film is already {_long(before)} long.")
        return
    kept = [(part, part.clips) for part in parts]
    limits = []
    for part in parts:
        usual = part.usual_seconds()
        seconds = part.seconds()
        least = min(seconds, max(SHORTEST_MOMENT_SECONDS, usual * 0.6))
        limits.append((least, seconds) if shorter else (seconds, seconds * 4))
    for part, seconds in zip(parts, share(wanted, limits), strict=True):
        if abs(seconds - part.seconds()) < 0.05:
            continue
        usual = part.usual_seconds()
        # At the pace that the part has, if its footage allows.
        pace = Pace(usual * 0.6, usual) if shorter else Pace(usual, usual * 1.6)
        film.recut(part, pace, seconds)
    after = film_seconds(film.shown())
    if (after * _NOTICED > before) if shorter and whole else (after == before):
        for part, clips in kept:
            part.clips = clips
        film.not_done.append("The film can't get any shorter this way.")
        return
    if not shorter and after < before * 1.02:
        for part, clips in kept:
            part.clips = clips
        film.not_done.append("There isn't enough footage in these parts for a longer film.")
        return
    film.done.append(
        (
            lambda: (film_seconds(film.shown()) < before) is shorter,
            lambda: (
                f"The film is now {_long(film_seconds(film.shown()))} long instead of "
                f"{_long(before)}."
            ),
        )
    )


_NUMBER = re.compile(r"(\d+(?:\.\d+)?|\ban?|\bone|\btwo|\bthree)[ -]?(sec|s\b|min|m\b)", re.I)
_NUMBERS = {"a": 1.0, "an": 1.0, "one": 1.0, "two": 2.0, "three": 3.0}


def _asked_seconds(note: str, now: float, *, shorter: bool) -> tuple[float, bool]:
    """Return the length that a note asks for: "30 seconds", "half as long" or only "shorter".

    Also return whether it is one that the film should have, and not only a limit or a direction.
    """
    text = note.lower()
    if len(found := _NUMBER.findall(text)) == 1:
        number, unit = found[0]
        seconds = _NUMBERS.get(number) or float(number)
        seconds *= 60 if unit.startswith("m") else 1
        if re.search(rf"{re.escape(number)}[ -]?{unit}\w* (?:shorter|longer|less|more)", text):
            return (max(1.0, now - seconds) if shorter else now + seconds), False
        under = re.search(r"\b(?:under|below|less than|at most|max\w*)\b", text)
        return (seconds * 0.95, False) if under else (seconds, True)
    if shorter and re.search(r"\bhalf\b|\bhalve", text):
        return now / 2, False
    if not shorter and re.search(r"\btwice\b|\bdouble\b", text):
        return now * 2, False
    return now * (_SHORTER if shorter else _LONGER), False


def _give_dissolves(film: _Film, starts: dict[str, Clip]) -> None:
    """Move the dissolves that a draft gave to its Story beats to where the beats begin now."""
    given = any(clip["transition"] == GIVEN_TRANSITION for clip in list(starts.values())[1:])
    is_first = True
    for part in film.parts:
        for index, clip in enumerate(part.shown()):
            is_given = clip["transition"] == GIVEN_TRANSITION
            if is_first or (index and clip["clip_id"] in starts):
                if is_given:
                    clip["transition"] = "Cut"
            elif not index and given and clip["transition"] == "Cut":
                was_first = clip["clip_id"] == next(iter(starts), None)
                if was_first or clip["clip_id"] not in starts:
                    clip["transition"] = GIVEN_TRANSITION
            is_first = False


def _content(film: _Film) -> list[object]:
    """Return what the person sees of the film, to tell whether it changed."""
    return [
        (part.name, part.line, [_footage_of(clip) for clip in part.shown()]) for part in film.parts
    ] + [_footage_of(clip) for clip in film.loose if clip["included"]]


def _footage_of(clip: Clip) -> tuple[str, float, float]:
    return clip["source_video_path"], clip["start_seconds"], clip["end_seconds"]


def _usual_seconds(film: _Film) -> float:
    shown = film.shown()
    return sum(map(_seconds, shown)) / len(shown) if shown else MODERATE.usual


def _unique(parts: Iterable[_Part]) -> list[_Part]:
    return list({id(part): part for part in parts}.values())


def _names(parts: list[_Part]) -> str:
    names = [f"“{part.name}”" for part in parts]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _quoted(what: str) -> str:
    return f"“{what}”" if what else "that"


def _as_name(what: str) -> str:
    name = re.sub(r"^(?:the|a|an|some)\s+", "", what.strip(), flags=re.IGNORECASE)[:60].strip()
    return name[:1].upper() + name[1:] or "New part"


def _count(number: int, thing: str) -> str:
    return f"{number} {thing}{'' if number == 1 else 's'}"


def _long(seconds: float) -> str:
    return _count(int(seconds + 0.5), "second")


def _seconds(clip: Clip) -> float:
    return clip["end_seconds"] - clip["start_seconds"]


def _number(clip: Clip) -> int:
    digits = re.match(r"[0-9]+", clip["clip_id"])
    return int(digits[0]) if digits else 0
