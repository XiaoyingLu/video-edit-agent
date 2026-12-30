"""An export is a saved job: it needs no open page, can be cancelled, and leaves a whole video.

Most of these tests run the real server, because only that can be killed partway through.
"""

from __future__ import annotations

import json
import signal
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_web_jobs import PROJECTS, Editor, editor, wait_until  # noqa: F401
from web_export import ended_export, export_film, start_export

from video_edit_agent import web_api
from video_edit_agent.jobs import MAX_CRASHES
from video_edit_agent.rendering import clip_preparation
from video_edit_agent.rendering.errors import RenderError

QUICK = {"resolution": "720p", "frame_rate": 24}
# Long enough to do something meanwhile.
SLOW = {"resolution": "4k", "frame_rate": 30}


@pytest.fixture(scope="module")
def footage(tmp_path_factory) -> Path:
    video = tmp_path_factory.mktemp("footage") / "beach.mp4"
    command = ["ffmpeg", "-v", "error", "-f", "lavfi"]
    command += ["-i", "testsrc2=size=640x360:rate=30:duration=6"]
    command += ["-f", "lavfi", "-i", "sine=duration=6", "-c:v", "libx264", "-c:a", "aac"]
    command += ["-preset", "ultrafast", "-pix_fmt", "yuv420p", "-movflags", "+faststart"]
    subprocess.run([*command, str(video)], check=True)
    return video


class Film:
    """A project whose film shows its footage, reached over HTTP."""

    def __init__(self, http, projects: Path, *videos: Path, name: str = "Trip") -> None:
        self.http = http
        project_id = http.post(PROJECTS, json={"name": name}).json()["id"]
        self.url = f"{PROJECTS}/{project_id}"
        self.root = projects / project_id
        self.revision = 0
        self.clips = []
        for number, video in enumerate(videos, start=1):
            (self.root / "source" / f"{number}.mp4").write_bytes(video.read_bytes())
            clip = {"scene_id": str(number), "source_video_path": f"source/{number}.mp4"}
            self.clips.append({**clip, "start_seconds": 0, "end_seconds": 6})
        found = json.dumps({"scenes": self.clips})
        (self.root / ".video-agent").mkdir(exist_ok=True)
        (self.root / ".video-agent" / "understanding.json").write_text(found)
        self.clips = [{**clip, "clip_id": clip["scene_id"]} for clip in self.clips]
        self.trim(6)

    def trim(self, end: float) -> None:
        """Save the film with every Clip ending at the same moment."""
        clips = [{**clip, "end_seconds": end} for clip in self.clips]
        edit = {"revision": self.revision, "shape": "16:9", "clips": clips}
        saved = self.http.put(f"{self.url}/edit", json=edit)
        assert saved.status_code == 200, saved.text
        self.revision = saved.json()["revision"]

    def export(self, settings: dict) -> str:
        return start_export(self.http, self.url, revision=self.revision, **settings)

    def cancel(self, export_id: str) -> dict:
        answer = self.http.post(f"{self.url}/exports/{export_id}/cancel")
        assert answer.status_code == 200, answer.text
        return next(export for export in answer.json()["exports"] if export["id"] == export_id)

    def shown(self) -> dict[str, dict]:
        exports = self.http.get(f"{self.url}/exports").json()["exports"]
        return {export["id"]: export for export in exports}

    def status(self, export_id: str) -> str:
        return self.shown()[export_id]["status"]

    def wait_until_running(self, export_id: str) -> None:
        wait_until(lambda: self.shown()[export_id].get("share_done", 0) > 0)

    def download(self, export_id: str):
        return self.http.get(f"{self.url}/exports/{export_id}/video")

    def expect_only(self, *export_ids: str) -> None:
        """Check that exports leave nothing but these videos, once they have tidied up."""
        folders = ["exports", ".video-agent/exports", ".video-agent/workspaces"]

        def names() -> set[str]:
            return {path.name for folder in folders for path in (self.root / folder).glob("*")}

        wait_until(lambda: names() == {f"video-{export_id}.mp4" for export_id in export_ids}, 10)


@pytest.fixture
def film(editor, footage) -> Film:  # noqa: F811
    return Film(editor.http, editor.projects, footage)


def _seconds(video: bytes, path: Path) -> float:
    path.write_bytes(video)
    probe = ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0"]
    return float(subprocess.run([*probe, str(path)], check=True, capture_output=True).stdout)


def test_an_export_shows_its_progress_and_can_be_downloaded_later(film, editor) -> None:  # noqa: F811
    export_id = film.export({"resolution": "4k", "frame_rate": 24})
    seen: list[float] = []

    def ended() -> bool:
        export = film.shown()[export_id]
        if export["status"] == "running" and export["share_done"] not in seen:
            seen.append(export["share_done"])
        return export["status"] not in {"waiting", "running"}

    wait_until(ended, 300)

    assert seen == sorted(seen)
    assert len([share for share in seen if 0 < share < 1]) >= 3
    editor.end(signal.SIGTERM)
    editor.start()
    (export,) = film.shown().values()
    assert (export["status"], export["resolution"], export["frame_rate"]) == ("completed", "4k", 24)
    assert export["created_at"].startswith("20")
    video = film.download(export_id)
    assert (video.status_code, video.headers["content-type"]) == (200, "video/mp4")
    assert 'filename="Trip.mp4"' in video.headers["content-disposition"]
    film.expect_only(export_id)


def test_the_video_is_the_film_as_it_was_when_asked_for(film, tmp_path) -> None:
    running = film.export(SLOW)
    film.trim(4)
    waiting = film.export(QUICK)
    film.trim(1)

    assert ended_export(film.http, film.url, running)["status"] == "completed"
    assert ended_export(film.http, film.url, waiting)["status"] == "completed"

    lengths = [_seconds(film.download(e).content, tmp_path / e) for e in (running, waiting)]
    assert lengths == [pytest.approx(6, abs=0.15), pytest.approx(4, abs=0.15)]
    assert film.http.get(f"{film.url}/edit").json()["clips"][0]["end_seconds"] == 1


def test_one_export_runs_at_a_time(film, editor, footage) -> None:  # noqa: F811
    other = Film(editor.http, editor.projects, footage, name="Other")
    first = film.export(SLOW)
    second = other.export(QUICK)
    third = film.export(QUICK)
    # Looking at another project doesn't change the order.
    other.http.post(f"{other.url}/open")

    film.wait_until_running(first)
    while film.status(first) == "running":
        states = (other.status(second), film.status(third))
        if film.status(first) == "running":
            assert states == ("waiting", "waiting")

    assert film.status(first) == "completed"
    assert ended_export(other.http, other.url, second)["status"] == "completed"
    assert ended_export(film.http, film.url, third)["status"] == "completed"


def test_a_cancelled_export_leaves_nothing_and_lets_the_next_one_start(film) -> None:
    before = (film.root / "edit.json").read_bytes()
    running, waiting, last = film.export(SLOW), film.export(SLOW), film.export(QUICK)
    film.wait_until_running(running)

    assert film.cancel(waiting)["status"] == "cancelled"
    assert film.status(running) == "running"
    assert film.cancel(running)["status"] == "cancelled"
    assert film.cancel(running)["status"] == "cancelled"

    assert ended_export(film.http, film.url, last)["status"] == "completed"
    assert (film.status(running), film.status(waiting)) == ("cancelled", "cancelled")
    assert film.download(running).status_code == 404
    film.expect_only(last)
    assert (film.root / "edit.json").read_bytes() == before
    # A finished one can't be cancelled any more.
    assert film.cancel(last)["status"] == "completed"
    # Trying again replaces what gave no video.
    again = film.export(QUICK)
    assert ended_export(film.http, film.url, again)["status"] == "completed"
    assert list(film.shown()) == [again, last]


@pytest.mark.parametrize("how", [signal.SIGKILL, signal.SIGTERM], ids=["killed", "stopped"])
def test_an_export_starts_again_after_a_restart(film, editor, tmp_path, how) -> None:  # noqa: F811
    running, waiting = film.export(SLOW), film.export(QUICK)
    film.wait_until_running(running)
    film.trim(1)

    editor.end(how)
    assert not list((film.root / "exports").glob("*"))
    editor.start()

    assert ended_export(film.http, film.url, running)["status"] == "completed"
    assert ended_export(film.http, film.url, waiting)["status"] == "completed"
    video = film.download(running).content
    assert _seconds(video, tmp_path / "film.mp4") == pytest.approx(6, abs=0.15)
    film.expect_only(running, waiting)


def test_an_export_that_keeps_stopping_the_server_is_given_up(film, editor) -> None:  # noqa: F811
    export_id = film.export(SLOW)
    for _ in range(MAX_CRASHES):
        film.wait_until_running(export_id)
        editor.end(signal.SIGKILL)
        editor.start()

    export = film.shown()[export_id]
    assert export["status"] == "failed"
    assert "The editor stopped" in export["error"]
    film.expect_only()


@pytest.fixture
def broken(footage, tmp_path) -> Path:
    """A video that says how long it is, but whose pictures can't be read."""
    video = bytearray(footage.read_bytes())
    pictures = video.index(b"mdat") + 4
    video[pictures:] = bytes(len(video) - pictures)
    path = tmp_path / "broken.mp4"
    path.write_bytes(video)
    return path


def _here(tmp_path: Path, monkeypatch, *videos: Path) -> Film:
    """A film in this process, so that a test can change how the server works."""
    projects = tmp_path / "projects"
    monkeypatch.setattr(web_api, "PROJECTS_DIR", projects)
    return Film(TestClient(web_api.app, base_url="http://localhost"), projects, *videos)


@pytest.mark.parametrize("prepared", [False, True], ids=["together", "one at a time"])
def test_a_failure_names_the_clip_that_caused_it(
    footage, broken, tmp_path, monkeypatch, prepared
) -> None:
    if prepared:
        monkeypatch.setattr(clip_preparation, "MEMORY_LIMIT_BYTES", 0)
    film = _here(tmp_path, monkeypatch, footage, broken, footage)
    before = (film.root / "edit.json").read_bytes()

    export = ended_export(film.http, film.url, film.export(QUICK))

    assert (export["status"], export["clip_id"]) == ("failed", "2")
    assert export["error"] == "Clip 2 stopped the export. Its video, 2.mp4, could not be read."
    assert "Decode error rate" in export["details"]
    assert film.download(export["id"]).status_code == 404
    film.expect_only()
    assert (film.root / "edit.json").read_bytes() == before

    # Once the footage is back, the film can be exported.
    (film.root / "source" / "2.mp4").write_bytes(footage.read_bytes())
    assert export_film(film.http, film.url, revision=film.revision, **QUICK)


def test_a_missing_or_unreadable_video_names_its_clip(footage, tmp_path, monkeypatch) -> None:
    film = _here(tmp_path, monkeypatch, footage, footage)
    video = film.root / "source" / "2.mp4"

    video.write_bytes(b"not a video")
    unreadable = ended_export(film.http, film.url, film.export(QUICK))
    video.unlink()
    missing = ended_export(film.http, film.url, film.export(QUICK))

    assert (unreadable["clip_id"], missing["clip_id"]) == ("2", "2")
    assert "2.mp4, could not be read" in unreadable["error"]
    assert "Invalid data found" in unreadable["details"]
    assert "2.mp4 is missing" in missing["error"]
    # Only the last one that gave no video is still shown.
    assert list(film.shown()) == [missing["id"]]


def test_a_failure_of_the_computer_blames_no_clip(footage, tmp_path, monkeypatch) -> None:
    film = _here(tmp_path, monkeypatch, footage)
    memory = RenderError("FFmpeg was stopped by the system")
    memory.out_of_memory = True
    memory.clip_index = 0
    for error, message in (
        (memory, "Your computer ran out of memory."),
        (RenderError("av_write_frame(): No space left on device"), "Your disk is full."),
        (RuntimeError("Something odd"), "The video could not be made."),
    ):

        def fail(*_args, error=error, **_options) -> None:
            raise error

        monkeypatch.setattr(web_api, "render_approved_shot_timeline", fail)
        export = ended_export(film.http, film.url, film.export(QUICK))
        assert export["status"] == "failed"
        assert export["error"].startswith(message)
        assert export["details"] == str(error)
        assert "clip_id" not in export


def test_a_video_that_somebody_deleted_is_not_offered(footage, tmp_path, monkeypatch) -> None:
    film = _here(tmp_path, monkeypatch, footage)
    export_id = film.export(QUICK)
    assert ended_export(film.http, film.url, export_id)["status"] == "completed"

    (film.root / "exports" / f"video-{export_id}.mp4").unlink()

    assert not film.shown()
    assert film.download(export_id).status_code == 404
    assert film.download("../../edit").status_code == 404
