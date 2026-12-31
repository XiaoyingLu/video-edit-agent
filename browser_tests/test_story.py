"""Making new drafts of a film with the AI director, and going back to the film before."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

from playwright.sync_api import Page, Route, expect

from tests.fake_ollama import FakeOllama

ANALYSIS_TIMEOUT_MS = 120_000


def _story(title: str, *numbers: int) -> str:
    beats = [{"moments": [n], "line": f"Line {n}.", "name": f"Part {n}"} for n in numbers]
    why = {"moments": [numbers[0]], "reason": f"I noticed {title}."}
    story = {"idea": "Naps.", "beats": beats, "title": title, "why": why}
    return json.dumps({**story, "moment": "Hm."})


def _lengths(page: Page) -> list[str]:
    return page.locator(".strip-clip small").all_inner_texts()


def _expect_lengths(page: Page, lengths: list[str], timeout: float = 10_000) -> None:
    expect(page.locator(".strip-clip small")).to_have_text(lengths, timeout=timeout)


def _make_new_draft(page: Page) -> None:
    """Ask for one, once the first film is there. These films start as the simpler draft."""
    page.get_by_role("button", name="Try again").or_(
        page.get_by_role("button", name="Make a new draft")
    ).click()


def _open_again(page: Page) -> None:
    page.reload()
    page.get_by_role("button", name="All projects").click()
    page.locator("button", has_text="Tiny film").last.click()


def test_make_a_new_draft_edit_meanwhile_and_go_back(
    page: Page, ollama: FakeOllama, make_footage, create_project, results_dir: Path
) -> None:
    # Four videos of different lengths, so that each Clip can be told apart.
    footage = [make_footage(f"{seconds}.mp4", ["red"], seconds) for seconds in (2, 3, 4, 5)]
    ollama.director_answer = _story("Nap", 3, 1, 4)
    create_project(*footage)
    _expect_lengths(page, ["4.0s", "2.0s", "5.0s"], timeout=ANALYSIS_TIMEOUT_MS)

    # Nothing is lost, so there is no warning. The film stays open meanwhile.
    ollama.director_answer = _story("Lunch", 4, 2, 1)
    ollama.delay_seconds = 3
    page.get_by_role("button", name="Make a new draft").click()
    expect(page.get_by_role("status").filter(has_text="The AI director is")).to_be_visible()
    expect(page).to_have_title("Writing the story · Tiny film")
    page.screenshot(path=results_dir / "new-draft.png")
    page.get_by_role("textbox", name="Part line").first.fill("My own words")
    page.get_by_role("button", name="Clips", exact=True).click()
    page.get_by_role("spinbutton", name="OUT").fill("1.5")
    _expect_lengths(page, ["1.5s", "2.0s", "5.0s"])
    expect(page.get_by_text("All changes saved")).to_be_visible()

    # It opens by itself.
    _expect_lengths(page, ["5.0s", "3.0s", "2.0s"], timeout=30_000)
    expect(page).to_have_title("Draft ready · Tiny film")
    page.get_by_role("button", name="Story", exact=True).click()
    # What was being typed for the film before it isn't applied to this one.
    _expect_lengths(page, ["5.0s", "3.0s", "2.0s"])
    expect(page.get_by_role("textbox", name="Part line").first).to_have_value("Line 4.")
    page.get_by_text("Why the director chose this story").click()
    expect(page.get_by_text("I noticed Lunch.")).to_be_visible()
    left_out = page.get_by_role("list", name="Left out").get_by_role("listitem")
    expect(left_out).to_have_count(1)
    page.screenshot(path=results_dir / "new-draft-open.png")

    # The film before it has the changes made while waiting, also after a reload.
    _open_again(page)
    go_back = page.get_by_role("button", name="Go back")
    go_back.click()
    expect(page.get_by_role("textbox", name="Part line").first).to_have_value("My own words")
    _expect_lengths(page, ["1.5s", "2.0s", "5.0s"])
    expect(page.get_by_text("I noticed Nap.")).to_have_count(1)
    go_back.click()
    expect(page.get_by_role("textbox", name="Part line").first).to_have_value("Line 4.")
    _expect_lengths(page, ["5.0s", "3.0s", "2.0s"])


def test_a_warning_says_that_changes_are_replaced(
    page: Page, ollama: FakeOllama, make_footage, create_project, results_dir: Path
) -> None:
    ollama.director_answer = _story("Nap", 3, 2, 1)
    create_project(*[make_footage(f"{seconds}.mp4", ["red"], seconds) for seconds in (2, 3, 4)])
    _expect_lengths(page, ["4.0s", "3.0s", "2.0s"], timeout=ANALYSIS_TIMEOUT_MS)
    asked = len(ollama.requests)
    page.get_by_role("textbox", name="Story title").fill("Mine")

    page.get_by_role("button", name="Make a new draft").click()
    warning = page.get_by_role("alertdialog", name="Replace your changes?")
    expect(warning).to_contain_text("Go back")
    page.screenshot(path=results_dir / "warning.png")
    warning.get_by_role("button", name="Keep this film").click()
    expect(warning).to_have_count(0)
    page.wait_for_timeout(500)
    assert len(ollama.requests) == asked

    # Putting the words back leaves nothing to warn about, also after a reload.
    page.get_by_role("textbox", name="Story title").fill("Nap")
    expect(page.get_by_text("All changes saved")).to_be_visible()
    _open_again(page)
    ollama.director_answer = _story("Lunch", 1, 2, 3)
    page.get_by_role("button", name="Make a new draft").click()
    expect(page.get_by_role("textbox", name="Story title")).to_have_value("Lunch", timeout=30_000)

    # The film before it is as a draft made it too. A changed one can be replaced.
    page.get_by_role("button", name="Go back").click()
    page.get_by_role("textbox", name="Story title").fill("Mine")
    ollama.director_answer = _story("Dinner", 2, 1, 3)
    page.get_by_role("button", name="Make a new draft").click()
    warning.get_by_role("button", name="Replace my changes").click()
    expect(page.get_by_role("textbox", name="Story title")).to_have_value("Dinner", timeout=30_000)
    page.get_by_role("button", name="Go back").click()
    expect(page.get_by_role("textbox", name="Story title")).to_have_value("Mine")


def test_a_cancelled_or_failed_draft_changes_nothing(
    page: Page, ollama: FakeOllama, make_footage, create_project
) -> None:
    ollama.director_answer = _story("Nap", 3, 2, 1)
    create_project(*[make_footage(f"{seconds}.mp4", ["red"], seconds) for seconds in (2, 3, 4)])
    film = ["4.0s", "3.0s", "2.0s"]
    _expect_lengths(page, film, timeout=ANALYSIS_TIMEOUT_MS)

    ollama.director_answer = _story("Lunch", 1, 2, 3)
    ollama.delay_seconds = 2
    page.get_by_role("button", name="Make a new draft").click()
    page.get_by_role("button", name="Cancel the new draft").click()
    expect(page.get_by_role("button", name="Make a new draft")).to_be_visible()
    page.wait_for_timeout(5000)
    _expect_lengths(page, film)
    expect(page.get_by_role("button", name="Go back")).to_have_count(0)

    ollama.delay_seconds = 0
    ollama.missing_models.add("granite4.2:3b")
    page.get_by_role("button", name="Make a new draft").click()
    expect(page.get_by_text("needs the model granite4.2:3b")).to_be_visible(timeout=30_000)
    _expect_lengths(page, film)

    # A draft that can't be opened leaves the film too, and can be opened later.
    ollama.missing_models.clear()
    page.route("**/api/projects/*/draft", lambda route: route.abort())
    page.get_by_role("button", name="Try again").click()
    expect(page.get_by_role("alert")).to_contain_text("Your film stays as it was", timeout=30_000)
    _expect_lengths(page, film)
    page.unroute("**/api/projects/*/draft")
    page.get_by_role("button", name="Open the new draft").click()
    _expect_lengths(page, film[::-1])


def test_changes_made_while_a_draft_opens_are_kept_for_go_back(
    page: Page, ollama: FakeOllama, make_footage, open_edit
) -> None:
    open_edit(*[make_footage(f"{seconds}.mp4", ["red"], seconds) for seconds in (2, 3, 4)])
    page.get_by_role("button", name="Story", exact=True).click()
    ollama.director_answer = _story("Nap", 3, 2, 1)
    waiting: list[Route] = []
    page.route("**/api/projects/*/draft", waiting.append)
    with page.expect_request("**/api/projects/*/draft", timeout=30_000):
        _make_new_draft(page)
    page.get_by_role("button", name="Clips", exact=True).click()
    page.get_by_role("spinbutton", name="OUT").fill("1.5")
    _expect_lengths(page, ["1.5s", "3.0s", "4.0s"])
    waiting[0].continue_()

    _expect_lengths(page, ["4.0s", "3.0s", "2.0s"])
    page.get_by_role("button", name="Export Preview & export").click()
    page.get_by_role("combobox").filter(has_text="9:16").select_option(label="9:16")
    page.get_by_role("button", name="Edit Polish your film").click()
    expect(page.get_by_text("All changes saved")).to_be_visible()
    _open_again(page)
    page.get_by_role("button", name="Go back").click()
    _expect_lengths(page, ["1.5s", "3.0s", "4.0s"])
    # The shape isn't part of what goes back.
    page.get_by_role("button", name="Export Preview & export").click()
    shape = page.get_by_role("combobox").filter(has_text="9:16")
    expect(shape.locator("option:checked")).to_have_text("9:16")


def test_a_new_draft_does_not_interrupt_the_film(
    page: Page, ollama: FakeOllama, make_footage, create_project
) -> None:
    ollama.director_answer = _story("Nap", 3, 2, 1)
    create_project(*[make_footage(f"{seconds}.mp4", ["red"], seconds) for seconds in (4, 5, 6)])
    _expect_lengths(page, ["5.0s", "5.0s", "4.0s"], timeout=ANALYSIS_TIMEOUT_MS)
    ollama.director_answer = _story("Lunch", 1, 2, 3)
    ollama.delay_seconds = 1
    page.get_by_role("button", name="Make a new draft").click()
    page.get_by_role("button", name="Play", exact=True).click()
    ready = page.get_by_role("button", name="Open the new draft")
    expect(ready).to_be_visible(timeout=12_000)
    _expect_lengths(page, ["5.0s", "5.0s", "4.0s"])
    ready.click()
    _expect_lengths(page, ["4.0s", "5.0s", "5.0s"])


def test_footage_without_a_story_gets_a_new_draft_too(
    page: Page, make_footage, create_project
) -> None:
    create_project(make_footage("a.mp4", ["red"], 2))
    _expect_lengths(page, ["2.0s"], timeout=ANALYSIS_TIMEOUT_MS)
    page.get_by_role("button", name="Clips", exact=True).click()
    page.get_by_role("spinbutton", name="OUT").fill("1.5")
    page.get_by_role("button", name="Story", exact=True).click()
    page.get_by_role("button", name="Make a new draft").click()
    page.get_by_role("button", name="Replace my changes").click()
    _expect_lengths(page, ["2.0s"], timeout=30_000)


def test_a_story_has_the_pace_and_the_length_asked_for(
    page: Page, ollama: FakeOllama, make_footage, create_project
) -> None:
    footage = [make_footage(f"{seconds}.mp4", ["red"], seconds) for seconds in (5, 28, 40)]
    create_project(*footage)
    clips = page.locator(".strip-clip")
    expect(clips.first).to_be_visible(timeout=ANALYSIS_TIMEOUT_MS)
    # There are 73 seconds of footage, but Clips are at most 5 seconds long, with gaps in between.
    expect(page.get_by_text("Your footage makes a")).to_contain_text("You asked for 60–90 seconds.")

    ollama.director_answer = _story("Nap", 3, 2, 1)
    _make_new_draft(page)
    title = page.get_by_role("textbox", name="Story title")
    expect(title).to_have_value("Nap", timeout=30_000)
    note = page.get_by_text("Your footage makes a")
    expect(note).to_contain_text("You asked for 60–90 seconds.")
    lengths = [float(length.removesuffix("s")) for length in _lengths(page)]
    assert max(lengths) <= 5

    # A shorter length changes the film only through a new draft.
    page.get_by_role("button", name="Create Add your footage").click()
    page.get_by_role("combobox").filter(has_text="2–3 minutes").select_option("30–60 seconds")
    page.get_by_role("button", name="Edit Polish your film").click()
    assert [float(length.removesuffix("s")) for length in _lengths(page)] == lengths
    ollama.director_answer = _story("Lunch", 3, 2, 1)
    _make_new_draft(page)
    expect(title).to_have_value("Lunch", timeout=30_000)
    expect(note).to_have_count(0)
    # 45 seconds, and half a second for each of the two dissolves.
    lengths = [float(length.removesuffix("s")) for length in _lengths(page)]
    assert abs(sum(lengths) - 46) < 0.6


def test_a_story_stays_during_an_analysis(
    page: Page, ollama: FakeOllama, make_footage, create_project, fail_analysis: Callable[[], Path]
) -> None:
    footage = [make_footage(f"{seconds}.mp4", ["red"], seconds) for seconds in (2, 3, 4)]
    ollama.director_answer = _story("Nap", 3, 2, 1)
    create_project(*footage)
    film = ["4.0s", "3.0s", "2.0s"]
    _expect_lengths(page, film, timeout=ANALYSIS_TIMEOUT_MS)

    fail_analysis()
    ollama.delay_seconds = 1
    _open_again(page)
    line = page.get_by_role("textbox", name="Part line").first
    expect(line).to_have_value("Line 3.")
    # A new draft needs a finished analysis.
    expect(page.get_by_role("button", name="Make a new draft")).to_be_disabled()
    page.get_by_role("button", name="Retry analysis").click()
    expect(page.get_by_role("progressbar", name="Analysis")).to_be_visible()
    line.fill("My own words")

    expect(page.get_by_text("Analysis complete")).to_be_visible(timeout=60_000)
    page.wait_for_timeout(1000)  # The stories are loaded again.
    expect(line).to_have_value("My own words")
    expect(line).to_be_focused()
    _expect_lengths(page, film)
