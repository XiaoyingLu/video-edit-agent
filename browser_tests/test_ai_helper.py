"""The editor says when the AI helper isn't running, before a long upload."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from playwright.sync_api import Page, expect

from tests.fake_ollama import FakeOllama

# The page checks again every 15 seconds, and every 3 while something is wrong.
CHECK_TIMEOUT_MS = 25_000


def test_a_stopped_ai_helper_is_named_until_it_runs_again(
    page: Page,
    ollama: FakeOllama,
    make_footage: Callable[..., Path],
    create_project: Callable[..., None],
    results_dir: Path,
) -> None:
    message = page.get_by_role("status", name="AI helper")
    expect(page.get_by_role("button", name="Create project")).to_be_visible()
    expect(message).to_have_count(0)

    ollama.stop()
    expect(message).to_contain_text(
        "The AI helper isn't running. You can still edit and export.", timeout=CHECK_TIMEOUT_MS
    )
    page.screenshot(path=results_dir / "ai-helper-stopped.png")

    # The technical error stays out of the way, and can be copied.
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    expect(message.get_by_text("Could not reach Ollama")).to_be_hidden()
    message.get_by_text("Show details").click()
    expect(message.get_by_text("Could not reach Ollama")).to_be_visible()
    message.get_by_role("button", name="Copy details").click()
    expect(message.get_by_text("Copied")).to_be_visible()
    assert ollama.url in page.evaluate("navigator.clipboard.readText()")
    page.screenshot(path=results_dir / "ai-helper-details.png")

    # It blocks nothing: a project can be made, and its Scenes are found.
    create_project(make_footage("a.mp4", ["red", "blue"], seconds=2))
    analysis = page.get_by_role("region", name="Analyzing your footage")
    expect(analysis).to_contain_text("Paused until the AI helper is ready", timeout=60_000)
    expect(analysis).to_contain_text("2 Scenes found, none described. This continues by itself.")
    expect(analysis).to_contain_text("The AI helper isn't running")
    page.screenshot(path=results_dir / "analysis-paused.png")

    page.get_by_role("button", name="Create Add your footage").click()
    expect(message).to_be_visible()
    ollama.start()
    expect(message).to_have_count(0, timeout=CHECK_TIMEOUT_MS)

    # The analysis carries on without being asked, and makes the film.
    page.get_by_role("button", name="Edit Polish your film").click()
    expect(page.locator(".strip-clip").first).to_be_visible(timeout=60_000)


def test_an_old_ollama_has_to_be_updated(page: Page, ollama: FakeOllama, results_dir: Path) -> None:
    ollama.version = "0.24.0"
    page.reload()
    message = page.get_by_role("status", name="AI helper")
    expect(message).to_contain_text("Update Ollama.")
    page.screenshot(path=results_dir / "ai-helper-old.png")
    ollama.version = "0.40.16"
    expect(message).to_have_count(0, timeout=CHECK_TIMEOUT_MS)
