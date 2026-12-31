"""Telling the AI director what to change, and going back to the film before."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from tests.fake_ollama import FakeOllama

ANALYSIS_TIMEOUT_MS = 120_000


def _answer(do: str, what: str = "", moments: tuple[int, ...] = (), parts: tuple[int, ...] = ()):
    """Answer every question about a note at once."""
    change = {"do": do, "what": what, "parts": parts, "after": 0}
    return json.dumps({"moment": "Hm.", "changes": [change], "moments": moments, "parts": []})


def _expect_lengths(page: Page, lengths: list[str], timeout: float = 10_000) -> None:
    expect(page.locator(".strip-clip small")).to_have_text(lengths, timeout=timeout)


def _send(page: Page, note: str) -> None:
    page.get_by_role("textbox", name="Tell the AI director what to change").fill(note)
    page.get_by_role("button", name="Send the note").click()


@pytest.fixture
def film(page: Page, ollama: FakeOllama, make_footage, create_project) -> Page:
    """A film with one Clip in each part, of 4, 2 and 5 seconds."""
    beats = [{"moments": [n], "line": f"Line {n}.", "name": f"Part {n}"} for n in (3, 1, 4)]
    why = {"moments": [3], "reason": "I noticed a nap."}
    story = {"idea": "Naps.", "beats": beats, "title": "Nap", "why": why}
    ollama.director_answer = json.dumps({**story, "moment": "Hm."})
    create_project(*[make_footage(f"{seconds}.mp4", ["red"], seconds) for seconds in (2, 3, 4, 5)])
    _expect_lengths(page, ["4.0s", "2.0s", "5.0s"], timeout=ANALYSIS_TIMEOUT_MS)
    ollama.extra_models.add("gemma4:latest")
    return page


def test_give_a_note_edit_meanwhile_and_go_back(
    film: Page, ollama: FakeOllama, results_dir: Path
) -> None:
    page = film
    ollama.director_answer = _answer("leave out", "the boat", moments=(1,))
    ollama.delay_seconds = 1.5
    _send(page, "No boats please")
    status = page.get_by_role("status").filter(has_text="The AI director is")
    expect(status).to_be_visible()
    expect(page.get_by_text("No boats please")).to_be_visible()
    expect(page).to_have_title("Changing the film · Tiny film")
    page.screenshot(path=results_dir / "note-running.png")
    # The film stays open.
    page.get_by_role("textbox", name="Part line").first.fill("My own words")

    _expect_lengths(page, ["4.0s", "5.0s"], timeout=60_000)
    notes = page.get_by_role("list", name="Notes so far").get_by_role("listitem")
    expect(notes).to_have_count(1)
    expect(notes).to_contain_text("No boats please")
    expect(notes).to_contain_text(
        "Left out 1 Clip with “the boat”. “Part 1” is no longer in the film."
    )
    expect(page.get_by_role("textbox", name="Part line").first).to_have_value("My own words")
    expect(page.get_by_role("textbox", name="Tell the AI director")).to_have_value("")
    page.screenshot(path=results_dir / "note-followed.png")

    # The notes are there after a reload, and "Go back" returns to the film without them.
    page.reload()
    page.get_by_role("button", name="All projects").click()
    page.locator("button", has_text="Tiny film").last.click()
    expect(notes).to_have_count(1)
    page.get_by_role("button", name="Go back").click()
    _expect_lengths(page, ["4.0s", "2.0s", "5.0s"])
    expect(notes).to_have_count(0)
    expect(page.get_by_role("textbox", name="Part line").first).to_have_value("My own words")

    # A new draft would lose what the notes did, so it asks first.
    page.get_by_role("button", name="Go back").click()
    expect(notes).to_have_count(1)
    page.get_by_role("button", name="Make a new draft").click()
    expect(page.get_by_role("alertdialog")).to_contain_text("from your notes")


def test_a_note_that_cannot_be_followed_is_kept(
    film: Page, ollama: FakeOllama, results_dir: Path
) -> None:
    page = film
    ollama.director_answer = _answer("other", "music")
    _send(page, "Add rock music")
    box = page.get_by_role("textbox", name="Tell the AI director")
    problem = page.get_by_role("alert").filter(has_text="The film stays as it is.")
    expect(problem).to_contain_text("It can't do anything else yet", timeout=30_000)
    expect(box).to_have_value("Add rock music")
    _expect_lengths(page, ["4.0s", "2.0s", "5.0s"])
    page.screenshot(path=results_dir / "note-refused.png")
    # What is typed is there after a look at another tool.
    box.fill("Swap the ends")
    page.get_by_role("button", name="Clips", exact=True).click()
    page.get_by_role("button", name="Story", exact=True).click()
    expect(box).to_have_value("Swap the ends")

    # The same without the model it needs.
    ollama.extra_models.clear()
    _send(page, "Make it calmer")
    expect(problem).to_contain_text("needs the model gemma4:latest", timeout=30_000)
    expect(box).to_have_value("Make it calmer")


def test_a_cancelled_note_is_kept_and_a_changed_film_waits_for_someone_watching(
    film: Page, ollama: FakeOllama
) -> None:
    page = film
    ollama.director_answer = _answer("move part", parts=(3,))
    ollama.delay_seconds = 2
    _send(page, "Start with the end")
    page.get_by_role("button", name="Cancel the note").click()
    box = page.get_by_role("textbox", name="Tell the AI director")
    expect(box).to_have_value("Start with the end")
    _expect_lengths(page, ["4.0s", "2.0s", "5.0s"])

    page.get_by_role("button", name="Send the note").click()
    page.get_by_role("button", name="Play", exact=True).click()
    page.get_by_role("button", name="Open the changed film").click(timeout=30_000)
    _expect_lengths(page, ["5.0s", "4.0s", "2.0s"])
