"""Small copies of videos, which the live preview plays in place of the originals."""

import json
import shutil
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from web_export import export_film

from tests import test_hdr_export as hdr
from video_edit_agent import preview_copies, web_api


@pytest.fixture(autouse=True)
def _needs_ffmpeg() -> None:
    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        pytest.skip("FFmpeg and ffprobe are required to make copies")


class Project:
    """A project reached through the web API, as the browser does."""

    def __init__(self, folder: Path) -> None:
        self.client = TestClient(web_api.app, base_url="http://localhost")
        self.id = self.client.post("/api/projects", json={"name": "Copies"}).json()["id"]
        self.folder = folder / self.id
        self.url = f"/api/projects/{self.id}"

    def ask(self, *videos: str) -> dict[str, str]:
        response = self.client.post(f"{self.url}/copies", json={"videos": videos})
        assert response.status_code == 202, response.text
        return response.json()["copies"]

    def wait_for(self, video: str, state: str) -> None:
        deadline = time.monotonic() + 120
        while (now := self.ask(video)[video]) != state:
            assert time.monotonic() < deadline, f"{video} is still {now}, not {state}"
            assert now != "failed"
            time.sleep(0.02)

    def download(self, video: str, path: Path) -> Path:
        response = self.client.get(f"{self.url}/copies/{video}")
        assert response.status_code == 200, response.text
        assert response.headers["content-type"] == "video/mp4"
        path.write_bytes(response.content)
        return path


@pytest.fixture
def project(tmp_path: Path, monkeypatch) -> Iterator[Project]:
    monkeypatch.setattr(web_api, "PROJECTS_DIR", tmp_path / "projects")
    yield Project(tmp_path / "projects")
    web_api._copies.close()  # Nothing is left running, even after a failure.


def _footage(path: Path, *options: str, size: str = "1920x1080", seconds: float = 3) -> None:
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i"]
        + [f"testsrc2=size={size}:rate=30:duration={seconds}"]
        + ["-f", "lavfi", "-i", f"sine=duration={seconds}"]
        + ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac"]
        + [*options, str(path)],
        check=True,
    )


def _probe(video: Path, entries: str, *options: str) -> dict:
    probe = ["ffprobe", "-v", "error", *options, "-of", "json", "-show_entries", entries]
    output = subprocess.run([*probe, str(video)], check=True, capture_output=True, text=True)
    return json.loads(output.stdout)


def _picture_times(video: Path) -> list[float]:
    frames = _probe(video, "frame=pts_time", "-select_streams", "v:0")["frames"]
    return [float(frame["pts_time"]) for frame in frames]


def test_a_copy_is_small_and_browsers_can_play_it(project, tmp_path) -> None:
    _footage(project.folder / "source" / "camera.mkv", "-c:v", "ffv1", "-c:a", "flac")

    assert project.ask("source/camera.mkv") == {"source/camera.mkv": "waiting"}
    project.wait_for("source/camera.mkv", "ready")

    copy = project.download("source/camera.mkv", tmp_path / "copy.mp4")
    streams = _probe(copy, "stream=codec_name,pix_fmt,width,height")["streams"]
    assert streams == [
        {"codec_name": "h264", "pix_fmt": "yuv420p", "width": 1280, "height": 720},
        {"codec_name": "aac"},
    ]
    # The project's own list of footage doesn't grow.
    assert [video.name for video in web_api.discover_videos(project.folder)] == ["camera.mkv"]


def test_times_in_a_copy_match_the_original(project, tmp_path) -> None:
    # An iPhone's pictures are unevenly spaced, and it records tall videos sideways.
    source = project.folder / "source" / "phone.mov"
    uneven = ["-vf", "setpts='N/30/TB+0.004*mod(N,3)/TB'", "-fps_mode", "passthrough"]
    _footage(tmp_path / "sideways.mov", *uneven, "-video_track_timescale", "600")
    subprocess.run(
        ["ffmpeg", "-v", "error", "-display_rotation", "-90", "-i", tmp_path / "sideways.mov"]
        + ["-c", "copy", source],
        check=True,
    )

    project.ask("source/phone.mov")
    project.wait_for("source/phone.mov", "ready")

    copy = project.download("source/phone.mov", tmp_path / "copy.mp4")
    assert len(_picture_times(source)) == 90
    assert _picture_times(copy) == pytest.approx(_picture_times(source), abs=0.0005)
    (picture, _sound) = _probe(copy, "stream=width,height")["streams"]
    assert picture == {"width": 720, "height": 1280}


def test_a_copy_of_hdr_footage_has_the_colors_chrome_shows(project, tmp_path) -> None:
    hdr._hdr_footage(project.folder / "source" / "iphone.mov")

    project.ask("source/iphone.mov")
    project.wait_for("source/iphone.mov", "ready")

    copy = project.download("source/iphone.mov", tmp_path / "copy.mp4")
    hdr._assert_marked_bt709(copy)
    hdr._assert_colors(hdr._colors(copy, 1), hdr.CHROME_HLG)


def _seconds(video: Path) -> float:
    return float(_probe(video, "format=duration")["format"]["duration"])


def _analyze(project: Project, monkeypatch, work: Callable[[], None]) -> None:
    def understand_folder(*_args, **_options):
        work()
        raise RuntimeError("Stopped by the test")

    allow_all = SimpleNamespace(require=lambda *_names: None)
    monkeypatch.setattr(web_api, "probe_runtime_capabilities", lambda _path: allow_all)
    monkeypatch.setattr(web_api, "understand_folder", understand_folder)
    monkeypatch.setattr(web_api.ai_helper, "check", lambda: None)
    project.client.post(f"{project.url}/analyze")


def _export(project: Project, monkeypatch, work: Callable[[], None]) -> None:
    def render(*_args, output_path: Path, **_options):
        work()
        output_path.write_bytes(b"film")

    monkeypatch.setattr(web_api, "render_approved_shot_timeline", render)
    clip = {
        "scene_id": "1",
        "source_video_path": "source/long.mp4",
        "start_seconds": 0,
        "end_seconds": 2,
    }
    web_api.write_json_atomic(
        project.folder / ".video-agent" / "understanding.json", {"scenes": [clip]}
    )
    edit = {"revision": 0, "shape": "16:9", "clips": [{**clip, "clip_id": "1"}]}
    assert project.client.put(f"{project.url}/edit", json=edit).status_code == 200
    export_film(project.client, project.url, revision=1)


@pytest.mark.parametrize("start", [_analyze, _export])
def test_a_copy_waits_for_other_work_and_is_made_again(
    project, tmp_path, monkeypatch, start
) -> None:
    _footage(tmp_path / "long.mp4", size="1280x720", seconds=30)
    with (tmp_path / "long.mp4").open("rb") as footage:
        response = project.client.post(f"{project.url}/media", files={"files": footage})
    assert response.status_code == 201, response.text
    project.ask("source/long.mp4")
    project.wait_for("source/long.mp4", "making")

    working, done = threading.Event(), threading.Event()

    def work() -> None:
        working.set()
        assert done.wait(60)

    other = threading.Thread(target=start, args=(project, monkeypatch, work))
    other.start()
    assert working.wait(30)
    project.wait_for("source/long.mp4", "waiting")
    time.sleep(1)
    assert project.ask("source/long.mp4") == {"source/long.mp4": "waiting"}
    assert project.client.get(f"{project.url}/copies/source/long.mp4").status_code == 404

    done.set()
    other.join()
    project.wait_for("source/long.mp4", "ready")
    copy = project.download("source/long.mp4", tmp_path / "copy.mp4")
    assert _seconds(copy) == pytest.approx(30, abs=0.05)


def test_a_copy_is_made_again_after_the_server_stops(project, tmp_path) -> None:
    _footage(project.folder / "source" / "long.mp4", size="1280x720", seconds=30)
    with project.client:
        project.ask("source/long.mp4")
        project.wait_for("source/long.mp4", "making")

    assert project.client.get(f"{project.url}/copies/source/long.mp4").status_code == 404
    project.wait_for("source/long.mp4", "ready")
    copy = project.download("source/long.mp4", tmp_path / "copy.mp4")
    assert _seconds(copy) == pytest.approx(30, abs=0.05)


def test_a_video_that_cannot_be_copied_is_reported(project) -> None:
    (project.folder / "source" / "broken.mp4").write_bytes(b"not a video")
    _footage(project.folder / "source" / "good.mp4", size="640x360")

    project.ask("source/broken.mp4", "source/good.mp4")
    project.wait_for("source/good.mp4", "ready")

    videos = ["source/broken.mp4", "source/good.mp4"]
    assert project.ask(*videos) == dict(zip(videos, ["failed", "ready"], strict=True))


@pytest.mark.parametrize("video", ["project.json", "../other/source/clip.mp4", "source/gone.mp4"])
def test_only_the_projects_own_videos_are_copied(project, video) -> None:
    _footage(project.folder / "source" / "good.mp4", size="640x360")

    assert project.ask(video, "source/good.mp4") == {video: "failed", "source/good.mp4": "waiting"}
    assert project.client.get(f"{project.url}/copies/{video}").status_code == 404


def test_a_replaced_video_gets_a_new_copy(project, tmp_path) -> None:
    source = project.folder / "source" / "trip.mp4"
    _footage(source, size="640x360", seconds=2)
    project.ask("source/trip.mp4")
    project.wait_for("source/trip.mp4", "ready")

    _footage(tmp_path / "new.mp4", size="640x360", seconds=4)
    (tmp_path / "new.mp4").replace(source)

    # The old copy isn't played meanwhile.
    assert project.client.get(f"{project.url}/copies/source/trip.mp4").status_code == 404
    assert project.ask("source/trip.mp4") == {"source/trip.mp4": "waiting"}
    project.wait_for("source/trip.mp4", "ready")
    copy = project.download("source/trip.mp4", tmp_path / "copy.mp4")
    assert _seconds(copy) == pytest.approx(4, abs=0.05)
    # The old one doesn't stay on the disk.
    assert len(list((project.folder / ".video-agent").rglob("*trip*"))) == 1


def test_a_video_replaced_while_its_copy_is_made_gets_a_new_copy(project, tmp_path) -> None:
    source = project.folder / "source" / "trip.mp4"
    _footage(source, size="1280x720", seconds=30)
    _footage(tmp_path / "new.mp4", size="640x360", seconds=4)
    project.ask("source/trip.mp4")
    project.wait_for("source/trip.mp4", "making")
    time.sleep(0.5)  # FFmpeg has opened the old video by now.

    (tmp_path / "new.mp4").replace(source)

    project.wait_for("source/trip.mp4", "ready")
    copy = project.download("source/trip.mp4", tmp_path / "copy.mp4")
    assert _seconds(copy) == pytest.approx(4, abs=0.05)


def test_browsers_check_that_a_video_is_still_the_same(project) -> None:
    _footage(project.folder / "source" / "trip.mp4", size="640x360")
    project.ask("source/trip.mp4")
    project.wait_for("source/trip.mp4", "ready")

    for kind in ("media", "copies"):
        response = project.client.get(f"{project.url}/{kind}/source/trip.mp4")
        assert response.headers["cache-control"] == "no-cache"
        assert response.headers["etag"]


def test_a_video_missing_for_a_moment_still_gets_its_copy(project, tmp_path) -> None:
    source = project.folder / "source" / "trip.mp4"
    _footage(source, size="640x360")
    with web_api._copies.paused():
        project.ask("source/trip.mp4")
        source.rename(tmp_path / "trip.mp4")
    _footage(project.folder / "source" / "next.mp4", size="640x360")
    project.ask("source/next.mp4")
    project.wait_for("source/next.mp4", "ready")
    assert project.ask("source/trip.mp4") == {"source/trip.mp4": "failed"}

    (tmp_path / "trip.mp4").rename(source)

    project.wait_for("source/trip.mp4", "ready")


def _wait_until_it_fails(project: Project, video: str) -> None:
    deadline = time.monotonic() + 60
    while project.ask(video) != {video: "failed"}:
        assert time.monotonic() < deadline
        time.sleep(0.02)


def test_a_failed_copy_is_tried_again_later(project, monkeypatch) -> None:
    monkeypatch.setattr(preview_copies, "FIRST_RETRY_SECONDS", 1)
    _footage(project.folder / "source" / "trip.mp4", size="640x360")
    # Nothing can be written, as on a full disk.
    blocked = project.folder / ".video-agent" / "preview-copies"
    blocked.parent.mkdir(exist_ok=True)
    blocked.write_bytes(b"")
    project.ask("source/trip.mp4")
    _wait_until_it_fails(project, "source/trip.mp4")

    blocked.unlink()
    time.sleep(1)

    project.wait_for("source/trip.mp4", "ready")


def test_a_bad_video_is_not_tried_over_and_over(project) -> None:
    (project.folder / "source" / "broken.mp4").write_bytes(b"not a video")
    project.ask("source/broken.mp4")
    _wait_until_it_fails(project, "source/broken.mp4")

    until = time.monotonic() + 2
    while time.monotonic() < until:
        assert project.ask("source/broken.mp4") == {"source/broken.mp4": "failed"}
