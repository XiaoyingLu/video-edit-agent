"""A browser export ignores the command line's own version of the film (ADR-0001)."""

from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Callable
from functools import partial
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from video_edit_agent import web_api
from video_edit_agent.artifact_tracking import register_artifact


def _shorten_clip(clip_id: str, root: Path) -> None:
    clips = {clip_id: {"source_end_seconds": 1}}
    web_api.write_json_atomic(
        root / ".video-agent" / "user-overrides.json", {"version": 1, "clips": clips}
    )


def _choose_a_soundtrack(root: Path) -> None:
    music = root / "music.wav"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=2000:duration=4"]
        + [str(music)],
        check=True,
    )
    selection = root / ".video-agent" / "soundtrack-selection.json"
    web_api.write_json_atomic(
        selection, {"project_path": str(root), "candidate": {"asset_path": music.name}}
    )
    register_artifact(root, selection)


def _analyze_before_the_browser_does(root: Path) -> None:
    """The command line records what its analysis looked like, and the browser then replaces it."""
    analysis = root / ".video-agent" / "understanding.json"
    register_artifact(root, analysis)
    scenes = json.loads(analysis.read_text(encoding="utf-8"))["scenes"]
    web_api.write_json_atomic(analysis, {"scenes": scenes, "model": "another"})


def _save_records_this_editor_cannot_read(root: Path) -> None:
    manifest = root / ".video-agent" / "artifact-manifest.json"
    web_api.write_json_atomic(manifest, {"version": 2})


def _approve_another_film(root: Path) -> None:
    timeline = {"timeline_approved": True, "clips": [{"clip_id": "command-line-shot"}]}
    web_api.write_json_atomic(root / ".video-agent" / "optimized-timeline.json", timeline)


def _plan_another_film(root: Path) -> None:
    web_api.write_json_atomic(root / ".video-agent" / "video-project-plan.json", {"version": 1})


@pytest.fixture
def project(tmp_path: Path, monkeypatch) -> tuple[TestClient, str, Path]:
    """A saved film of two 2-second Clips."""
    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        pytest.skip("FFmpeg and ffprobe are required for the export integration test")
    monkeypatch.setattr(web_api, "PROJECTS_DIR", tmp_path)
    client = TestClient(web_api.app, base_url="http://localhost")
    project_id = client.post("/api/projects", json={"name": "Trip"}).json()["id"]
    root = tmp_path / project_id
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=30:duration=4"]
        + ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=4"]
        + ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac"]
        + [str(root / "source" / "trip.mp4")],
        check=True,
    )
    scene = {
        "scene_id": "scene-1",
        "source_video_path": "source/trip.mp4",
        "start_seconds": 0,
        "end_seconds": 4,
    }
    web_api.write_json_atomic(root / ".video-agent" / "understanding.json", {"scenes": [scene]})
    clips = [
        {
            **scene,
            "clip_id": clip_id,
            "start_seconds": start,
            "end_seconds": start + 2,
            "included": True,
            "transition": "Cut",
        }
        for start, clip_id in ((0, "first"), (2, "second"))
    ]
    url = f"/api/projects/{project_id}"
    saved = client.put(f"{url}/edit", json={"revision": 0, "shape": "16:9", "clips": clips})
    assert saved.status_code == 200, saved.text
    return client, url, root


def _command_line_files(root: Path) -> dict[Path, bytes]:
    names = (
        "artifact-manifest.json",
        "optimized-timeline.json",
        "soundtrack-selection.json",
        "user-overrides.json",
        "video-project-plan.json",
    )
    files = (root / ".video-agent" / name for name in names)
    return {file: file.read_bytes() for file in files if file.exists()}


def _finished_renders(root: Path) -> set[str]:
    """The films kept so that exporting the same one again is quick."""
    return {film.name for film in (root / ".video-agent" / "render-cache").glob("*.mp4")}


def _export(client: TestClient, url: str) -> bytes:
    response = client.post(f"{url}/export", json={"revision": 1, "resolution": "720p"})
    assert response.status_code == 200, response.text
    return response.content


@pytest.mark.parametrize(
    "use_command_line",
    [
        pytest.param(partial(_shorten_clip, "first"), id="shorten a Clip"),
        pytest.param(partial(_shorten_clip, "command-line-shot"), id="shorten another film's"),
        _choose_a_soundtrack,
        _analyze_before_the_browser_does,
        _save_records_this_editor_cannot_read,
        _approve_another_film,
        _plan_another_film,
    ],
)
def test_the_film_is_the_same_after_using_the_command_line(
    project, use_command_line: Callable[[Path], None]
) -> None:
    client, url, root = project
    film = _export(client, url)
    renders = _finished_renders(root)

    use_command_line(root)
    before = _command_line_files(root)

    assert _export(client, url) == film
    assert _command_line_files(root) == before
    assert len(renders) == 1
    assert _finished_renders(root) == renders, "The same film was rendered again"
