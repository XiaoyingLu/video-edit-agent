"""Drafts have the pace that the description asks for, and come close to the target length."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_web_draft import VIDEO, Film, _clip, _lengths

from video_edit_agent import web_api
from video_edit_agent.editing.web_transitions import plan_transitions


@pytest.fixture
def film(tmp_path: Path, monkeypatch) -> Film:
    monkeypatch.setattr(web_api, "PROJECTS_DIR", tmp_path)
    return Film(TestClient(web_api.app, base_url="http://localhost"), tmp_path)


def _shown(edit: dict) -> list[dict]:
    return [clip for clip in edit["clips"] if clip["included"]]


def _film_seconds(edit: dict) -> float:
    """Return the length of the export, where Transitions overlap Clips."""
    clips = [
        (clip["end_seconds"] - clip["start_seconds"], clip["transition"]) for clip in _shown(edit)
    ]
    overlaps = [overlap for _, overlap in plan_transitions(clips)]
    return sum(seconds for seconds, _ in clips) - sum(overlaps)


def _beat_seconds(edit: dict) -> dict[int, float]:
    seconds: dict[int, float] = {}
    for clip in _shown(edit):
        length = clip["end_seconds"] - clip["start_seconds"]
        seconds[clip["beat"]] = seconds.get(clip["beat"], 0) + length
    return seconds


SLOW, MODERATE, FAST = (4, 8), (2.5, 5), (1, 3.5)


@pytest.mark.parametrize(
    ("description", "expected"),
    [
        ("", MODERATE),
        ("Our weekend at the lake", MODERATE),
        ("A fast film with lots of energy", FAST),
        ("Upbeat and snappy!", FAST),
        ("Fast-paced, with a calm ending", FAST),
        ("Calm and dreamy", SLOW),
        (
            "A relaxed, cinematic film of our trip. Let the landscapes breathe, with a few "
            "energetic moments.",
            SLOW,
        ),
        ("A slow pace, although the race was quick and energetic", SLOW),
        ("Not too fast please", MODERATE),
        ("It shouldn't be slow", MODERATE),
        ("Our fast car, and a slow lunch", MODERATE),
        ("Show the slow motion shots", MODERATE),
    ],
)
def test_the_description_sets_the_pace(film, description, expected) -> None:
    film.analyzed(30, 30, 30, 30)
    film.describe(brief=description, target_duration="40 seconds")
    shortest, longest = expected

    drafted = film.open()
    assert all(shortest <= length <= longest for length in _lengths(drafted))
    assert _film_seconds(drafted) == pytest.approx(40, abs=0.1)

    story = film.use(["s3", "s1"], ["s0"], ["s2"])
    lengths = [clip["end_seconds"] - clip["start_seconds"] for clip in _shown(story)]
    assert all(shortest <= length <= longest for length in lengths)
    # The overlaps of the dissolves are counted.
    assert _film_seconds(story) == pytest.approx(40, abs=0.1)


@pytest.mark.parametrize(("description", "enters"), [("", "Cross dissolve"), ("Fast film", "Cut")])
def test_later_beats_enter_with_a_dissolve_except_in_fast_films(film, description, enters) -> None:
    film.analyzed(20, 20, 20, 20)
    film.describe(brief=description, target_duration="60 seconds")
    assert {clip["transition"] for clip in film.open()["clips"]} == {"Cut"}

    clips = _shown(film.use(["s0", "s1"], ["s2"], ["s3"]))

    firsts = [
        index == 0 or clips[index - 1]["beat"] != clip["beat"] for index, clip in enumerate(clips)
    ]
    assert clips[0]["transition"] == "Cut"
    for clip, first in list(zip(clips, firsts, strict=True))[1:]:
        assert clip["transition"] == (enters if first else "Cut")


def test_one_long_beat_does_not_take_most_of_the_time(film) -> None:
    film.analyzed(*[20] * 10)
    film.describe(target_duration="60 seconds")

    cut = film.use([f"s{n}" for n in range(8)], ["s8"], ["s9"])

    seconds = _beat_seconds(cut)
    # A single Scene can fill its share, up to the space needed between its Clips.
    assert seconds[0] < 32
    assert min(seconds[1], seconds[2]) > 14
    assert _film_seconds(cut) == pytest.approx(60, abs=0.1)
    # Scenes of the story that there was no time for can still be switched on.
    assert {clip["scene_id"] for clip in cut["clips"]} == {f"s{n}" for n in range(10)}


def test_a_beat_with_little_footage_leaves_its_time_to_the_others(film) -> None:
    film.analyzed(2, 40, 40)
    film.describe(target_duration="40 seconds")
    cut = film.use(["s0"], ["s1"], ["s2"])
    assert _beat_seconds(cut)[0] == pytest.approx(2)
    assert _film_seconds(cut) == pytest.approx(40, abs=0.1)


def test_too_little_footage_makes_a_shorter_film_and_says_so(film) -> None:
    film.analyzed(4, 3, 3.7)
    film.describe(target_duration="60–90 seconds")

    drafted = film.open()
    assert _lengths(drafted) == [4, 3, 3.7]  # Everything once, at its own speed.
    assert drafted["short_of_footage"] == {"seconds": 11, "asked": "60–90 seconds"}

    cut = film.use(["s2"], ["s0", "s1"])
    assert cut["short_of_footage"] == {"seconds": 10, "asked": "60–90 seconds"}  # One dissolve.

    film.describe(target_duration="10 seconds")
    assert film.use(["s2"], ["s0", "s1"])["short_of_footage"] is None


def test_clips_of_one_scene_are_apart_and_repeat_nothing(film) -> None:
    film.analyzed(60)
    film.describe(target_duration="30 seconds")
    clips = film.open()["clips"]
    assert len(clips) > 4
    gaps = [
        later["start_seconds"] - earlier["end_seconds"]
        for earlier, later in zip(clips, clips[1:], strict=False)
    ]
    # Otherwise a Cut inside a Scene looks like a fault.
    assert min(gaps) >= 2 - 1e-6


def test_clips_that_a_person_changed_stay_as_they_are(film) -> None:
    film.analyzed(20, 20, 20)
    film.describe(target_duration="60 seconds")
    drafted = film.open()
    mine = {**drafted["clips"][0], "end_seconds": drafted["clips"][0]["end_seconds"] - 0.4}
    wiped = next(clip for clip in drafted["clips"] if clip["scene_id"] == "s1")
    wiped["transition"] = "Wipe"
    film.save([mine, *drafted["clips"][1:]])
    film.describe(brief="A slow film")

    cut = film.use(["s2"], ["s1"], ["s0"])

    by_id = {clip["clip_id"]: clip for clip in _shown(cut)}
    assert (by_id["1"]["start_seconds"], by_id["1"]["end_seconds"]) == (
        mine["start_seconds"],
        mine["end_seconds"],
    )
    assert by_id[wiped["clip_id"]]["transition"] == "Wipe"
    # The app's own Clips get the new pace.
    lengths = [
        clip["end_seconds"] - clip["start_seconds"]
        for clip in _shown(cut)
        if clip["scene_id"] == "s2"
    ]
    assert all(4 <= length <= 8 for length in lengths)


def test_a_dissolve_given_by_a_story_goes_when_the_clip_no_longer_starts_a_beat(film) -> None:
    film.analyzed(20, 20, 20)
    film.save([_clip("1", 0, 0, 5), _clip("2", 1, 20, 25), _clip("3", 2, 40, 45)])
    first = film.use(["s1"], ["s0", "s2"])
    assert [clip["transition"] for clip in first["clips"]] == ["Cut", "Cross dissolve", "Cut"]
    second = film.use(["s1", "s0"], ["s2"])
    assert [(clip["clip_id"], clip["transition"]) for clip in second["clips"]] == [
        ("1", "Cut"),
        ("2", "Cut"),
        ("3", "Cross dissolve"),
    ]


def test_going_back_and_using_a_story_again_cuts_it_the_same_way(film) -> None:
    film.analyzed(20, 20, 20)
    film.describe(target_duration="30 seconds")
    film.open()
    first = film.use(["s2"], ["s0"], ["s1"])
    previous = first["previous"]
    now = {"clips": first["clips"], "story": first["story"]}
    film.save(previous["clips"], story=previous["story"], previous=now)

    again = film.use(["s2"], ["s0"], ["s1"])

    assert [(c["start_seconds"], c["end_seconds"]) for c in _shown(again)] == [
        (c["start_seconds"], c["end_seconds"]) for c in _shown(first)
    ]


def test_a_film_from_an_earlier_editor_gets_the_pace_too(film) -> None:
    """It used whole Scenes, and nothing said who cut them."""
    film.analyzed(24, 9, 30)
    whole = [_clip("1", 0, 0, 24), _clip("2", 1, 24, 33), _clip("3", 2, 33, 63)]
    web_api.write_json_atomic(
        film.root / "edit.json",
        {"format_version": 1, "revision": 2, "shape": "9:16", "clips": whole},
    )
    film.describe(target_duration="30 seconds")
    cut = film.use(["s0"], ["s1"], ["s2"])
    assert max(_lengths(cut)) <= 5
    assert _film_seconds(cut) == pytest.approx(30, abs=0.1)
    assert {clip["source_video_path"] for clip in cut["clips"]} == {VIDEO}
