"""The server turns a story, or the description alone, into the film's Clips."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from video_edit_agent import web_api

VIDEO = "source/trip.mp4"


class Film:
    """An analyzed project whose Scenes the test decides."""

    def __init__(self, client: TestClient, projects: Path) -> None:
        self.client = client
        project_id = client.post("/api/projects", json={"name": "Trip"}).json()["id"]
        self.url, self.root = f"/api/projects/{project_id}", projects / project_id
        (self.root / "source" / "trip.mp4").write_bytes(b"video")

    def analyzed(self, *lengths: float, **changes: dict) -> None:
        """Pretend that an analysis found Scenes of these lengths, one after the other."""
        scenes, start = [], 0.0
        for index, length in enumerate(lengths):
            scene = {
                "scene_id": f"s{index}",
                "source_video_path": VIDEO,
                "start_seconds": start,
                "end_seconds": start + length,
                "summary": f"Scene {index}",
            }
            scenes.append({**scene, **changes.get(f"s{index}", {})})
            start += length
        path = self.root / ".video-agent" / "understanding.json"
        web_api.write_json_atomic(path, {"scenes": scenes})
        web_api._update_project(self.root, lambda saved: saved.update(analysis_status="completed"))

    def describe(self, **details: str) -> None:
        assert self.client.patch(self.url, json=details).status_code == 200

    def open(self) -> dict:
        assert self.client.post(f"{self.url}/open").status_code == 200
        return self.edit()

    def edit(self) -> dict:
        return self.client.get(f"{self.url}/edit").json()

    def save(self, clips: list[dict], **choices) -> dict:
        edit = {"revision": self.edit()["revision"], "shape": "16:9", "clips": clips, **choices}
        saved = self.client.put(f"{self.url}/edit", json=edit)
        assert saved.status_code == 200, saved.text
        return saved.json()

    def ask(self, *beats: list[str], revision: int | None = None):
        """Ask for a film cut from a story with these Scenes in its beats."""
        story = {
            "title": "Nap",
            "idea": "A nap.",
            "beats": [
                {"name": f"Part {index}", "line": f"Line {index}.", "scene_ids": scene_ids}
                for index, scene_ids in enumerate(beats)
            ],
        }
        revision = self.edit()["revision"] if revision is None else revision
        return self.client.post(f"{self.url}/draft", json={"revision": revision, "story": story})

    def use(self, *beats: list[str]) -> dict:
        answer = self.ask(*beats)
        assert answer.status_code == 200, answer.text
        assert answer.json() == self.edit()
        return answer.json()


@pytest.fixture
def film(tmp_path: Path, monkeypatch) -> Film:
    monkeypatch.setattr(web_api, "PROJECTS_DIR", tmp_path)
    return Film(TestClient(web_api.app, base_url="http://localhost"), tmp_path)


def _clip(clip_id: str, scene: int, start: float, end: float, **choices) -> dict:
    return {
        "clip_id": clip_id,
        "scene_id": f"s{scene}",
        "source_video_path": VIDEO,
        "start_seconds": start,
        "end_seconds": end,
        "included": True,
        "transition": "Cut",
        **choices,
    }


def _outline(edit: dict) -> list[tuple]:
    return [
        (clip["clip_id"], clip["scene_id"], clip.get("beat"), clip["included"])
        for clip in edit["clips"]
    ]


def _lengths(edit: dict) -> list[float]:
    return [round(clip["end_seconds"] - clip["start_seconds"], 3) for clip in edit["clips"]]


# The first draft


def test_the_first_draft_has_the_scenes_in_filming_order_and_is_saved(film) -> None:
    film.analyzed(10, 10, 10)

    opened = film.open()

    assert opened["clips"] == [_clip("1", 0, 0, 10), _clip("2", 1, 10, 20), _clip("3", 2, 20, 30)]
    assert (opened["revision"], opened["story"], opened["previous"]) == (1, None, None)
    assert json.loads((film.root / "edit.json").read_text(encoding="utf-8")) == opened


def test_a_short_first_draft_takes_the_scenes_that_match_the_description(film) -> None:
    summaries = {f"s{n}": {"summary": text} for n, text in enumerate(["city", "lake", "lake view"])}
    film.analyzed(10, 10, 10, **summaries)
    film.describe(brief="The lake and its view", target_duration="15 seconds")

    # "s2" matches two words, so it goes first and is used whole.
    assert film.open()["clips"] == [_clip("1", 1, 10, 15), _clip("2", 2, 20, 30)]


@pytest.mark.parametrize(
    ("asked", "seconds"),
    [("60–90 seconds", 75), ("2–3 minutes", 150), ("5+ minutes", 300), ("Any", 75)],
)
def test_the_first_draft_is_as_long_as_asked(film, asked, seconds) -> None:
    film.analyzed(1000)
    film.describe(target_duration=asked)
    assert _lengths(film.open()) == [seconds]


def test_the_first_draft_is_made_once(film) -> None:
    film.analyzed(10, 10, 10)
    drafted = film.open()
    film.describe(brief="Scene 2", target_duration="5 seconds")
    film.analyzed(4, 4)
    assert film.open() == drafted


def test_a_scene_without_a_description_waits_outside_the_first_draft(film) -> None:
    film.analyzed(10, 10, 10, s1={"summary": "", "problem": "No answer."})
    assert _outline(film.open()) == [
        ("1", "s0", None, True),
        ("2", "s1", None, False),
        ("3", "s2", None, True),
    ]


@pytest.mark.parametrize("saved_by", ["this editor", "an earlier editor"])
def test_a_saved_film_is_kept_exactly(film, saved_by) -> None:
    film.analyzed(10, 10, 10)
    clips = [_clip("7", 2, 21, 23, transition="Wipe"), _clip("2", 0, 0, 4, included=False)]
    if saved_by == "this editor":
        film.save(clips)
    else:
        path = film.root / ".video-agent" / "edit-decisions.json"
        web_api.write_json_atomic(path, {"clips": clips})
    before = film.edit()
    assert film.open() == before
    assert before["clips"] == clips


def test_a_film_from_a_newer_editor_still_opens_and_is_not_changed(film) -> None:
    film.analyzed(10)
    path = film.root / "edit.json"
    path.write_text(json.dumps({"format_version": 99}))
    assert film.client.post(f"{film.url}/open").status_code == 200
    assert json.loads(path.read_text()) == {"format_version": 99}


def test_a_project_that_is_not_analyzed_gets_no_draft(film) -> None:
    assert (film.open()["clips"], film.edit()["revision"]) == ([], 0)


def test_a_shape_chosen_while_the_first_draft_was_made_is_kept_with_it(film) -> None:
    film.client.put(f"{film.url}/edit", json={"revision": 0, "shape": "1:1"})
    film.analyzed(10, 10)
    drafted = film.open()
    assert (drafted["revision"], drafted["shape"], len(drafted["clips"])) == (2, "1:1", 2)

    # The page doesn't know about the draft yet.
    late = film.client.put(f"{film.url}/edit", json={"revision": 1, "shape": "9:16"})

    assert late.status_code == 200
    saved = film.edit()
    assert (saved["revision"], saved["shape"], saved["clips"]) == (3, "9:16", drafted["clips"])
    # Now the person has changed the film, so an older page can't.
    stale = film.client.put(f"{film.url}/edit", json={"revision": 2, "shape": "16:9"})
    assert stale.status_code == 412


def test_a_page_that_does_not_know_the_first_draft_cannot_replace_its_clips(film) -> None:
    film.analyzed(10, 10)
    drafted = film.open()
    edit = {"revision": 0, "shape": "16:9", "clips": [_clip("1", 0, 0, 1)]}
    assert film.client.put(f"{film.url}/edit", json=edit).status_code == 412
    assert film.edit() == drafted


# A film from a story


def test_a_story_orders_the_clips_and_leaves_out_the_others(film) -> None:
    film.analyzed(20, 20, 20)
    clips = [_clip("1", 0, 0, 5), _clip("2", 1, 20, 25), _clip("3", 2, 40, 45)]
    film.save(clips)

    cut = film.use(["s2"], ["s0"])

    assert _outline(cut) == [("3", "s2", 0, True), ("1", "s0", 1, True), ("2", "s1", None, False)]
    assert cut["story"] == {
        "title": "Nap",
        "idea": "A nap.",
        "beats": [{"name": "Part 0", "line": "Line 0."}, {"name": "Part 1", "line": "Line 1."}],
    }
    assert cut["previous"] == {"clips": clips, "story": None}


def test_a_split_clip_stays_together_and_its_switched_off_half_stays_off(film) -> None:
    film.analyzed(20, 20)
    film.save([_clip("1", 0, 0, 5), _clip("2", 1, 20, 25), _clip("3", 0, 5, 9, included=False)])
    cut = film.use(["s1"], ["s0"])
    assert _outline(cut) == [("2", "s1", 0, True), ("1", "s0", 1, True), ("3", "s0", 1, False)]
    assert _lengths(cut) == [5, 5, 4]


def test_a_scene_that_was_switched_off_or_unused_comes_back(film) -> None:
    film.analyzed(20, 20, 20, 20)
    film.save([_clip("4", 0, 0, 5, included=False)])
    cut = film.use(["s0", "s3"])
    assert _outline(cut) == [("4", "s0", 0, True), ("5", "s3", 0, True)]
    assert (cut["clips"][1]["start_seconds"], cut["clips"][1]["end_seconds"]) == (60, 68)


def test_clips_belong_to_the_scene_they_show_now(film) -> None:
    film.analyzed(20, 20)
    film.save([_clip("1", 0, 0, 5), _clip("2", 1, 20, 25)])
    film.analyzed(10, 10, 20)  # Analyzing again moved the Scenes, so "2" is in "s2".
    assert _outline(film.use(["s2"])) == [("2", "s2", 0, True), ("1", "s0", None, False)]


def test_repeated_and_invented_scenes_and_empty_beats_are_removed(film) -> None:
    film.analyzed(5, 5, 5, s1={"summary": "", "problem": "No answer."})
    film.open()

    cut = film.use(["invented"], ["s2", "s2"], ["s1"], [], ["s2", "s0"])

    assert _outline(cut) == [("3", "s2", 0, True), ("1", "s0", 1, True), ("2", "s1", None, False)]
    assert [beat["name"] for beat in cut["story"]["beats"]] == ["Part 1", "Part 4"]


def test_a_film_that_is_too_long_has_its_longest_clips_shortened_around_their_middle(film) -> None:
    film.analyzed(30, 4, 20)
    film.save([_clip("1", 0, 0, 30), _clip("2", 1, 30, 34), _clip("3", 2, 34, 54)])
    film.describe(target_duration="24 seconds")

    cut = film.use(["s0"], ["s1"], ["s2"])

    assert _lengths(cut) == [10, 4, 10]
    assert (cut["clips"][0]["start_seconds"], cut["clips"][0]["end_seconds"]) == (10, 20)

    # Another story starts from the Clips as they were, except those trimmed since.
    trimmed = [{**cut["clips"][0], "end_seconds": 15}, *cut["clips"][1:]]
    film.save(trimmed, story=cut["story"], previous=cut["previous"])
    film.describe(target_duration="60 seconds")
    assert _lengths(film.use(["s0"], ["s1"], ["s2"])) == [5, 4, 20]


def test_clips_are_never_shorter_than_a_second_and_a_half(film) -> None:
    film.analyzed(9, 9, 1)
    film.open()
    film.describe(target_duration="2 seconds")
    assert _lengths(film.use(["s0"], ["s1"], ["s2"])) == [1.5, 1.5, 1]


def test_going_back_returns_to_the_film_as_it_was_edited(film) -> None:
    film.analyzed(20, 20)
    film.save([_clip("1", 0, 0, 5), _clip("2", 1, 20, 25)])
    first = film.use(["s1"], ["s0"])
    edited = [{**first["clips"][0], "end_seconds": 23}, first["clips"][1]]
    story = {**first["story"], "title": "Mine"}
    film.save(edited, story=story, previous=first["previous"])

    second = film.use(["s0"])

    assert second["previous"] == {"clips": edited, "story": story}


def test_a_draft_that_fails_changes_nothing(film) -> None:
    film.analyzed(20, 20)
    old = film.save([_clip("1", 0, 0, 5), _clip("2", 1, 20, 25)])
    film.save(old["clips"], shape="1:1")
    saved = (film.root / "edit.json").read_bytes()

    # A page that hasn't seen the latest film can't replace it.
    stale = film.ask(["s0"], revision=old["revision"])
    assert (stale.status_code, "Reload" in stale.json()["detail"]) == (412, True)
    # None of the story's Scenes are left.
    gone = film.ask(["gone"])
    assert (gone.status_code, "another story" in gone.json()["detail"]) == (409, True)
    # A video is missing.
    (film.root / "source" / "trip.mp4").rename(film.root / "away.mp4")
    missing = film.ask(["s0"])
    assert (missing.status_code, "trip.mp4 is missing" in missing.json()["detail"]) == (400, True)

    assert (film.root / "edit.json").read_bytes() == saved


def test_a_story_needs_analyzed_footage(film) -> None:
    assert film.ask(["s0"]).status_code == 409
    assert film.edit()["clips"] == []
