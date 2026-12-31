"""A film can be made without the AI, and descriptions and a story can come later."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from playwright.sync_api import Download, Page, expect

from tests.fake_ollama import FakeOllama

PAUSED = "Paused until the AI helper is ready"
COLORS = ["red", "blue", "green", "white"]


def test_make_and_export_a_film_with_ollama_stopped_throughout(
    page: Page,
    ollama: FakeOllama,
    make_footage: Callable[..., Path],
    create_project: Callable[..., None],
    export_video: Callable[[], Download],
    results_dir: Path,
) -> None:
    ollama.stop()
    create_project(make_footage("a.mp4", COLORS, seconds=2))
    analysis = page.get_by_role("region", name="Analyzing your footage")
    expect(analysis).to_contain_text(PAUSED, timeout=60_000)
    expect(analysis).to_contain_text("in filming order, with no story")
    page.screenshot(path=results_dir / "without-ai-paused.png")
    analysis.get_by_role("button", name="Continue without AI").click()

    expect(page.locator(".strip-clip")).to_have_count(4, timeout=60_000)
    expect(page.get_by_role("textbox", name="Story title")).to_have_count(0)
    later = page.get_by_role("region", name="Scenes without a description")
    expect(later).to_contain_text("4 Scenes have no description yet")
    expect(page.get_by_role("list", name="Script")).to_contain_text("Scene 1")
    page.screenshot(path=results_dir / "without-ai-film.png")

    # A new draft offers a simple one again, and the film stays until that is chosen.
    story = page.get_by_role("region", name="Story", exact=True)
    story.get_by_role("button", name="Make a new draft").click()
    expect(story).to_contain_text("hasn't described enough of your Scenes", timeout=30_000)
    expect(story.get_by_role("button", name="Make a simple draft")).to_be_visible()
    page.screenshot(path=results_dir / "without-ai-new-draft.png")

    page.get_by_role("button", name="Clips", exact=True).click()
    page.get_by_role("button", name="Leave out").click()
    expect(page.locator(".strip-clip")).to_have_count(3)
    page.get_by_role("button", name="Preview film").click()
    assert export_video().path().stat().st_size > 0
    assert not [path for path, _ in ollama.requests if path == "/api/chat"]


def test_descriptions_and_a_story_can_come_later(
    page: Page,
    ollama: FakeOllama,
    make_footage: Callable[..., Path],
    create_project: Callable[..., None],
    results_dir: Path,
) -> None:
    ollama.stop()
    create_project(make_footage("a.mp4", COLORS, seconds=2))
    page.get_by_role("button", name="Continue without AI").click(timeout=60_000)
    clips = page.locator(".strip-clip")
    expect(clips).to_have_count(4, timeout=60_000)
    page.get_by_role("button", name="Clips", exact=True).click()
    page.get_by_role("button", name="Leave out").click()
    expect(clips).to_have_count(3)
    lengths = page.locator(".strip-clip small").all_inner_texts()

    ollama.start()
    later = page.get_by_role("region", name="Scenes without a description")
    later.get_by_role("button", name="Describe the Scenes").click()

    script = page.get_by_role("region", name="Clips", exact=True)
    expect(script).to_contain_text("Fake answer", timeout=60_000)
    expect(later).to_have_count(0)
    expect(page.locator(".strip-clip small")).to_have_text(lengths)
    page.get_by_role("button", name="Story", exact=True).click()
    can_write = page.get_by_text("The AI director can now write a story for this film")
    expect(can_write).to_be_visible(timeout=30_000)
    page.screenshot(path=results_dir / "without-ai-can-write.png")


def test_a_stopped_analysis_can_go_on_without_the_ai(
    page: Page,
    ollama: FakeOllama,
    make_footage: Callable[..., Path],
    create_project: Callable[..., None],
    results_dir: Path,
) -> None:
    ollama.delay_seconds = 1.5
    create_project(make_footage("a.mp4", COLORS, seconds=2))
    expect(
        page.get_by_role("list", name="Scenes found so far").get_by_role("button")
    ).to_have_count(4, timeout=60_000)
    page.get_by_role("button", name="Stop", exact=True).click()
    without_ai = page.get_by_role("button", name="Continue without AI")
    expect(without_ai).to_be_visible()
    page.screenshot(path=results_dir / "without-ai-stopped.png")
    without_ai.click()
    expect(page.locator(".strip-clip")).to_have_count(4, timeout=60_000)
    expect(page.get_by_role("textbox", name="Story title")).to_have_count(0)


def test_a_new_draft_without_ollama_offers_a_simple_one(
    page: Page,
    ollama: FakeOllama,
    make_footage: Callable[..., Path],
    open_edit: Callable[..., None],
    results_dir: Path,
) -> None:
    open_edit(*[make_footage(f"{seconds}.mp4", ["red"], seconds) for seconds in (2, 3, 4)])
    page.get_by_role("button", name="Leave out").click()
    clips = page.locator(".strip-clip")
    expect(clips).to_have_count(2)
    page.get_by_role("button", name="Story", exact=True).click()
    ollama.stop()
    story = page.get_by_role("region", name="Story", exact=True)
    story.get_by_role("button", name="Make a new draft").or_(
        story.get_by_role("button", name="Try again")
    ).click()
    page.get_by_role("button", name="Replace my changes").click()
    expect(story).to_contain_text("The AI helper isn't running", timeout=30_000)
    expect(clips).to_have_count(2)
    page.screenshot(path=results_dir / "new-draft-without-ollama.png")

    story.get_by_role("button", name="Make a simple draft").click()
    page.get_by_role("button", name="Replace my changes").click()
    expect(clips).to_have_count(3)
    expect(story).not_to_contain_text("The AI helper isn't running")

    # Once Ollama is back, the editor mentions the director, and changes nothing.
    can_write = page.get_by_text("The AI director can now write a story for this film")
    expect(can_write).to_have_count(0)
    ollama.start()
    expect(can_write).to_be_visible(timeout=30_000)
    expect(clips).to_have_count(3)
    page.get_by_role("button", name="Go back").click()
    expect(clips).to_have_count(2)
