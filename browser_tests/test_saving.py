"""The film saves itself, and an out-of-date tab can't overwrite it."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Download, Page, Route, expect

from tests.fake_ollama import FakeOllama


def _open_project(page: Page) -> None:
    page.goto("/")
    page.get_by_role("button", name="All projects").click()
    page.locator("button", has_text="Tiny film").last.click()


def _open_edit(page: Page) -> None:
    _open_project(page)
    page.get_by_role("button", name="Clips", exact=True).click()


def _expect_end(page: Page, seconds: str) -> None:
    expect(page.get_by_role("spinbutton", name="OUT")).to_have_value(seconds)


@pytest.fixture
def film(page: Page, make_footage: Callable[..., Path], open_edit: Callable[..., None]) -> Page:
    """A 4-second Clip, open in Edit. Nothing has been changed."""
    open_edit(make_footage("footage.mp4", ["red"], seconds=4))
    _expect_end(page, "4")
    return page


def test_changes_are_the_same_after_a_reload(film: Page) -> None:
    saves: list[str] = []
    film.context.on(
        "request", lambda request: saves.append(request.url) if request.method == "PUT" else None
    )
    # The first draft isn't a change.
    film.wait_for_timeout(1500)
    assert not saves
    expect(film.get_by_role("button", name="Save edit decisions")).to_have_count(0)

    film.get_by_role("spinbutton", name="OUT").fill("2.5")
    expect(film.get_by_text("All changes saved")).to_be_visible()
    film.get_by_role("button", name="Preview film").click()
    shape = film.get_by_role("combobox").filter(has_text="9:16")
    shape.select_option(label="9:16")
    expect(film.get_by_text("Saving changes…")).to_be_visible()
    expect(film.get_by_text("All changes saved")).to_be_visible()
    assert len(saves) == 2

    _open_edit(film)
    _expect_end(film, "2.5")
    film.get_by_role("button", name="Preview film").click()
    expect(shape.locator("option:checked")).to_have_text("9:16")
    film.wait_for_timeout(1500)
    assert len(saves) == 2  # Opening the project saved nothing.


def test_an_out_of_date_tab_has_to_reload(film: Page) -> None:
    other = film.context.new_page()
    _open_edit(other)
    film.get_by_role("spinbutton", name="OUT").fill("3")
    expect(film.get_by_text("All changes saved")).to_be_visible()

    other.get_by_role("spinbutton", name="OUT").fill("2")

    expect(other.get_by_text("changed in another tab")).to_be_visible()
    _expect_end(other, "2")
    # The story's words are loaded again too.
    with other.expect_response("**/stories"):
        other.get_by_role("button", name="Reload", exact=True).click()
    _expect_end(other, "3")
    # The reloaded tab can save again.
    other.get_by_role("spinbutton", name="OUT").fill("3.5")
    expect(other.get_by_text("All changes saved")).to_be_visible()


def test_a_failed_save_keeps_the_changes_and_can_be_tried_again(film: Page) -> None:
    film.route(
        "**/api/projects/*/edit",
        lambda route: route.abort() if route.request.method == "PUT" else route.fallback(),
    )
    film.get_by_role("spinbutton", name="OUT").fill("2.5")
    try_again = film.get_by_role("button", name="Try again")
    expect(try_again).to_be_visible()
    # Changes that aren't saved would be lost by opening another project.
    film.get_by_role("button", name="All projects").click()
    film.locator("button", has_text="Tiny film").last.click()
    expect(film.get_by_role("alert")).to_contain_text("Could not leave this film")
    film.get_by_role("button", name="Close project library").click()
    _expect_end(film, "2.5")

    film.unroute("**/api/projects/*/edit")
    try_again.click()
    expect(film.get_by_text("All changes saved")).to_be_visible()
    _open_edit(film)
    _expect_end(film, "2.5")


@pytest.mark.parametrize("seconds", ["4", "3"], ids=["undone", "changed again"])
def test_a_save_whose_answer_was_lost_is_not_mistaken_for_another_tab(
    film: Page, seconds: str
) -> None:
    def lose_answer(route: Route) -> None:
        if route.request.method == "PUT":
            route.fetch()
            route.abort()
        else:
            route.fallback()

    film.route("**/api/projects/*/edit", lose_answer)
    film.get_by_role("spinbutton", name="OUT").fill("2.5")
    expect(film.get_by_role("button", name="Try again")).to_be_visible()
    film.unroute("**/api/projects/*/edit")

    film.get_by_role("spinbutton", name="OUT").fill(seconds)

    expect(film.get_by_text("All changes saved")).to_be_visible()
    _open_edit(film)
    _expect_end(film, seconds)


def test_a_finished_analysis_keeps_changes_that_could_not_be_saved(
    page: Page,
    ollama: FakeOllama,
    make_footage: Callable[..., Path],
    create_project: Callable[..., None],
) -> None:
    ollama.delay_seconds = 1.5  # Leave time to change the shape during the analysis.
    create_project(make_footage("a.mp4", ["red"], seconds=4))
    expect(page.get_by_role("progressbar", name="Analysis")).to_be_visible()
    page.route(
        "**/api/projects/*/edit",
        lambda route: route.abort() if route.request.method == "PUT" else route.fallback(),
    )
    page.get_by_role("button", name="Export Preview & export").click()
    page.get_by_role("combobox").filter(has_text="9:16").select_option(label="9:16")
    expect(page.get_by_role("button", name="Try again")).to_be_visible()

    expect(page.get_by_role("alert")).to_contain_text("aren't saved", timeout=60_000)
    page.unroute("**/api/projects/*/edit")
    page.get_by_role("button", name="Try again").click()
    expect(page.get_by_text("All changes saved")).to_be_visible()

    # A film saved without Clips still gets its first draft.
    _open_edit(page)
    _expect_end(page, "4")
    page.get_by_role("button", name="Preview film").click()
    shape = page.get_by_role("combobox").filter(has_text="9:16")
    expect(shape.locator("option:checked")).to_have_text("9:16")


def test_the_film_stays_the_same_when_its_scenes_move(
    page: Page,
    tmp_path: Path,
    fail_analysis: Callable[[], Path],
    make_footage: Callable[..., Path],
    open_edit: Callable[..., None],
) -> None:
    open_edit(make_footage("footage.mp4", ["red", "blue"], seconds=3))
    trim_in = page.get_by_role("spinbutton", name="IN")
    trim_out = page.get_by_role("spinbutton", name="OUT")
    second_clip = page.get_by_role("button", name=re.compile(r"^2\. "))
    second_clip.click()
    # A Clip can't grow past the edge of its Scene.
    trim_in.fill("1")
    trim_in.blur()
    expect(trim_in).to_have_value("3")
    trim_out.fill("5.5")
    expect(page.get_by_text("All changes saved")).to_be_visible()

    # The command line can analyze the same project, and find other Scenes.
    (project,) = (tmp_path / "projects").glob("*/project.json")
    analysis = project.parent / ".video-agent" / "understanding.json"
    found = json.loads(analysis.read_text())
    found["scenes"] = [
        {**found["scenes"][0], "start_seconds": 0, "end_seconds": 4, "summary": "Early"},
        {**found["scenes"][1], "start_seconds": 4, "end_seconds": 6, "summary": "Late"},
    ]
    analysis.write_text(json.dumps(found))
    _open_project(page)
    expect(page.locator(".strip-clip small")).to_have_text(["3.0s", "2.5s"])
    expect(page.locator(".strip-clip span")).to_have_text(["1. Early", "2. Late"])

    # The second Clip, from 3 to 5.5, now touches both Scenes, so it can reach their outer edges.
    page.get_by_role("button", name="Clips", exact=True).click()
    second_clip.click()
    trim_in.fill("1")
    expect(page.get_by_role("button", expanded=True)).to_contain_text("Early")
    trim_out.fill("9")
    trim_out.blur()
    expect(trim_out).to_have_value("6")
    expect(page.get_by_text("All changes saved")).to_be_visible()

    # Trying a failed analysis again finds the first Scenes, and keeps the film too.
    expect(page.get_by_role("button", name="Analyze again")).to_have_count(0)
    fail_analysis()
    saved = (project.parent / "edit.json").read_bytes()
    _open_project(page)
    page.get_by_role("button", name="Retry analysis").click()
    expect(page.get_by_text("Analysis complete")).to_be_visible(timeout=60_000)
    expect(page.locator(".strip-clip small")).to_have_text(["3.0s", "5.0s"])
    assert len(json.loads(analysis.read_text())["scenes"]) == 2
    assert json.loads(analysis.read_text())["scenes"][0]["end_seconds"] == pytest.approx(3, abs=0.1)
    page.wait_for_timeout(1500)
    assert (project.parent / "edit.json").read_bytes() == saved


def test_a_saved_film_opens_after_a_failed_analysis(
    film: Page, fail_analysis: Callable[[], Path], export_video: Callable[[], Download]
) -> None:
    film.get_by_role("spinbutton", name="OUT").fill("2.5")
    expect(film.get_by_text("All changes saved")).to_be_visible()
    fail_analysis()

    _open_project(film)
    expect(film.locator(".strip-clip small")).to_have_text(["2.5s"])
    expect(film.get_by_text("Analysis needs another try")).to_be_visible()
    expect(film.get_by_role("button", name="Retry analysis")).to_be_enabled()

    film.get_by_role("button", name="Clips", exact=True).click()
    film.get_by_role("spinbutton", name="OUT").fill("2")
    expect(film.get_by_text("All changes saved")).to_be_visible()
    _open_edit(film)
    _expect_end(film, "2")
    film.get_by_role("button", name="Preview film").click()
    assert export_video().path().stat().st_size > 0


def test_a_saved_film_can_be_changed_during_an_analysis(
    page: Page,
    ollama: FakeOllama,
    fail_analysis: Callable[[], Path],
    make_footage: Callable[..., Path],
    open_edit: Callable[..., None],
) -> None:
    open_edit(make_footage("footage.mp4", ["red", "blue"], seconds=3))
    trim_out = page.get_by_role("spinbutton", name="OUT")
    trim_out.fill("2.5")
    expect(page.get_by_text("All changes saved")).to_be_visible()
    project = fail_analysis()
    ollama.delay_seconds = 2  # Leave time to change the film during the analysis.
    _open_project(page)
    page.get_by_role("button", name="Retry analysis").click()
    expect(page.get_by_role("progressbar", name="Analysis")).to_be_visible()

    _open_project(page)
    expect(page.get_by_role("progressbar", name="Analysis")).to_be_visible()
    expect(page.locator(".strip-clip small")).to_have_text(["2.5s", "3.0s"])
    page.get_by_role("button", name="Clips", exact=True).click()
    page.get_by_role("button", name=re.compile(r"^2\. ")).click()
    trim_out.fill("5.5")
    expect(page.get_by_text("All changes saved")).to_be_visible()
    # A change that can't be saved is kept too.
    page.route(
        "**/api/projects/*/edit",
        lambda route: route.abort() if route.request.method == "PUT" else route.fallback(),
    )
    trim_out.fill("5")
    expect(page.get_by_role("button", name="Try again")).to_be_visible()
    assert json.loads((project / "project.json").read_text())["analysis_status"] == "running"

    expect(page.get_by_text("Analysis complete")).to_be_visible(timeout=60_000)
    _expect_end(page, "5")  # The same Clip is still selected.
    # The new descriptions make the page save again. Let that fail before trying by hand.
    expect(page.get_by_role("button", name="Try again")).to_be_visible()
    page.unroute("**/api/projects/*/edit")
    page.get_by_role("button", name="Try again").click()
    expect(page.get_by_text("All changes saved")).to_be_visible()
    _open_project(page)
    expect(page.locator(".strip-clip small")).to_have_text(["2.5s", "2.0s"])


def test_a_film_stays_during_an_analysis_that_waits_for_ollama(
    film: Page,
    ollama: FakeOllama,
    fail_analysis: Callable[[], Path],
    export_video: Callable[[], Download],
    results_dir: Path,
) -> None:
    film.get_by_role("spinbutton", name="OUT").fill("2.5")
    expect(film.get_by_text("All changes saved")).to_be_visible()
    project = fail_analysis() / "project.json"
    ollama.delay_seconds = 60  # The analysis waits until Ollama stops.
    _open_project(film)
    film.get_by_role("button", name="Retry analysis").click()
    expect(film.get_by_role("progressbar", name="Analysis")).to_be_visible()
    film.get_by_role("button", name="Clips", exact=True).click()
    film.get_by_role("button", name="Preview film").click()
    assert export_video().path().stat().st_size > 0
    assert json.loads(project.read_text())["analysis_status"] == "running"

    ollama.stop()

    film.get_by_role("button", name="Edit Polish your film").click()
    paused = film.get_by_text("Paused until the AI helper is ready")
    expect(paused).to_be_visible(timeout=60_000)
    film.screenshot(path=results_dir / "analysis-paused-with-film.png")
    film.get_by_role("button", name="Play", exact=True).click()  # Nothing covers it.
    expect(film.locator(".strip-clip small")).to_have_text(["2.5s"])
    ollama.delay_seconds = 0
    ollama.start()
    expect(film.get_by_text("Analysis complete")).to_be_visible(timeout=60_000)
    expect(paused).to_have_count(0)
    expect(film.locator(".strip-clip small")).to_have_text(["2.5s"])


def test_a_failed_analysis_without_a_saved_film_only_offers_a_retry(
    film: Page, fail_analysis: Callable[[], Path]
) -> None:
    (fail_analysis() / "edit.json").unlink()

    _open_project(film)

    expect(film.get_by_text("Analysis needs another try")).to_be_visible()
    expect(film.get_by_role("navigation", name="Tools")).to_have_count(0)
    expect(film.get_by_role("button", name="Retry analysis")).to_be_enabled()


def test_a_film_from_a_newer_editor_is_not_opened(film: Page, tmp_path: Path) -> None:
    (project,) = (tmp_path / "projects").glob("*/project.json")
    newer = json.dumps({"format_version": 99})
    (project.parent / "edit.json").write_text(newer)

    _open_project(film)

    expect(film.get_by_role("alert")).to_contain_text("newer version of the editor")
    assert (project.parent / "edit.json").read_text() == newer
