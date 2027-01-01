"""The editor downloads the AI models that are missing, once somebody asks for them."""

from __future__ import annotations

import json
import shutil
import signal
import time
from collections import namedtuple

import pytest
from test_web_first_draft import FirstDraft
from test_web_first_draft import new_project as new_project  # A fixture.
from test_web_jobs import Editor, wait_until
from test_web_jobs import editor as editor  # A fixture.
from test_web_jobs import footage as footage  # A fixture.
from test_web_scene_descriptions import Trip
from test_web_scene_descriptions import trip as trip  # A fixture.

from video_edit_agent import ai_models, web_api

VISION, WRITER, BEST = "qwen3-vl:2b-instruct", "granite4.2:3b", "gemma4:latest"
BOTH_BYTES = 1_930_568_531 + 2_244_023_965
BEST_BYTES = 6_583_656_505
URL = "/api/ai-models"
GB = 1_000_000_000


@pytest.fixture(autouse=True)
def quick_checks(monkeypatch) -> None:
    monkeypatch.setattr(web_api, "CHECK_PAUSED_SECONDS", 0.1)
    monkeypatch.setattr(ai_models, "RETRY_SECONDS", 0.05)
    monkeypatch.setattr(ai_models, "_looked_up", {})


@pytest.fixture
def free_space(monkeypatch):
    """Set how much space is free."""

    def set_free(free: int) -> None:
        usage = namedtuple("usage", "total used free")
        monkeypatch.setattr(ai_models.shutil, "disk_usage", lambda _path: usage(free, 0, free))

    set_free(100 * GB)
    return set_free


@pytest.fixture
def bare(trip: Trip, monkeypatch, free_space) -> Trip:
    """An editor whose Ollama has no models."""
    monkeypatch.setenv("OLLAMA_REGISTRY_URL", trip.ollama.url)
    trip.ollama.missing_models |= {VISION, WRITER}
    return trip


def _models(project: Trip | FirstDraft) -> dict:
    return project.client.get(URL).json()


def _download(project: Trip | FirstDraft, offer: str = "needed"):
    return project.client.post(f"{URL}/{offer}/download")


def _wait_for(project: Trip, offer: str, status: str | None) -> dict | None:
    def now() -> dict | None:
        return _models(project)[offer]

    wait_until(lambda: (now() or {}).get("status") == status, 10)
    return now()


def _pulls(project: Trip | FirstDraft) -> list[dict]:
    return [payload for path, payload in project.ollama.requests if path == "/api/pull"]


def test_missing_models_are_one_offer_and_nothing_downloads_by_itself(bare) -> None:
    offer = _models(bare)["needed"]
    assert offer == {
        "models": [VISION, WRITER],
        "total_bytes": BOTH_BYTES,
        "completed_bytes": 0,
        "status": "missing",
        "problem": None,
    }
    time.sleep(0.3)
    assert _pulls(bare) == []
    # The editor knows the size of its own models, so it asks nobody before the click.
    assert bare.ollama.sizes_asked == []


def test_nothing_is_offered_that_is_there(trip) -> None:
    assert _models(trip)["needed"] is None
    trip.ollama.extra_models.add(BEST)
    assert _models(trip) == {"needed": None, "better_director": None}


def test_only_what_is_missing_is_offered(bare) -> None:
    bare.ollama.missing_models.discard(VISION)
    assert _models(bare)["needed"]["models"] == [WRITER]
    # The best model writes the stories too.
    bare.ollama.extra_models.add(BEST)
    assert _models(bare)["needed"] is None


def test_nothing_is_offered_while_ollama_does_not_answer(bare) -> None:
    bare.ollama.stop()
    assert _models(bare) == {"needed": None, "better_director": None}
    refused = _download(bare)
    assert refused.status_code == 409
    assert "The AI helper isn't running" in refused.json()["detail"]


def test_one_progress_covers_all_models(bare) -> None:
    bare.ollama.pull_seconds = 0.5
    started = _download(bare)
    assert started.status_code == 202
    assert started.json()["needed"]["status"] == "downloading"

    seen = []
    while (offer := _models(bare)["needed"]) is not None:
        assert offer["status"] == "downloading"
        assert offer["models"] == [VISION, WRITER]
        seen.append((offer["completed_bytes"], offer["total_bytes"]))
        time.sleep(0.02)
    done = [completed for completed, _total in seen]
    assert done == sorted(done)
    assert {total for _completed, total in seen} == {BOTH_BYTES}
    assert len(set(done)) > 10
    # The second model goes on where the first one ended.
    assert any(BOTH_BYTES / 2 < completed < BOTH_BYTES for completed in done)
    assert [pull["model"] for pull in _pulls(bare)] == [VISION, WRITER]


def test_models_that_arrive_during_a_check_are_not_offered_again(bare, monkeypatch) -> None:
    bare.ollama.pull_seconds = 0.5
    _download(bare)
    find_missing = ai_models._missing_models
    checks = []

    def finish_meanwhile() -> dict:
        missing = find_missing()
        checks.append(missing["needed"])
        if len(checks) == 1:
            # The file goes once the download is over.
            wait_until(lambda: not (web_api.PROJECTS_DIR / ai_models.DOWNLOADS).exists(), 10)
        return missing

    monkeypatch.setattr(ai_models, "_missing_models", finish_meanwhile)
    assert _models(bare)["needed"] is None
    assert checks[0]  # They were still missing when the check began.


def test_asking_twice_downloads_once(bare) -> None:
    bare.ollama.pull_seconds = 0.3
    _download(bare)
    _download(bare)
    _wait_for(bare, "needed", None)
    assert len(_pulls(bare)) == 2
    # Nor is anything downloaded that is there.
    assert _download(bare).json()["needed"] is None
    assert len(_pulls(bare)) == 2


def test_a_download_can_be_stopped_and_continues_where_it_was(bare) -> None:
    bare.ollama.pull_seconds = 1
    _download(bare)
    wait_until(lambda: _models(bare)["needed"]["completed_bytes"] > 0.4 * GB)
    stopped = bare.client.post(f"{URL}/needed/stop").json()["needed"]
    assert stopped["status"] == "missing"
    time.sleep(0.2)
    kept = bare.ollama.pulled[VISION]
    time.sleep(0.3)
    assert bare.ollama.pulled[VISION] == kept

    _download(bare)
    wait_until(lambda: _models(bare)["needed"]["completed_bytes"] > 0)
    assert _models(bare)["needed"]["completed_bytes"] >= kept
    _wait_for(bare, "needed", None)


def test_a_download_waits_for_ollama_and_continues(bare) -> None:
    bare.ollama.pull_seconds = 1
    _download(bare)
    wait_until(lambda: _models(bare)["needed"]["completed_bytes"] > 0.4 * GB)
    bare.ollama.stop()
    waiting = _wait_for(bare, "needed", "waiting")
    assert waiting["completed_bytes"] > 0.4 * GB
    assert waiting["problem"]["message"].startswith("The AI helper isn't running.")
    assert waiting["problem"]["details"]
    kept = bare.ollama.pulled[VISION]

    bare.ollama.start()
    assert _wait_for(bare, "needed", "downloading")["problem"] is None
    wait_until(lambda: _models(bare)["needed"]["completed_bytes"] > kept)
    _wait_for(bare, "needed", None)


def test_a_short_interruption_is_not_a_failure(bare) -> None:
    bare.ollama.pull_failures = ["max retries exceeded: EOF"] * 2
    _download(bare)
    _wait_for(bare, "needed", None)
    assert len(_pulls(bare)) == 4


def test_a_download_that_keeps_failing_says_so_and_can_be_tried_again(bare) -> None:
    error = "max retries exceeded: dial tcp: lookup registry.ollama.ai: no such host"
    bare.ollama.pull_failures = [error] * 10
    _download(bare)
    failed = _wait_for(bare, "needed", "failed")
    assert "Check your internet connection" in failed["problem"]["message"]
    assert error in failed["problem"]["details"]
    assert failed["completed_bytes"] > 0
    assert 0 < len(_pulls(bare)) < 10
    bare.ollama.pull_failures.clear()

    assert _download(bare).json()["needed"]["status"] == "downloading"
    _wait_for(bare, "needed", None)


def test_a_model_that_does_not_exist_fails_at_once(bare, monkeypatch) -> None:
    monkeypatch.setenv("OLLAMA_MODEL", "typo:1b")
    _download(bare)
    failed = _wait_for(bare, "needed", "failed")
    assert "typo:1b" in failed["problem"]["message"]
    assert len(_pulls(bare)) == 1


def test_it_is_refused_when_it_clearly_will_not_fit(bare, free_space) -> None:
    free_space(3 * GB)
    refused = _download(bare)
    assert refused.status_code == 507
    assert "4.2 GB" in refused.json()["detail"]
    assert "3.0 GB is free" in refused.json()["detail"]
    # It stays there until it is asked for again.
    assert _models(bare)["needed"]["status"] == "failed"
    assert _models(bare)["needed"]["problem"]["message"] == refused.json()["detail"]
    assert _pulls(bare) == []

    free_space(5 * GB)
    assert _download(bare).status_code == 202
    # What the first download still needs isn't free for another.
    bare.ollama.pull_seconds = 2
    assert _download(bare, "better_director").status_code == 507


def test_only_the_rest_of_a_download_has_to_fit(bare, free_space) -> None:
    bare.ollama.pulled[VISION] = 1_800_000_000
    bare.ollama.pull_failures = ["max retries exceeded"] * 10
    _download(bare)
    _wait_for(bare, "needed", "failed")
    bare.ollama.pull_failures.clear()
    free_space(3 * GB)
    assert _download(bare).status_code == 202
    _wait_for(bare, "needed", None)


def test_a_disk_that_fills_up_is_named(bare, free_space) -> None:
    bare.ollama.pull_failures = ["write /models/blobs/sha256-1-partial: no space left on device"]
    _download(bare)
    wait_until(lambda: bool(_pulls(bare)))
    failed = _wait_for(bare, "needed", "failed")
    assert failed["problem"]["message"].startswith("The disk is full.")


@pytest.mark.parametrize(
    ("ollama_url", "folder"),
    [
        # On a Mac, only the shared projects folder is on the Mac's disk.
        ("http://host.docker.internal:11434", "projects"),
        # In Docker, Ollama's volume is on the same disk as the editor's own files.
        ("http://ollama:11434", "/"),
        # Another computer's disk can't be seen.
        ("http://192.168.1.20:11434", None),
    ],
)
def test_the_disk_that_has_the_models_is_measured(
    tmp_path, monkeypatch, ollama_url, folder
) -> None:
    measured = []
    usage = namedtuple("usage", "free")

    def disk_usage(path):
        measured.append(str(path))
        return usage(7)

    monkeypatch.setenv("OLLAMA_BASE_URL", ollama_url)
    monkeypatch.setattr(ai_models.shutil, "disk_usage", disk_usage)
    monkeypatch.setattr(ai_models, "_models_folder", lambda: None)
    projects = tmp_path / "projects"
    projects.mkdir()
    free = ai_models.free_bytes(projects)
    expected = {"projects": str(projects), None: None}.get(folder, folder)
    assert (free, measured) == ((7, [expected]) if expected else (None, []))


def test_a_models_folder_that_is_private_does_not_stop_a_download(bare, tmp_path) -> None:
    """On Linux, Ollama can be another user."""
    private = tmp_path / "ollama"
    (private / "models").mkdir(parents=True)
    private.chmod(0)
    try:
        bare.ollama.missing_models.discard(VISION)
        bare.ollama.models_folder = str(private / "models")
        assert _download(bare).status_code == 202
        _wait_for(bare, "needed", None)
    finally:
        private.chmod(0o700)


def test_models_on_an_external_disk_are_never_refused(bare, monkeypatch, free_space) -> None:
    monkeypatch.setattr(ai_models, "_host", lambda: "host.docker.internal")
    bare.ollama.missing_models.discard(VISION)
    free_space(1)
    assert _download(bare).status_code == 507
    bare.ollama.models_folder = "/Volumes/Big/ollama"
    assert _download(bare).status_code == 202


def test_people_with_other_models_are_offered_those(bare, monkeypatch) -> None:
    monkeypatch.setenv("OLLAMA_MODEL", "my-vision:7b")
    monkeypatch.setenv("VIDEO_STORY_MODEL", "my-writer")
    bare.ollama.model_sizes |= {"my-vision:7b": 5 * GB, "my-writer:latest": 1 * GB}
    offer = _models(bare)["needed"]
    assert (offer["models"], offer["total_bytes"]) == (["my-vision:7b", "my-writer"], 6 * GB)
    _models(bare)
    assert sorted(bare.ollama.sizes_asked) == ["my-vision:7b", "my-writer:latest"]  # Once.

    _download(bare)
    # Ollama lists the second one as "my-writer:latest".
    _wait_for(bare, "needed", None)


def test_an_unknown_size_is_not_made_up(bare, monkeypatch) -> None:
    monkeypatch.setenv("OLLAMA_MODEL", "my-vision:7b")
    monkeypatch.setenv("OLLAMA_REGISTRY_URL", "http://127.0.0.1:9")
    assert _models(bare)["needed"]["total_bytes"] is None
    bare.ollama.model_sizes["my-vision:7b"] = 5 * GB
    assert _download(bare).status_code == 202
    _wait_for(bare, "needed", None)


def test_the_better_director_is_a_separate_offer(trip, monkeypatch, free_space) -> None:
    monkeypatch.setenv("OLLAMA_REGISTRY_URL", trip.ollama.url)
    trip.ollama.missing_models.add(WRITER)
    offer = _models(trip)["better_director"]
    assert (offer["models"], offer["total_bytes"]) == ([BEST], BEST_BYTES)
    assert offer["status"] == "missing"

    _download(trip)
    _wait_for(trip, "needed", None)
    assert [pull["model"] for pull in _pulls(trip)] == [WRITER]
    assert _models(trip)["better_director"]["status"] == "missing"

    _download(trip, "better_director")
    _wait_for(trip, "better_director", None)
    # On a Mac, Ollama would otherwise choose another kind of this model, larger and untried.
    assert _pulls(trip)[-1] == {"model": BEST, "runner": "llamacpp"}


def test_the_better_director_is_not_offered_if_it_would_not_be_used(trip, monkeypatch) -> None:
    monkeypatch.setenv("VIDEO_STORY_MODEL", WRITER)
    assert _models(trip)["better_director"] is not None  # It would still look at the footage.
    monkeypatch.setenv("VIDEO_STORY_VISION_MODEL", VISION)
    assert _models(trip)["better_director"] is None
    # Someone who chose it needs it.
    monkeypatch.setenv("VIDEO_STORY_MODEL", BEST)
    models = _models(trip)
    assert (models["needed"]["models"], models["better_director"]) == ([BEST], None)


def test_the_director_uses_the_better_model_once_it_is_there(
    new_project, monkeypatch, free_space
) -> None:
    film = new_project("red", "blue", "green", "white")
    monkeypatch.setenv("OLLAMA_REGISTRY_URL", film.ollama.url)
    film.make()
    assert BEST not in {question["model"] for question in film.questions()}
    _download(film, "better_director")
    wait_until(lambda: _models(film)["better_director"] is None)
    film.ollama.requests.clear()
    film.client.post(f"{film.url}/stories")
    film.ended()
    assert {question["model"] for question in film.questions()} == {BEST}


def test_waiting_work_starts_by_itself(new_project, monkeypatch, free_space) -> None:
    """From nothing to a first film with one click."""
    film = new_project("red", "blue", "green", "white")
    monkeypatch.setenv("OLLAMA_REGISTRY_URL", film.ollama.url)
    film.ollama.missing_models |= {VISION, WRITER}
    project = film.analyze()
    assert project["analysis_status"] == "paused"
    assert "isn't downloaded yet" in project["analysis_error"]
    assert "ollama pull" not in project["analysis_error"]
    assert VISION in project["analysis_error_details"]

    # The analysis is done before the second model is there.
    film.ollama.pull_seconds = 1
    _download(film)
    wait_until(lambda: VISION in film.ollama.extra_models)
    film.ollama.pull_seconds = 30

    def stories() -> dict:
        return film.client.get(film.url).json()

    wait_until(lambda: stories().get("story_status") == "failed", 20)
    assert WRITER in stories()["story_error"]
    film.ollama.pull_seconds = 0
    wait_until(lambda: stories().get("story_status") == "ready", 20)
    assert film.edit()["story"]["title"] == "Nap time"


def test_a_simple_draft_is_not_replaced_when_the_model_arrives(
    new_project, monkeypatch, free_space
) -> None:
    film = new_project("red", "blue", "green", "white")
    monkeypatch.setenv("OLLAMA_REGISTRY_URL", film.ollama.url)
    film.ollama.missing_models.add(WRITER)
    film.make()
    simple = film.client.post(f"{film.url}/draft/simple").json()
    _download(film)
    wait_until(lambda: _models(film)["needed"] is None)
    time.sleep(0.4)
    assert film.edit() == simple
    assert film.story_prompts() == []


@pytest.mark.parametrize("how", [signal.SIGKILL, signal.SIGTERM], ids=["killed", "stopped"])
def test_a_download_continues_after_a_restart(editor: Editor, how) -> None:
    if shutil.disk_usage("/").free < 8 * GB:
        pytest.skip("The editor measures the real disk here")
    editor.ollama.missing_models |= {VISION, WRITER}
    editor.ollama.pull_seconds = 4

    def needed() -> dict | None:
        return editor.http.get(URL).json()["needed"]

    assert editor.http.post(f"{URL}/needed/download").status_code == 202
    wait_until(lambda: needed()["completed_bytes"] > 0.5 * GB)
    editor.end(how)
    time.sleep(0.4)
    kept = editor.ollama.pulled[VISION]
    editor.ollama.pull_seconds = 1

    editor.start()  # Nobody opens a page.
    wait_until(lambda: editor.ollama.pulled[VISION] > kept)
    assert needed()["status"] == "downloading"
    assert needed()["total_bytes"] == BOTH_BYTES
    wait_until(lambda: needed() is None)
    assert editor.http.get("/api/projects").json() == []
    # It is done, so it doesn't start again.
    editor.end(how)
    editor.start()
    pulls = sum(path == "/api/pull" for path, _ in editor.ollama.requests)
    time.sleep(0.5)
    assert sum(path == "/api/pull" for path, _ in editor.ollama.requests) == pulls


def test_a_damaged_list_of_downloads_does_not_stop_the_editor(tmp_path, monkeypatch) -> None:
    from fastapi.testclient import TestClient

    projects = tmp_path / "projects"
    projects.mkdir()
    (projects / ai_models.DOWNLOADS).write_text(json.dumps({"needed": 5}))
    monkeypatch.setattr(web_api, "PROJECTS_DIR", projects)
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://127.0.0.1:9")
    with TestClient(web_api.app, base_url="http://localhost") as client:
        assert client.get("/api/health").status_code == 200
