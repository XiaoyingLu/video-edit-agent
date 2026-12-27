"""A saved film stays as it was when analyzing the footage again moves its Scenes."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from video_edit_agent import web_api

EXAMPLES = json.loads(
    (Path(__file__).parent / "fixtures" / "web_scenes.json").read_text(encoding="utf-8")
)


@pytest.fixture
def project(tmp_path: Path, monkeypatch) -> tuple[TestClient, str, Path]:
    """A project with one 12-second video."""
    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        pytest.skip("FFmpeg and ffprobe are required to check Clips against their video")
    monkeypatch.setattr(web_api, "PROJECTS_DIR", tmp_path)
    client = TestClient(web_api.app, base_url="http://localhost")
    project_id = client.post("/api/projects", json={"name": "Trip"}).json()["id"]
    root = tmp_path / project_id
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=30:duration=12"]
        + ["-c:v", "libx264", "-pix_fmt", "yuv420p", str(root / "source" / "a.mp4")],
        check=True,
    )
    return client, f"/api/projects/{project_id}", root


def _analyze(root: Path, scenes: list) -> None:
    """Save an analysis that found these Scenes, given as a video, a start and an end."""
    found = [
        {
            # Scenes are numbered in order, so a number can mean other footage the next time.
            "scene_id": f"scene-{index}",
            "source_video_path": f"source/{video}.mp4",
            "start_seconds": start,
            "end_seconds": end,
            "summary": f"Scene {index}",
        }
        for index, (video, start, end) in enumerate(scenes)
    ]
    web_api.write_json_atomic(root / ".video-agent" / "understanding.json", {"scenes": found})


def _clip(clip_id: str, scene: int, start: float, end: float, video: str = "a") -> dict:
    return {
        "clip_id": clip_id,
        "scene_id": f"scene-{scene}",
        "source_video_path": f"source/{video}.mp4",
        "start_seconds": start,
        "end_seconds": end,
        "included": True,
        "transition": "Cut",
    }


def test_a_saved_film_is_kept_when_its_scenes_move(project, tmp_path) -> None:
    client, url, root = project
    _analyze(root, [("a", 0, 4), ("a", 4, 8), ("a", 8, 12)])
    clips = [_clip("1", 2, 8, 12), _clip("2", 0, 1, 3), _clip("3", 1, 4, 7)]
    edit = {"revision": 0, "shape": "16:9", "clips": clips}
    assert client.put(f"{url}/edit", json=edit).status_code == 200

    # The first and last Clips now cross a boundary, and scene-2 no longer exists.
    _analyze(root, [("a", 0, 5), ("a", 5, 12)])

    opened = client.get(f"{url}/edit").json()
    assert (opened["revision"], opened["clips"]) == (1, clips)
    # Trimming one Clip saves them all.
    clips[1]["end_seconds"] = 2
    saved = client.put(f"{url}/edit", json={**edit, "revision": 1, "clips": clips})
    assert (saved.status_code, saved.json()["clips"]) == (200, clips)
    exported = client.post(f"{url}/export", json={"revision": 2, "resolution": "720p"})
    assert exported.status_code == 200, exported.text
    film = tmp_path / "film.mp4"
    film.write_bytes(exported.content)
    probe = ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0"]
    seconds = subprocess.run([*probe, str(film)], check=True, capture_output=True, text=True)
    assert float(seconds.stdout) == pytest.approx(8, abs=0.15)


def test_a_clip_must_stay_inside_its_video(project) -> None:
    client, url, root = project
    # The Scenes leave out the end of the video.
    _analyze(root, [("a", 0, 6), ("a", 6, 11)])

    def save(clip: dict) -> int:
        edit = {"revision": 0, "shape": "16:9", "clips": [clip]}
        return client.put(f"{url}/edit", json=edit).status_code

    assert save(_clip("1", 1, 10, 13)) == 400
    assert save(_clip("1", 1, 0, 1, video="missing")) == 400
    assert save(_clip("1", 1, 0, 1, video="../../a")) == 400
    assert not (root / "edit.json").exists()
    assert save(_clip("1", 1, 10, 12)) == 200


def test_the_export_refuses_a_clip_outside_its_video(project) -> None:
    client, url, root = project
    _analyze(root, [("a", 0, 12)])
    edit = {"format_version": 1, "revision": 1, "shape": "16:9", "clips": [_clip("1", 0, 10, 13)]}
    web_api.write_json_atomic(root / "edit.json", edit)
    exported = client.post(f"{url}/export", json={"revision": 1})
    assert exported.status_code == 400
    assert "outside its video" in exported.json()["detail"]


def test_an_export_that_fails_says_why_and_keeps_the_film(project) -> None:
    client, url, root = project
    _analyze(root, [("a", 0, 12)])
    edit = {"revision": 0, "shape": "16:9", "clips": [_clip("1", 0, 1, 3)]}
    assert client.put(f"{url}/edit", json=edit).status_code == 200
    saved = (root / "edit.json").read_bytes()
    video = root / "source" / "a.mp4"

    video.write_bytes(b"not a video")
    unreadable = client.post(f"{url}/export", json={"revision": 1})
    assert unreadable.status_code == 422
    assert "Invalid data found" in unreadable.json()["detail"]
    video.unlink()
    missing = client.post(f"{url}/export", json={"revision": 1})
    assert missing.status_code == 400
    assert "a.mp4 is missing" in missing.json()["detail"]

    assert (root / "edit.json").read_bytes() == saved
    assert not list((root / "exports").glob("*"))


@pytest.mark.parametrize("example", EXAMPLES, ids=lambda example: example["name"])
def test_the_export_describes_a_clip_like_the_editor(project, monkeypatch, example) -> None:
    client, url, root = project
    monkeypatch.setattr(
        web_api,
        "render_approved_shot_timeline",
        lambda *_args, output_path, **_kwargs: output_path.write_bytes(b"film"),
    )
    _analyze(root, example["scenes"])
    video, start, end = example["clip"]
    edit = {"revision": 0, "shape": "16:9", "clips": [_clip("1", 99, start, end, video)]}
    assert client.put(f"{url}/edit", json=edit).status_code == 200
    assert client.post(f"{url}/export", json={"revision": 1}).status_code == 200

    timeline = json.loads((root / ".video-agent" / "web-export-timeline.json").read_text())
    expected = "" if example["scene"] is None else f"Scene {example['scene']}"
    assert timeline["clips"][0]["scene_summary"] == expected
