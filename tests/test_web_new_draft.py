"""People make another draft of a film, and can return to the one they had."""

from __future__ import annotations

import time

import pytest
from test_web_first_draft import NO_STORY, FirstDraft, _answer
from test_web_first_draft import new_project as new_project  # A fixture.


@pytest.fixture
def film(new_project) -> FirstDraft:
    """A film that the person has changed: the first Clip is shorter."""
    film = new_project("red", "blue", "green", "white")
    film.make()
    film.ollama.requests.clear()
    film.ollama.answer = _answer(2, 4, 3).replace("Nap time", "Lunch")
    _trim(film)
    return film


def _trim(film: FirstDraft, by: float = 0.5) -> dict:
    """Shorten the first Clip, as the page saves it."""
    edit = film.edit()
    clips = [{**edit["clips"][0], "end_seconds": edit["clips"][0]["end_seconds"] - by}]
    changed = {name: edit[name] for name in ("revision", "shape", "story", "previous")}
    changed["clips"] = clips + edit["clips"][1:]
    saved = film.client.put(f"{film.url}/edit", json=changed)
    assert saved.status_code == 200, saved.text
    return saved.json()


def _ask(film: FirstDraft) -> dict:
    assert film.client.post(f"{film.url}/stories").status_code == 202
    film.ended()
    return film.stories()


def _use(film: FirstDraft) -> dict:
    """Open the draft that is ready, as the page does."""
    draft = film.stories()["new_draft"]
    body = {"revision": film.edit()["revision"], "start_over": True, **draft}
    answer = film.client.post(f"{film.url}/draft", json=body)
    assert answer.status_code == 200, answer.text
    return answer.json()


def test_a_new_draft_waits_until_the_page_opens_it(film) -> None:
    before = film.edit()
    film.describe("A fast film")

    stories = _ask(film)

    assert stories["new_draft"]["story"]["title"] == "Lunch"
    assert "A fast film" in film.story_prompts()[0]
    assert film.edit() == before


def test_a_new_draft_starts_over_and_keeps_the_film_for_going_back(film) -> None:
    before = film.edit()
    _ask(film)
    meanwhile = _trim(film)  # Changed after asking.
    assert meanwhile["clips"] != before["clips"]

    drafted = _use(film)

    assert (drafted["story"]["title"], film.in_film()) == ("Lunch", [2, 4, 3])
    # The Clips that the person trimmed are cut again.
    lengths = [clip["end_seconds"] - clip["start_seconds"] for clip in drafted["clips"]]
    assert lengths == pytest.approx([2, 2, 2, 2], abs=0.1)
    assert drafted["previous"] == {"clips": meanwhile["clips"], "story": meanwhile["story"]}
    assert drafted["shape"] == before["shape"]
    # It is opened once.
    assert film.stories()["new_draft"] is None


def test_the_new_draft_has_the_length_asked_for(film) -> None:
    film.client.patch(film.url, json={"target_duration": "5 seconds"})
    _ask(film)
    clips = [clip for clip in _use(film)["clips"] if clip["included"]]
    assert sum(clip["end_seconds"] - clip["start_seconds"] for clip in clips) < 6.5


def test_the_story_says_why_the_director_chose_it(film) -> None:
    _ask(film)
    story = _use(film)["story"]
    assert (story["why"], len(story["why_scene_ids"])) == ("It yawns.", 1)


def test_the_edit_remembers_its_last_two_drafts(film) -> None:
    """The page compares the film with them, to warn before changes are replaced."""
    (first,) = film.edit()["drafts"]
    assert first["clips"] != film.edit()["clips"]  # It was trimmed.
    _ask(film)
    drafted = _use(film)
    assert drafted["drafts"] == [{"clips": drafted["clips"], "story": drafted["story"]}, first]


def test_a_draft_that_was_gone_back_to_is_still_known_as_one(film) -> None:
    _ask(film)
    lunch = _use(film)
    film.ollama.answer = _answer(1, 2, 3).replace("Nap time", "Dinner")
    _ask(film)
    dinner = _use(film)
    back = {"clips": lunch["clips"], "story": lunch["story"]}
    now = {"clips": dinner["clips"], "story": dinner["story"]}
    edit = {"revision": dinner["revision"], "shape": "16:9", **back, "previous": now}
    assert film.client.put(f"{film.url}/edit", json=edit).status_code == 200
    film.ollama.answer = _answer(4, 2, 1).replace("Nap time", "Tea")
    _ask(film)
    assert _use(film)["drafts"][1] == back


def test_cancelling_changes_nothing(film) -> None:
    before = film.edit()
    film.ollama.delay_seconds = 0.2
    film.client.post(f"{film.url}/stories")
    film.wait_for_story_prompt()

    cancelled = film.client.post(f"{film.url}/stories/cancel")

    assert (cancelled.status_code, cancelled.json()["status"]) == (200, "none")
    asked = len(film.questions())
    time.sleep(0.5)  # The question that was being answered is the last one.
    film.client.post(f"{film.url}/open")
    assert (film.stories()["status"], film.stories()["new_draft"]) == ("none", None)
    assert (film.edit(), len(film.questions())) == (before, asked)

    # Asking again after cancelling works.
    assert _ask(film)["new_draft"]["story"]["title"] == "Lunch"


def test_a_draft_that_is_ready_can_still_be_cancelled(film) -> None:
    _ask(film)
    film.client.post(f"{film.url}/stories/cancel")
    assert film.stories()["new_draft"] is None


def test_the_first_draft_cannot_be_cancelled(new_project) -> None:
    film = new_project("red", "blue", "green", "white")
    film.ollama.delay_seconds = 0.1
    film.analyze()
    assert film.client.post(f"{film.url}/stories/cancel").status_code == 409
    film.ended()
    assert film.edit()["clips"]


@pytest.mark.parametrize("problem", ["no story", "Ollama is stopped"])
def test_a_failure_changes_nothing(film, problem) -> None:
    before = film.edit()
    if problem == "no story":
        film.ollama.answer = NO_STORY
    else:
        film.ollama.stop()
    stories = _ask(film)
    assert (stories["status"], stories["new_draft"]) == ("failed", None)
    assert "simpler draft" not in stories["error"]
    assert film.edit() == before


def test_a_few_scenes_make_a_new_draft_without_a_story(new_project) -> None:
    film = new_project("red", "blue")
    film.analyze()
    trimmed = _trim(film)
    assert _ask(film)["new_draft"] == {"story": None}
    assert film.story_prompts() == []

    drafted = _use(film)

    assert (film.in_film(), drafted["story"]) == ([1, 2], None)
    assert drafted["clips"] != trimmed["clips"]
    assert drafted["previous"]["clips"] == trimmed["clips"]


def test_a_new_draft_about_scenes_that_are_gone_is_dropped(film) -> None:
    _ask(film)
    path = film.root / ".video-agent" / "understanding.json"
    path.write_text(path.read_text().replace("scene-0002", "scene-new"))
    assert film.stories()["new_draft"] is None


def test_a_story_from_an_earlier_editor_never_opens_by_itself(film) -> None:
    _ask(film)
    details = film.root / "project.json"
    details.write_text(details.read_text().replace('"new_draft"', '"unknown"'))
    assert (film.stories()["status"], film.stories()["new_draft"]) == ("ready", None)
