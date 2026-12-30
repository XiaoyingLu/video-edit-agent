"""Scenes are described while later ones are still being found, and the page can follow along."""

from __future__ import annotations

import json
import threading
import time

import pytest
from test_web_analysis import Footage
from test_web_analysis import footage as footage  # noqa: PLC0414
from test_web_jobs import PROJECTS, editor, wait_until  # noqa: F401
from test_web_jobs import footage as two_scenes  # noqa: F401
from test_web_scene_descriptions import ANSWER, BAD, Trip
from test_web_scene_descriptions import trip as trip  # noqa: PLC0414

from video_edit_agent import web_api
from video_edit_agent.jobs import JobKind
from video_edit_agent.understanding import pipeline


def _so_far(project: Footage | Trip) -> dict:
    answer = project.client.get(f"{project.url}/analysis/so-far")
    assert answer.status_code == 200, answer.text
    return answer.json()


def _wait(ready, seconds: float = 20) -> None:
    deadline = time.monotonic() + seconds
    while not ready():
        assert time.monotonic() < deadline, "It took too long"
        time.sleep(0.01)


class SlowFinder:
    """Finds the Scenes of a video one at a time, each when the test says so."""

    def __init__(self, footage: Footage, monkeypatch) -> None:
        self._go_on = threading.Semaphore(0)
        self.looked_at: list[str] = []

        def detect(video, *_args, on_scene, check_stop, **_options):
            self.looked_at.append(video.name)
            for scene in footage.scenes[video.name]:
                while not self._go_on.acquire(timeout=0.01):
                    check_stop()
                on_scene(scene)
            while not self._go_on.acquire(timeout=0.01):
                check_stop()
            return footage.scenes[video.name]

        monkeypatch.setattr(pipeline, "detect_scenes", detect)

    def go_on(self, times: int = 1) -> None:
        self._go_on.release(times)


def _is_done(footage: Footage) -> bool:
    status = footage.client.get(footage.url).json()["analysis_status"]
    return status not in {"queued", "running"}


def test_a_scene_is_described_while_the_next_one_is_being_found(footage, monkeypatch) -> None:
    finder = SlowFinder(footage, monkeypatch)
    footage.scenes = {"a.mp4": [(0, 2), (2, 4), (4, 6)], "b.mp4": [(0, 6)]}
    footage.add("a.mp4", "b.mp4")
    assert footage.client.post(f"{footage.url}/analyze").status_code == 202

    _wait(lambda: _so_far(footage)["videos"][0]["status"] == "finding")
    finder.go_on()
    _wait(lambda: len(footage.described) == 1)
    _wait(lambda: _so_far(footage)["videos"][0]["described_scenes"] == 1)

    so_far = _so_far(footage)
    assert [(v["path"], v["status"]) for v in so_far["videos"]] == [
        ("source/a.mp4", "finding"),
        ("source/b.mp4", "waiting"),
    ]
    [scene] = so_far["scenes"]
    assert (scene["start_seconds"], scene["end_seconds"], scene["described"]) == (0, 2, True)
    assert scene["summary"] == "Scene 1"

    finder.go_on(5)
    _wait(lambda: _is_done(footage))
    after = _so_far(footage)
    assert [(v["status"], v["found_scenes"], v["described_scenes"]) for v in after["videos"]] == [
        ("done", 3, 3),
        ("done", 1, 1),
    ]
    assert [{k: v for k, v in s.items() if k != "described"} for s in after["scenes"]] == (
        footage.found()
    )


def test_a_found_scene_has_its_pictures_before_it_is_described(footage, monkeypatch) -> None:
    finder = SlowFinder(footage, monkeypatch)
    footage.scenes = {"a.mp4": [(0, 3), (3, 6)]}
    footage.add("a.mp4")
    answer = threading.Event()
    footage.during = lambda: answer.wait(20)
    footage.client.post(f"{footage.url}/analyze")
    finder.go_on(3)

    _wait(lambda: len(_so_far(footage)["scenes"]) == 2)
    so_far = _so_far(footage)
    assert [scene["described"] for scene in so_far["scenes"]] == [False, False]
    for scene in so_far["scenes"]:
        assert (scene["summary"], scene["problem"]) == ("", None)
        assert len(scene["observations"]) == 3
        for seen in scene["observations"]:
            picture = footage.client.get(f"{footage.url}/frames/{seen['frame_path']}")
            assert picture.status_code == 200
    _wait(lambda: _so_far(footage)["videos"][0]["status"] == "describing")
    answer.set()
    _wait(lambda: _is_done(footage))


def test_the_result_follows_the_finished_list_of_scenes(footage, monkeypatch) -> None:
    """If a Scene turned out differently in the end, that is the one that counts."""

    def detect(_video, *_args, on_scene, **_options):
        on_scene((0, 1))
        on_scene((1, 6))
        return [(0, 1), (1, 3), (3, 6)]

    monkeypatch.setattr(pipeline, "detect_scenes", detect)
    footage.add("a.mp4")
    assert footage.analyze() == "completed"
    found = footage.found()
    assert [(s["start_seconds"], s["end_seconds"]) for s in found] == [(0, 1), (1, 3), (3, 6)]
    assert [s["scene_id"][-4:] for s in found] == ["0001", "0002", "0003"]
    assert all(s["summary"] for s in found)


def test_finding_stops_when_the_model_fails(footage, monkeypatch) -> None:
    finder = SlowFinder(footage, monkeypatch)
    footage.scenes = {"a.mp4": [(0, 3), (3, 6)], "b.mp4": [(0, 6)]}
    footage.add("a.mp4", "b.mp4")
    footage.works_for, footage.described = 0, []
    footage.client.post(f"{footage.url}/analyze")
    finder.go_on()
    _wait(lambda: _is_done(footage))
    assert footage.client.get(footage.url).json()["analysis_status"] == "failed"
    # What was found is kept, with its pictures.
    [scene] = _so_far(footage)["scenes"]
    assert scene["described"] is False
    for seen in scene["observations"]:
        assert footage.client.get(f"{footage.url}/frames/{seen['frame_path']}").status_code == 200


def test_a_video_whose_scenes_were_all_found_is_not_searched_again(footage, monkeypatch) -> None:
    finder = SlowFinder(footage, monkeypatch)
    footage.scenes = {"a.mp4": [(0, 3), (3, 6)], "b.mp4": [(0, 6)]}
    footage.add("a.mp4", "b.mp4")
    allowed = threading.Event()
    footage.during = lambda: allowed.wait(20)
    footage.works_for, footage.described = 1, []
    footage.client.post(f"{footage.url}/analyze")
    finder.go_on(3)
    _wait(lambda: finder.looked_at == ["a.mp4", "b.mp4"])
    allowed.set()
    _wait(lambda: _is_done(footage))
    assert len(footage.described) == 1

    finder.looked_at.clear()
    finder.go_on(10)
    assert footage.analyze() == "completed"

    assert finder.looked_at == ["b.mp4"]
    assert len(footage.described) == 2
    assert len(footage.found()) == 3


def test_videos_that_fail_are_named_while_the_others_go_on(trip) -> None:
    trip.add_file("broken.mp4", b"This is not a video.")
    trip.add_footage()
    trip.ollama.delay_seconds = 0.3
    trip.client.post(f"{trip.url}/analyze")

    _wait(lambda: _so_far(trip)["videos"][0]["status"] == "failed")
    failed, _other = _so_far(trip)["videos"]
    assert failed["path"] == "source/broken.mp4"
    assert failed["reason"] == "The file is damaged, or it isn't a video."
    assert trip.client.get(trip.url).json()["analysis_status"] == "running"
    _wait(lambda: trip.client.get(trip.url).json()["analysis_status"] == "completed")
    assert [video["status"] for video in _so_far(trip)["videos"]] == ["failed", "done"]


def test_a_scene_that_cannot_be_described_says_so_while_the_others_go_on(trip) -> None:
    trip.ollama.first_answers = [BAD, BAD]
    trip.ollama.delay_seconds = 0.2
    trip.add_footage()
    trip.client.post(f"{trip.url}/analyze")
    _wait(lambda: any(scene["problem"] for scene in _so_far(trip)["scenes"]))
    first = _so_far(trip)["scenes"][0]
    assert BAD in first["problem"]
    assert first["described"] is False
    _wait(lambda: trip.client.get(trip.url).json()["analysis_status"] == "completed")

    # Describing it again shows the new description as soon as it is there.
    trip.ollama.answer = json.dumps(ANSWER)
    assert trip.analyze()["analysis_status"] == "completed"
    assert [scene["described"] for scene in _so_far(trip)["scenes"]] == [True, True]


def test_real_footage_gives_scenes_before_it_has_all_been_looked_at(trip, monkeypatch) -> None:
    trip.add_footage()
    live = []
    detect = pipeline.detect_scenes

    def watch(*args, on_scene, **options):
        def found(scene):
            live.append(scene)
            on_scene(scene)

        intervals = detect(*args, on_scene=found, **options)
        live.append("finished")
        return intervals

    monkeypatch.setattr(pipeline, "detect_scenes", watch)
    assert trip.analyze()["analysis_status"] == "completed"
    first, second = trip.found()["scenes"]
    assert live == [(first["start_seconds"], first["end_seconds"]), "finished"]
    assert second["start_seconds"] == first["end_seconds"]


def test_a_project_that_was_never_analyzed_has_nothing_so_far(footage) -> None:
    footage.add("a.mp4")
    so_far = _so_far(footage)
    assert so_far["scenes"] == []
    assert [video["status"] for video in so_far["videos"]] == ["waiting"]


def test_added_footage_shows_beside_what_was_found_before(footage, monkeypatch) -> None:
    footage.scenes = {"a.mp4": [(0, 6)], "b.mp4": [(0, 6)]}
    footage.add("a.mp4")
    assert footage.analyze() == "completed"
    footage.add("b.mp4")
    so_far = _so_far(footage)
    assert [video["status"] for video in so_far["videos"]] == ["done", "waiting"]
    assert len(so_far["scenes"]) == 1


def test_found_scenes_survive_a_killed_server(editor, two_scenes) -> None:  # noqa: F811
    editor.ollama.delay_seconds = 1
    project_id = editor.add("Trip", two_scenes)
    url = f"{PROJECTS}/{project_id}/analysis/so-far"
    wait_until(lambda: len(editor.http.get(url).json()["scenes"]) == 2)
    before = editor.http.get(url).json()["scenes"]

    editor.end(9)
    editor.ollama.stop()
    editor.start()

    after = editor.http.get(url).json()["scenes"]
    assert [(s["scene_id"], s["observations"]) for s in after] == [
        (s["scene_id"], s["observations"]) for s in before
    ]


def _add_urgent_job(footage: Footage, work=lambda: None) -> threading.Event:
    """Add work that goes before the analysis. The event says when it ran."""
    ran = threading.Event()
    kind = JobKind(
        name="urgent",
        order=-1,
        run=lambda *_: (ran.set(), work()),
        is_active=lambda _project: False,
        show_waiting=lambda _project: None,
        give_up=lambda _project: None,
    )
    web_api._jobs.add(kind, footage.url.split("/")[-1])
    return ran


def test_other_work_waits_for_the_scene_being_described(footage, monkeypatch) -> None:
    """Otherwise two models would be asked at once."""
    finder = SlowFinder(footage, monkeypatch)
    footage.scenes = {"a.mp4": [(0, 3), (3, 6)]}
    footage.add("a.mp4")
    asked, answer = threading.Event(), threading.Event()
    footage.during = lambda: (asked.set(), answer.wait(20))
    footage.client.post(f"{footage.url}/analyze")
    finder.go_on()
    assert asked.wait(20)
    urgent_ran = _add_urgent_job(footage)
    finder.go_on(2)  # Finding goes on, and reports.
    assert not urgent_ran.wait(0.7)

    answer.set()
    assert urgent_ran.wait(5)
    _wait(lambda: _is_done(footage))
    assert len(footage.found()) == 2


def test_other_work_can_start_while_nothing_is_ready_to_describe(footage, monkeypatch) -> None:
    finder = SlowFinder(footage, monkeypatch)
    footage.scenes = {"a.mp4": [(0, 6)]}
    footage.add("a.mp4")
    footage.client.post(f"{footage.url}/analyze")
    _wait(lambda: finder.looked_at)
    assert _add_urgent_job(footage).wait(5)
    finder.go_on(2)
    _wait(lambda: _is_done(footage))
    assert len(footage.found()) == 1


@pytest.fixture(autouse=True)
def _no_leftover_threads():
    before = threading.active_count()
    yield
    deadline = time.monotonic() + 5
    while threading.active_count() > before + 4 and time.monotonic() < deadline:
        time.sleep(0.05)
    assert "find-scenes" not in {thread.name for thread in threading.enumerate()}
