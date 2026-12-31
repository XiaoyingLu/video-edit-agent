"""The editor says when the AI helper isn't running, before a long upload."""

from __future__ import annotations

import re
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


def test_missing_models_are_downloaded_with_one_click(
    page: Page,
    ollama: FakeOllama,
    make_footage: Callable[..., Path],
    create_project: Callable[..., None],
    results_dir: Path,
) -> None:
    """From an empty Ollama to a first film, with one click and no commands."""
    ollama.missing_models |= {"qwen3-vl:2b-instruct", "granite4.2:3b"}
    page.reload()
    models = page.get_by_role("region", name="AI models", exact=True)
    expect(models).to_contain_text("AI models, 4.2 GB")
    page.screenshot(path=results_dir / "models-missing.png")

    # The analysis waits, and offers them there too.
    create_project(make_footage("a.mp4", ["red", "blue", "green", "white"], seconds=2))
    analysis = page.get_by_role("region", name="Analyzing your footage")
    expect(analysis).to_contain_text("Paused until the AI helper is ready", timeout=60_000)
    expect(analysis).to_contain_text("needs an AI model that isn't downloaded yet")
    page.screenshot(path=results_dir / "models-analysis.png")
    assert not [path for path, _ in ollama.requests if path == "/api/pull"]

    ollama.pull_seconds = 12
    models.get_by_role("button", name="Download").click()
    progress = models.get_by_role("progressbar")
    expect(progress).to_have_attribute("aria-valuetext", re.compile(r"\d\.\d GB of 4\.2 GB"))
    page.wait_for_timeout(3000)
    page.screenshot(path=results_dir / "models-downloading.png")

    # It goes on without the page.
    page.goto("about:blank")
    before = ollama.pulled["qwen3-vl:2b-instruct"]
    page.wait_for_timeout(2000)
    assert ollama.pulled["qwen3-vl:2b-instruct"] > before
    page.goto("/")
    page.get_by_role("button", name="All projects").click()
    page.get_by_text("Tiny film").first.click()

    # The second model comes after the Scenes are described, and then the draft makes itself.
    while "qwen3-vl:2b-instruct" not in ollama.extra_models:
        page.wait_for_timeout(100)
    ollama.pull_seconds = 60
    draft = page.get_by_role("region", name="Your first draft")
    expect(draft).to_contain_text("The AI director needs an AI model", timeout=60_000)
    expect(draft.get_by_role("progressbar")).to_be_visible()
    page.screenshot(path=results_dir / "models-draft.png")
    ollama.pull_seconds = 0
    expect(page.locator(".strip-clip").first).to_be_visible(timeout=60_000)
    expect(models).to_have_count(0)


def test_the_better_director_has_its_own_click(
    page: Page,
    ollama: FakeOllama,
    make_footage: Callable[..., Path],
    open_edit: Callable[..., None],
    results_dir: Path,
) -> None:
    open_edit(make_footage("a.mp4", ["red", "blue"], seconds=2))
    page.get_by_role("button", name="Story", exact=True).click()
    better = page.get_by_role("region", name="Better AI director")
    expect(better).to_contain_text("Better AI director, 6.6 GB")
    better.scroll_into_view_if_needed()
    page.screenshot(path=results_dir / "better-director.png")

    # A failure stays there, with what to do.
    ollama.pull_failures = ["max retries exceeded: no such host"] * 3
    better.get_by_role("button", name="Download").click()
    expect(better).to_contain_text("Check your internet connection", timeout=30_000)
    page.screenshot(path=results_dir / "better-director-failed.png")
    better.get_by_role("button", name="Try again").click()
    expect(better).to_have_count(0, timeout=30_000)
    assert "gemma4:latest" in ollama.extra_models
