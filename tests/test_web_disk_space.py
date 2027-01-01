"""People find out that something won't fit before they wait for it."""

from __future__ import annotations

import errno
import json
import shutil
import signal
import subprocess
import tempfile
from collections import namedtuple
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_web_exports import QUICK, Film
from test_web_exports import footage as footage  # A fixture.
from test_web_jobs import Editor
from test_web_jobs import editor as editor  # A fixture.
from web_export import ended_export

from video_edit_agent import disk_space, uploads, web_api
from video_edit_agent.rendering import shot_renderer

GB = 1_000_000_000


@pytest.fixture
def free_space(monkeypatch):
    """Set how much space is free."""

    def set_free(free: int) -> None:
        usage = namedtuple("usage", "total used free")
        monkeypatch.setattr(disk_space.shutil, "disk_usage", lambda _path: usage(free, 0, free))

    set_free(100 * GB)
    return set_free


@pytest.fixture
def http(tmp_path: Path, monkeypatch, free_space) -> TestClient:
    monkeypatch.setattr(web_api, "PROJECTS_DIR", tmp_path / "projects")
    return TestClient(web_api.app, base_url="http://localhost", raise_server_exceptions=False)


@pytest.fixture
def url(http) -> str:
    return "/api/projects/" + http.post("/api/projects", json={"name": "Trip"}).json()["id"]


def _files(*videos: bytes) -> list:
    return [("files", (f"{n}.mp4", video)) for n, video in enumerate(videos, start=1)]


def _left(projects: Path) -> set[str]:
    """Return every file and folder of the projects, except what describes a project."""
    paths = {path.relative_to(projects).as_posix() for path in projects.rglob("*")}
    return {path.split("/", 1)[1] for path in paths if "/" in path and "project.json" not in path}


def _full_disk() -> OSError:
    return OSError(errno.ENOSPC, "No space left on device")


def test_the_page_can_ask_whether_videos_fit(http, free_space) -> None:
    free_space(3 * GB)
    ask = "/api/disk-space?upload_bytes="
    assert http.get(f"{ask}{3 * GB}").json() == {"problem": None}
    problem = http.get(f"{ask}{5 * GB + 1}").json()["problem"]
    assert problem["message"].startswith("These videos need 5.1 GB, but only 3.0 GB is free.")
    # It goes once there is space.
    free_space(6 * GB)
    assert http.get(f"{ask}{5 * GB + 1}").json() == {"problem": None}


def test_an_upload_that_does_not_fit_is_refused_before_anything_is_read(
    http, url, free_space, monkeypatch
) -> None:
    async def receive(*_args) -> None:
        raise AssertionError("The upload was read")

    monkeypatch.setattr(web_api, "receive_files", receive)
    free_space(1_000_000)
    refused = http.post(f"{url}/media", files=_files(b"v" * 2_000_000))
    assert refused.status_code == 507
    assert "need 3 MB, but only 1 MB is free" in refused.json()["detail"]
    assert http.get(url).json()["media"] == []


def test_videos_are_saved_only_once(http, url, monkeypatch) -> None:
    """Uploads don't go through the system's temporary folder, which would take the space twice."""

    def refuse(*_args, **_options):
        raise AssertionError("The upload was saved in the temporary folder")

    monkeypatch.setattr(tempfile, "SpooledTemporaryFile", refuse)
    monkeypatch.setattr("starlette.formparsers.SpooledTemporaryFile", refuse)
    videos = [bytes(range(256)) * 20_000, b"--boundary\r\n" * 1000, b""]
    added = http.post(f"{url}/media", files=_files(*videos))
    assert added.status_code == 201, added.text
    media = added.json()["media"]
    assert [Path(item["path"]).read_bytes() for item in media] == videos
    assert [item["size_bytes"] for item in media] == [len(video) for video in videos]
    assert _left(web_api.PROJECTS_DIR) == {"source", "source/1.mp4", "source/2.mp4", "source/3.mp4"}


@pytest.mark.parametrize("name", ["../../x.mp4", "..\\..\\x.mp4", "/etc/x.mp4"])
def test_a_file_name_never_leads_out_of_the_project(http, url, name) -> None:
    media = http.post(f"{url}/media", files=[("files", (name, b"v"))]).json()["media"]
    assert media[0]["name"] == "x.mp4"
    assert Path(media[0]["path"]).parent.name == "source"


def test_names_in_other_alphabets_are_kept(http, url) -> None:
    media = http.post(f"{url}/media", files=[("files", ('海 "é".mp4', b"v"))]).json()["media"]
    assert media[0]["name"].startswith("海")


@pytest.mark.parametrize(
    ("body", "kind"),
    [
        (b"", "multipart/form-data; boundary=b"),
        (b"--b\r\nnonsense", "multipart/form-data; boundary=b"),
        (
            b'--b\r\nContent-Disposition: form-data; name="files"; filename="a.mp4"\r\n\r\nhalf',
            "multipart/form-data; boundary=b",
        ),
        (b"{}", "application/json"),
        (b"x", "multipart/form-data"),
    ],
)
def test_a_broken_upload_adds_nothing(http, url, body, kind) -> None:
    refused = http.post(f"{url}/media", content=body, headers={"Content-Type": kind})
    assert refused.status_code == 400
    assert _left(web_api.PROJECTS_DIR) == {"source"}


def test_a_disk_that_fills_up_during_an_upload_keeps_earlier_videos(http, url, monkeypatch) -> None:
    http.post(f"{url}/media", files=_files(b"earlier"))
    write = uploads._Receiver._write

    def fill(self, data, start, end) -> None:
        if len(self.files) == 2:
            raise _full_disk()
        write(self, data, start, end)

    monkeypatch.setattr(uploads._Receiver, "_write", fill)
    failed = http.post(f"{url}/media", files=_files(b"first", b"second"))
    assert failed.status_code == 507
    assert failed.json()["detail"].startswith("Your disk filled up, so these videos weren't added.")
    assert [item["name"] for item in http.get(url).json()["media"]] == ["1.mp4"]
    assert _left(web_api.PROJECTS_DIR) == {"source", "source/1.mp4"}


def test_an_upload_that_ended_with_the_editor_is_removed(editor: Editor) -> None:
    project_id = editor.http.post("/api/projects", json={"name": "Trip"}).json()["id"]
    editor.end(signal.SIGKILL)
    unfinished = editor.projects / f".{project_id}-upload-abc"
    unfinished.mkdir()
    (unfinished / "0000.upload").write_bytes(b"half a video")
    other = editor.projects / ".something-upload-else"
    other.mkdir()
    editor.start()
    assert not unfinished.exists()
    assert other.exists()


def test_an_export_that_may_not_fit_gives_a_warning(
    footage, tmp_path, monkeypatch, http, free_space
) -> None:
    film = Film(http, tmp_path / "projects", footage)
    ask = f"{film.url}/exports/space"
    assert http.get(ask).json() == {"warning": None}

    free_space(2_000_000)
    warning = http.get(ask).json()["warning"]["message"]
    assert "Making it can take up to 12 MB, and 2 MB is free." in warning
    # 4K needs more, and what is left out needs nothing.
    assert "up to 47 MB" in http.get(ask, params={"resolution": "4k"}).json()["warning"]["message"]
    # It is only a warning.
    with http:
        assert ended_export(http, film.url, film.export(QUICK))["status"] == "completed"


def test_big_footage_needs_space_for_prepared_clips(
    footage, tmp_path, monkeypatch, http, free_space
) -> None:
    film = Film(http, tmp_path / "projects", footage)
    free_space(50_000_000)
    assert http.get(f"{film.url}/exports/space").json() == {"warning": None}
    monkeypatch.setattr(shot_renderer, "too_big_to_open_together", lambda _streams: True)
    assert http.get(f"{film.url}/exports/space").json()["warning"]


def test_the_estimate_covers_a_video_with_much_detail(tmp_path) -> None:
    """The estimate is compared with a real export's settings on moving detail."""
    if not shutil.which("ffmpeg"):
        pytest.skip("FFmpeg is needed")
    source = "mandelbrot=size=1280x720:rate=24"
    command = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", source, "-t", "3"]
    video, prepared = tmp_path / "film.mp4", tmp_path / "prepared.mov"
    settings = ["-c:v", "libx264", "-pix_fmt", "yuv420p"]
    subprocess.run([*command, *settings, "-preset", "medium", "-crf", "20", video], check=True)
    settings += ["-preset", "ultrafast", "-crf", "8", "-g", "1"]
    subprocess.run([*command, *settings, prepared], check=True)
    estimate = disk_space.export_bytes(3, 1280, 720, 24)
    both = disk_space.export_bytes(3, 1280, 720, 24, prepared_seconds=3)
    assert video.stat().st_size < estimate < 20 * video.stat().st_size
    assert prepared.stat().st_size < both - estimate < 20 * prepared.stat().st_size


def test_a_missing_video_gives_no_warning(footage, tmp_path, http, free_space) -> None:
    film = Film(http, tmp_path / "projects", footage)
    (film.root / "source" / "1.mp4").unlink()
    free_space(1)
    assert http.get(f"{film.url}/exports/space").json() == {"warning": None}


def test_a_disk_that_fills_up_during_an_export_leaves_nothing_of_it(
    footage, tmp_path, monkeypatch, http
) -> None:
    film = Film(http, tmp_path / "projects", footage)
    left_when_saved = []
    end_export = web_api._end_export

    def end(path, export_id, outcome) -> bool:
        left_when_saved.extend((path / "exports").glob("*"))
        return end_export(path, export_id, outcome)

    def fill(_path, *, output_path: Path, **_options) -> None:
        output_path.write_bytes(b"half a video")
        raise _full_disk()

    monkeypatch.setattr(web_api, "_end_export", end)
    with http:
        whole = film.export(QUICK)
        assert ended_export(http, film.url, whole)["status"] == "completed"
        left_when_saved.clear()
        monkeypatch.setattr(web_api, "render_approved_shot_timeline", fill)
        failed = ended_export(http, film.url, film.export(QUICK))
    assert failed["error"] == "Your disk is full. Free up some space and try again."
    # The half video goes first, so that there is room to save what happened.
    assert [path.name for path in left_when_saved] == [f"video-{whole}.mp4"]
    film.expect_only(whole)


def test_a_change_that_cannot_be_saved_says_that_the_disk_is_full(http, url, monkeypatch) -> None:
    def fill(*_args) -> None:
        raise _full_disk()

    before = json.dumps(http.get(url).json())
    monkeypatch.setattr(web_api, "write_json_atomic", fill)
    failed = http.patch(url, json={"name": "Other"})
    assert failed.status_code == 507
    assert failed.json()["detail"] == "Your disk is full. Free up some space and try again."
    assert json.dumps(http.get(url).json()) == before
