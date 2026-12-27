"""The browser saves the film as an Edit, which an out-of-date tab can't overwrite."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from video_edit_agent import web_api


@pytest.fixture
def project(tmp_path: Path, monkeypatch) -> tuple[TestClient, str, Path]:
    """A vertical project with one analyzed video that has two Scenes."""
    monkeypatch.setattr(web_api, "PROJECTS_DIR", tmp_path)
    client = TestClient(web_api.app, base_url="http://localhost")
    details = {"name": "Trip", "format": "9:16 · Reels / TikTok"}
    project_id = client.post("/api/projects", json=details).json()["id"]
    root = tmp_path / project_id
    (root / "source" / "trip.mp4").write_bytes(b"video")
    scenes = [
        {
            "scene_id": f"scene-{number}",
            "source_video_path": "source/trip.mp4",
            "start_seconds": number * 10,
            "end_seconds": number * 10 + 10,
        }
        for number in range(2)
    ]
    web_api.write_json_atomic(root / ".video-agent" / "understanding.json", {"scenes": scenes})
    return client, f"/api/projects/{project_id}", root


def _clip(clip_id: str, scene: int, start: float, end: float, **choices) -> dict:
    return {
        "clip_id": clip_id,
        "scene_id": f"scene-{scene}",
        "source_video_path": "source/trip.mp4",
        "start_seconds": start,
        "end_seconds": end,
        "included": True,
        "transition": "Cut",
        **choices,
    }


def test_a_saved_edit_is_the_same_when_opened_again(project) -> None:
    client, url, root = project
    clips = [
        _clip("2", 1, 12, 15.5, transition="Wipe", beat=1),
        _clip("1", 0, 0, 4, included=False),
    ]

    saved = client.put(f"{url}/edit", json={"revision": 0, "shape": "1:1", "clips": clips})

    assert saved.status_code == 200
    assert saved.json()["revision"] == 1
    opened = client.get(f"{url}/edit").json()
    assert (opened["revision"], opened["shape"], opened["clips"]) == (1, "1:1", clips)
    assert json.loads((root / "edit.json").read_text(encoding="utf-8")) == opened


def test_a_save_from_an_out_of_date_tab_is_refused(project) -> None:
    client, url, root = project
    first = {"revision": 0, "shape": "16:9", "clips": [_clip("1", 0, 0, 4)]}
    client.put(f"{url}/edit", json=first)
    client.put(f"{url}/edit", json={**first, "revision": 1, "shape": "1:1"})
    saved = (root / "edit.json").read_bytes()

    # One tab opened the project before anything was saved, and the other after the first save.
    for revision in (0, 1):
        stale = client.put(f"{url}/edit", json={**first, "revision": revision, "shape": "9:16"})
        assert stale.status_code == 412
        assert "Reload" in stale.json()["detail"]
    assert (root / "edit.json").read_bytes() == saved


STORY = {"title": "Nap", "idea": "A nap.", "beats": [{"name": "Start", "line": "Once."}]}


def test_the_story_and_the_film_before_it_are_saved_with_the_clips(project) -> None:
    client, url, _root = project
    before = {"clips": [_clip("1", 0, 0, 4)], "story": None}
    with_story = {"clips": [_clip("1", 0, 1, 3, beat=0)], "story": STORY}
    first = {"revision": 0, "shape": "16:9", **with_story, "previous": before}
    assert client.put(f"{url}/edit", json=first).status_code == 200
    opened = client.get(f"{url}/edit").json()
    assert (opened["story"], opened["previous"]) == (STORY, before)

    # Going back swaps the two films.
    swapped = {"revision": 1, "shape": "16:9", **before, "previous": with_story}
    assert client.put(f"{url}/edit", json=swapped).status_code == 200
    opened = client.get(f"{url}/edit").json()
    assert (opened["clips"], opened["story"]) == (before["clips"], None)
    assert opened["previous"] == with_story


def test_an_out_of_date_tab_cannot_replace_the_story(project) -> None:
    client, url, root = project
    film = {"shape": "16:9", "clips": [_clip("1", 0, 0, 4, beat=0)]}
    client.put(f"{url}/edit", json={**film, "revision": 0, "story": STORY})
    client.put(f"{url}/edit", json={**film, "revision": 1, "story": {**STORY, "title": "Mine"}})
    saved = (root / "edit.json").read_bytes()

    for story in (None, {**STORY, "title": "Stale"}):
        stale = client.put(f"{url}/edit", json={**film, "revision": 1, "story": story})
        assert stale.status_code == 412
    assert (root / "edit.json").read_bytes() == saved


def test_a_save_that_does_not_mention_the_story_keeps_it(project) -> None:
    client, url, _root = project
    film = {"shape": "16:9", "clips": [_clip("1", 0, 0, 4, beat=0)]}
    previous = {"clips": film["clips"], "story": None}
    client.put(f"{url}/edit", json={**film, "revision": 0, "story": STORY, "previous": previous})

    # A tab that has been open since an update sends only what it knows.
    client.put(f"{url}/edit", json={**film, "revision": 1, "shape": "1:1"})

    opened = client.get(f"{url}/edit").json()
    assert (opened["shape"], opened["story"], opened["previous"]) == ("1:1", STORY, previous)


def test_a_film_can_be_saved_when_the_one_before_it_lost_its_video(project) -> None:
    client, url, _root = project
    gone = {"clips": [_clip("1", 0, 0, 4, source_video_path="source/gone.mp4")], "story": None}
    film = {"revision": 0, "shape": "16:9", "clips": [_clip("1", 0, 0, 4)], "previous": gone}
    assert client.put(f"{url}/edit", json=film).status_code == 200


@pytest.mark.parametrize("saved_film", [True, False], ids=["edit.json", "edit-decisions.json"])
def test_a_story_saved_by_the_earlier_editor_opens_with_its_film(project, saved_film) -> None:
    client, url, root = project
    clips = [_clip("1", 0, 0, 4, beat=0)]
    old_film = {"format_version": 1, "revision": 3, "shape": "1:1", "clips": clips}
    old_story = root / ".video-agent" / "story-accepted.json"
    if saved_film:
        web_api.write_json_atomic(root / "edit.json", old_film)
    else:
        web_api.write_json_atomic(root / ".video-agent" / "edit-decisions.json", {"clips": clips})
    web_api.write_json_atomic(old_story, STORY)
    before = old_story.read_bytes()

    opened = client.get(f"{url}/edit").json()
    assert (opened["clips"], opened["story"], opened["previous"]) == (clips, STORY, None)

    # Once the film is saved, the old file no longer counts.
    film = {"revision": opened["revision"], "shape": "1:1", "clips": clips, "story": None}
    client.put(f"{url}/edit", json=film)
    assert client.get(f"{url}/edit").json()["story"] is None
    assert old_story.read_bytes() == before
    # The earlier editor refuses any format above 1.
    assert json.loads((root / "edit.json").read_text(encoding="utf-8"))["format_version"] == 2


def test_an_edit_from_a_newer_editor_is_never_changed(project) -> None:
    client, url, root = project
    # A newer editor may store Clips in a way this one can't read.
    web_api.write_json_atomic(root / "edit.json", {"format_version": 99, "reels": []})
    saved = (root / "edit.json").read_bytes()

    edit = {"revision": 0, "shape": "16:9", "clips": [_clip("1", 0, 0, 4)]}
    for response in (
        client.get(f"{url}/edit"),
        client.put(f"{url}/edit", json=edit),
        client.post(f"{url}/export", json={"revision": 0}),
    ):
        assert response.status_code == 412
        assert "newer version of the editor" in response.json()["detail"]
    assert (root / "edit.json").read_bytes() == saved


def test_an_older_project_opens_and_keeps_its_old_file(project) -> None:
    client, url, root = project
    old_file = root / ".video-agent" / "edit-decisions.json"
    clips = [_clip("2", 1, 12, 15), _clip("1", 0, 0, 4, included=False)]
    web_api.write_json_atomic(old_file, {"clips": clips})
    before = {path: path.read_bytes() for path in (old_file, root / "project.json")}

    opened = client.get(f"{url}/edit").json()

    assert (opened["revision"], opened["shape"], opened["clips"]) == (0, "9:16", clips)
    # Opening saves nothing.
    assert not (root / "edit.json").exists()
    assert {path: path.read_bytes() for path in before} == before

    edit = {"revision": 0, "shape": "9:16", "clips": clips[:1]}
    assert client.put(f"{url}/edit", json=edit).status_code == 200
    assert client.get(f"{url}/edit").json()["clips"] == clips[:1]
    assert old_file.read_bytes() == before[old_file]


def test_a_project_without_a_saved_film_has_only_its_shape(project) -> None:
    client, url, root = project
    opened = client.get(f"{url}/edit").json()
    assert (opened["revision"], opened["shape"], opened["clips"]) == (0, "9:16", [])
    assert not (root / "edit.json").exists()


def test_the_shape_can_be_saved_before_the_footage_is_analyzed(project) -> None:
    client, url, root = project
    (root / ".video-agent" / "understanding.json").unlink()

    edit = {"revision": 0, "shape": "1:1", "clips": []}
    assert client.put(f"{url}/edit", json=edit).status_code == 200
    assert client.get(f"{url}/edit").json()["shape"] == "1:1"

    edit = {"revision": 1, "shape": "1:1", "clips": [_clip("1", 0, 0, 4)]}
    assert client.put(f"{url}/edit", json=edit).status_code == 409


def test_trying_a_save_again_after_losing_the_answer_works(project) -> None:
    client, url, _root = project
    edit = {"revision": 0, "shape": "16:9", "clips": [_clip("1", 0, 0, 4)]}
    client.put(f"{url}/edit", json=edit)

    again = client.put(f"{url}/edit", json=edit)

    assert (again.status_code, again.json()["revision"]) == (200, 1)


@pytest.mark.parametrize(
    "change",
    [
        {"start_seconds": 4, "end_seconds": 4},
        {"end_seconds": 21},
        {"source_video_path": "source/gone.mp4"},
        {"transition": "Explode"},
    ],
)
def test_clips_that_do_not_fit_the_footage_are_refused(project, change) -> None:
    client, url, root = project
    edit = {"revision": 0, "shape": "16:9", "clips": [{**_clip("1", 0, 0, 4), **change}]}
    assert client.put(f"{url}/edit", json=edit).status_code in {400, 422}
    assert not (root / "edit.json").exists()


def test_the_export_makes_the_saved_film(project, monkeypatch) -> None:
    client, url, root = project
    asked = {}

    def render(_folder, *, output_path, **settings) -> None:
        asked.update(settings)
        output_path.write_bytes(b"film")

    monkeypatch.setattr(web_api, "render_approved_shot_timeline", render)
    clips = [_clip("1", 0, 0, 4, included=False), _clip("2", 1, 12, 15)]
    client.put(f"{url}/edit", json={"revision": 0, "shape": "1:1", "clips": clips})
    saved = (root / "edit.json").read_bytes()

    settings = {"resolution": "720p", "frame_rate": 60}
    exported = client.post(f"{url}/export", json={"revision": 1, **settings})

    assert (exported.status_code, exported.content) == (200, b"film")
    timeline = json.loads(asked["timeline_path"].read_text(encoding="utf-8"))
    assert [clip["clip_id"] for clip in timeline["clips"]] == ["2"]
    assert asked["output_aspect_ratio"] == timeline["aspect_ratio"] == "1:1"
    assert (asked["output_resolution"], asked["output_frame_rate"]) == ("720p", 60)
    # Resolution and frame rate belong to the export, not the Edit.
    assert (root / "edit.json").read_bytes() == saved

    # An out-of-date tab would show a different film from the one exported.
    stale = client.post(f"{url}/export", json={"revision": 0, **settings})
    assert stale.status_code == 412
