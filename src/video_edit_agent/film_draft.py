"""Turn a story, or the description alone, into the Clips of a film.

The AI chooses a story's Scenes. The rules here cut the Clips. Clips and Scenes are as they are
saved in edit.json and understanding.json.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterable
from typing import Any

from .moments import Ratings, Stretch, best_moments, best_window

NEW_CLIP_SECONDS = 8.0
SHORTEST_CLIP_SECONDS = 1.5
# When a project doesn't say how long its film should be.
USUAL_FILM_SECONDS = 75.0

_STOP_WORDS = frozenset(
    "the and for with from that this into your film video some few make want about then than "
    "over under while there their have keep more less".split()
)

Clip = dict[str, Any]
Scene = dict[str, Any]
# Where a story moved a Clip's start and end, by its id: {"from": [2, 9], "to": [4, 7]}.
Trims = dict[str, dict[str, list[float]]]


def _seconds_in(length: str) -> list[float]:
    """Return the numbers in a length such as "2–3 minutes", in seconds."""
    unit = 60 if "min" in length.lower() else 1
    return [float(number) * unit for number in re.findall(r"[0-9]+(?:\.[0-9]+)?", length)]


def longest_film(length: str) -> float:
    """Return the most seconds that a length such as "60–90 seconds" or "5+ minutes" allows."""
    seconds = _seconds_in(length)
    if not seconds or "+" in length:
        return math.inf
    return seconds[:2][-1]


def first_draft(scenes: list[Scene], description: str, length: str, ratings: Ratings) -> list[Clip]:
    """Cut the best moments of the Scenes that match the description best, in filming order.

    Scenes that couldn't be described are there too, but left out of the film.
    """
    chosen = _choose_scenes(
        [scene for scene in scenes if not scene.get("problem")], description, length, ratings
    )
    clips = []
    for scene in scenes:
        described = not scene.get("problem")
        whole = (scene["start_seconds"], scene["end_seconds"])
        for moment in chosen.get(scene["scene_id"], []) if described else [whole]:
            if moment[1] > moment[0]:
                clips.append(_new_clip(len(clips) + 1, scene, moment, included=described))
    return clips


def _choose_scenes(
    scenes: list[Scene], description: str, length: str, ratings: Ratings
) -> dict[str, list[Stretch]]:
    """Return the moments to use from each chosen Scene, by the Scene's id."""
    words = re.findall(r"[a-z0-9]+", description.lower())
    terms = {word for word in words if len(word) > 2 and word not in _STOP_WORDS}

    def score(scene: Scene) -> float:
        summary = (scene.get("summary") or "").lower()
        labels = [scene.get("story_function"), scene.get("dominant_mood")]
        details = " ".join(label for label in labels if label).lower()
        matches = sum(3 if term in summary else 1 if term in details else 0 for term in terms)
        seen = scene.get("observations") or []
        confidence = sum(picture.get("confidence") or 0 for picture in seen) / max(1, len(seen))
        return matches or confidence

    asked = _seconds_in(length)[:2]
    left = max(1.0, sum(asked) / len(asked) if asked else USUAL_FILM_SECONDS)
    chosen: dict[str, list[Stretch]] = {}
    for scene in sorted(scenes, key=score, reverse=True):  # Equal ones stay in filming order.
        if left <= 0.5:
            break
        start, end = scene["start_seconds"], scene["end_seconds"]
        if end <= start:
            continue
        measured = ratings.get(scene["source_video_path"])
        moments = best_moments(measured, start, end, min(end - start, left))
        chosen[scene["scene_id"]] = moments
        left -= sum(last - first for first, last in moments)
    return chosen


def _new_clip(number: int, scene: Scene, moment: Stretch, **choices: Any) -> Clip:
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
    length: str,
    trims: Trims,
    ratings: Ratings,
    scene_of: Callable[[Clip], Scene | None],
) -> tuple[list[Clip], Trims]:
    """Put a film's Clips in the order of a story's usable beats.

    A Scene that the film doesn't use yet gives its best moments. Within a beat, Clips are in
    filming order. Clips that the story leaves out go to
    the end, switched off, so that nothing is lost. Long Clips are shortened if the film would run
    over its length. Returns those trims too: give them back with the next story, so that it
    starts from the Clips as they were.
    """
    clips = [_undo_trim(clip, trims.get(clip["clip_id"])) for clip in clips]
    for clip in clips:
        # Analyzing the footage again can move the Scenes under a saved Clip.
        clip["scene_id"] = (scene_of(clip) or clip)["scene_id"]
    by_id = {scene["scene_id"]: scene for scene in scenes}
    filmed = {scene["scene_id"]: index for index, scene in enumerate(scenes)}
    in_beats = {scene_id for beat in beats for scene_id in beat["scene_ids"]}
    # A Clip can reach into another Scene. No moment is shown twice.
    shown = [clip for clip in clips if clip["scene_id"] in in_beats]
    number = max((_number(clip) for clip in clips), default=0)
    in_story: list[Clip] = []
    for index, beat in enumerate(beats):
        for scene_id in sorted(beat["scene_ids"], key=lambda scene_id: filmed[scene_id]):
            existing = [clip for clip in clips if clip["scene_id"] == scene_id]
            existing.sort(key=lambda clip: clip["start_seconds"])
            if existing:
                all_off = not any(clip["included"] for clip in existing)
                in_story += [
                    {**clip, "beat": index, "included": all_off or clip["included"]}
                    for clip in existing
                ]
            else:
                scene = by_id[scene_id]
                video = scene["source_video_path"]
                taken = [_times(clip) for clip in shown if clip["source_video_path"] == video]
                start, end = scene["start_seconds"], scene["end_seconds"]
                for moment in best_moments(
                    ratings.get(video), start, end, NEW_CLIP_SECONDS, taken=taken
                ):
                    number += 1
                    in_story.append(_new_clip(number, scene, moment, beat=index))
    used = {clip["clip_id"] for clip in in_story}
    left_out = [
        {**{name: value for name, value in clip.items() if name != "beat"}, "included": False}
        for clip in clips
        if clip["clip_id"] not in used
    ]
    fitted = _fit(in_story, longest_film(length), ratings)
    new_trims = {
        after["clip_id"]: {"from": list(_times(before)), "to": list(_times(after))}
        for before, after in zip(in_story, fitted, strict=True)
        if _times(before) != _times(after)
    }
    return fitted + left_out, new_trims


def _number(clip: Clip) -> int:
    digits = re.match(r"[0-9]+", clip["clip_id"])
    return int(digits[0]) if digits else 0


def _times(clip: Clip) -> Stretch:
    return clip["start_seconds"], clip["end_seconds"]


def _undo_trim(clip: Clip, trim: dict[str, list[float]] | None) -> Clip:
    """Return a Clip with the length it had, unless the person has trimmed it since."""
    if trim is None or list(_times(clip)) != trim["to"]:
        return dict(clip)
    start, end = trim["from"]
    return {**clip, "start_seconds": start, "end_seconds": end}


def _fit(clips: list[Clip], longest_seconds: float, ratings: Ratings) -> list[Clip]:
    """Shorten the longest Clips until the film fits, keeping the best part of each."""

    def length_of(clip: Clip) -> float:
        return clip["end_seconds"] - clip["start_seconds"]

    lengths = sorted(length_of(clip) for clip in clips if clip["included"])
    if sum(lengths) <= longest_seconds:
        return clips
    # Short Clips keep their length, and the rest share what is left equally.
    left = longest_seconds
    while lengths and lengths[0] <= left / len(lengths):
        left -= lengths.pop(0)
    if not lengths:
        return clips
    longest = max(SHORTEST_CLIP_SECONDS, left / len(lengths))
    fitted = []
    for clip in clips:
        if clip["included"] and length_of(clip) > longest:
            measured = ratings.get(clip["source_video_path"])
            start, end = best_window(measured, *_times(clip), longest)
            clip = {**clip, "start_seconds": start, "end_seconds": end}
        fitted.append(clip)
    return fitted
