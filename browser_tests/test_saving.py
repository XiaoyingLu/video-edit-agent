"""The film saves itself, and an out-of-date tab can't overwrite it."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Page, Route, expect


def _open_project(page: Page) -> None:
    page.goto("/")
    page.get_by_role("button", name="All projects").click()
    page.locator("button", has_text="A weekend in the mountains").last.click()


def _open_edit(page: Page) -> None:
    _open_project(page)
    page.get_by_role("button", name="Continue to edit").click()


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
    film.locator("button", has_text="A weekend in the mountains").last.click()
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


def test_new_analysis_keeps_changes_that_could_not_be_saved(film: Page) -> None:
    film.route(
        "**/api/projects/*/edit",
        lambda route: route.abort() if route.request.method == "PUT" else route.fallback(),
    )
    film.get_by_role("spinbutton", name="OUT").fill("2.5")
    expect(film.get_by_role("button", name="Try again")).to_be_visible()

    film.get_by_role("button", name="Storyboard Review the story").click()
    film.get_by_role("button", name="Analyze again").click()

    expect(film.get_by_role("alert")).to_contain_text("aren't saved", timeout=60_000)
    expect(film.locator(".shot-duration")).to_have_text("2.5s")
    film.unroute("**/api/projects/*/edit")
    film.get_by_role("button", name="Try again").click()
    expect(film.get_by_text("All changes saved")).to_be_visible()


def test_a_film_from_a_newer_editor_is_not_opened(film: Page, tmp_path: Path) -> None:
    (project,) = (tmp_path / "projects").glob("*/project.json")
    newer = json.dumps({"format_version": 99})
    (project.parent / "edit.json").write_text(newer)

    _open_project(film)

    expect(film.get_by_role("alert")).to_contain_text("newer version of the editor")
    assert (project.parent / "edit.json").read_text() == newer
