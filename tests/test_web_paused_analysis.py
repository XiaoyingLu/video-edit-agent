"""An analysis finds the Scenes without the AI helper, then waits for it and carries on."""

from __future__ import annotations

import signal
import threading
import time

import pytest
from test_web_exports import QUICK, Film
from test_web_exports import film as film  # A fixture.
from test_web_jobs import Editor, wait_until
from test_web_jobs import editor as editor  # A fixture.
from test_web_jobs import footage as footage  # A fixture.
from test_web_scene_descriptions import Trip
from test_web_scene_descriptions import trip as trip  # A fixture.
from web_export import ended_export

from video_edit_agent import web_api
from video_edit_agent.understanding import pipeline

MODEL = "qwen3-vl:2b-instruct"
NOT_RUNNING = "The AI helper isn't running. You can still edit and export."


@pytest.fixture(autouse=True)
def check_often(monkeypatch) -> None:
    """Look for the AI helper more often. The tests with their own server keep the real time."""
    monkeypatch.setattr(web_api, "CHECK_PAUSED_SECONDS", 0.1)
    monkeypatch.setattr(pipeline, "_CHECK_AGAIN_SECONDS", 0.1)


def _take_away(trip: Trip, what: str) -> None:
    if what == "stopped":
        trip.ollama.stop()
    elif what == "missing model":
        trip.ollama.missing_models.add(MODEL)
    else:
        trip.ollama.version = "0.24.0"


def _bring_back(trip: Trip) -> None:
    trip.ollama.delay_seconds = 0
    trip.ollama.missing_models.clear()
    trip.ollama.version = "0.40.16"
    trip.ollama.stop()
    trip.ollama.start()


def _wait_for(trip: Trip, status: str, seconds: float = 20) -> dict:
    wait_until(lambda: trip.client.get(trip.url).json()["analysis_status"] == status, seconds)
    return trip.client.get(trip.url).json()


@pytest.mark.parametrize(
    ("what", "says"),
    [
        ("stopped", NOT_RUNNING),
        ("missing model", "isn't downloaded yet"),
        ("old", "Update Ollama."),
    ],
)
def test_without_the_ai_helper_the_scenes_are_found_and_wait_for_it(trip, what, says) -> None:
    trip.add_footage()
    _take_away(trip, what)

    project = trip.analyze()

    assert project["analysis_status"] == "paused"
    assert says in project["analysis_error"]
    assert project["analysis_error_details"]
    assert trip.questions() == []
    so_far = trip.client.get(f"{trip.url}/analysis/so-far").json()
    assert [video["status"] for video in so_far["videos"]] == ["describing"]
    assert len(so_far["scenes"]) == 2
    for scene in so_far["scenes"]:
        assert (scene["problem"], scene["described"]) == (None, False)
        assert len(scene["observations"]) == 3
        for picture in scene["observations"]:
            frame = trip.client.get(f"{trip.url}/frames/{picture['frame_path']}")
            assert frame.status_code == 200

    # Nobody has to do anything in the editor.
    _bring_back(trip)
    project = _wait_for(trip, "completed")
    assert (project["analysis_error"], project["analysis_error_details"]) == (None, None)
    assert len(trip.questions()) == 2
    assert [scene["problem"] for scene in trip.found()["scenes"]] == [None, None]


@pytest.mark.parametrize("what", ["stopped", "missing model"])
def test_an_analysis_that_loses_the_ai_helper_repeats_nothing_later(trip, what) -> None:
    trip.add_footage()
    trip.ollama.delay_seconds = 0.4
    assert trip.client.post(f"{trip.url}/analyze").status_code == 202
    wait_until(lambda: len(trip.questions()) == 2)
    _take_away(trip, what)

    project = _wait_for(trip, "paused")
    assert project["analysis_error"].startswith(NOT_RUNNING if what == "stopped" else "Analysis")
    assert project["analysis_progress"]["completed_scenes"] == 1
    assert project["analysis_progress"]["total_scenes"] == 2
    trip.ollama.requests.clear()

    _bring_back(trip)
    _wait_for(trip, "completed")
    assert len(trip.questions()) == 1
    assert [scene["problem"] for scene in trip.found()["scenes"]] == [None, None]


def test_a_failure_while_the_ai_helper_goes_away_is_not_the_scenes_fault(trip) -> None:
    trip.add_footage()
    trip.ollama.failure = "llama runner process has terminated: EOF"
    trip.ollama.delay_seconds = 0.4
    assert trip.client.post(f"{trip.url}/analyze").status_code == 202
    # A model that fails is asked once more.
    wait_until(lambda: len(trip.questions()) == 2)
    trip.ollama.version = "0.24.0"

    _wait_for(trip, "paused")
    trip.ollama.failure = None
    _bring_back(trip)
    _wait_for(trip, "completed")
    assert [scene["problem"] for scene in trip.found()["scenes"]] == [None, None]


def test_descriptions_start_as_soon_as_the_ai_helper_is_there(trip, monkeypatch) -> None:
    """Finding the Scenes of a long video can take minutes."""
    trip.add_footage(name="a.mp4")
    trip.add_footage(name="b.mp4")
    trip.ollama.stop()
    go_on = threading.Event()
    detect = pipeline.detect_scenes

    def detect_slowly(video, *args, **options):
        if video.name == "b.mp4":
            assert go_on.wait(20)
        return detect(video, *args, **options)

    monkeypatch.setattr(pipeline, "detect_scenes", detect_slowly)
    try:
        assert trip.client.post(f"{trip.url}/analyze").status_code == 202

        def progress() -> dict:
            return trip.client.get(trip.url).json()["analysis_progress"]

        wait_until(lambda: progress().get("total_scenes") == 2)
        wait_until(lambda: progress().get("is_describing") is False)
        trip.ollama.start()
        wait_until(lambda: len(trip.questions()) == 2)
        wait_until(lambda: progress().get("is_describing") is True)
        assert trip.client.get(trip.url).json()["analysis_status"] == "running"
    finally:
        go_on.set()
    _wait_for(trip, "completed")
    about_scenes = [q for q in trip.questions() if "pictures" in q["format"]["properties"]]
    assert len(about_scenes) == 4


def test_the_message_changes_with_the_problem(trip) -> None:
    trip.add_footage()
    trip.ollama.stop()
    assert trip.analyze()["analysis_status"] == "paused"

    trip.ollama.missing_models.add(MODEL)
    trip.ollama.start()
    wait_until(lambda: MODEL in trip.client.get(trip.url).json()["analysis_error_details"])
    assert trip.client.get(trip.url).json()["analysis_status"] == "paused"


def test_a_paused_analysis_can_be_stopped(trip) -> None:
    trip.add_footage()
    trip.ollama.stop()
    assert trip.analyze()["analysis_status"] == "paused"

    stopped = trip.client.post(f"{trip.url}/analysis/stop").json()
    assert stopped["analysis_status"] == "stopped"
    trip.ollama.start()
    time.sleep(0.5)
    assert trip.client.get(trip.url).json()["analysis_status"] == "stopped"
    assert trip.questions() == []
    assert trip.analyze()["analysis_status"] == "completed"


def test_footage_can_be_added_while_an_analysis_is_paused(trip) -> None:
    trip.add_footage(name="a.mp4")
    trip.ollama.stop()
    assert trip.analyze()["analysis_status"] == "paused"

    trip.add_footage(name="b.mp4")
    assert trip.analyze()["analysis_status"] == "paused"
    so_far = trip.client.get(f"{trip.url}/analysis/so-far").json()
    assert len(so_far["scenes"]) == 4

    trip.ollama.start()
    _wait_for(trip, "completed")
    assert trip.found()["scene_count"] == 4


@pytest.mark.parametrize("how", [signal.SIGKILL, signal.SIGTERM], ids=["killed", "stopped"])
def test_a_paused_analysis_stays_paused_after_a_restart(editor: Editor, footage, how) -> None:
    editor.ollama.stop()
    project_id = editor.add("Trip", footage)
    wait_until(lambda: editor.status(project_id) == "paused")

    editor.end(how)
    editor.start()

    project = editor.project(project_id)
    assert project["analysis_status"] == "paused"
    assert project["analysis_error"].startswith(NOT_RUNNING)
    editor.ollama.start()
    wait_until(lambda: editor.status(project_id) == "completed", 10)
    assert editor.questions() == 2


def test_a_paused_analysis_holds_up_nothing_else(editor: Editor, film: Film, footage) -> None:
    editor.ollama.stop()
    first = editor.add("First", footage)
    wait_until(lambda: editor.status(first) == "paused")

    export = film.export(QUICK)
    assert ended_export(film.http, film.url, export)["status"] == "completed"
    # Another project's Scenes are found too.
    second = editor.add("Second", footage)
    wait_until(lambda: editor.status(second) == "paused")
    assert editor.status(first) == "paused"

    editor.ollama.start()
    wait_until(lambda: {editor.status(first), editor.status(second)} == {"completed"})
    assert editor.questions() == 4
