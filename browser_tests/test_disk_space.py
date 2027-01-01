"""The editor says that something won't fit before anybody waits for it."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

from playwright.sync_api import Download, Page, Route, expect

# The page asks again every 3 seconds while something doesn't fit.
GONE_TIMEOUT_MS = 10_000


def _answer(page: Page, url: str, name: str, message: str) -> None:
    """Pretend that the disk is too small. The web API's own tests cover its answers."""
    body = json.dumps({name: {"message": message, "details": ""}})
    page.route(url, lambda route: route.fulfill(body=body, content_type="application/json"))


def test_footage_that_does_not_fit_is_refused_before_a_project_is_made(
    page: Page, make_footage: Callable[..., Path], results_dir: Path
) -> None:
    sent: list[str] = []
    page.on("request", lambda sent_now: sent.append(sent_now.method + sent_now.url))
    url = "**/api/disk-space?*"
    _answer(page, url, "problem", "These videos need 5.1 GB, but only 3.0 GB is free.")
    page.get_by_role("textbox", name="PROJECT NAME").fill("Tiny film")
    footage = make_footage("a.mp4", ["red", "blue"], seconds=2)
    page.locator("input[type=file]").set_input_files(footage)

    message = page.get_by_role("status", name="Disk space")
    expect(message).to_contain_text("These videos need 5.1 GB, but only 3.0 GB is free.")
    create = page.get_by_role("button", name="Create project")
    expect(create).to_be_disabled()
    page.screenshot(path=results_dir / "disk-upload.png")
    # It stays until there is space.
    page.wait_for_timeout(7000)
    expect(message).to_be_visible()
    asked = [url for url in sent if "disk-space" in url]
    assert asked[0].endswith(f"upload_bytes={footage.stat().st_size}")
    assert not [url for url in sent if url.startswith("POST")]

    page.unroute(url)
    expect(message).to_have_count(0, timeout=GONE_TIMEOUT_MS)
    create.click()
    expect(page.locator(".strip-clip")).to_have_count(2, timeout=60_000)


def test_space_that_runs_out_before_the_click_makes_no_project(
    page: Page, make_footage: Callable[..., Path], create_project: Callable[..., None]
) -> None:
    footage = make_footage("a.mp4", ["red"], seconds=2)
    answers = [None, {"message": "These videos need more space.", "details": ""}]

    def answer(route: Route) -> None:
        problem = answers.pop(0) if len(answers) > 1 else answers[0]
        route.fulfill(body=json.dumps({"problem": problem}), content_type="application/json")

    page.route("**/api/disk-space?*", answer)
    with page.expect_response("**/api/disk-space?*"):
        page.locator("input[type=file]").set_input_files(footage)
    page.get_by_role("textbox", name="PROJECT NAME").fill("Tiny film")
    page.get_by_role("button", name="Create project").click()
    expect(page.get_by_role("alert")).to_contain_text("These videos need more space.")
    page.get_by_role("button", name="All projects").click()
    expect(page.get_by_text("Tiny film")).to_have_count(0)


def test_an_export_that_may_not_fit_can_be_made_anyway(
    page: Page,
    make_footage: Callable[..., Path],
    open_edit: Callable[..., None],
    export_video: Callable[[], Download],
    results_dir: Path,
) -> None:
    open_edit(make_footage("a.mp4", ["red", "blue"], seconds=2))
    url = "**/exports/space?*"
    _answer(page, url, "warning", "This video may not fit. Making it can take up to 5.1 GB.")
    page.get_by_role("button", name="Preview film").click()
    message = page.get_by_role("status", name="Disk space")
    expect(message).to_contain_text("This video may not fit.")
    page.screenshot(path=results_dir / "disk-export.png")
    assert export_video().path().stat().st_size > 0
    expect(message).to_be_visible()
    page.unroute(url)
    expect(message).to_have_count(0, timeout=GONE_TIMEOUT_MS)
