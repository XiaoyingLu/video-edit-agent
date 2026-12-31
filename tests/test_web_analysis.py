"""An analysis keeps what an earlier one found until it has something better."""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from web_export import export_film

from video_edit_agent import web_api
from video_edit_agent.storage_cleanup import cleanup_generated_storage
from video_edit_agent.understanding import pipeline
from video_edit_agent.understanding.visual_analyzer import VisionModelError

_UNFINISHED = {"queued", "running"}


class Footage:
    """A project whose Scenes and vision model the test decides."""

    def __init__(self, root: Path, client: TestClient, url: str, folder: Path) -> None:
        self.root, self.client, self.url, self._folder = root, client, url, folder
        # Each video's Scenes, by its name.
        self.scenes: dict[str, list[tuple[float, float]]] = {}
        # The pictures of each Scene the model described since the last analysis started.
        self.described: list[list[Path]] = []
        # The model stops working after describing this many Scenes.
        self.works_for: int | None = None
        self.during = lambda: None

    def add(self, *names: str) -> dict:
        files = []
        for name in names:
            video = self._folder / name
            subprocess.run(
                ["ffmpeg", "-v", "error", "-y", "-f", "lavfi"]
                + ["-i", "testsrc=size=320x180:rate=30:duration=6"]
                + ["-c:v", "libx264", "-pix_fmt", "yuv420p", str(video)],
                check=True,
            )
            files.append(("files", (name, video.read_bytes(), "video/mp4")))
        added = self.client.post(f"{self.url}/media", files=files)
        assert added.status_code == 201, added.text
        return added.json()

    def analyze(self, *, works_for: int | None = None) -> str:
        self.described, self.works_for = [], works_for
        assert self.client.post(f"{self.url}/analyze").status_code == 202
        deadline = time.monotonic() + 15
        while (status := self.client.get(self.url).json()["analysis_status"]) in _UNFINISHED:
            assert time.monotonic() < deadline, "The analysis took too long"
            time.sleep(0.01)
        return status

    def found(self) -> list[dict]:
        return self.client.get(f"{self.url}/analysis").json()["scenes"]

    def pictures(self) -> dict[str, bytes]:
        """Every picture the last finished analysis names, as the page gets it."""
        pictures = {}
        for scene in self.found():
            for seen in scene["observations"]:
                answer = self.client.get(f"{self.url}/frames/{seen['frame_path']}")
                assert answer.status_code == 200
                pictures[seen["frame_path"]] = answer.content
        return pictures

    def stored(self) -> set[str]:
        frames = (self.root / ".video-agent" / "frames").rglob("*.jpg")
        return {path.relative_to(self.root).as_posix() for path in frames}


@pytest.fixture
def footage(tmp_path: Path, monkeypatch) -> Iterator[Footage]:
    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        pytest.skip("FFmpeg and ffprobe are required to take pictures from videos")
    projects = tmp_path / "projects"
    monkeypatch.setattr(web_api, "PROJECTS_DIR", projects)
    monkeypatch.setenv("VISION_PROVIDER", "ollama")
    with TestClient(web_api.app, base_url="http://localhost") as client:
        yield _make_footage(client, projects, tmp_path, monkeypatch)


def _make_footage(client: TestClient, projects: Path, tmp_path: Path, monkeypatch) -> Footage:
    project_id = client.post("/api/projects", json={"name": "Trip"}).json()["id"]
    footage = Footage(projects / project_id, client, f"/api/projects/{project_id}", tmp_path)

    class Model:
        def __init__(self, model: str, check_memory: bool) -> None:
            self.model = model

        def describe_scene(self, frames: list[tuple[float, Path]]) -> dict:
            footage.during()
            if len(footage.described) == footage.works_for:
                raise VisionModelError("The model stopped")
            footage.described.append([path for _, path in frames])
            description = f"Scene {len(footage.described)}"
            return {
                "observations": [{"description": description} for _ in frames],
                "dynamics": {"temporal_summary": "It moves."},
            }

        def unload_model(self) -> bool:
            return True

    monkeypatch.setattr(pipeline, "OllamaVisionAnalyzer", Model)
    monkeypatch.setattr(web_api.ai_helper, "check_for_analysis", lambda: None)
    monkeypatch.setattr(
        pipeline, "detect_scenes", lambda video, *_args, **_kwargs: footage.scenes[video.name]
    )
    monkeypatch.setattr(
        web_api,
        "probe_runtime_capabilities",
        lambda _path: type("Report", (), {"require": lambda *_names: None})(),
    )
    return footage


def _save_and_export(footage: Footage, revision: int, end: float) -> None:
    """Trim the film's Clip, save it and export it."""
    scene = footage.found()[0]
    clip = {
        "clip_id": "1",
        "scene_id": scene["scene_id"],
        "source_video_path": "source/old.mp4",
        "start_seconds": 0,
        "end_seconds": end,
    }
    edit = {"revision": revision, "shape": "16:9", "clips": [clip]}
    saved = footage.client.put(f"{footage.url}/edit", json=edit)
    assert saved.status_code == 200, saved.text
    assert footage.client.get(f"{footage.url}/edit").json() == saved.json()
    export_film(footage.client, footage.url, revision=revision + 1, resolution="720p")


def test_a_saved_film_still_works_after_footage_is_added(footage) -> None:
    footage.scenes = {"old.mp4": [(0, 3), (3, 6)], "new.mp4": [(0, 6)]}
    footage.add("old.mp4")
    assert footage.analyze() == "completed"
    _save_and_export(footage, revision=1, end=2)  # The first draft was revision 1.
    before = footage.found()

    assert footage.add("new.mp4")["analysis_status"] == "not_started"

    assert footage.found() == before
    _save_and_export(footage, revision=2, end=1.5)


def test_only_added_footage_is_analyzed(footage) -> None:
    footage.scenes = {"b.mp4": [(0, 3), (3, 6)], "a.mp4": [(0, 6)], "c.mp4": [(0, 6)]}
    footage.add("b.mp4")
    assert footage.analyze() == "completed"
    before = footage.found()
    pictures = footage.pictures()
    # Looking at the first video again would find something else.
    footage.scenes["b.mp4"] = [(0, 6)]

    footage.add("a.mp4", "c.mp4")
    # The model stops at the second new video.
    assert footage.analyze(works_for=1) == "failed"
    assert footage.found() == before
    assert footage.pictures() == pictures

    assert footage.analyze() == "completed"
    assert len(footage.described) == 1
    found = footage.found()
    assert [scene["source_video_path"] for scene in found] == [
        "source/a.mp4",
        "source/b.mp4",
        "source/b.mp4",
        "source/c.mp4",
    ]
    assert found[1:3] == before
    assert pictures.items() <= footage.pictures().items()
    progress = footage.client.get(footage.url).json()["analysis_progress"]
    assert (progress["video_count"], progress["scene_count"]) == (3, 4)


def test_footage_added_to_an_unfinished_analysis_keeps_its_finished_work(footage) -> None:
    footage.scenes = {"a.mp4": [(0, 6)], "b.mp4": [(0, 3), (3, 6)]}
    footage.add("b.mp4")
    assert footage.analyze(works_for=1) == "failed"

    footage.add("a.mp4")

    assert footage.analyze() == "completed"
    # One of the three Scenes was already described.
    assert len(footage.described) == 2


def test_a_retry_that_moves_the_scenes_leaves_the_pictures_until_it_finishes(footage) -> None:
    footage.scenes = {"a.mp4": [(0, 3), (3, 6)]}
    footage.add("a.mp4")
    assert footage.analyze() == "completed"
    before, pictures = footage.found(), footage.pictures()
    assert len(set(pictures.values())) == 6

    footage.scenes = {"a.mp4": [(0, 2), (2, 4), (4, 6)]}
    while_running = []
    footage.during = lambda: while_running.append(footage.pictures() == pictures)
    # It fails in the last Scene, after taking new pictures of all three.
    assert footage.analyze(works_for=2) == "failed"

    assert while_running and all(while_running)
    assert footage.found() == before
    assert footage.pictures() == pictures

    # Trying again continues where it stopped.
    assert footage.analyze() == "completed"
    assert len(footage.described) == 1
    assert [scene["end_seconds"] for scene in footage.found()] == [2, 4, 6]
    after = footage.pictures()
    assert len(after) == 9
    # The second Scene was 3-6 seconds and is now 2-4.
    second = [seen["frame_path"] for seen in footage.found()[1]["observations"]]
    earlier = [seen["frame_path"] for seen in before[1]["observations"]]
    assert [after[path] for path in second] != [pictures[path] for path in earlier]


def test_a_failed_analysis_can_be_tried_again_at_once(footage) -> None:
    footage.scenes = {"a.mp4": [(0, 6)]}
    footage.add("a.mp4")
    for _ in range(10):
        assert footage.analyze(works_for=0) == "failed"
    assert footage.analyze() == "completed"


def test_pictures_no_analysis_uses_are_removed(footage) -> None:
    footage.scenes = {"a.mp4": [(0, 3), (3, 6)]}
    footage.add("a.mp4")
    assert footage.analyze() == "completed"
    first = set(footage.pictures())
    assert footage.stored() == first

    # Two attempts fail, each finding other Scenes because the video was replaced.
    video = footage.root / "source" / "a.mp4"
    for later, scenes in enumerate(([(0, 2), (2, 4), (4, 6)], [(0, 1), (1, 6)]), start=1):
        footage.scenes = {"a.mp4": scenes}
        os.utime(video, (video.stat().st_atime, video.stat().st_mtime + later))
        assert footage.analyze(works_for=1) == "failed"
        assert len(footage.described) == 1
        # Scenes that were found but not described keep their pictures too.
        so_far = footage.client.get(f"{footage.url}/analysis/so-far").json()["scenes"]
        found = {seen["frame_path"] for scene in so_far for seen in scene["observations"]}
        assert footage.stored() == first | found

    assert footage.analyze() == "completed"
    assert footage.stored() == set(footage.pictures())
    frames = footage.root / ".video-agent" / "frames"
    assert len(list(frames.rglob("*.timestamp"))) == 6
    assert all(any(folder.iterdir()) for folder in frames.rglob("*") if folder.is_dir())


def test_adding_footage_brings_back_pictures_that_were_cleaned_up(footage) -> None:
    footage.scenes = {"a.mp4": [(0, 3), (3, 6)], "b.mp4": [(0, 6)]}
    footage.add("a.mp4")
    assert footage.analyze() == "completed"
    before, pictures = footage.found(), footage.pictures()
    cleanup_generated_storage(footage.root, max_age_days=0)
    assert footage.stored() == set()

    footage.add("b.mp4")
    assert footage.analyze() == "completed"

    assert len(footage.described) == 1
    assert footage.found()[:2] == before
    assert pictures.items() <= footage.pictures().items()


def test_footage_can_be_added_after_a_retry_failed(footage) -> None:
    footage.scenes = {"a.mp4": [(0, 3), (3, 6)], "b.mp4": [(0, 6)]}
    footage.add("a.mp4")
    assert footage.analyze() == "completed"
    before, pictures = footage.found(), footage.pictures()
    footage.scenes["a.mp4"] = [(0, 2), (2, 6)]
    assert footage.analyze(works_for=1) == "failed"

    footage.add("b.mp4")
    assert footage.analyze() == "completed"

    assert len(footage.described) == 1
    assert footage.found()[:2] == before
    assert pictures.items() <= footage.pictures().items()
    assert footage.stored() == set(footage.pictures())
