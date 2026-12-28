"""Work carries on by itself, and the project opened last goes first."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from playwright.sync_api import Page, expect

from tests.fake_ollama import FakeOllama


def test_an_analysis_waits_while_another_project_is_open(
    page: Page,
    ollama: FakeOllama,
    make_footage: Callable[..., Path],
    create_project: Callable[..., None],
    results_dir: Path,
) -> None:
    ollama.delay_seconds = 2
    footage = make_footage("a.mp4", ["red", "blue", "green", "white"], seconds=2)
    create_project(footage)
    expect(page.get_by_text("ANALYSIS IN PROGRESS")).to_be_visible()
    expect(page.get_by_text("of 4 scenes described")).to_be_visible(timeout=30_000)
    page.screenshot(path=results_dir / "progress.png")

    other = page.context.new_page()
    other.goto("/")
    other.get_by_role("textbox", name="PROJECT NAME").fill("Second film")
    other.locator("input[type=file]").set_input_files(footage)
    other.get_by_role("button", name="Create project").click()

    expect(page.get_by_role("heading", name="Waiting for its turn")).to_be_visible(timeout=30_000)
    page.screenshot(path=results_dir / "waiting.png")
    expect(other.locator(".strip-clip")).to_have_count(4, timeout=60_000)
    expect(page.locator(".strip-clip")).to_have_count(0)

    # The first one continues without anybody pressing anything.
    expect(page.locator(".strip-clip")).to_have_count(4, timeout=60_000)
    # Each film has four Scenes, and none was asked about twice.
    assert sum(path == "/api/chat" for path, _ in ollama.requests) == 8
