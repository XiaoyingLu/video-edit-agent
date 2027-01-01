"""The page says when the editor's own service has stopped, and loses nothing."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Page, Route, expect

from browser_tests.conftest import WebApi

MESSAGE = "The editor has stopped. Open Docker and start it again."


@pytest.fixture
def film(page: Page, make_footage: Callable[..., Path], open_edit: Callable[..., None]) -> Page:
    """Two 4-second Clips, open in the Clips tool."""
    open_edit(make_footage("footage.mp4", ["red", "blue"], seconds=4))
    return page


def test_changes_are_kept_and_saved_when_the_editor_is_back(
    film: Page, web_api: WebApi, tmp_path: Path, results_dir: Path
) -> None:
    loads: list[str] = []
    film.on("load", lambda _page: loads.append("load"))
    banner = film.get_by_role("alert").filter(has_text=MESSAGE)
    end = film.get_by_role("spinbutton", name="OUT")
    end.focus()

    web_api.stop()
    end.fill("2.5")
    expect(banner).to_be_visible(timeout=10_000)
    expect(film.get_by_text("Changes not saved")).to_be_visible()
    film.screenshot(path=results_dir / "editor-stopped.png")

    # Editing pauses, and the change stays.
    film.keyboard.type("9")
    film.keyboard.press("Tab")
    film.mouse.click(*_middle(film, ".strip-clip >> nth=1"))
    expect(film.locator(".strip-clip small")).to_have_text(["2.5s", "4.0s"])
    expect(film.locator(".strip-clip[aria-current=true]")).to_contain_text("1. ")

    # Closing the tab asks first.
    asked: list[str] = []
    film.once("dialog", lambda dialog: (asked.append(dialog.type), dialog.dismiss()))
    film.close(run_before_unload=True)
    film.wait_for_timeout(500)
    assert asked == ["beforeunload"]

    web_api.start()
    expect(banner).to_have_count(0, timeout=10_000)
    expect(film.get_by_text("All changes saved")).to_be_visible()
    (edit,) = (tmp_path / "projects").glob("*/edit.json")
    assert json.loads(edit.read_text())["clips"][0]["end_seconds"] == pytest.approx(2.5)
    assert not loads
    expect(end).to_be_focused()
    end.fill("3")
    expect(film.get_by_text("All changes saved")).to_be_visible()
    expect(film.locator(".strip-clip small")).to_have_text(["3.0s", "4.0s"])


def _middle(page: Page, selector: str) -> tuple[float, float]:
    box = page.locator(selector).bounding_box()
    assert box
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def test_the_banner_comes_without_any_change_and_pauses_the_film(
    film: Page, web_api: WebApi
) -> None:
    film.get_by_role("button", name="Play", exact=True).click()
    expect(film.get_by_role("button", name="Pause", exact=True)).to_be_visible()
    stopped = time.monotonic()
    web_api.stop()
    banner = film.get_by_role("alert").filter(has_text=MESSAGE)
    expect(banner).to_be_visible(timeout=12_000)
    assert time.monotonic() - stopped < 10
    # Not by name, because what is paused is hidden from assistive technology.
    expect(film.locator(".film-preview button").first).to_have_attribute("aria-label", "Play")

    web_api.start()
    expect(banner).to_have_count(0, timeout=10_000)
    # The film plays again, to its end.
    film.get_by_role("slider", name="Position in the film").fill("5")
    film.get_by_role("button", name="Play", exact=True).click()
    expect(film.get_by_role("button", name="Pause", exact=True)).to_be_visible()
    expect(film.get_by_text("This browser can't play this video")).to_have_count(0)
    expect(film.locator(".player-time").first).to_have_text(re.compile("0?0:08"), timeout=15_000)


def test_a_lost_or_slow_answer_shows_nothing(film: Page) -> None:
    answers = ["ok", "lost", "ok", "slow", "ok", "lost", "ok"]
    given: list[str] = []

    def answer(route: Route) -> None:
        now = answers[len(given)] if len(given) < len(answers) else "ok"
        given.append(now)
        if now == "lost":
            route.abort()
        elif now == "ok":
            route.continue_()
        # A slow one gets no answer at all.

    film.evaluate(
        """() => {
            window.sawBanner = false;
            new MutationObserver(() => {
                if (document.querySelector(".stopped-banner")) window.sawBanner = true;
            }).observe(document.body, { childList: true, subtree: true });
        }"""
    )
    film.route("**/api/health", answer)
    deadline = time.monotonic() + 40
    while len(given) <= len(answers) and time.monotonic() < deadline:
        film.wait_for_timeout(200)
    assert len(given) > len(answers)
    assert film.evaluate("window.sawBanner") is False


def test_an_analysis_goes_on_after_the_editor_stopped(
    page: Page,
    web_api: WebApi,
    make_footage: Callable[..., Path],
    create_project: Callable[..., None],
    ollama,
) -> None:
    ollama.delay_seconds = 2
    create_project(make_footage("a.mp4", ["red", "blue", "green"], seconds=2))
    expect(page.get_by_role("progressbar", name="Analysis")).to_be_visible()
    web_api.stop()
    alerts = page.get_by_role("alert")
    expect(alerts.filter(has_text=MESSAGE)).to_be_visible(timeout=12_000)
    # Only the banner says so.
    page.wait_for_timeout(4000)
    expect(alerts).to_have_count(1)
    ollama.delay_seconds = 0
    web_api.start()
    expect(page.locator(".strip-clip")).to_have_count(3, timeout=60_000)
    expect(alerts).to_have_count(0)


def test_a_save_that_fails_after_the_editor_is_back_is_tried_again(film: Page) -> None:
    waiting: list[Route] = []

    def hold_first(route: Route) -> None:
        if route.request.method == "PUT" and not waiting:
            waiting.append(route)
        else:
            route.fallback()

    film.route("**/api/projects/*/edit", hold_first)
    film.route("**/api/health", lambda route: route.abort())
    film.get_by_role("spinbutton", name="OUT").fill("2.5")
    banner = film.get_by_role("alert").filter(has_text=MESSAGE)
    expect(banner).to_be_visible(timeout=12_000)
    assert waiting

    film.unroute("**/api/health")
    expect(banner).to_have_count(0, timeout=10_000)
    waiting[0].abort()
    expect(film.get_by_text("All changes saved")).to_be_visible()
