"""People can go on without the AI: a simple draft now, and descriptions and a story later."""

from __future__ import annotations

import signal
import threading
import time

import pytest
from test_web_first_draft import FirstDraft
from test_web_first_draft import new_project as new_project  # A fixture.
from test_web_jobs import Editor, wait_until
from test_web_jobs import editor as editor  # A fixture.
from test_web_jobs import footage as footage  # A fixture.

from video_edit_agent import web_api
from video_edit_agent.understanding import pipeline

WRITER = "granite4.2:3b"


@pytest.fixture(autouse=True)
def check_often(monkeypatch) -> None:
    monkeypatch.setattr(web_api, "CHECK_PAUSED_SECONDS", 0.1)
    monkeypatch.setattr(pipeline, "_CHECK_AGAIN_SECONDS", 0.1)


@pytest.fixture
def film(new_project) -> FirstDraft:
    return new_project("red", "blue", "green", "white")


def _project(film: FirstDraft) -> dict:
    return film.client.get(film.url).json()


def _go_on(film: FirstDraft):
    return film.client.post(f"{film.url}/analysis/without-ai")


def _wait_for(film: FirstDraft, status: str) -> dict:
    wait_until(lambda: _project(film)["analysis_status"] == status, 20)
    return _project(film)


def _draft_without_ai(film: FirstDraft) -> dict:
    """Make a first draft while Ollama is stopped."""
    film.ollama.stop()
    assert film.analyze()["analysis_status"] == "paused"
    assert _go_on(film).status_code == 202
    return _wait_for(film, "completed")


def test_a_paused_analysis_can_go_on_without_the_ai(film) -> None:
    film.describe("Show me blue")
    project = _draft_without_ai(film)

    assert (project["analysis_error"], project.get("story_status") or "none") == (None, "none")
    assert film.edit()["story"] is None
    assert film.in_film() == [1, 2, 3, 4]
    assert film.questions() == []
    scenes = film.found()["scenes"]
    assert [(scene["skipped"], scene["summary"]) for scene in scenes] == [(True, "")] * 4
    # The best moments need no model.
    assert (film.root / ".video-agent" / "moments.json").is_file()


def test_it_stays_like_that_when_ollama_returns(film) -> None:
    _draft_without_ai(film)
    before = film.edit()
    film.ollama.start()
    time.sleep(0.5)
    film.client.post(f"{film.url}/open")
    assert film.edit() == before
    assert _project(film)["analysis_status"] == "completed"
    assert film.questions() == []


def test_descriptions_can_be_added_later_without_changing_the_film(film) -> None:
    _draft_without_ai(film)
    before = film.edit()
    assert film.stories()["can_write_story"] is False
    film.ollama.start()

    assert film.analyze()["analysis_status"] == "completed"

    scenes = film.found()["scenes"]
    assert [(scene["skipped"], scene["problem"]) for scene in scenes] == [(False, None)] * 4
    assert all(scene["summary"] for scene in scenes)
    assert len(film.questions()) == 4
    assert film.edit() == before
    # Now the director has something to go by.
    assert film.stories()["can_write_story"] is True
    film.client.post(f"{film.url}/stories")
    film.ended()
    assert film.stories()["new_draft"]["story"]["title"] == "Nap time"
    assert film.edit() == before


def test_descriptions_that_wait_for_ollama_can_be_given_up_again(film) -> None:
    _draft_without_ai(film)
    before = film.edit()
    assert film.analyze()["analysis_status"] == "paused"
    assert _go_on(film).status_code == 202
    _wait_for(film, "completed")
    assert film.edit() == before
    assert len(film.found()["scenes"]) == 4


def test_a_stopped_analysis_can_go_on_with_what_it_found(film) -> None:
    film.ollama.delay_seconds = 0.4
    assert film.client.post(f"{film.url}/analyze").status_code == 202
    wait_until(lambda: len(film.questions()) >= 2, 60)
    # The questions begin before every Scene is found.
    film.ollama.delay_seconds = 3
    so_far = f"{film.url}/analysis/so-far"
    wait_until(lambda: len(film.client.get(so_far).json()["scenes"]) == 4, 60)
    film.client.post(f"{film.url}/analysis/stop")
    assert _go_on(film).status_code == 202
    _wait_for(film, "completed")

    assert film.edit()["story"] is None
    assert film.in_film() == [1, 2, 3, 4]
    skipped = [scene["skipped"] for scene in film.found()["scenes"]]
    assert skipped[0] is False
    assert skipped[-1] is True
    asked = len(film.questions())
    film.ollama.delay_seconds = 0
    # Only the others are described later.
    film.analyze()
    assert len(film.questions()) - asked == skipped.count(True)


def test_footage_that_was_not_searched_yet_is_searched_later(film, monkeypatch) -> None:
    found_two = threading.Event()
    detect = pipeline.detect_scenes

    def detect_two(video, *args, on_scene, check_stop, **options):
        """Find two Scenes, and then search until the person stops it."""
        given = 0

        def give(interval):
            nonlocal given
            if given < 2:
                given += 1
                on_scene(interval)

        detect(video, *args, on_scene=give, check_stop=check_stop, **options)
        found_two.set()
        while True:
            check_stop()
            time.sleep(0.01)

    monkeypatch.setattr(pipeline, "detect_scenes", detect_two)
    film.ollama.stop()
    assert film.client.post(f"{film.url}/analyze").status_code == 202
    assert found_two.wait(20)
    film.client.post(f"{film.url}/analysis/stop")
    assert _go_on(film).status_code == 202
    _wait_for(film, "completed")
    assert film.in_film() == [1, 2]
    assert film.found()["unfinished_videos"]
    before = film.edit()

    # Going on again changes nothing until the search ends.
    found_two.clear()
    assert film.client.post(f"{film.url}/analyze").status_code == 202
    assert found_two.wait(20)
    film.client.post(f"{film.url}/analysis/stop")
    assert _go_on(film).status_code == 202
    _wait_for(film, "completed")
    assert len(film.found()["scenes"]) == 2
    assert film.found()["unfinished_videos"]

    monkeypatch.setattr(pipeline, "detect_scenes", detect)
    film.ollama.start()
    assert film.analyze()["analysis_status"] == "completed"
    assert film.found()["unfinished_videos"] == []
    assert [scene["problem"] for scene in film.found()["scenes"]] == [None] * 4
    assert film.edit() == before


def test_it_needs_scenes_and_an_analysis_that_waits(film) -> None:
    assert _go_on(film).status_code == 409
    film.make()
    before = film.edit()
    assert _go_on(film).status_code == 409
    assert film.edit() == before

    web_api._update_project(film.root, lambda p: p.update(analysis_status="stopped"))
    (film.root / ".video-agent" / "understanding.json").unlink()
    refused = _go_on(film)
    assert refused.status_code == 409
    assert "no Scenes" in refused.json()["detail"]


def test_a_new_draft_needs_descriptions_and_says_so(film) -> None:
    _draft_without_ai(film)
    before = film.edit()
    film.client.post(f"{film.url}/stories")
    film.ended()
    stories = film.stories()
    assert (stories["status"], stories["new_draft"]) == ("failed", None)
    assert "hasn't described" in stories["error"]
    assert stories["waits_for"] == "descriptions"
    assert film.edit() == before


def test_a_new_draft_offers_a_simple_one_without_ollama(film) -> None:
    film.make()
    story = film.edit()
    film.ollama.stop()
    film.client.post(f"{film.url}/stories")
    film.ended()
    assert (film.stories()["status"], film.stories()["new_draft"]) == ("failed", None)
    assert film.stories()["waits_for"] == "ollama"
    assert film.edit() == story

    request = {"revision": story["revision"], "story": None, "start_over": True}
    simple = film.client.post(f"{film.url}/draft", json=request).json()
    assert simple["story"] is None
    assert simple["previous"]["story"]["title"] == "Nap time"
    # The question is answered. The director can still be asked.
    assert (film.stories()["status"], film.stories()["error"]) == ("none", None)
    assert film.stories()["can_write_story"] is True


def test_a_first_draft_that_waits_for_ollama_is_made_when_it_returns(film) -> None:
    film.ollama.delay_seconds = 0.1
    film.analyze()
    film.wait_for_story_prompt()
    film.ollama.stop()
    film.ended()
    assert film.stories()["status"] == "failed"
    assert _project(film)["story_waits_for"] == "ollama"
    assert film.edit()["clips"] == []

    film.ollama.start()
    wait_until(lambda: film.stories()["status"] == "ready", 20)
    assert film.edit()["story"]["title"] == "Nap time"
    assert film.stories()["can_write_story"] is False


def test_a_chosen_simple_draft_is_never_replaced(film) -> None:
    film.ollama.missing_models.add(WRITER)
    film.make()
    simple = film.client.post(f"{film.url}/draft/simple").json()
    assert film.stories()["status"] == "none"
    film.ollama.missing_models.clear()
    time.sleep(0.5)
    assert film.edit() == simple
    assert film.stories()["can_write_story"] is True


def test_a_simple_draft_chosen_just_as_the_director_starts_stays(film) -> None:
    film.ollama.delay_seconds = 0.2
    film.analyze()
    film.wait_for_story_prompt()
    simple = film.client.post(f"{film.url}/draft/simple").json()
    assert simple["story"] is None
    time.sleep(2)
    assert (film.stories()["status"], film.stories()["new_draft"]) == ("none", None)
    assert film.edit() == simple


def test_going_on_without_the_ai_ends_a_wait_for_the_director(film) -> None:
    film.ollama.missing_models.add(WRITER)
    film.make()
    assert film.stories()["waits_for"] == "model"
    # Such as after adding footage.
    web_api._update_project(film.root, lambda p: p.update(analysis_status="stopped"))
    assert _go_on(film).status_code == 202
    _wait_for(film, "completed")
    assert film.in_film() == [1, 2, 3, 4]
    assert film.stories()["status"] == "none"


def test_a_draft_that_the_ai_could_not_make_is_not_a_choice(film) -> None:
    film.ollama.director_answer = "not JSON"
    film.make()
    assert "simpler draft" in film.stories()["error"]
    assert film.stories()["can_write_story"] is False


@pytest.mark.parametrize("how", [signal.SIGKILL, signal.SIGTERM], ids=["killed", "stopped"])
def test_the_choice_survives_a_restart(editor: Editor, footage, how) -> None:
    editor.ollama.stop()
    project_id = editor.add("Trip", footage)
    wait_until(lambda: editor.status(project_id) == "paused")
    # An export goes first, so the draft waits while the server stops.
    url = f"/api/projects/{project_id}"
    assert editor.http.post(f"{url}/analysis/without-ai").status_code == 202
    editor.end(how)
    editor.start()
    wait_until(lambda: editor.status(project_id) == "completed")
    assert len(editor.http.get(f"{url}/edit").json()["clips"]) == 2
