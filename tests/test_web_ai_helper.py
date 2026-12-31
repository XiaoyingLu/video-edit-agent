"""The editor says when the AI helper, Ollama, can't work, and what to do about it."""

from __future__ import annotations

import sys

import pytest
from test_web_first_draft import FirstDraft
from test_web_first_draft import new_project as new_project  # A fixture.
from test_web_notes import GEMMA, _answer, _change, _note
from test_web_scene_descriptions import Trip
from test_web_scene_descriptions import trip as trip  # A fixture.

from video_edit_agent import resource_manager
from video_edit_agent.resource_manager import MemorySnapshot

NOT_RUNNING = "The AI helper isn't running. You can still edit and export."
OUT_OF_MEMORY = "Your computer ran out of memory. Close some apps and try again."


def _helper(project: Trip | FirstDraft) -> dict:
    return project.client.get("/api/ai-helper").json()


@pytest.fixture
def little_memory(monkeypatch) -> None:
    monkeypatch.setenv("OLLAMA_MIN_MEMORY_GB", "6")
    monkeypatch.setattr(resource_manager, "memory_snapshot", lambda: MemorySnapshot(1.0, "host"))


def test_nothing_is_said_while_the_ai_helper_works(trip) -> None:
    assert _helper(trip) == {"problem": None, "warning": None}


def test_a_stopped_ai_helper_is_a_problem_until_it_runs_again(trip) -> None:
    trip.ollama.stop()
    problem = _helper(trip)["problem"]
    assert problem["message"].startswith(NOT_RUNNING)
    assert trip.ollama.url in problem["details"]

    trip.ollama.start()
    assert _helper(trip)["problem"] is None


@pytest.mark.parametrize(
    ("url", "advice", "other"),
    [
        ("http://host.docker.internal:1", "ollama.com/download", "Restart the editor"),
        ("http://ollama:11434", "Restart the editor", "ollama.com"),
    ],
)
def test_the_advice_fits_where_ollama_runs(trip, monkeypatch, url, advice, other) -> None:
    monkeypatch.setenv("OLLAMA_BASE_URL", url)
    message = _helper(trip)["problem"]["message"]
    assert message.startswith(NOT_RUNNING)
    assert advice in message
    assert other not in message


@pytest.mark.parametrize("version", ["0.24.0", "0.9.12"])
def test_an_old_ollama_has_to_be_updated(trip, version) -> None:
    trip.ollama.version = version
    problem = _helper(trip)["problem"]
    assert problem["message"].startswith("Update Ollama.")
    assert version in problem["details"]
    assert "0.30.0" in problem["details"]


@pytest.mark.parametrize("version", ["0.30.0", "0.100.0", "1.0.0", "0.0.0", "made at home"])
def test_a_new_or_unknown_version_is_not_a_problem(trip, version) -> None:
    trip.ollama.version = version
    assert _helper(trip)["problem"] is None


def test_an_old_ollama_can_run_another_model(trip, monkeypatch) -> None:
    monkeypatch.setenv("OLLAMA_MODEL", "qwen2.5vl:3b")
    trip.ollama.version = "0.24.0"
    assert _helper(trip)["problem"] is None


def test_little_memory_is_a_warning_except_on_a_mac(trip, monkeypatch, little_memory) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    helper = _helper(trip)
    assert helper["problem"] is None
    assert "may not have enough free memory" in helper["warning"]["message"]
    assert "1.0 GB" in helper["warning"]["details"]

    monkeypatch.setattr(sys, "platform", "darwin")
    assert _helper(trip) == {"problem": None, "warning": None}


def test_little_memory_does_not_stop_an_analysis(trip, little_memory) -> None:
    trip.add_footage()
    assert trip.analyze()["analysis_status"] == "completed"


@pytest.mark.parametrize("trouble", ["stopped", "old"])
def test_an_analysis_checks_the_ai_helper_first(trip, trouble) -> None:
    trip.add_footage()
    if trouble == "stopped":
        trip.ollama.stop()
    else:
        trip.ollama.version = "0.24.0"

    project = trip.analyze()
    assert project["analysis_status"] == "failed"
    expected = NOT_RUNNING if trouble == "stopped" else "Update Ollama."
    assert project["analysis_error"].startswith(expected)
    assert project["analysis_error_details"]
    assert trip.questions() == []

    if trouble == "stopped":
        trip.ollama.start()
    trip.ollama.version = "0.30.0"
    project = trip.analyze()
    assert project["analysis_status"] == "completed"
    assert (project["analysis_error"], project["analysis_error_details"]) == (None, None)


def test_an_ai_helper_that_stops_during_an_analysis_is_named(trip) -> None:
    trip.add_footage()
    project = trip.analyze_until_ollama_stops()
    assert "The AI helper" in project["analysis_error"]
    assert "/api/chat" not in project["analysis_error"]
    assert "/api/chat" in project["analysis_error_details"]


@pytest.mark.parametrize(
    "error",
    [
        "model requires more system memory (5.5 GiB) than is available (3.2 GiB)",
        "llama runner process has terminated: signal: killed",
        "cudaMalloc failed: out of memory",
        "Insufficient Memory (00000008:kIOGPUCommandBufferCallbackErrorOutOfMemory)",
    ],
)
def test_an_analysis_says_when_a_model_runs_out_of_memory(trip, error) -> None:
    trip.add_footage()
    trip.ollama.failure = error
    project = trip.analyze()
    assert project["analysis_status"] == "failed"
    assert project["analysis_error"] == OUT_OF_MEMORY
    assert error in project["analysis_error_details"]


def test_the_director_checks_the_ai_helper_first(new_project) -> None:
    film = new_project("red", "blue", "green", "white")
    film.make()
    film.ollama.stop()
    assert film.client.post(f"{film.url}/stories").status_code == 202
    film.ended()
    stories = film.stories()
    assert stories["status"] == "failed"
    assert stories["error"].startswith(NOT_RUNNING)
    assert film.ollama.url in stories["error_details"]


def test_the_director_says_when_a_model_runs_out_of_memory(new_project) -> None:
    film = new_project("red", "blue", "green", "white")
    film.make()
    film.ollama.extra_models.add(GEMMA)
    film.ollama.failure = "model requires more system memory (9.8 GiB) than is available (3 GiB)"
    assert film.client.post(f"{film.url}/stories").status_code == 202
    film.ended()
    assert film.stories()["error"] == OUT_OF_MEMORY
    assert "9.8 GiB" in film.stories()["error_details"]

    stories = _note(film, _answer(_change("slower")))
    assert stories["error"] == OUT_OF_MEMORY
    assert "9.8 GiB" in stories["error_details"]


def test_a_note_checks_the_ai_helper_first(new_project) -> None:
    film = new_project("red", "blue", "green", "white")
    film.make()
    film.ollama.stop()
    stories = _note(film, "")
    assert (stories["status"], stories["note"]) == ("failed", "Change it")
    assert stories["error"].startswith(NOT_RUNNING)
    assert stories["error_details"]
