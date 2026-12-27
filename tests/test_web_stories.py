"""The browser asks the AI director for a story, and waits for it."""

import json
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from fake_ollama import FakeOllama
from fastapi.testclient import TestClient

from video_edit_agent import web_api


@pytest.fixture
def project(tmp_path: Path, monkeypatch) -> Iterator[tuple[TestClient, str, Path]]:
    monkeypatch.setattr(web_api, "PROJECTS_DIR", tmp_path)
    with TestClient(web_api.app, base_url="http://localhost") as client:
        yield _make_project(client, tmp_path)


def _make_project(client: TestClient, tmp_path: Path) -> tuple[TestClient, str, Path]:
    project_id = client.post("/api/projects", json={"name": "Penguins"}).json()["id"]
    root = tmp_path / project_id
    scenes = []
    for number in (1, 2, 3, 4):
        frame = f".video-agent/frames/{number}.jpg"
        (root / frame).parent.mkdir(parents=True, exist_ok=True)
        (root / frame).write_bytes(b"picture")
        scenes.append(
            {
                "scene_id": f"scene-{number}",
                "source_video_path": "source/zoo.mp4",
                "start_seconds": 0,
                "end_seconds": 5,
                "summary": "A penguin.",
                "story_function": "establishing",
                "dominant_mood": "serene",
                "observations": [
                    {"timestamp_seconds": 1, "frame_path": frame, "description": "A penguin."}
                ],
                "dynamics": {"subject_motion": "stationary", "camera_motion": "static"},
            }
        )
    (root / "source").mkdir(exist_ok=True)
    (root / "source" / "zoo.mp4").write_bytes(b"video")
    (root / ".video-agent" / "understanding.json").write_text(json.dumps({"scenes": scenes}))
    web_api._update_project(root, lambda saved: saved.update(analysis_status="completed"))
    return client, f"/api/projects/{project_id}", root


def _ask(client: TestClient, url: str) -> dict:
    """Ask the director, and return the stories once it is done."""
    assert client.post(f"{url}/stories").status_code == 202
    deadline = time.monotonic() + 15
    while (stories := client.get(f"{url}/stories").json())["status"] == "running":
        assert time.monotonic() < deadline, "The director took too long"
        time.sleep(0.01)
    return stories


def _story_answer(title: str = "Nap time") -> str:
    beats = [{"moments": [n], "line": f"Line {n}.", "name": f"Part {n}"} for n in (2, 1, 4)]
    why = {"moments": [4], "reason": "It yawns."}
    story = {"idea": "A nap.", "beats": beats, "title": title, "why": why}
    return json.dumps({**story, "moment": "Asleep."})


def test_a_story_is_written_and_returned(project, monkeypatch) -> None:
    client, url, _root = project
    with FakeOllama() as ollama:
        ollama.answer = _story_answer()
        monkeypatch.setenv("OLLAMA_BASE_URL", ollama.url)
        assert client.get(f"{url}/stories").json() == {
            "status": "none",
            "progress": None,
            "error": None,
            "draft": None,
        }

        stories = _ask(client, url)

    assert stories["status"] == "ready"
    draft = stories["draft"]
    assert (draft["title"], draft["idea"]) == ("Nap time", "A nap.")
    assert (draft["why"], draft["why_scene_ids"]) == ("It yawns.", ["scene-4"])
    assert [beat["scene_ids"] for beat in draft["beats"]] == [["scene-2"], ["scene-1"], ["scene-4"]]


def test_asking_again_doesnt_repeat_a_story(project, monkeypatch) -> None:
    client, url, _root = project
    in_use = {"title": "In use", "idea": "An older idea.", "beats": []}
    client.put(f"{url}/edit", json={"revision": 0, "shape": "16:9", "clips": [], "story": in_use})
    with FakeOllama() as ollama:
        monkeypatch.setenv("OLLAMA_BASE_URL", ollama.url)
        ollama.answer = _story_answer()
        _ask(client, url)
        repeated = _ask(client, url)
        assert repeated["status"] == "failed"
        assert "different story" in repeated["error"]
        assert repeated["draft"]["title"] == "Nap time"

        ollama.answer = _story_answer("Lunch time")
        assert _ask(client, url)["draft"]["title"] == "Lunch time"

        ollama.answer = json.dumps(
            {**json.loads(_story_answer("In use")), "idea": "An older idea."}
        )
        assert _ask(client, url)["status"] == "failed"


def test_unused_stories_from_the_earlier_editor_are_not_shown(project) -> None:
    client, url, root = project
    old = {"title": "Old", "idea": "I", "voice": "funny", "beats": []}
    (root / ".video-agent" / "story-drafts.json").write_text(json.dumps([old]))
    web_api._update_project(root, lambda saved: saved.update(story_status="ready"))

    stories = client.get(f"{url}/stories").json()
    assert (stories["status"], stories["draft"]) == ("none", None)


def test_a_missing_model_is_explained(project, monkeypatch) -> None:
    client, url, _root = project
    with FakeOllama() as ollama:
        ollama.missing_models.add("granite4.2:3b")
        monkeypatch.setenv("OLLAMA_BASE_URL", ollama.url)
        stories = _ask(client, url)

    assert stories["status"] == "failed"
    assert "ollama pull granite4.2:3b" in stories["error"]


def test_a_failure_keeps_the_earlier_story(project, monkeypatch) -> None:
    client, url, _root = project
    with FakeOllama() as ollama:
        ollama.answer = _story_answer()
        monkeypatch.setenv("OLLAMA_BASE_URL", ollama.url)
        _ask(client, url)
    stories = _ask(client, url)  # Ollama has stopped.

    assert stories["status"] == "failed"
    assert "Check that it is running" in stories["error"]
    assert stories["draft"]["title"] == "Nap time"


def test_the_director_waits_for_the_analysis(project) -> None:
    client, url, root = project
    web_api._update_project(root, lambda saved: saved.update(analysis_status="running"))
    assert client.post(f"{url}/stories").status_code == 409


def test_a_second_request_does_not_start_another_run(project, monkeypatch) -> None:
    client, url, root = project
    web_api._update_project(root, lambda saved: saved.update(story_status="running"))
    monkeypatch.setattr(web_api, "_write_director_story", lambda *_args: pytest.fail("started"))
    assert client.post(f"{url}/stories").json()["status"] == "running"
    assert client.post(f"{url}/analyze").status_code == 409


def test_the_accepted_story_keeps_the_persons_words(project) -> None:
    client, url, _root = project
    story = {"title": "My title", "idea": "", "beats": [{"name": "Start", "line": ""}]}
    assert client.put(f"{url}/stories/accepted", json=story).status_code == 200
    assert client.get(f"{url}/stories").json()["accepted"] == story

    assert client.put(f"{url}/stories/accepted", json=None).status_code == 200
    assert client.get(f"{url}/stories").json()["accepted"] is None
    
def test_a_run_cut_short_by_a_restart_can_be_tried_again(project) -> None:
    client, url, root = project
    web_api._update_project(root, lambda saved: saved.update(story_status="running"))
    web_api._recover_interrupted_analyses()
    stories = client.get(f"{url}/stories").json()
    assert stories["status"] == "failed"
    assert "interrupted" in stories["error"]


def test_clips_remember_their_story_beat(project) -> None:
    client, url, _root = project
    clip = {
        "clip_id": "1",
        "scene_id": "scene-1",
        "source_video_path": "source/zoo.mp4",
        "start_seconds": 0,
        "end_seconds": 5,
    }
    client.put(
        f"{url}/edit",
        json={
            "revision": 0,
            "shape": "16:9",
            "clips": [{**clip, "beat": 2}, {**clip, "clip_id": "2"}],
        },
    )
    clips = client.get(f"{url}/edit").json()["clips"]
    assert [saved.get("beat") for saved in clips] == [2, None]


def test_new_analysis_drops_a_story_about_old_scenes(project, monkeypatch) -> None:
    client, url, root = project
    with FakeOllama() as ollama:
        ollama.answer = _story_answer()
        monkeypatch.setenv("OLLAMA_BASE_URL", ollama.url)
        _ask(client, url)
    path = root / ".video-agent" / "understanding.json"
    path.write_text(path.read_text().replace("scene-1", "scene-new"))

    stories = client.get(f"{url}/stories").json()
    assert (stories["status"], stories["draft"]) == ("none", None)
