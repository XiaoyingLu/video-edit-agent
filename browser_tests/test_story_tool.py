"""The Story tool shows the film as a script, and Edit shows the analysis that makes it."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path

from playwright.sync_api import Locator, Page, expect

from tests.fake_ollama import FakeOllama

ANALYSIS_TIMEOUT_MS = 120_000


# What the AI director answers: three beats, with the second video first.
NAP = json.dumps(
    {
        "idea": "Naps.",
        "beats": [{"moments": [n], "line": f"Line {n}.", "name": f"Part {n}"} for n in (2, 1, 3)],
        "why": {"moments": [2], "reason": "I noticed a yawn."},
        "title": "Nap",
        "moment": "Hm.",
    }
)


def _story(page: Page) -> Locator:
    return page.get_by_role("region", name="Story", exact=True)


def _tool(page: Page, name: str) -> Locator:
    return page.get_by_role("navigation", name="Tools").get_by_role("button", name=name)


def _strip(page: Page) -> Locator:
    return page.get_by_role("group", name="Clips in your film")


def test_a_new_project_opens_in_edit_and_shows_its_draft_as_a_script(
    page: Page,
    ollama: FakeOllama,
    make_footage: Callable[..., Path],
    create_project: Callable[..., None],
) -> None:
    ollama.delay_seconds = 1
    page.get_by_role("textbox", name="WHAT'S THE STORY?").fill("Two days in Oslo")
    create_project(make_footage("footage.mp4", ["red", "blue", "red"], seconds=3))

    # There are three steps, and the person is in the second one, watching the analysis.
    steps = page.get_by_role("navigation", name="Steps").get_by_role("button")
    expect(steps).to_have_text([re.compile("^Create"), re.compile("^Edit"), re.compile("^Export")])
    expect(steps.nth(1)).to_have_attribute("aria-current", "step")
    expect(page.get_by_role("progressbar", name="Analysis")).to_be_visible()

    # The first draft takes its place, with Story open.
    story = _story(page)
    expect(story).to_be_visible(timeout=ANALYSIS_TIMEOUT_MS)
    expect(page.get_by_role("progressbar", name="Analysis")).to_have_count(0)
    expect(_tool(page, "Story")).to_have_attribute("aria-current", "true")
    expect(story).to_contain_text("Two days in Oslo")
    script = story.get_by_role("list", name="Script")
    clips = script.get_by_role("button")
    expect(clips).to_have_text(
        [re.compile(rf"Clip {n} · 3\.0 sec.*Fake answer") for n in (1, 2, 3)]
    )
    for picture in script.locator(".clip-picture").all():
        assert "/frames/" in picture.evaluate("element => element.style.backgroundImage")
    # Without a story there is one part, and it has no name.
    expect(script.get_by_role("textbox")).to_have_count(0)
    expect(script.get_by_role("heading")).to_have_count(0)
    expect(page.get_by_role("button", name="Make a new draft")).to_have_count(0)
    expect(page.get_by_role("button", name=re.compile("^Go back"))).to_have_count(0)

    # The description is changed in Create.
    story.get_by_role("button", name="Change").click()
    page.get_by_role("textbox", name="WHAT'S THE STORY?").fill("")
    page.get_by_role("button", name="Continue to edit").click()
    expect(story).to_contain_text("No description")


def test_story_follows_the_strip_the_preview_and_the_clips_tool(
    page: Page, make_footage: Callable[..., Path], open_edit: Callable[..., None]
) -> None:
    open_edit(make_footage("footage.mp4", ["red", "blue", "red"], seconds=3))
    _tool(page, "Story").click()
    clips = _story(page).get_by_role("list", name="Script").get_by_role("button")
    position = page.get_by_role("slider", name="Position in the film")

    clips.nth(2).focus()
    page.keyboard.press("Enter")
    expect(clips.nth(2)).to_have_attribute("aria-current", "true")
    expect(_strip(page).locator("[aria-current=true]")).to_have_text(re.compile(r"^3\. "))
    expect(position).to_have_value("6")

    _strip(page).get_by_role("button", name=re.compile(r"^2\. ")).click()
    expect(clips.nth(1)).to_have_attribute("aria-current", "true")
    expect(clips.nth(2)).to_have_attribute("aria-current", "false")

    # The Clip stays selected in the Clips tool. One left out there is not in the script.
    _tool(page, "Clips").click()
    expect(page.get_by_role("spinbutton", name="IN")).to_have_value("3")
    page.get_by_role("button", name="Leave out").click()
    # Export and back keeps the tool that was open.
    page.get_by_role("button", name="Preview film").click()
    page.get_by_role("button", name=re.compile("^Edit ")).click()
    expect(page.get_by_role("spinbutton", name="IN")).to_have_value("6")
    _tool(page, "Story").click()
    expect(clips).to_have_count(2)


def test_parts_of_a_story_keep_their_clips_and_words(
    page: Page,
    ollama: FakeOllama,
    make_footage: Callable[..., Path],
    create_project: Callable[..., None],
) -> None:
    footage = [make_footage(f"{seconds}.mp4", ["red"], seconds) for seconds in (2, 3, 4, 5)]
    create_project(*footage)
    expect(page.locator(".strip-clip")).to_have_count(4, timeout=ANALYSIS_TIMEOUT_MS)
    ollama.answer = NAP
    page.get_by_role("button", name="Ask the director").click()
    page.get_by_role("button", name="Use this story").click(timeout=30_000)

    parts = _story(page).get_by_role("list", name="Script").locator("> li")
    names = page.get_by_role("textbox", name="Part name")

    def expect_parts(*lengths: list[str]) -> None:
        expect(parts).to_have_count(len(lengths))
        for part, seconds in zip(parts.all(), lengths, strict=True):
            expect(part.get_by_role("button")).to_have_text(
                [re.compile(re.escape(f"· {length} sec")) for length in seconds]
            )

    expect_parts(["3.0"], ["2.0"], ["4.0"])
    expect(names.nth(0)).to_have_value("Part 2")
    # The film's new first Clip is selected and shown.
    expect(_strip(page).locator("[aria-current=true]")).to_have_text(re.compile(r"^1\. "))
    expect(page.get_by_role("slider", name="Position in the film")).to_have_value("0")

    # The strip's arrows move a Clip into the next part. A part without Clips keeps its words.
    _strip(page).get_by_role("button", name=re.compile(r"^1\. ")).click()
    _strip(page).get_by_role("button", name="Move later").click()
    expect_parts([], ["2.0", "3.0"], ["4.0"])
    expect(parts.nth(0)).to_contain_text("No Clips in this part")
    expect(names.nth(0)).to_have_value("Part 2")

    # The Clip the story left out can be put back, and then joins a part.
    left_out = _story(page).get_by_role("list", name="Left out")
    left_out.get_by_role("button", name="Put back").click()
    expect(left_out).to_have_count(0)
    expect_parts([], ["2.0", "3.0"], ["4.0"], ["5.0"])
    expect(parts.nth(3)).to_contain_text("Not in a part")
    _strip(page).get_by_role("button", name="Move earlier").click()
    expect_parts([], ["2.0", "3.0"], ["5.0", "4.0"])

    # A part without Clips can get one again.
    _strip(page).get_by_role("button", name=re.compile(r"^1\. ")).click()
    _strip(page).get_by_role("button", name="Move earlier").click()
    expect_parts(["2.0"], ["3.0"], ["5.0", "4.0"])
    expect(page.get_by_text("Clip moved into “Part 2”")).to_be_visible()


def test_the_directors_story_stays_open_when_the_tool_changes(
    page: Page,
    ollama: FakeOllama,
    make_footage: Callable[..., Path],
    open_edit: Callable[..., None],
) -> None:
    open_edit(*[make_footage(f"{seconds}.mp4", ["red"], seconds) for seconds in (2, 3, 4)])
    ollama.answer = NAP
    _tool(page, "Story").click()
    page.get_by_role("button", name="Ask the director").click()
    expect(page.get_by_text("I noticed a yawn.")).to_be_visible(timeout=30_000)
    _tool(page, "Clips").click()
    _tool(page, "Story").click()
    expect(page.get_by_text("I noticed a yawn.")).to_be_visible()
    page.get_by_role("button", name="Not now").click()
    _tool(page, "Clips").click()
    # Without any Clip in the film, Story still offers a way to put one back.
    for _ in range(3):
        page.get_by_role("button", name="Leave out").click()
    _tool(page, "Story").click()
    expect(page.get_by_role("button", name="See the director's story")).to_be_visible()
    left_out = _story(page).get_by_role("list", name="Left out")
    expect(left_out.get_by_role("listitem").first).to_contain_text("establishing · serene")
    left_out.get_by_role("button", name="Put back").first.click()
    expect(page.locator(".strip-clip")).to_have_count(1)


def test_a_failed_first_analysis_can_be_retried_in_edit(
    page: Page,
    ollama: FakeOllama,
    make_footage: Callable[..., Path],
    create_project: Callable[..., None],
) -> None:
    ollama.delay_seconds = 60  # The analysis waits until Ollama stops.
    create_project(make_footage("footage.mp4", ["red"], seconds=3))
    expect(page.get_by_role("progressbar", name="Analysis")).to_be_visible()
    ollama.stop()

    expect(page.get_by_text("Analysis needs another try")).to_be_visible(timeout=60_000)
    expect(page.get_by_role("alert")).to_contain_text("Ollama")
    page.get_by_role("button", name="Retry analysis").click()
    expect(page.get_by_text("Footage analysis started")).to_be_visible()
