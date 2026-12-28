"""A video or Scene that fails affects only itself."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from playwright.sync_api import Page, expect

from tests.fake_ollama import FakeOllama

BAD = "I would rather not."


def test_the_rest_of_the_footage_works_and_the_failed_part_can_be_tried_again(
    page: Page,
    ollama: FakeOllama,
    make_footage: Callable[..., Path],
    open_edit: Callable[..., None],
    tmp_path: Path,
    results_dir: Path,
) -> None:
    broken = tmp_path / "broken.mp4"
    broken.write_text("This is not a video.")
    ollama.first_answers = [BAD, BAD]
    open_edit(broken, make_footage("good.mp4", ["red", "blue", "green"], seconds=2))

    problems = page.get_by_role("region", name="Footage that needs another try")
    expect(problems).to_contain_text("broken.mp4 could not be read. The file is damaged")
    expect(problems).to_contain_text("1 Scene has no description")
    expect(problems.get_by_text(BAD)).to_be_hidden()
    problems.get_by_text("Show details").click()
    expect(problems.get_by_text(BAD)).to_be_visible()

    # The first draft leaves the Scene out, and it can be used by hand.
    expect(page.locator(".strip-clip")).to_have_count(2)
    page.get_by_role("button", name="Put back No description").click()
    expect(page.locator(".strip-clip")).to_have_count(3)
    page.screenshot(path=results_dir / "failed-footage.png")

    # Trying again describes it, and leaves the film and the other Scenes as they are.
    asked = len(ollama.requests)
    clips = page.get_by_role("region", name="Clips")
    clips.get_by_role("button", name="Try again").click()
    expect(clips.get_by_text("No description")).to_have_count(0, timeout=30_000)
    expect(page.locator(".strip-clip")).to_have_count(3)
    assert sum(path == "/api/chat" for path, _ in ollama.requests[asked:]) == 1
    expect(problems).to_contain_text("broken.mp4")
    expect(problems).not_to_contain_text("no description")

    page.reload()
    page.get_by_role("button", name="All projects").click()
    page.get_by_text("Tiny film").first.click()
    expect(problems).to_contain_text("broken.mp4")


def test_an_analysis_without_any_result_says_why(
    page: Page,
    ollama: FakeOllama,
    make_footage: Callable[..., Path],
    create_project: Callable[..., None],
) -> None:
    ollama.answer = BAD
    create_project(make_footage("good.mp4", ["red", "blue"], seconds=2))

    failed = page.locator(".empty-film")
    expect(failed).to_contain_text("None of the 2 Scenes could be described", timeout=60_000)
    ollama.answer = None
    failed.get_by_role("button", name="Retry analysis").click()
    expect(page.locator(".strip-clip")).to_have_count(2, timeout=60_000)
