"""Work carries on after the server restarts, one project at a time.

These tests run the real server, because only that can be killed partway through its work.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import httpx2
import pytest
from fake_ollama import FakeOllama

PROJECTS = "/api/projects"


class Editor:
    """The editor's server, which can be stopped, killed and started again."""

    def __init__(self, folder: Path, ollama: FakeOllama) -> None:
        self.projects = folder / "projects"
        self.ollama = ollama
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        self._command = [sys.executable, "-m", "uvicorn", "video_edit_agent.web_api:app"]
        self._command += ["--port", str(port), "--log-level", "warning"]
        self._options = {
            "cwd": folder,
            "env": {
                **os.environ,
                "VIDEO_PROJECTS_DIR": str(self.projects),
                "VISION_PROVIDER": "ollama",
                "OLLAMA_BASE_URL": ollama.url,
                "OLLAMA_REGISTRY_URL": ollama.url,
                "OLLAMA_MODEL": "qwen3-vl:2b-instruct",
                "OLLAMA_MIN_MEMORY_GB": "0.01",
            },
        }
        self.http = httpx2.Client(base_url=f"http://127.0.0.1:{port}", timeout=30)
        self._process: subprocess.Popen | None = None

    def start(self) -> None:
        self._process = subprocess.Popen(self._command, **self._options)

        def answers() -> bool:
            assert self._process.poll() is None, "The server stopped by itself"
            try:
                return self.http.get(PROJECTS).status_code == 200
            except httpx2.TransportError:
                return False

        wait_until(answers)

    def end(self, how: signal.Signals) -> None:
        self._process.send_signal(how)
        self._process.wait(timeout=20)

    def add(self, name: str, footage: Path) -> str:
        """Make a project with footage, and start analyzing it."""
        project_id = self.http.post(PROJECTS, json={"name": name}).json()["id"]
        files = [("files", (footage.name, footage.read_bytes(), "video/mp4"))]
        assert self.http.post(f"{PROJECTS}/{project_id}/media", files=files).status_code == 201
        assert self.http.post(f"{PROJECTS}/{project_id}/analyze").status_code == 202
        return project_id

    def project(self, project_id: str) -> dict:
        return self.http.get(f"{PROJECTS}/{project_id}").json()

    def status(self, project_id: str) -> str:
        return self.project(project_id)["analysis_status"]

    def questions(self) -> int:
        """How often the model has been asked something."""
        return sum(path == "/api/chat" for path, _ in self.ollama.requests)


def wait_until(ready: Callable[[], bool], seconds: float = 40) -> None:
    deadline = time.monotonic() + seconds
    while not ready():
        assert time.monotonic() < deadline, "It took too long"
        time.sleep(0.05)


@pytest.fixture
def editor(tmp_path: Path) -> Iterator[Editor]:
    with FakeOllama() as ollama:
        editor = Editor(tmp_path, ollama)
        try:
            editor.start()
            yield editor
        finally:
            editor.end(signal.SIGKILL)


@pytest.fixture
def footage(tmp_path: Path) -> Path:
    """A video with two Scenes. The model is asked about each once."""
    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        pytest.skip("FFmpeg and ffprobe are required to analyze videos")
    video = tmp_path / "footage.mp4"
    command = ["ffmpeg", "-v", "error"]
    for color in ("red", "blue"):
        command += ["-f", "lavfi", "-i", f"color={color}:size=320x180:rate=30:duration=3"]
    command += ["-filter_complex", "concat=n=2[v]", "-map", "[v]", "-pix_fmt", "yuv420p"]
    subprocess.run([*command, str(video)], check=True)
    return video


QUESTIONS = 2


@pytest.mark.parametrize("how", [signal.SIGKILL, signal.SIGTERM], ids=["killed", "stopped"])
def test_an_analysis_continues_after_a_restart(editor, footage, how) -> None:
    editor.ollama.delay_seconds = 0.3
    project_id = editor.add("Trip", footage)
    wait_until(lambda: editor.questions() == 2)

    editor.end(how)
    editor.start()

    wait_until(lambda: editor.status(project_id) == "completed")
    assert len(editor.http.get(f"{PROJECTS}/{project_id}/analysis").json()["scenes"]) == 2
    # Only the question that was cut short is asked again.
    assert editor.questions() <= QUESTIONS + 1


def test_a_story_continues_after_a_restart(editor, footage) -> None:
    project_id = editor.add("Trip", footage)
    wait_until(lambda: editor.status(project_id) == "completed")
    analysis = editor.projects / project_id / ".video-agent" / "understanding.json"
    found = json.loads(analysis.read_text())
    found["scenes"] = [{**found["scenes"][0], "scene_id": f"scene-{n}"} for n in range(1, 5)]
    analysis.write_text(json.dumps(found))
    beats = [{"moments": [n], "line": f"Line {n}.", "name": f"Part {n}"} for n in (2, 1, 4)]
    why = {"moments": [4], "reason": "It yawns."}
    story = {"idea": "A nap.", "beats": beats, "title": "Nap", "why": why, "moment": "Asleep."}
    editor.ollama.answer = json.dumps(story)
    editor.ollama.delay_seconds = 0.4
    before = editor.questions()
    assert editor.http.post(f"{PROJECTS}/{project_id}/stories").status_code == 202
    wait_until(lambda: editor.questions() == before + 3)

    editor.end(signal.SIGKILL)
    editor.start()

    wait_until(
        lambda: editor.http.get(f"{PROJECTS}/{project_id}/stories").json()["status"] != "running"
    )
    stories = editor.http.get(f"{PROJECTS}/{project_id}/stories").json()
    assert (stories["status"], stories["draft"]["title"]) == ("ready", "Nap")
    # Two questions about each of the four Scenes, the story, and the Scene that was cut short.
    assert editor.questions() - before <= 11


def test_work_that_keeps_stopping_the_server_is_given_up(editor, footage) -> None:
    editor.ollama.delay_seconds = 60  # No Scene is ever finished.
    project_id = editor.add("Trip", footage)
    # Stopping the editor on purpose isn't the work's fault.
    ends = [signal.SIGTERM] * 3 + [signal.SIGKILL] * 3
    for asked, how in enumerate(ends, start=1):
        wait_until(lambda asked=asked: editor.questions() == asked)
        editor.end(how)
        editor.start()

    project = editor.project(project_id)
    assert project["analysis_status"] == "failed"
    assert "stopped unexpectedly" in project["analysis_error"]

    # The person can still try again.
    editor.ollama.delay_seconds = 0
    assert editor.http.post(f"{PROJECTS}/{project_id}/analyze").status_code == 202
    wait_until(lambda: editor.status(project_id) == "completed")


def test_one_project_is_analyzed_at_a_time_and_the_open_one_goes_first(editor, footage) -> None:
    editor.ollama.delay_seconds = 0.2
    first, second, third = (editor.add(name, footage) for name in ("One", "Two", "Three"))
    assert editor.http.post(f"{PROJECTS}/{second}/open").json()["name"] == "Two"

    finished: list[str] = []

    def all_finished() -> bool:
        projects = {project["id"]: project for project in editor.http.get(PROJECTS).json()}
        running = [p for p in projects.values() if p["analysis_status"] == "running"]
        assert len(running) <= 1
        for project_id, project in projects.items():
            if project["analysis_status"] == "completed" and project_id not in finished:
                finished.append(project_id)
        return len(finished) == 3

    wait_until(all_finished)
    # The others go in the order they were asked for.
    assert finished == [second, first, third]
    # The analysis that had to wait carried on where it was.
    assert editor.questions() == 3 * QUESTIONS


def test_the_open_project_still_goes_first_after_a_restart(editor, footage) -> None:
    editor.ollama.delay_seconds = 0.3
    first, second = (editor.add(name, footage) for name in ("One", "Two"))
    editor.http.post(f"{PROJECTS}/{first}/open")
    wait_until(lambda: editor.status(first) == "running")

    editor.end(signal.SIGKILL)
    editor.start()

    wait_until(lambda: editor.status(first) == "completed")
    assert editor.status(second) != "completed"
    wait_until(lambda: editor.status(second) == "completed")
