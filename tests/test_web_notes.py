"""People tell the AI director what to change, and it makes a new version of the film."""

from __future__ import annotations

import json
import time

import pytest
from test_web_first_draft import A_STORY, FirstDraft
from test_web_first_draft import new_project as new_project  # A fixture.

GEMMA = "gemma4:latest"


def _change(do: str, what: str = "", parts: tuple[int, ...] = (), after: int = 0) -> dict:
    return {"do": do, "what": what, "parts": list(parts), "after": after}


def _answer(*changes: dict, moments: tuple[int, ...] = (), words: int = 1, **more) -> str:
    """Answer every question about a note at once."""
    parts = [{"name": f"New {n}", "line": f"New line {n}."} for n in range(1, words + 1)]
    checks = {str(n): "yes" for n in moments}
    answer = {"moment": "Asleep.", "changes": changes, "moments": moments, "parts": parts}
    return json.dumps({**answer, **checks, **more})


@pytest.fixture
def film(new_project) -> FirstDraft:
    """A film of Scenes 3, 1 and 4, in the parts "Part 3", "Part 1" and "Part 4"."""
    film = new_project("red", "blue", "green", "white")
    film.make()
    assert film.in_film() == [3, 1, 4]
    film.ollama.extra_models.add(GEMMA)
    film.ollama.requests.clear()
    return film


def _note(film: FirstDraft, answer: str, note: str = "Change it") -> dict:
    film.ollama.answer = answer
    sent = film.client.post(f"{film.url}/notes", json={"note": note})
    assert sent.status_code == 202, sent.text
    film.ended()
    return film.stories()


def _open(film: FirstDraft):
    """Open the changed film, as the page does."""
    draft = film.stories()["new_draft"]
    return film.client.post(
        f"{film.url}/draft", json={"revision": film.edit()["revision"], **draft}
    )


def _follow(film: FirstDraft, answer: str, note: str = "Change it") -> dict:
    stories = _note(film, answer, note)
    assert stories["new_draft"] == {"note": note}, stories["error"]
    opened = _open(film)
    assert opened.status_code == 200, opened.text
    return opened.json()


def _save(film: FirstDraft, **changes) -> dict:
    edit = film.edit()
    names = ("revision", "shape", "clips", "story", "previous")
    saved = film.client.put(f"{film.url}/edit", json={n: edit[n] for n in names} | changes)
    assert saved.status_code == 200, saved.text
    return saved.json()


def _trim(film: FirstDraft, place: int, by: float = 0.4) -> dict:
    clips = film.edit()["clips"]
    clips[place] = {**clips[place], "end_seconds": clips[place]["end_seconds"] - by}
    return _save(film, clips=clips)


def _reply(film: FirstDraft) -> str:
    return film.edit()["story"]["notes"][-1]["reply"]


def _names(edit: dict) -> list[str]:
    return [beat["name"] for beat in edit["story"]["beats"]]


def test_a_followed_note_changes_only_what_it_asks_for(film) -> None:
    trimmed = _trim(film, 0)
    stories = _note(film, _answer(_change("leave out", "the boat", (2,)), moments=(1,)))

    # The film waits for the page.
    assert (stories["status"], stories["note"]) == ("ready", "Change it")
    assert film.edit() == trimmed

    changed = _open(film).json()

    assert changed["short_of_footage"] is None  # It is shorter because of the note.
    assert (film.in_film(), _names(changed)) == ([3, 4], ["Part 3", "Part 4"])
    # The Clip that was changed by hand, and the untouched one.
    kept = {clip["clip_id"]: clip["end_seconds"] for clip in trimmed["clips"]}
    assert all(clip["end_seconds"] == kept[clip["clip_id"]] for clip in changed["clips"])
    assert len(changed["clips"]) == len(trimmed["clips"])  # Nothing is lost.
    (followed,) = changed["story"]["notes"]
    assert followed["note"] == "Change it"
    assert (
        followed["reply"] == "Left out 1 Clip with “the boat”. “Part 1” is no longer in the film."
    )
    assert changed["previous"] == {"clips": trimmed["clips"], "story": trimmed["story"]}
    # It is opened once.
    assert (film.stories()["new_draft"], film.stories()["note"]) == (None, None)


def test_changes_made_while_the_director_works_are_in_both_films(film) -> None:
    _note(film, _answer(_change("move part", parts=(3,))))
    meanwhile = _trim(film, 1)
    changed = _open(film).json()
    assert film.in_film() == [4, 3, 1]
    assert changed["clips"][2]["end_seconds"] == meanwhile["clips"][1]["end_seconds"]
    assert changed["previous"]["clips"] == meanwhile["clips"]
    assert _reply(film) == "“Part 4” now comes first."


@pytest.mark.parametrize(
    ("answer", "scenes", "names", "reply"),
    [
        (
            _answer(_change("show more", "the dog"), moments=(2,)),
            [2, 3, 1, 4],
            ["Part 3", "Part 1", "Part 4"],
            "Added 1 Scene with “the dog” to “Part 3”.",
        ),
        (
            _answer(_change("begin with", "the dog"), moments=(2,)),
            [2, 3, 1, 4],
            ["Dog", "Part 3", "Part 1", "Part 4"],
            "The film now begins with “Dog”.",
        ),
        (
            _answer(_change("end with", "the boat"), moments=(1,)),
            [3, 4, 1],
            ["Part 3", "Part 4", "Part 1"],
            "The film now ends with “Part 1”.",
        ),
        (
            _answer(_change("show only", "boats"), moments=(1, 4)),
            [1, 4],
            ["Part 1", "Part 4"],
            "Kept the Clips with “boats”. “Part 3” is no longer in the film.",
        ),
        (
            _answer(_change("join parts", parts=(1, 3))),
            [3, 4, 1],
            ["New 1", "Part 1"],
            "Joined “Part 3” and “Part 4” into one part.",
        ),
        (
            _answer(_change("move part", parts=(1,), after=2)),
            [1, 3, 4],
            ["Part 1", "Part 3", "Part 4"],
            "“Part 3” now comes after “Part 1”.",
        ),
    ],
)
def test_notes_about_scenes_order_and_parts(film, answer, scenes, names, reply) -> None:
    changed = _follow(film, answer)
    assert (film.in_film(), _names(changed), _reply(film)) == (scenes, names, reply)


def _part_seconds(edit: dict, beat: int) -> float:
    clips = [clip for clip in edit["clips"] if clip["included"] and clip.get("beat") == beat]
    return sum(clip["end_seconds"] - clip["start_seconds"] for clip in clips)


def test_a_note_about_the_pace_of_one_part_leaves_the_others(film) -> None:
    before = film.edit()
    changed = _follow(film, _answer(_change("faster", parts=(3,))))
    assert _part_seconds(changed, 2) == pytest.approx(1.5, abs=0.1)
    assert [_part_seconds(changed, n) for n in (0, 1)] == [_part_seconds(before, n) for n in (0, 1)]
    assert "“Part 4” are shorter, about 1.5 seconds instead of 2.0" in _reply(film)


def test_a_note_can_ask_for_a_length(film) -> None:
    changed = _follow(film, _answer(_change("shorter film")), "Make it 4 seconds")
    seconds = sum(_part_seconds(changed, beat) for beat in range(3))
    assert seconds == pytest.approx(5, abs=0.1)  # Two dissolves of half a second overlap.
    assert len(changed["story"]["beats"]) == 3
    assert "The film is now 4 seconds long" in _reply(film)


def test_the_number_in_a_note_counts_whichever_way_the_director_took_it(film) -> None:
    _follow(film, _answer(_change("shorter film")), "Make it 4 seconds")
    _follow(film, _answer(_change("shorter film")), "Make it 5 seconds")
    assert _reply(film) == "The film is now 5 seconds long instead of 4 seconds."


def test_a_new_part_never_repeats_the_words_of_another(film) -> None:
    repeated = [{"name": "Part 3", "line": "Line 3."}]
    answer = _answer(_change("end with", "the sleepy dog"), moments=(2,), parts=repeated)
    changed = _follow(film, answer)
    assert changed["story"]["beats"][-1] == {"name": "Sleepy dog", "line": ""}


def test_a_note_about_the_words(film) -> None:
    answer = _answer(_change("new words"), words=3, title="Ha", idea="A nap.")
    before = film.edit()
    changed = _follow(film, answer)
    assert (changed["story"]["title"], _names(changed)) == ("Ha", ["New 1", "New 2", "New 3"])
    assert changed["clips"] == before["clips"]
    assert "“New 1”, “New 2” and “New 3”" in _reply(film)
    assert "The title is now “Ha”" in _reply(film)


@pytest.mark.parametrize(
    ("answer", "why"),
    [
        (_answer(_change("show more", "a polar bear")), "No Scene shows “a polar bear”."),
        (_answer(_change("other", "music")), "It can't do anything else yet."),
        (_answer(_change("show more", "boats"), moments=(1,)), "already in the film"),
        (_answer(_change("begin with", "cats"), moments=(3,)), "already begins with “cats”"),
        (_answer(_change("slower")), "no more footage for longer Clips"),
        (_answer(_change("move part", parts=(1,))), "leave the film as it is"),
        (
            _answer(
                _change("new words", parts=(1,)), parts=[{"name": "Part 3", "line": "Line 3."}]
            ),
            "leave the film as it is",
        ),
        (_answer(_change("leave out", "all"), moments=(1, 3, 4)), "nothing would be left"),
    ],
)
def test_a_note_that_cannot_be_followed_says_why(film, answer, why) -> None:
    before = film.edit()
    stories = _note(film, answer)
    assert (stories["status"], stories["new_draft"]) == ("failed", None)
    assert why in stories["error"]
    assert (stories["note"], film.edit()) == ("Change it", before)


def test_the_part_of_a_note_that_was_not_followed_is_said_too(film) -> None:
    _follow(film, _answer(_change("move part", parts=(3,)), _change("other", "music")))
    assert _reply(film).startswith("“Part 4” now comes first. The AI director can change")


def test_later_notes_build_on_earlier_ones(film) -> None:
    _follow(film, _answer(_change("leave out", "boats"), moments=(1,)), "No boats")
    # Scenes 1 and 2 match, but the first note took out Scene 1.
    changed = _follow(film, _answer(_change("show more", "water"), moments=(1, 2)), "More water")
    assert film.in_film() == [2, 3, 4]
    assert [note["note"] for note in changed["story"]["notes"]] == ["No boats", "More water"]
    # A new note can replace it.
    _follow(film, _answer(_change("show more", "boats"), moments=(1,)), "Boats after all")
    assert sorted(film.in_film()) == [1, 2, 3, 4]


@pytest.mark.parametrize("answer", ["not JSON", "{}", _answer(_change("dance"))])
def test_a_bad_answer_changes_nothing(film, answer) -> None:
    before = film.edit()
    stories = _note(film, answer)
    assert (stories["status"], stories["note"]) == ("failed", "Change it")
    assert "could not make sense of this note" in stories["error"]
    assert film.edit() == before


def test_without_the_larger_model_the_note_is_kept(film) -> None:
    film.ollama.extra_models.clear()
    stories = _note(film, _answer(_change("slower")))
    assert (stories["status"], stories["note"]) == ("failed", "Change it")
    assert "the model gemma4:latest, which isn't downloaded yet" in stories["error"]
    assert film.questions() == []


def test_without_ollama_the_note_is_kept(film) -> None:
    before = film.edit()
    film.ollama.stop()
    stories = _note(film, "")
    assert (stories["status"], stories["note"]) == ("failed", "Change it")
    assert "The AI helper" in stories["error"]
    assert film.edit() == before


def test_a_changed_film_cannot_replace_a_newer_one(film) -> None:
    _note(film, _answer(_change("move part", parts=(3,))))
    old = film.edit()["revision"]
    newer = _trim(film, 0)
    body = {"revision": old, "note": "Change it"}
    assert film.client.post(f"{film.url}/draft", json=body).status_code == 412
    assert film.edit() == newer


def test_a_note_for_another_film_is_not_used_on_this_one(film) -> None:
    before = _follow(film, _answer(_change("move part", parts=(3,))), "First")
    _note(film, _answer(_change("leave out", "boats"), moments=(1,)))
    # The person goes back to the film before the first note.
    previous = before["previous"]
    back = _save(film, **previous, previous={"clips": before["clips"], "story": before["story"]})

    refused = _open(film)

    assert (refused.status_code, film.edit()) == (409, back)
    stories = film.stories()
    assert (stories["status"], stories["note"]) == ("failed", "Change it")
    assert "another version of this film" in stories["error"]


def test_cancelling_a_note_changes_nothing_and_keeps_it(film) -> None:
    before = film.edit()
    film.ollama.answer = _answer(_change("move part", parts=(3,)))
    film.ollama.delay_seconds = 0.3
    film.client.post(f"{film.url}/notes", json={"note": "Change it"})
    again = film.client.post(f"{film.url}/notes", json={"note": "Another"})
    assert again.status_code == 409

    cancelled = film.client.post(f"{film.url}/stories/cancel").json()

    assert (cancelled["status"], cancelled["note"]) == ("none", "Change it")
    time.sleep(0.7)
    assert (film.edit(), film.stories()["new_draft"]) == (before, None)


def test_a_new_draft_starts_over_without_the_notes(film) -> None:
    _follow(film, _answer(_change("move part", parts=(3,))))
    film.ollama.answer = A_STORY.replace("Nap time", "Lunch")
    film.client.post(f"{film.url}/stories")
    film.ended()
    story = film.stories()["new_draft"]["story"]
    body = {"revision": film.edit()["revision"], "start_over": True, "story": story}
    drafted = film.client.post(f"{film.url}/draft", json=body).json()
    assert "notes" not in drafted["story"]
    assert drafted["previous"]["story"]["notes"]


def test_notes_need_a_film_with_a_story(new_project) -> None:
    film = new_project("red", "blue")
    film.analyze()
    refused = film.client.post(f"{film.url}/notes", json={"note": "Change it"})
    assert (refused.status_code, "new draft first" in refused.json()["detail"]) == (409, True)
    assert film.client.post(f"{film.url}/notes", json={"note": "  "}).status_code == 422
