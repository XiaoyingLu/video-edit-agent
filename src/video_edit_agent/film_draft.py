"""Turn a story, or the description alone, into the Clips of a film.

The AI chooses a story's Scenes. The rules here cut the Clips. Clips and Scenes are as they are
saved in edit.json and understanding.json.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from typing import Any

from .editing.web_transitions import TRANSITION_SECONDS, plan_transitions
from .film_pace import (
    Footage,
    Pace,
    least_seconds_asked,
    pace_of,
    seconds_asked,
    share,
)
from .moments import Ratings, Stretch, good_parts

_STOP_WORDS = frozenset(
    "the and for with from that this into your film video some few make want about then than "
    "over under while there their have keep more less".split()
)

Clip = dict[str, Any]
Scene = dict[str, Any]
# A piece of footage that a draft cut: its video, start and end. The person has not changed a Clip
# that still shows it.
Cut = tuple[str, float, float]
# How the first Clip of a later Story beat enters.
GIVEN_TRANSITION = "Cross dissolve"


def first_draft(scenes: list[Scene], description: str, length: str, ratings: Ratings) -> list[Clip]:
    """Cut the best moments of the Scenes that match the description best, in filming order.

    Scenes that couldn't be described are there too, but left out of the film. Those that nobody
    tried to describe can be in it.
    """
    usable = [scene for scene in scenes if not _failed(scene)]
    pace, left = pace_of(description), seconds_asked(length)
    chosen: dict[str, list[Stretch]] = {}
    # The Scenes that match come first. The others only fill the time that is left.
    for group in _by_match(usable, description):
        footage = _footage(group, ratings, pace)
        if group and left >= (pace.shortest if chosen else 0):
            chosen |= footage.cut(left)
            left = seconds_asked(length) - sum(
                end - start for moments in chosen.values() for start, end in moments
            )
    clips = []
    for scene in scenes:
        problem = _failed(scene)
        whole = (scene["start_seconds"], scene["end_seconds"])
        for moment in [whole] if problem else chosen.get(scene["scene_id"], []):
            if moment[1] > moment[0]:
                clips.append(new_clip(len(clips) + 1, scene, moment, included=not problem))
    return clips


def _failed(scene: Scene) -> bool:
    """Whether the AI tried to describe the Scene and couldn't."""
    return bool(scene.get("problem")) and not scene.get("skipped")


def _by_match(scenes: list[Scene], description: str) -> tuple[list[Scene], list[Scene]]:
    """Split the Scenes into those that match the description and the others, best first."""
    words = re.findall(r"[a-z0-9]+", description.lower())
    terms = {word for word in words if len(word) > 2 and word not in _STOP_WORDS}

    def matches(scene: Scene) -> int:
        summary = (scene.get("summary") or "").lower()
        labels = [scene.get("story_function"), scene.get("dominant_mood")]
        details = " ".join(label for label in labels if label).lower()
        return sum(3 if term in summary else 1 if term in details else 0 for term in terms)

    def confidence(scene: Scene) -> float:
        seen = scene.get("observations") or []
        return sum(picture.get("confidence") or 0 for picture in seen) / max(1, len(seen))

    # Equal ones stay in filming order.
    return (
        sorted(filter(matches, scenes), key=matches, reverse=True),
        sorted((scene for scene in scenes if not matches(scene)), key=confidence, reverse=True),
    )


def _footage(
    scenes: Iterable[Scene], ratings: Ratings, pace: Pace, shown: Iterable[Clip] = ()
) -> Footage:
    """Return what Scenes can give to a draft, without the moments that Clips already show."""
    taken: dict[str, list[Stretch]] = {}
    for clip in shown:
        taken.setdefault(clip["source_video_path"], []).append(_times(clip))
    found = []
    for scene in scenes:
        start, end = scene["start_seconds"], scene["end_seconds"]
        if end > start:
            video = scene["source_video_path"]
            parts = good_parts(ratings.get(video), start, end, taken.get(video, ()))
            found.append((scene["scene_id"], ratings.get(video), parts))
    return Footage(found, pace)


def cut_footage(
    scenes: list[Scene], ratings: Ratings, pace: Pace, seconds: float, shown: Iterable[Clip]
) -> dict[str, list[Stretch]]:
    """Return the best moments of the Scenes that fill this time, without any already shown."""
    return _footage(scenes, ratings, pace, shown).cut(seconds)


def film_seconds(clips: Iterable[Clip]) -> float:
    """Return how long a film is. Transitions overlap Clips, so they shorten it."""
    included = [(_seconds(clip), clip["transition"]) for clip in clips if clip["included"]]
    overlaps = [overlap for _, overlap in plan_transitions(included)]
    return sum(seconds for seconds, _ in included) - sum(overlaps)


def short_of_footage(clips: list[Clip], length: str) -> dict[str, Any] | None:
    """Say how long a draft is, if there wasn't enough footage for the length asked for."""
    seconds = int(film_seconds(clips) + 0.5)  # As the page rounds it.
    return {"seconds": seconds, "asked": length} if seconds < least_seconds_asked(length) else None


def cut_of(clip: Clip) -> Cut:
    return clip["source_video_path"], clip["start_seconds"], clip["end_seconds"]


def new_clip(number: int, scene: Scene, moment: Stretch, **choices: Any) -> Clip:
    return {
        "clip_id": str(number),
        "scene_id": scene["scene_id"],
        "source_video_path": scene["source_video_path"],
        "start_seconds": moment[0],
        "end_seconds": moment[1],
        "included": True,
        "transition": "Cut",
        **choices,
    }


def usable_beats(beats: Iterable[dict], scenes: list[Scene]) -> list[dict]:
    """Drop repeated and invented Scenes, those without a description, and beats left empty."""
    unused = {scene["scene_id"] for scene in scenes if not scene.get("problem")}
    usable = []
    for beat in beats:
        scene_ids = []
        for scene_id in beat["scene_ids"]:
            if scene_id in unused:
                unused.remove(scene_id)
                scene_ids.append(scene_id)
        if scene_ids:
            usable.append({**beat, "scene_ids": scene_ids})
    return usable


def cut_story(
    clips: list[Clip],
    scenes: list[Scene],
    beats: list[dict],
    *,
    description: str,
    length: str,
    own_cuts: set[Cut],
    ratings: Ratings,
    scene_of: Callable[[Clip], Scene | None],
) -> list[Clip]:
    """Cut a film from a story's usable beats, at the pace and length asked for.

    Clips that the person changed stay as they are. The others, whose footage is in own_cuts, are
    cut again. The beats share the time, and within a beat, Clips are in filming order. What the
    story leaves out goes to the end, switched off, so that nothing is lost. In a first film, that
    is every other Scene.
    """
    pace = pace_of(description)
    by_id = {scene["scene_id"]: scene for scene in scenes}
    filmed = {scene["scene_id"]: index for index, scene in enumerate(scenes)}
    existing: dict[str, list[Clip]] = {}
    for clip in _without_given_dissolves(clips):
        # Analyzing the footage again can move the Scenes under a saved Clip.
        clip["scene_id"] = (scene_of(clip) or clip)["scene_id"]
        existing.setdefault(clip["scene_id"], []).append(clip)
    changed = {
        scene_id
        for scene_id, group in existing.items()
        if len({clip["included"] for clip in group}) > 1
        or any(cut_of(clip) not in own_cuts or clip["transition"] != "Cut" for clip in group)
    }

    kept: list[list[Clip]] = []
    for beat in beats:
        groups = [existing[scene_id] for scene_id in beat["scene_ids"] if scene_id in changed]
        kept.append(
            [
                {**clip, "included": clip["included"] or not any(c["included"] for c in group)}
                for group in groups
                for clip in group
            ]
        )
    # A Clip can reach into another Scene. No moment is shown twice.
    shown = [clip for part in kept for clip in part]
    free = [
        [by_id[scene_id] for scene_id in beat["scene_ids"] if scene_id not in changed]
        for beat in beats
    ]
    footage = [_footage(part, ratings, pace, shown) for part in free]
    used = [sum(_seconds(clip) for clip in part if clip["included"]) for part in kept]
    overlaps = TRANSITION_SECONDS * (len(beats) - 1) if pace.dissolves else 0
    times = share(
        seconds_asked(length) + overlaps,
        [(least, least + part.most_seconds()) for least, part in zip(used, footage, strict=True)],
    )

    number = max((_number(clip) for group in existing.values() for clip in group), default=0)
    film: list[Clip] = []
    unused: list[Clip] = []

    def keep_unused(scene: Scene) -> None:
        """Add a Clip that the person can still switch on."""
        nonlocal number
        spare = _footage([scene], ratings, pace, shown).cut(pace.usual)
        for moment in spare.get(scene["scene_id"], [])[:1]:
            number += 1
            unused.append(new_clip(number, scene, moment, included=False))

    for index, part in enumerate(kept):
        left = times[index] - used[index]
        cuts = footage[index].cut(left) if left >= pace.shortest or not part else {}
        for scene in free[index]:
            moments = cuts.get(scene["scene_id"], [])
            earlier = existing.get(scene["scene_id"], [])
            if not moments and not earlier:
                keep_unused(scene)
            for place, moment in enumerate(moments):
                clip = new_clip(number + 1, scene, moment)
                if place < len(earlier):
                    clip["clip_id"] = earlier[place]["clip_id"]
                else:
                    number += 1
                part.append(clip)
        part.sort(key=lambda clip: (filmed[clip["scene_id"]], clip["start_seconds"]))
        first = next((clip for clip in part if clip["included"]), None)
        if first and first["transition"] == "Cut" and pace.dissolves and film:
            first["transition"] = GIVEN_TRANSITION
        film += [{**clip, "beat": index} for clip in part]
    if not clips:
        in_story = {scene_id for beat in beats for scene_id in beat["scene_ids"]}
        for scene in scenes:
            if scene["scene_id"] not in in_story:
                keep_unused(scene)
    in_film = {clip["clip_id"] for clip in film}
    left_out = [
        {**{name: value for name, value in clip.items() if name != "beat"}, "included": False}
        for scene_id, group in existing.items()
        if not any(clip["clip_id"] in in_film for clip in group)
        for clip in group
    ]
    return film + left_out + unused


def _without_given_dissolves(clips: list[Clip]) -> list[Clip]:
    """Take back the dissolves that an earlier draft gave to the first Clips of its beats."""
    result = []
    last_beat = None
    for clip in clips:
        clip = dict(clip)
        if clip["included"]:
            begins_beat = clip.get("beat") is not None and clip["beat"] != last_beat
            if begins_beat and clip["transition"] == GIVEN_TRANSITION:
                clip["transition"] = "Cut"
            last_beat = clip.get("beat")
        result.append(clip)
    return result


def _number(clip: Clip) -> int:
    digits = re.match(r"[0-9]+", clip["clip_id"])
    return int(digits[0]) if digits else 0


def _seconds(clip: Clip) -> float:
    return clip["end_seconds"] - clip["start_seconds"]


def _times(clip: Clip) -> Stretch:
    return clip["start_seconds"], clip["end_seconds"]
