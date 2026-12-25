"""The browser asks for stories, waits for them, and saves the one the person accepts."""

import json
from pathlib import Path

import pytest
from fake_ollama import FakeOllama
from fastapi.testclient import TestClient

from video_edit_agent import web_api


@pytest.fixture
def project(tmp_path: Path, monkeypatch) -> tuple[TestClient, str, Path]:
    monkeypatch.setattr(web_api, "PROJECTS_DIR", tmp_path)
    client = TestClient(web_api.app, base_url="http://localhost")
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


def _story_answer() -> str:
    beats = [{"clips": [n], "line": f"Line {n}.", "name": f"Part {n}"} for n in (2, 1, 4)]
    return json.dumps({"idea": "A nap.", "beats": beats, "title": "Nap time", "moment": "Asleep."})


def test_stories_are_written_and_returned(project, monkeypatch) -> None:
    client, url, _root = project
    with FakeOllama() as ollama:
        ollama.answer = _story_answer()
        monkeypatch.setenv("OLLAMA_BASE_URL", ollama.url)
        assert client.get(f"{url}/stories").json() == {
            "status": "none",
            "progress": None,
            "error": None,
            "drafts": [],
            "accepted": None,
        }

        assert client.post(f"{url}/stories").status_code == 202

    stories = client.get(f"{url}/stories").json()
    assert stories["status"] == "ready"
    assert [draft["voice"] for draft in stories["drafts"]] == ["thoughtful", "tender", "funny"]
    assert [beat["scene_ids"] for beat in stories["drafts"][0]["beats"]] == [
        ["scene-2"],
        ["scene-1"],
        ["scene-4"],
    ]


def test_a_missing_model_is_explained(project, monkeypatch) -> None:
    client, url, _root = project
    with FakeOllama() as ollama:
        ollama.missing_models.add("granite4.2:3b")
        monkeypatch.setenv("OLLAMA_BASE_URL", ollama.url)
        client.post(f"{url}/stories")

    stories = client.get(f"{url}/stories").json()
    assert stories["status"] == "failed"
    assert "ollama pull granite4.2:3b" in stories["error"]


def test_a_failure_keeps_the_earlier_drafts(project, monkeypatch) -> None:
    client, url, _root = project
    with FakeOllama() as ollama:
        ollama.answer = _story_answer()
        monkeypatch.setenv("OLLAMA_BASE_URL", ollama.url)
        client.post(f"{url}/stories")
    client.post(f"{url}/stories")  # Ollama has stopped.

    stories = client.get(f"{url}/stories").json()
    assert stories["status"] == "failed"
    assert "Check that it is running" in stories["error"]
    assert len(stories["drafts"]) == 3


def test_stories_wait_for_the_analysis(project) -> None:
    client, url, root = project
    web_api._update_project(root, lambda saved: saved.update(analysis_status="running"))
    assert client.post(f"{url}/stories").status_code == 409


def test_a_second_request_does_not_start_another_run(project, monkeypatch) -> None:
    client, url, root = project
    web_api._update_project(root, lambda saved: saved.update(story_status="running"))
    monkeypatch.setattr(web_api, "_write_project_stories", lambda _id: pytest.fail("started"))
    assert client.post(f"{url}/stories").json()["status"] == "running"
    assert client.post(f"{url}/analyze").status_code == 409


def test_a_run_cut_short_by_a_restart_can_be_tried_again(project) -> None:
    client, url, root = project
    web_api._update_project(root, lambda saved: saved.update(story_status="running"))
    web_api._recover_interrupted_analyses()
    stories = client.get(f"{url}/stories").json()
    assert stories["status"] == "failed"
    assert "interrupted" in stories["error"]


def test_the_accepted_story_keeps_the_persons_words(project) -> None:
    client, url, _root = project
    story = {"title": "My title", "idea": "", "beats": [{"name": "Start", "line": ""}]}
    assert client.put(f"{url}/stories/accepted", json=story).status_code == 200
    assert client.get(f"{url}/stories").json()["accepted"] == story

    assert client.put(f"{url}/stories/accepted", json=None).status_code == 200
    assert client.get(f"{url}/stories").json()["accepted"] is None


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


def test_new_analysis_drops_drafts_about_old_scenes(project, monkeypatch) -> None:
    client, url, root = project
    with FakeOllama() as ollama:
        ollama.answer = _story_answer()
        monkeypatch.setenv("OLLAMA_BASE_URL", ollama.url)
        client.post(f"{url}/stories")
    path = root / ".video-agent" / "understanding.json"
    path.write_text(path.read_text().replace("scene-1", "scene-new"))

    stories = client.get(f"{url}/stories").json()
    assert (stories["status"], stories["drafts"]) == ("none", [])
