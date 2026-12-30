"""The AI director makes the first film by itself, from the upload to an open draft."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path

from playwright.sync_api import Page, expect

from tests.fake_ollama import FakeOllama

DRAFT_TIMEOUT_MS = 90_000
COLORS = ["red", "blue", "green", "white"]


def _story(title: str, *numbers: int) -> str:
    """Answer the director with a story whose beats have one of these Scenes each."""
    beats = [{"moments": [n], "line": f"Line {n}.", "name": f"Part {n}"} for n in numbers]
    why = {"moments": [numbers[0]], "reason": f"I noticed {title}."}
    return json.dumps({"idea": "Naps.", "beats": beats, "why": why, "title": title, "moment": "Hm"})


def _is_story_question(payload: dict) -> bool:
    return "You are the director" in payload["messages"][0]["content"]


def test_a_draft_opens_by_itself_after_the_upload(
    page: Page,
    ollama: FakeOllama,
    make_footage: Callable[..., Path],
    create_project: Callable[..., None],
    results_dir: Path,
) -> None:
    ollama.director_answer = _story("Nap", 3, 1, 4)
    ollama.delay_seconds = 0.7
    page.get_by_role("textbox", name="WHAT'S THE STORY?").fill("A sleepy film")
    create_project(make_footage("a.mp4", COLORS, seconds=2))

    # The Scenes stay while the director works.
    writing = page.get_by_role("region", name="Your first draft")
    expect(writing).to_contain_text("The AI director is", timeout=DRAFT_TIMEOUT_MS)
    expect(page).to_have_title("Writing the story · Tiny film")
    scenes = page.get_by_role("list", name="Scenes found so far").get_by_role("button")
    expect(scenes).to_have_count(4)
    expect(page.get_by_text("The AI director has read this.")).to_be_visible()
    expect(writing).to_contain_text(re.compile("Scene [1-4] of 4"))
    page.screenshot(path=results_dir / "director.png")

    story = page.get_by_role("region", name="Story", exact=True)
    title = story.get_by_role("textbox", name="Story title")
    expect(title).to_have_value("Nap", timeout=DRAFT_TIMEOUT_MS)
    expect(page.locator(".strip-clip")).to_have_count(3)
    expect(page.get_by_role("list", name="Left out").get_by_role("listitem")).to_have_count(1)
    expect(page.get_by_role("button", name="Ask the director")).to_have_count(0)
    asked = [payload for path, payload in ollama.requests if path == "/api/chat"]
    (question,) = [payload for payload in asked if _is_story_question(payload)]
    assert "A sleepy film" in question["messages"][0]["content"]

    # The tab says so until someone does something here.
    expect(page).to_have_title("Draft ready · Tiny film")
    page.screenshot(path=results_dir / "first-draft.png")
    story.get_by_role("button", name="Change").click()
    expect(page).to_have_title("Frame — AI Video Editor")

    # With another description, the director can be asked again. The film stays.
    page.get_by_role("textbox", name="WHAT'S THE STORY?").fill("A fast film")
    page.get_by_role("button", name="Continue to edit").click()
    expect(story).to_contain_text("You changed the description after the AI director read it")
    expect(title).to_have_value("Nap")
    page.screenshot(path=results_dir / "description-changed.png")
    ollama.director_answer = _story("Lunch", 1, 2, 3)
    story.get_by_role("button", name="Ask the director again").click()
    expect(story.get_by_role("heading", name="Lunch")).to_be_visible(timeout=DRAFT_TIMEOUT_MS)
    expect(story.get_by_text("You changed the description")).to_have_count(0)


def test_a_draft_waits_while_someone_watches_a_scene(
    page: Page,
    ollama: FakeOllama,
    make_footage: Callable[..., Path],
    create_project: Callable[..., None],
    results_dir: Path,
) -> None:
    ollama.director_answer = _story("Nap", 3, 1, 4)
    ollama.delay_seconds = 0.7
    create_project(make_footage("a.mp4", COLORS, seconds=4))
    writing = page.get_by_role("region", name="Your first draft")
    expect(writing).to_be_visible(timeout=DRAFT_TIMEOUT_MS)
    scenes = page.get_by_role("list", name="Scenes found so far").get_by_role("button")
    scenes.nth(1).click()
    page.wait_for_timeout(1000)
    page.get_by_role("button", name="Pause", exact=True).click()

    expect(page.get_by_role("heading", name="Your draft is ready")).to_be_visible(timeout=30_000)
    expect(page).to_have_title("Draft ready · Tiny film")
    page.wait_for_timeout(3000)
    expect(page.locator(".strip-clip")).to_have_count(0)
    expect(page.get_by_role("group", name="Scene preview")).to_be_visible()
    page.screenshot(path=results_dir / "draft-waits.png")

    page.get_by_role("button", name="Open your draft").click()
    expect(page.locator(".strip-clip")).to_have_count(3)
    expect(page.get_by_role("textbox", name="Story title")).to_have_value("Nap")
    expect(page).to_have_title("Frame — AI Video Editor")


def test_without_a_model_people_can_try_again_or_make_a_simple_draft(
    page: Page,
    ollama: FakeOllama,
    make_footage: Callable[..., Path],
    create_project: Callable[..., None],
    results_dir: Path,
) -> None:
    ollama.missing_models.add("granite4.2:3b")
    create_project(make_footage("a.mp4", COLORS, seconds=2))
    problem = page.get_by_role("region", name="Your first draft")
    expect(problem).to_contain_text("ollama pull granite4.2:3b", timeout=DRAFT_TIMEOUT_MS)
    page.screenshot(path=results_dir / "director-missing.png")

    # It is still there after a reload, and after another try without the model.
    page.reload()
    page.get_by_role("button", name="All projects").click()
    page.get_by_text("Tiny film").first.click()
    problem.get_by_role("button", name="Try again").click()
    expect(problem.get_by_role("heading", name="is getting ready")).to_be_visible()
    expect(problem).to_contain_text("ollama pull granite4.2:3b", timeout=30_000)

    problem.get_by_role("button", name="Make a simple draft").click()
    expect(page.locator(".strip-clip")).to_have_count(4)
    # The director can still be asked for a story.
    expect(page.get_by_role("button", name=re.compile("^Try again"))).to_be_visible()


def test_a_simpler_draft_says_so(
    page: Page,
    make_footage: Callable[..., Path],
    create_project: Callable[..., None],
    results_dir: Path,
) -> None:
    # The fake model's made-up story has only one Scene, so the director can't use it.
    page.get_by_role("textbox", name="WHAT'S THE STORY?").fill("Penguins")
    create_project(make_footage("a.mp4", COLORS, seconds=2))
    expect(page.locator(".strip-clip")).to_have_count(4, timeout=DRAFT_TIMEOUT_MS)
    story = page.get_by_role("region", name="Story", exact=True)
    expect(story).to_contain_text("The editor made a simpler draft instead")
    expect(story.get_by_role("button", name="Try again")).to_be_visible()
    page.screenshot(path=results_dir / "simpler-draft.png")
