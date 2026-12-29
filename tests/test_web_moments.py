"""Drafts use the sharpest, steadiest and best-lit moments of each Scene."""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from video_edit_agent import moments, web_api

VIDEO = "source/trip.mp4"
# What is wrong with a part of a video, and the FFmpeg filter that does it.
FAULTS = {
    "blurred": "boxblur=6:2:enable='{when}'",
    "shaking": "crop=w=iw*0.9:h=ih*0.9"
    ":x='iw*0.05+iw*0.03*{when}*sin(t*22)':y='ih*0.05+ih*0.04*{when}*cos(t*17)'",
    "dark": "lutyuv=y=val*0.12:enable='{when}'",
}


def _film(path: Path, seconds: int, *faults: tuple[str, float, float]) -> None:
    """Make a video that pans slowly over a detailed picture, with faults in parts of it."""
    picture = "mandelbrot=size=1280x720:rate=1:maxiter=300"
    filters = [
        "trim=end_frame=1,loop=loop=-1:size=1,setpts=N/30/TB,fps=30",
        "crop=w=640:h=360:x='100+t*8':y=180",
    ]
    filters += [
        FAULTS[fault].format(when=f"between(t,{start},{end})") for fault, start, end in faults
    ]
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", picture, "-t", str(seconds)]
        + ["-vf", ",".join([*filters, "format=yuv420p"]), "-preset", "veryfast", str(path)],
        check=True,
    )


class Trip:
    """An analyzed project whose footage and Scenes the test decides."""

    def __init__(self, client: TestClient, projects: Path) -> None:
        self.client = client
        project_id = client.post("/api/projects", json={"name": "Trip"}).json()["id"]
        self.url, self.root = f"/api/projects/{project_id}", projects / project_id

    def film(self, seconds: int, *faults: tuple[str, float, float]) -> None:
        _film(self.root / VIDEO, seconds, *faults)

    def analyzed(self, *scenes: tuple[float, float]) -> None:
        """Pretend that an earlier version of the editor has found these Scenes."""
        found = [
            {
                "scene_id": f"s{index}",
                "source_video_path": VIDEO,
                "start_seconds": start,
                "end_seconds": end,
                "summary": f"Scene {index}",
            }
            for index, (start, end) in enumerate(scenes)
        ]
        path = self.root / ".video-agent" / "understanding.json"
        web_api.write_json_atomic(path, {"scenes": found})
        web_api._update_project(self.root, lambda saved: saved.update(analysis_status="completed"))

    def measured(self) -> None:
        """Rate the moments, as the analysis does."""
        moments.measure_videos(self.root, [VIDEO])

    def drafted(self, length: str = "") -> list[tuple[float, float]]:
        """Return the Clips of the first draft."""
        if length:
            self.client.patch(self.url, json={"target_duration": length})
        assert self.client.post(f"{self.url}/open").status_code == 200
        return _times(self.edit())

    def edit(self) -> dict:
        return self.client.get(f"{self.url}/edit").json()

    def use(self, *beats: list[str]) -> dict:
        beats = [{"name": "Part", "line": "Line.", "scene_ids": ids} for ids in beats]
        story = {"title": "Nap", "idea": "A nap.", "beats": beats}
        body = {"revision": self.edit()["revision"], "story": story}
        answer = self.client.post(f"{self.url}/draft", json=body)
        assert answer.status_code == 200, answer.text
        return answer.json()


def _times(edit: dict) -> list[tuple[float, float]]:
    return [
        (clip["start_seconds"], clip["end_seconds"]) for clip in edit["clips"] if clip["included"]
    ]


def _avoid(clips: list[tuple[float, float]], start: float, end: float) -> bool:
    """Whether the Clips stay out of a bad part, give or take half a second at its edges."""
    return all(last <= start + 0.5 or first >= end - 0.5 for first, last in clips)


@pytest.fixture
def trip(tmp_path: Path, monkeypatch) -> Iterator[Trip]:
    if shutil.which("ffmpeg") is None:
        pytest.skip("FFmpeg is required to make videos")
    monkeypatch.setattr(web_api, "PROJECTS_DIR", tmp_path)
    with TestClient(web_api.app, base_url="http://localhost") as client:
        yield Trip(client, tmp_path)


@pytest.mark.parametrize("fault", FAULTS)
def test_the_first_draft_avoids_a_bad_part(trip, fault) -> None:
    trip.film(12, (fault, 4, 7))
    trip.analyzed((0, 12))
    trip.measured()

    clips = trip.drafted()

    # The good parts on both sides of it become a Clip each.
    assert len(clips) == 2
    assert _avoid(clips, 4, 7)
    assert sum(end - start for start, end in clips) > 7.5


@pytest.mark.parametrize("fault", FAULTS)
def test_a_short_draft_starts_where_a_scene_is_good(trip, fault) -> None:
    trip.film(10, (fault, 0, 5))
    trip.analyzed((0, 10))
    trip.measured()
    [(start, end)] = trip.drafted("4 seconds")
    assert start >= 4.5
    assert end - start == pytest.approx(4)


def test_a_long_scene_supplies_several_clips_without_repeating_a_moment(trip) -> None:
    trip.film(24, ("blurred", 5, 8), ("dark", 14, 17))
    trip.analyzed((0, 24))
    trip.measured()

    clips = trip.drafted("15 seconds")

    assert len(clips) >= 2
    assert _avoid(clips, 5, 8) and _avoid(clips, 14, 17)
    assert all(end <= start for (_, end), (start, _) in zip(clips, clips[1:], strict=False))
    assert sum(end - start for start, end in clips) == pytest.approx(13, abs=2)
    assert len({clip["clip_id"] for clip in trip.edit()["clips"]}) == len(clips)


def test_clips_stay_inside_their_scene(trip) -> None:
    trip.film(12, ("shaking", 0, 4))
    trip.analyzed((0, 6), (6, 12))
    trip.measured()
    trip.drafted()
    limits = {"s0": (0, 6), "s1": (6, 12)}
    for clip in trip.edit()["clips"]:
        start, end = limits[clip["scene_id"]]
        assert start <= clip["start_seconds"] < clip["end_seconds"] <= end


def test_a_scene_without_a_good_moment_still_gets_a_clip(trip) -> None:
    trip.film(4, ("shaking", 0, 4))
    trip.analyzed((0, 4))
    trip.measured()
    assert trip.drafted()


def test_a_story_uses_the_best_moments_for_all_the_clips_it_cuts(trip) -> None:
    trip.film(30, ("blurred", 0, 4), ("shaking", 18, 24))
    trip.analyzed((0, 12), (12, 30))
    trip.measured()
    clip = {"scene_id": "s1", "source_video_path": VIDEO, "start_seconds": 12, "end_seconds": 30}
    body = {"revision": 0, "shape": "16:9", "clips": [{**clip, "clip_id": "1"}]}
    trip.client.put(f"{trip.url}/edit", json=body)
    trip.client.patch(trip.url, json={"target_duration": "10 seconds"})

    cut = trip.use(["s0"], ["s1"])

    # "s0" had no Clip. The one from "s1" was the whole Scene, which shakes in the middle.
    assert {clip["scene_id"] for clip in cut["clips"]} == {"s0", "s1"}
    assert _avoid(_times(cut), 0, 4) and _avoid(_times(cut), 18, 24)


def test_clips_of_a_beat_stay_in_filming_order_and_repeat_nothing(trip) -> None:
    trip.film(18)
    trip.analyzed((0, 6), (6, 12), (12, 18))
    trip.measured()
    # A Clip that belongs to "s1" shows the end of "s0" too, because the Scenes have moved.
    clip = {"clip_id": "1", "scene_id": "s1", "source_video_path": VIDEO}
    body = {"revision": 0, "shape": "16:9"}
    body["clips"] = [{**clip, "start_seconds": 4, "end_seconds": 11}]
    trip.client.put(f"{trip.url}/edit", json=body)

    cut = trip.use(["s2", "s0", "s1"])

    assert [clip["scene_id"] for clip in cut["clips"]] == ["s0", "s1", "s2"]
    assert _times(cut)[:2] == [(0, 4), (4, 11)]


def test_moments_are_worked_out_once_and_again_for_a_replaced_video(trip, monkeypatch) -> None:
    trip.film(4)
    trip.analyzed((0, 4))
    trip.measured()
    saved = (trip.root / moments.MOMENTS).read_bytes()
    with monkeypatch.context() as patch:
        patch.setattr(moments, "_measure", lambda *_args: pytest.fail("measured again"))
        trip.analyzed((0, 2), (2, 4))  # Scenes that move need nothing new.
        trip.measured()
    assert (trip.root / moments.MOMENTS).read_bytes() == saved

    trip.film(6, ("dark", 0, 3))
    assert moments.read_ratings(trip.root) == {}
    trip.measured()
    assert (trip.root / moments.MOMENTS).read_bytes() != saved


def test_a_project_analyzed_earlier_gets_its_moments_when_it_is_opened(trip) -> None:
    trip.film(6)
    trip.analyzed((0, 6))
    changed = trip.client.get(trip.url).json()["updated_at"]

    trip.client.post(f"{trip.url}/open")

    deadline = time.monotonic() + 20
    while VIDEO not in moments.read_ratings(trip.root):
        assert time.monotonic() < deadline, "The moments were never rated"
        time.sleep(0.02)
    while trip.client.get(trip.url).json().get("moments_status") == "running":
        assert time.monotonic() < deadline, "Rating the moments never ended"
        time.sleep(0.02)
    # Opening a project isn't a change, so it keeps its place in the list.
    assert trip.client.get(trip.url).json()["updated_at"] == changed


def test_a_video_that_cannot_be_measured_still_gets_a_draft(trip) -> None:
    (trip.root / VIDEO).write_bytes(b"This is not a video.")
    trip.analyzed((0, 100))
    trip.measured()
    assert sum(end - start for start, end in trip.drafted("30 seconds")) == pytest.approx(30)
    assert json.loads((trip.root / moments.MOMENTS).read_text())["videos"][VIDEO]["times"] == []
