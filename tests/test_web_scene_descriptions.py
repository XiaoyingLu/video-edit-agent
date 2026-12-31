"""The vision model describes each Scene in one request."""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from fake_ollama import FakeOllama
from fastapi.testclient import TestClient

from video_edit_agent import web_api

ANSWER = {
    "setting": "zoo enclosure",
    "primary_subject": "penguins",
    "objects": ["penguins", "rocks"],
    "activities": ["walking"],
    "shot_scale": "wide",
    "camera_angle": "high_angle",
    "composition": "centered",
    "lighting": "overcast",
    "mood": "joyful",
    "visual_role": "action",
    "pictures": [
        {"description": "A penguin stands on a rock."},
        {"description": "A penguin walks to the water."},
        {"description": "A penguin swims."},
    ],
    "temporal_summary": "A penguin goes for a swim.",
    "action_progression": ["It walks", "It swims"],
    "subject_motion": "receding",
    "camera_motion": "pan",
    "confidence": 0.9,
}


class Trip:
    """A project with one video of two Scenes, analyzed by the fake Ollama."""

    def __init__(self, client: TestClient, ollama: FakeOllama, folder: Path, projects: Path):
        self.client, self.ollama, self._folder = client, ollama, folder
        project_id = client.post("/api/projects", json={"name": "Trip"}).json()["id"]
        self.url, self.root = f"/api/projects/{project_id}", projects / project_id

    def add_footage(self, size: str = "320x180", name: str = "footage.mp4") -> None:
        video = self._folder / name
        command = ["ffmpeg", "-v", "error"]
        for color in ("red", "blue"):
            command += ["-f", "lavfi", "-i", f"color={color}:size={size}:rate=30:duration=3"]
        command += ["-filter_complex", "concat=n=2[v]", "-map", "[v]", "-pix_fmt", "yuv420p"]
        subprocess.run([*command, str(video)], check=True)
        self.add_file(name, video.read_bytes())

    def add_file(self, name: str, content: bytes) -> None:
        files = [("files", (name, content, "video/mp4"))]
        assert self.client.post(f"{self.url}/media", files=files).status_code == 201

    def analyze(self) -> dict:
        """Analyze the footage and return the project."""
        assert self.client.post(f"{self.url}/analyze").status_code == 202
        deadline = time.monotonic() + 30
        while True:
            project = self.client.get(self.url).json()
            if project["analysis_status"] not in {"queued", "running"}:
                return project
            assert time.monotonic() < deadline, "The analysis took too long"
            time.sleep(0.02)

    def analyze_until_ollama_stops(self) -> dict:
        """Stop Ollama while it is asked about the second Scene, and return the project."""
        self.ollama.delay_seconds = 0.3
        assert self.client.post(f"{self.url}/analyze").status_code == 202
        while len(self.questions()) < 2:
            time.sleep(0.02)
        self.ollama.stop()
        while (project := self.client.get(self.url).json())["analysis_status"] == "running":
            time.sleep(0.02)
        self.ollama.start()
        self.ollama.requests.clear()
        return project

    def found(self) -> dict:
        return self.client.get(f"{self.url}/analysis").json()

    def questions(self) -> list[dict]:
        return [payload for path, payload in self.ollama.requests if path == "/api/chat"]


@pytest.fixture
def trip(tmp_path: Path, monkeypatch) -> Iterator[Trip]:
    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        pytest.skip("FFmpeg and ffprobe are required to analyze videos")
    monkeypatch.setattr(web_api, "PROJECTS_DIR", tmp_path / "projects")
    monkeypatch.setenv("VISION_PROVIDER", "ollama")
    monkeypatch.setenv("OLLAMA_MIN_MEMORY_GB", "0.01")
    monkeypatch.delenv("OLLAMA_MODEL", raising=False)
    with FakeOllama() as ollama, TestClient(web_api.app, base_url="http://localhost") as client:
        monkeypatch.setenv("OLLAMA_BASE_URL", ollama.url)
        ollama.answer = json.dumps(ANSWER)
        yield Trip(client, ollama, tmp_path, tmp_path / "projects")


def test_one_request_describes_a_scene_its_pictures_and_its_movement(trip) -> None:
    trip.add_footage()
    assert trip.analyze()["analysis_status"] == "completed"

    questions = trip.questions()
    assert len(questions) == 2
    for question in questions:
        assert question["model"] == "qwen3-vl:2b-instruct"
        assert question["options"]["num_ctx"] == 8192
        assert len(question["messages"][0]["images"]) == 3
    found = trip.found()
    assert (found["model"], found["scene_count"]) == ("qwen3-vl:2b-instruct", 2)
    scene = found["scenes"][0]
    assert scene["summary"] == (
        "A penguin stands on a rock. A penguin walks to the water. A penguin swims."
    )
    assert (scene["story_function"], scene["dominant_mood"]) == ("action", "joyful")
    assert scene["dynamics"] == {
        "temporal_summary": "A penguin goes for a swim.",
        "action_progression": ["It walks", "It swims"],
        "subject_motion": "receding",
        "camera_motion": "pan",
        "confidence": 0.9,
    }
    seen = scene["observations"]
    assert [picture["description"] for picture in seen] == [
        picture["description"] for picture in ANSWER["pictures"]
    ]
    times = [picture["timestamp_seconds"] for picture in seen]
    assert times == sorted(times)
    assert len(set(times)) == 3
    for picture in seen:
        assert trip.client.get(f"{trip.url}/frames/{picture['frame_path']}").status_code == 200
        labels = {name: picture[name] for name in ANSWER if name in picture}
        assert labels == {name: ANSWER[name] for name in labels}
        assert {"shot_scale", "setting", "primary_subject", "objects", "mood"} <= set(labels)


def test_another_chosen_model_is_kept(trip, monkeypatch) -> None:
    monkeypatch.setenv("OLLAMA_MODEL", "my-vision:7b")
    trip.add_footage()

    trip.analyze()

    assert {question["model"] for question in trip.questions()} == {"my-vision:7b"}


def test_a_missing_model_says_how_to_install_it(trip) -> None:
    trip.ollama.missing_models.add("qwen3-vl:2b-instruct")
    trip.add_footage()

    project = trip.analyze()

    assert project["analysis_status"] == "failed"
    assert "ollama pull qwen3-vl:2b-instruct" in project["analysis_error"]


@pytest.mark.parametrize(
    "bad",
    [
        json.dumps(ANSWER)[:200],
        json.dumps({**ANSWER, "pictures": ANSWER["pictures"][:2]}),
        json.dumps({**ANSWER, "pictures": [{"description": " "}] * 3}),
        json.dumps({**ANSWER, "confidence": 7}),
        "[]",
    ],
    ids=["cut short", "a picture missing", "an empty description", "bad confidence", "a list"],
)
def test_a_bad_answer_is_asked_for_once_more(trip, bad) -> None:
    trip.ollama.first_answers = [bad]
    trip.add_footage()

    assert trip.analyze()["analysis_status"] == "completed"

    first, again, _other_scene = trip.questions()
    assert first["messages"][0]["images"] == again["messages"][0]["images"]
    # The same question would get the same answer.
    assert first["messages"][0]["content"] != again["messages"][0]["content"]


BAD = "I would rather not."


def test_a_scene_without_a_description_leaves_the_others_alone(trip) -> None:
    trip.ollama.first_answers = [BAD, BAD]
    trip.add_footage()

    assert trip.analyze()["analysis_status"] == "completed"

    failed, described = trip.found()["scenes"]
    assert BAD in failed["problem"]
    assert failed["summary"] == ""
    assert (described["problem"], described["dominant_mood"]) == (None, "joyful")
    # It can still be used by hand, so its times and pictures are there.
    assert failed["end_seconds"] == described["start_seconds"]
    for picture in failed["observations"]:
        assert picture["description"] == ""
        assert trip.client.get(f"{trip.url}/frames/{picture['frame_path']}").status_code == 200
    assert len(failed["observations"]) == 3


def test_trying_again_describes_only_the_scene_without_a_description(trip) -> None:
    trip.ollama.first_answers = [BAD, BAD]
    trip.add_footage()
    trip.analyze()
    failed, described = trip.found()["scenes"]
    trip.ollama.requests.clear()

    # It can fail again, and the others stay.
    trip.ollama.answer = BAD
    assert trip.analyze()["analysis_status"] == "completed"
    assert trip.found()["scenes"] == [failed, described]
    assert len(trip.questions()) == 2

    trip.ollama.answer = json.dumps(ANSWER)
    assert trip.analyze()["analysis_status"] == "completed"
    assert len(trip.questions()) == 3
    fixed, same = trip.found()["scenes"]
    assert same == described
    assert (fixed["scene_id"], fixed["problem"]) == (failed["scene_id"], None)
    assert fixed["summary"].startswith("A penguin stands on a rock.")


def test_a_video_that_cannot_be_read_is_named_and_the_others_are_analyzed(trip) -> None:
    trip.add_file("broken.mp4", b"This is not a video.")
    trip.add_footage()

    project = trip.analyze()

    assert project["analysis_status"] == "completed"
    found = trip.found()
    assert (found["video_count"], found["scene_count"]) == (1, 2)
    [failed] = found["failed_videos"]
    assert failed["path"] == "source/broken.mp4"
    assert failed["reason"] == "The file is damaged, or it isn't a video."

    # Trying again looks only at the video that failed.
    trip.ollama.requests.clear()
    good = (trip.root / "source" / "footage.mp4").read_bytes()
    (trip.root / "source" / "broken.mp4").write_bytes(good)
    assert trip.analyze()["analysis_status"] == "completed"
    assert len(trip.questions()) == 2
    fixed = trip.found()
    assert (fixed["video_count"], fixed["scene_count"], fixed["failed_videos"]) == (2, 4, [])


def test_a_file_with_only_sound_says_so(trip) -> None:
    sound = trip.root / "sound.mp4"
    command = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=2", str(sound)]
    subprocess.run(command, check=True)
    content = sound.read_bytes()
    sound.unlink()
    trip.add_file("sound.mp4", content)
    trip.add_footage()

    trip.analyze()

    [failed] = trip.found()["failed_videos"]
    assert (failed["path"], failed["reason"]) == ("source/sound.mp4", "It has no picture.")


def test_an_analysis_where_every_scene_fails_says_so(trip) -> None:
    trip.ollama.answer = BAD
    trip.add_footage()

    project = trip.analyze()

    assert project["analysis_status"] == "failed"
    assert "None of the 2 Scenes could be described" in project["analysis_error"]
    assert BAD in project["analysis_error"]
    assert trip.client.get(f"{trip.url}/analysis").status_code == 404


def test_an_analysis_where_every_video_fails_names_them(trip) -> None:
    trip.add_file("one.mp4", b"This is not a video.")
    trip.add_file("two.mp4", b"Neither is this.")

    project = trip.analyze()

    assert project["analysis_status"] == "failed"
    for part in ("None of the videos could be read", "one.mp4", "two.mp4", "damaged"):
        assert part in project["analysis_error"]


def test_a_stopped_ollama_fails_the_analysis_and_not_the_scenes_left(trip) -> None:
    trip.add_footage()
    project = trip.analyze_until_ollama_stops()
    assert project["analysis_status"] == "failed"
    assert "The AI helper" in project["analysis_error"]

    assert trip.analyze()["analysis_status"] == "completed"
    assert len(trip.questions()) == 1
    assert [scene["problem"] for scene in trip.found()["scenes"]] == [None, None]


def test_a_finished_analysis_saves_the_first_draft_without_an_open_page(trip) -> None:
    trip.ollama.first_answers = [BAD, BAD]
    trip.add_footage()
    assert trip.analyze()["analysis_status"] == "completed"

    drafted = trip.client.get(f"{trip.url}/edit").json()
    scenes = trip.found()["scenes"]
    assert [clip["scene_id"] for clip in drafted["clips"]] == [
        scene["scene_id"] for scene in scenes
    ]
    assert [clip["included"] for clip in drafted["clips"]] == [False, True]

    # Describing the other Scene later leaves the film as it is.
    assert trip.analyze()["analysis_status"] == "completed"
    assert trip.client.get(f"{trip.url}/edit").json() == drafted


def test_an_analysis_rates_the_moments_of_each_video_once(trip, monkeypatch) -> None:
    seen = []
    change = web_api._update_project

    def watch(path, changing):
        project = change(path, changing)
        progress = project.get("analysis_progress") or {}
        if progress.get("event") == "rating_moments":
            seen.append((progress["video_path"], progress["total_videos"]))
        return project

    monkeypatch.setattr(web_api, "_update_project", watch)
    trip.add_footage()
    assert trip.analyze()["analysis_status"] == "completed"
    assert trip.analyze()["analysis_status"] == "completed"
    assert seen == [("source/footage.mp4", 1)]


def test_portrait_pictures_are_no_bigger_than_landscape_ones(trip) -> None:
    trip.add_footage(size="180x320")
    trip.analyze()

    picture = trip.root / trip.found()["scenes"][0]["observations"][0]["frame_path"]
    size = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=width,height"]
        + ["-of", "csv=p=0", str(picture)],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    assert size == "576,1024"


def test_an_analysis_interrupted_before_the_update_can_still_finish(trip) -> None:
    trip.add_footage()
    trip.analyze()
    found = trip.found()
    # What the app saved when it asked about each picture and then about the movement: the first
    # Scene is finished, and only one picture of the second one was described.
    scenes = {}
    for scene, described, complete in zip(found["scenes"], (3, 1), (True, False), strict=True):
        frames = {}
        for picture in scene["observations"][:described]:
            stat = (trip.root / picture["frame_path"]).stat()
            frames[picture["frame_path"]] = {
                "timestamp_seconds": picture["timestamp_seconds"],
                "fingerprint": {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns},
                "observation": {**picture, "description": "Seen before the update."},
            }
        scenes[scene["scene_id"]] = {
            "video_path": scene["source_video_path"],
            "start_seconds": scene["start_seconds"],
            "end_seconds": scene["end_seconds"],
            "frames": frames,
            "dynamics": scene["dynamics"] if complete else None,
            "complete": complete,
        }
    video = trip.root / "source" / "footage.mp4"
    stat = video.stat()
    checkpoint = {
        "version": 1,
        "project_path": str(trip.root.resolve()),
        "model": "qwen3-vl:2b-instruct",
        "samples_per_scene": 3,
        "sources": {
            "source/footage.mp4": {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns},
        },
        "scenes": scenes,
    }
    saved = trip.root / ".video-agent"
    (saved / "understanding-checkpoint.json").write_text(json.dumps(checkpoint))
    (saved / "understanding.json").unlink()
    trip.ollama.requests.clear()

    assert trip.analyze()["analysis_status"] == "completed"

    # The finished Scene is kept, and the other one is described from the start.
    assert len(trip.questions()) == 1
    first, second = trip.found()["scenes"]
    assert first["summary"] == "Seen before the update."
    assert first["dynamics"] == found["scenes"][0]["dynamics"]
    assert second == found["scenes"][1]


def test_an_analysis_interrupted_with_the_old_default_model_can_still_finish(
    trip, monkeypatch
) -> None:
    trip.add_footage()
    monkeypatch.setenv("OLLAMA_MODEL", "qwen2.5vl:3b")
    assert trip.analyze_until_ollama_stops()["analysis_status"] == "failed"

    monkeypatch.delenv("OLLAMA_MODEL")
    assert trip.analyze()["analysis_status"] == "completed"

    found = trip.found()
    assert (found["model"], found["scene_count"]) == ("qwen3-vl:2b-instruct", 2)


def test_progress_counts_scenes(trip) -> None:
    trip.ollama.delay_seconds = 0.3
    trip.add_footage()
    assert trip.client.post(f"{trip.url}/analyze").status_code == 202

    counted = []
    while (project := trip.client.get(trip.url).json())["analysis_status"] in {"queued", "running"}:
        progress = project["analysis_progress"]
        if "total_scenes" in progress:
            counted.append((progress["completed_scenes"], progress["total_scenes"]))
        time.sleep(0.02)

    # The total grows while Scenes are being found.
    assert counted == sorted(counted)
    assert (1, 2) in counted
