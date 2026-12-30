"""The AI director in the Story tool, from asking again to Clips in the story's order.

The fake model's first story can't be used, so these films start as the editor's simpler draft.
"""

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


def _expect_lengths(page: Page, lengths: list[str]) -> None:
    expect(page.locator(".strip-clip small")).to_have_text(lengths)


def test_use_a_story_change_its_words_and_go_back(
    page: Page, ollama: FakeOllama, make_footage, create_project
) -> None:
    # Four videos of different lengths, so that each Clip can be told apart.
    footage = [make_footage(f"{seconds}.mp4", ["red"], seconds) for seconds in (2, 3, 4, 5)]
    create_project(*footage)
    expect(page.locator(".strip-clip")).to_have_count(4, timeout=ANALYSIS_TIMEOUT_MS)
    first_order = _lengths(page)

    ollama.answer = _story("Nap", 3, 1, 4)
    page.get_by_role("button", name="Try again").click()
    expect(page.get_by_role("heading", name="Nap", exact=True)).to_be_visible(timeout=30_000)
    expect(page.get_by_text("I noticed Nap.")).to_be_visible()
    expect(page.get_by_text("Try another story")).to_have_count(0)
    # Nothing changes until the story is used.
    _expect_lengths(page, first_order)

    page.get_by_role("button", name="Use this story").click()
    left_out = page.get_by_role("list", name="Left out").get_by_role("listitem")
    expect(left_out).to_have_count(1)
    expect(left_out).to_contain_text(first_order[1].replace("s", " sec"))
    story_order = [first_order[index] for index in (2, 0, 3)]
    _expect_lengths(page, story_order)

    # The person's own words are kept with the project.
    line = page.get_by_role("textbox", name="Part line").first
    line.fill("My own words")
    expect(page.get_by_text("Saving changes…")).to_be_visible()
    expect(page.get_by_text("All changes saved")).to_be_visible()

    page.reload()
    page.get_by_role("button", name="All projects").click()
    page.locator("button", has_text="Tiny film").last.click()
    expect(page.get_by_role("textbox", name="Part line").first).to_have_value("My own words")
    _expect_lengths(page, story_order)

    # Asking again gives another story. The film stays until it is used, and that can be undone.
    ollama.answer = _story("Lunch", 4, 2, 1)
    page.get_by_role("button", name="Ask for another story").click()
    expect(page.get_by_role("heading", name="Lunch", exact=True)).to_be_visible(timeout=30_000)
    _expect_lengths(page, story_order)
    page.get_by_role("button", name="Use this story").click()
    expect(page.get_by_role("textbox", name="Part line").first).to_have_value("Line 4.")
    expect(page.get_by_text("All changes saved")).to_be_visible()
    second_order = [first_order[index] for index in (3, 1, 0)]
    _expect_lengths(page, second_order)

    # The film before it is still there after a reload, and going back again returns.
    page.reload()
    page.get_by_role("button", name="All projects").click()
    page.locator("button", has_text="Tiny film").last.click()
    go_back = page.get_by_role("button", name="Go back")
    go_back.click()
    expect(page.get_by_role("textbox", name="Part line").first).to_have_value("My own words")
    _expect_lengths(page, story_order)
    go_back.click()
    expect(page.get_by_role("textbox", name="Part line").first).to_have_value("Line 4.")
    _expect_lengths(page, second_order)


def test_going_back_keeps_the_shape_and_changes_made_just_before(
    page: Page, ollama: FakeOllama, make_footage, open_edit
) -> None:
    open_edit(*[make_footage(f"{seconds}.mp4", ["red"], seconds) for seconds in (2, 3, 4)])
    page.get_by_role("button", name="Story", exact=True).click()
    ollama.answer = _story("Nap", 3, 2, 1)
    page.get_by_role("button", name="Try again").click()
    expect(page.get_by_role("heading", name="Nap", exact=True)).to_be_visible(timeout=30_000)

    # Use the story before the trim can have been saved.
    page.get_by_role("button", name="Clips", exact=True).click()
    page.get_by_role("spinbutton", name="OUT").fill("1.5")
    page.get_by_role("button", name="Story", exact=True).click()
    page.get_by_role("button", name="Use this story").click()
    page.get_by_role("button", name="Export Preview & export").click()
    page.get_by_role("combobox").filter(has_text="9:16").select_option(label="9:16")
    page.get_by_role("button", name="Edit Polish your film").click()

    page.get_by_role("button", name="Go back").click()

    expect(page.locator(".strip-clip small").first).to_have_text("1.5s")
    expect(page.get_by_role("textbox", name="Part line")).to_have_count(0)
    expect(page.get_by_text("All changes saved")).to_be_visible()
    page.get_by_role("button", name="Export Preview & export").click()
    shape = page.get_by_role("combobox").filter(has_text="9:16")
    expect(shape.locator("option:checked")).to_have_text("9:16")


def test_changes_made_while_the_film_is_cut_are_kept_for_go_back(
    page: Page, ollama: FakeOllama, make_footage, open_edit
) -> None:
    open_edit(*[make_footage(f"{seconds}.mp4", ["red"], seconds) for seconds in (2, 3, 4)])
    page.get_by_role("button", name="Story", exact=True).click()
    ollama.answer = _story("Nap", 3, 2, 1)
    page.get_by_role("button", name="Try again").click()
    use = page.get_by_role("button", name="Use this story")
    expect(use).to_be_visible(timeout=30_000)

    # A cut that fails leaves the film as it is, and the story can be used again.
    page.route("**/api/projects/*/draft", lambda route: route.abort())
    use.click()
    expect(page.get_by_role("alert")).to_contain_text("Your film stays as it was")
    _expect_lengths(page, ["2.0s", "3.0s", "4.0s"])
    page.unroute("**/api/projects/*/draft")

    waiting: list[Route] = []
    page.route("**/api/projects/*/draft", waiting.append)
    with page.expect_request("**/api/projects/*/draft"):
        use.click()
    expect(use).to_be_disabled()
    page.get_by_role("button", name="Clips", exact=True).click()
    page.get_by_role("spinbutton", name="OUT").fill("1.5")
    _expect_lengths(page, ["1.5s", "3.0s", "4.0s"])
    waiting[0].continue_()

    _expect_lengths(page, ["4.0s", "3.0s", "2.0s"])
    expect(page.get_by_text("All changes saved")).to_be_visible()
    page.reload()
    page.get_by_role("button", name="All projects").click()
    page.locator("button", has_text="Tiny film").last.click()
    page.get_by_role("button", name="Go back").click()
    _expect_lengths(page, ["1.5s", "3.0s", "4.0s"])


def test_a_stopped_ollama_is_explained_and_can_be_tried_again(
    page: Page, ollama: FakeOllama, make_footage, create_project
) -> None:
    create_project(make_footage("a.mp4", ["red"], 2))
    expect(page.locator(".strip-clip")).to_have_count(1, timeout=ANALYSIS_TIMEOUT_MS)
    ollama.missing_models.add("granite4.2:3b")
    page.get_by_role("button", name="Ask the director").click()
    expect(page.get_by_text("ollama pull granite4.2:3b")).to_be_visible(timeout=30_000)
    expect(page.get_by_role("button", name="Try again")).to_be_visible()


def test_a_story_has_the_pace_and_the_length_asked_for(
    page: Page, ollama: FakeOllama, make_footage, create_project
) -> None:
    footage = [make_footage(f"{seconds}.mp4", ["red"], seconds) for seconds in (5, 28, 40)]
    create_project(*footage)
    clips = page.locator(".strip-clip")
    expect(clips.first).to_be_visible(timeout=ANALYSIS_TIMEOUT_MS)
    # There are 73 seconds of footage, but Clips are at most 5 seconds long, with gaps in between.
    expect(page.get_by_text("Your footage makes a")).to_contain_text("You asked for 60–90 seconds.")

    ollama.answer = _story("Nap", 3, 2, 1)
    page.get_by_role("button", name="Try again").click()
    use = page.get_by_role("button", name="Use this story")
    use.click(timeout=30_000)
    note = page.get_by_text("Your footage makes a")
    expect(note).to_contain_text("You asked for 60–90 seconds.")
    lengths = [float(length.removesuffix("s")) for length in _lengths(page)]
    assert max(lengths) <= 5

    # Ask for a shorter film.
    page.get_by_role("button", name="Create Add your footage").click()
    page.get_by_role("combobox").filter(has_text="2–3 minutes").select_option("30–60 seconds")
    page.get_by_role("button", name="Edit Polish your film").click()
    for _ in range(2):  # Using it again gives the same film.
        page.get_by_role("button", name="See the director's story").click()
        use.click()
        expect(page.get_by_role("textbox", name="Story title")).to_be_visible()
        expect(note).to_have_count(0)
        # 45 seconds, and half a second for each of the two dissolves.
        lengths = [float(length.removesuffix("s")) for length in _lengths(page)]
        assert abs(sum(lengths) - 46) < 0.6


def test_a_story_stays_during_an_analysis(
    page: Page, ollama: FakeOllama, make_footage, create_project, fail_analysis: Callable[[], Path]
) -> None:
    footage = [make_footage(f"{seconds}.mp4", ["red"], seconds) for seconds in (2, 3, 4)]
    create_project(*footage)
    expect(page.locator(".strip-clip")).to_have_count(3, timeout=ANALYSIS_TIMEOUT_MS)
    first_order = _lengths(page)
    ollama.answer = _story("Nap", 3, 2, 1)
    page.get_by_role("button", name="Try again").click()
    page.get_by_role("button", name="Use this story").click(timeout=30_000)
    expect(page.get_by_text("All changes saved")).to_be_visible()

    fail_analysis()
    ollama.answer = None
    ollama.delay_seconds = 1
    page.reload()
    page.get_by_role("button", name="All projects").click()
    page.locator("button", has_text="Tiny film").last.click()
    line = page.get_by_role("textbox", name="Part line").first
    expect(line).to_have_value("Line 3.")
    page.get_by_role("button", name="See the director's story").click()
    # The director needs a finished analysis, but a story that is already written can be used.
    expect(page.get_by_role("button", name="Ask for another story")).to_be_disabled()
    page.get_by_role("button", name="Use this story").click()
    page.get_by_role("button", name="Retry analysis").click()
    expect(page.get_by_role("progressbar", name="Analysis")).to_be_visible()
    line.fill("My own words")

    expect(page.get_by_text("Analysis complete")).to_be_visible(timeout=60_000)
    page.wait_for_timeout(1000)  # The stories are loaded again.
    expect(line).to_have_value("My own words")
    expect(line).to_be_focused()
    _expect_lengths(page, first_order[::-1])
    expect(page.get_by_role("button", name="Go back")).to_be_visible()
