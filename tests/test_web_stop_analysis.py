"""An analysis can be stopped and continued, and says how far it is."""

from __future__ import annotations

import signal
import threading
import time

import pytest
from test_web_analysis import Footage
from test_web_analysis import footage as footage  # noqa: PLC0414
from test_web_jobs import PROJECTS, editor, wait_until  # noqa: F401
from test_web_jobs import footage as two_scenes  # noqa: F401
from test_web_overlapped_analysis import SlowFinder, _add_urgent_job, _is_done, _so_far, _wait

from video_edit_agent import web_api
from video_edit_agent.understanding import pipeline


def _status(footage: Footage) -> str:
    return footage.client.get(footage.url).json()["analysis_status"]


def _stop(footage: Footage) -> dict:
    answer = footage.client.post(f"{footage.url}/analysis/stop")
    assert answer.status_code == 200, answer.text
    return answer.json()


def _wait_until_free(footage: Footage) -> None:
    """Wait until no job works, after the Scene that was being described when it stopped."""
    _wait(lambda: not web_api._jobs._jobs)


def test_stopping_keeps_finished_work_and_continuing_carries_on(footage) -> None:
    footage.scenes = {"a.mp4": [(0, 2), (2, 4), (4, 6)]}
    footage.add("a.mp4")
    answer = threading.Event()
    footage.during = lambda: None if not footage.described else answer.wait(20)
    footage.client.post(f"{footage.url}/analyze")
    _wait(lambda: len(footage.described) == 1)
    _wait(lambda: _so_far(footage)["videos"][0]["found_scenes"] == 3)

    # It says so at once, although the model is still busy with a Scene.
    assert _stop(footage)["analysis_status"] == "stopped"
    answer.set()
    _wait_until_free(footage)
    assert _status(footage) == "stopped"
    assert footage.client.get(f"{footage.url}/analysis").status_code == 404
    # The Scene that was being described isn't wasted.
    assert [s["described"] for s in _so_far(footage)["scenes"]] == [True, True, False]

    assert footage.analyze() == "completed"
    assert len(footage.described) == 1
    assert len(footage.found()) == 3


def test_finding_scenes_can_be_stopped(footage, monkeypatch) -> None:
    finder = SlowFinder(footage, monkeypatch)
    footage.scenes = {"a.mp4": [(0, 3), (3, 6)], "b.mp4": [(0, 6)]}
    footage.add("a.mp4", "b.mp4")
    footage.client.post(f"{footage.url}/analyze")
    _wait(lambda: finder.looked_at)
    _stop(footage)
    _wait_until_free(footage)
    assert finder.looked_at == ["a.mp4"]
    assert footage.described == []

    finder.go_on(10)
    assert footage.analyze() == "completed"
    assert len(footage.found()) == 3


def test_continuing_at_once_waits_for_the_scene_being_described(footage) -> None:
    footage.scenes = {"a.mp4": [(0, 3), (3, 6)]}
    footage.add("a.mp4")
    answer = threading.Event()
    asked = threading.Event()
    footage.during = lambda: (asked.set(), answer.wait(20))
    footage.client.post(f"{footage.url}/analyze")
    assert asked.wait(10)
    _stop(footage)
    assert footage.client.post(f"{footage.url}/analyze").json()["analysis_status"] == "queued"
    answer.set()
    _wait(lambda: _is_done(footage))
    assert _status(footage) == "completed"
    assert len(footage.described) == 2


def test_a_waiting_analysis_can_be_stopped(footage, monkeypatch) -> None:
    footage.scenes = {"a.mp4": [(0, 6)]}
    footage.add("a.mp4")
    done = threading.Event()
    _add_urgent_job(footage, work=lambda: done.wait(20))
    footage.client.post(f"{footage.url}/analyze")
    assert _status(footage) == "queued"
    _stop(footage)
    done.set()
    _wait_until_free(footage)
    assert _status(footage) == "stopped"
    assert footage.described == []


def test_stopping_changes_nothing_when_no_analysis_is_going_on(footage) -> None:
    footage.scenes = {"a.mp4": [(0, 6)]}
    footage.add("a.mp4")
    assert _stop(footage)["analysis_status"] == "not_started"
    assert footage.analyze() == "completed"
    assert _stop(footage)["analysis_status"] == "completed"
    assert footage.client.post("/api/projects/" + "0" * 32 + "/analysis/stop").status_code == 404


@pytest.mark.parametrize("how", [signal.SIGKILL, signal.SIGTERM], ids=["killed", "stopped"])
def test_a_stopped_analysis_stays_stopped_after_a_restart(editor, two_scenes, how) -> None:  # noqa: F811
    editor.ollama.delay_seconds = 0.5
    project_id = editor.add("Trip", two_scenes)
    wait_until(lambda: editor.questions() == 1)
    url = f"{PROJECTS}/{project_id}"
    assert editor.http.post(f"{url}/analysis/stop").json()["analysis_status"] == "stopped"

    editor.end(how)
    editor.start()
    editor.http.post(f"{url}/open")
    time.sleep(1.5)
    assert editor.status(project_id) == "stopped"
    asked = editor.questions()
    assert asked == 1

    editor.http.post(f"{url}/analyze")
    wait_until(lambda: editor.status(project_id) == "completed")
    assert editor.questions() <= asked + 2


def test_the_progress_never_goes_back_and_the_time_left_needs_an_example(
    footage, monkeypatch
) -> None:
    seen: list[dict] = []
    original = web_api._update_project

    def watch(path, change):
        project = original(path, change)
        if "share_done" in project["analysis_progress"]:
            seen.append(project["analysis_progress"])
        return project

    monkeypatch.setattr(web_api, "_update_project", watch)
    footage.scenes = {"a.mp4": [(0, 2), (2, 4), (4, 6)], "b.mp4": [(0, 3), (3, 6)]}
    footage.add("a.mp4", "b.mp4")
    footage.during = lambda: time.sleep(0.4)  # Longer than finding takes.
    assert footage.analyze() == "completed"

    shares = [progress["share_done"] for progress in seen]
    assert shares == sorted(shares)
    assert 0 <= shares[0] < 0.5
    assert shares[-1] == 1
    for progress in seen:
        if progress["completed_scenes"] < 2:
            assert progress["seconds_left"] is None
    left = [p["seconds_left"] for p in seen if p["event"] == "scene_completed"]
    assert 0.3 < left[-2] < 3  # One Scene of 0.4 seconds, on a computer that can be slow.
    assert left[-1] == 0


def test_the_time_left_never_counts_a_scene_that_was_just_described(footage, monkeypatch) -> None:
    finder = SlowFinder(footage, monkeypatch)
    footage.scenes = {"a.mp4": [(0, 3), (3, 6)], "b.mp4": [(0, 6)]}
    footage.add("a.mp4", "b.mp4")
    seen: list[dict] = []
    original, observation = web_api._update_project, pipeline.FrameObservation

    def watch(path, change):
        project = original(path, change)
        seen.append(project["analysis_progress"])
        return project

    def second_video() -> list[dict]:
        starts = [progress for progress in seen if progress["event"] == "scene_detection_started"]
        return starts[1:]

    def observe(**details):
        """Go on to the second video just after its second Scene was described."""
        if len(footage.described) == 2 and not second_video():
            finder.go_on()
            _wait(lambda: bool(second_video()))
        return observation(**details)

    monkeypatch.setattr(web_api, "_update_project", watch)
    monkeypatch.setattr(pipeline, "FrameObservation", observe)
    assert footage.client.post(f"{footage.url}/analyze").status_code == 202
    finder.go_on(2)
    _wait(lambda: bool(second_video()))
    finder.go_on(2)
    _wait(lambda: _is_done(footage))

    assert _status(footage) == "completed"
    assert second_video()[0]["completed_scenes"] == 1
    assert second_video()[0]["seconds_left"] is None  # One finished Scene isn't enough to tell.
