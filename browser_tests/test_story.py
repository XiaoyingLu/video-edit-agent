"""The AI's stories in Storyboard, from the first request to Clips in the story's order."""

from __future__ import annotations

import json

from playwright.sync_api import Page, expect

from tests.fake_ollama import FakeOllama

ANALYSIS_TIMEOUT_MS = 120_000


def _lengths(page: Page) -> list[str]:
    return page.locator(".shot-duration").all_inner_texts()


def test_use_a_story_change_its_words_and_go_back(
    page: Page, ollama: FakeOllama, make_footage
) -> None:
    # Four videos of different lengths, so that each Clip can be told apart.
    footage = [make_footage(f"{seconds}.mp4", ["red"], seconds) for seconds in (2, 3, 4, 5)]
    page.locator("input[type=file]").set_input_files(footage)
    page.get_by_role("button", name="Create project").click()
    expect(page.get_by_role("article")).to_have_count(4, timeout=ANALYSIS_TIMEOUT_MS)
    first_order = _lengths(page)

    beats = [{"clips": [n], "line": f"Line {n}.", "name": f"Part {n}"} for n in (3, 1, 4)]
    ollama.answer = json.dumps({"idea": "Naps.", "beats": beats, "title": "Nap", "moment": "Hm."})
    page.get_by_role("button", name="Find a story").click()
    expect(page.get_by_text("STORY 1 OF 3")).to_be_visible(timeout=30_000)
    page.get_by_role("button", name="Try another story").click()
    expect(page.get_by_text("STORY 2 OF 3")).to_be_visible()
    assert _lengths(page) == first_order  # Nothing changes until a story is used.

    page.get_by_role("button", name="Use this story").click()
    expect(page.get_by_text("Not in this story")).to_be_visible()
    story_order = [first_order[index] for index in (2, 0, 3, 1)]
    assert _lengths(page) == story_order
    expect(page.locator(".shot-card.dimmed")).to_have_count(1)

    # The person's own words are kept with the project.
    line = page.get_by_role("textbox", name="Part line").first
    line.fill("My own words")
    with page.expect_response(lambda response: "stories/accepted" in response.url):
        line.blur()
    expect(page.get_by_text("All changes saved")).to_be_visible()

    page.reload()
    page.get_by_role("button", name="All projects").click()
    page.locator("button", has_text="A weekend in the mountains").last.click()
    expect(page.get_by_role("textbox", name="Part line").first).to_have_value("My own words")
    assert _lengths(page) == story_order

    # A second story can be undone.
    page.get_by_role("button", name="Try another story").click()
    page.get_by_role("button", name="Use this story").click()
    expect(page.get_by_role("textbox", name="Part line").first).to_have_value("Line 3.")
    page.get_by_role("button", name="Go back to my order").click()
    expect(page.get_by_role("textbox", name="Part line").first).to_have_value("My own words")


def test_a_stopped_ollama_is_explained_and_can_be_tried_again(
    page: Page, ollama: FakeOllama, make_footage
) -> None:
    page.locator("input[type=file]").set_input_files(make_footage("a.mp4", ["red"], 2))
    page.get_by_role("button", name="Create project").click()
    expect(page.get_by_role("article")).to_have_count(1, timeout=ANALYSIS_TIMEOUT_MS)
    ollama.missing_models.add("granite4.2:3b")
    page.get_by_role("button", name="Find a story").click()
    expect(page.get_by_text("ollama pull granite4.2:3b")).to_be_visible(timeout=30_000)
    expect(page.get_by_role("button", name="Try again")).to_be_visible()
