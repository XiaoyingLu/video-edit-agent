"""The top bar and the steps show only real controls and true information."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path

from playwright.sync_api import Locator, Page, Route, expect


def _top_bar(page: Page) -> Locator:
    return page.get_by_role("banner")


def _projects(tmp_path: Path) -> list[dict]:
    return [json.loads(path.read_text()) for path in tmp_path.glob("projects/*/project.json")]


def test_the_examples_are_never_submitted(
    page: Page, tmp_path: Path, create_project: Callable[..., None]
) -> None:
    name = page.get_by_role("textbox", name="PROJECT NAME")
    description = page.get_by_role("textbox", name="WHAT'S THE STORY?")
    for field in (name, description):
        expect(field).to_have_value("")
        expect(field).to_have_attribute("placeholder", re.compile(r"\w"))
    create = page.get_by_role("button", name="Create project")
    expect(create).to_be_disabled()
    name.fill("   ")
    expect(create).to_be_disabled()
    # Without a project there is nothing to show in the other steps.
    for step in ("Edit", "Export"):
        expect(page.get_by_role("button", name=re.compile(f"^{step} "))).to_be_disabled()

    create_project()

    expect(_top_bar(page)).to_contain_text("Tiny film")
    (project,) = _projects(tmp_path)
    assert (project["name"], project["brief"]) == ("Tiny film", "")


def test_new_project_starts_empty_and_keeps_the_open_film(
    page: Page, tmp_path: Path, make_footage: Callable[..., Path], open_edit: Callable[..., None]
) -> None:
    name = page.get_by_role("textbox", name="PROJECT NAME")
    page.get_by_role("textbox", name="WHAT'S THE STORY?").fill("Two days in Oslo")
    open_edit(make_footage("footage.mp4", ["red"], seconds=4))
    new_project = _top_bar(page).get_by_role("button", name="New project")

    # A change that can't be saved would be lost, so the film stays open.
    def refuse_saves(route: Route) -> None:
        if route.request.method == "PUT":
            route.abort()
        else:
            route.fallback()

    page.route("**/api/projects/*/edit", refuse_saves)
    page.get_by_role("spinbutton", name="OUT").fill("2.5")
    new_project.click()
    expect(page.get_by_role("alert")).to_contain_text("Could not leave this film")
    expect(page.get_by_role("spinbutton", name="OUT")).to_have_value("2.5")
    page.unroute("**/api/projects/*/edit")

    # Changes still waiting are saved on the way out.
    new_project.click()
    expect(name).to_have_value("")
    expect(page.get_by_role("textbox", name="WHAT'S THE STORY?")).to_have_value("")
    expect(page.get_by_text("Browse files")).to_be_visible()
    expect(page.get_by_text("footage.mp4")).to_have_count(0)
    expect(_top_bar(page)).not_to_contain_text("Tiny film")
    expect(_top_bar(page).get_by_role("status")).to_have_count(0)
    (edit,) = tmp_path.glob("projects/*/edit.json")
    assert json.loads(edit.read_text())["clips"][0]["end_seconds"] == 2.5

    # A name typed for the next project isn't shown as the open one.
    name.fill("Second film")
    expect(_top_bar(page)).not_to_contain_text("Second film")
    page.get_by_role("button", name="Create project").click()
    expect(_top_bar(page)).to_contain_text("Second film")
    assert {(item["name"], len(item["media"])) for item in _projects(tmp_path)} == {
        ("Tiny film", 1),
        ("Second film", 0),
    }


def test_a_project_can_be_renamed_in_all_projects(
    page: Page, tmp_path: Path, create_project: Callable[..., None]
) -> None:
    create_project()
    _top_bar(page).get_by_role("button", name="All projects").click()
    projects = page.get_by_role("dialog", name="All projects")

    projects.get_by_role("button", name="Rename Tiny film").click()
    new_name = projects.get_by_role("textbox", name="New name for Tiny film")
    expect(new_name).to_be_focused()
    new_name.fill("Not this")
    new_name.press("Escape")
    expect(projects.get_by_role("button", name="Rename Tiny film")).to_be_visible()

    projects.get_by_role("button", name="Rename Tiny film").click()
    new_name.fill(" ")
    expect(projects.get_by_role("button", name="Save")).to_be_disabled()
    new_name.fill("Oslo")
    new_name.press("Enter")

    expect(projects.get_by_role("button", name="Rename Oslo")).to_be_visible()
    projects.get_by_role("button", name="Close project library").click()
    expect(_top_bar(page)).to_contain_text("Oslo")
    assert [project["name"] for project in _projects(tmp_path)] == ["Oslo"]


def test_the_steps_show_nothing_made_up(
    page: Page, make_footage: Callable[..., Path], open_edit: Callable[..., None]
) -> None:
    made_up = re.compile(
        "coming soon|pending|workspace|media library|^settings$|^help|my account|current project"
        "|01 / 04|draft 01|confidence|ai suggestion|scene detected|estimated file size"
        "|ambient journey|first light over the coast|add a clip",
        re.IGNORECASE,
    )

    def expect_nothing_made_up() -> None:
        expect(page.get_by_text(made_up)).to_have_count(0)
        # Every button says what it does.
        expect(page.get_by_role("button", name=re.compile(r"^$"))).to_have_count(0)

    expect_nothing_made_up()
    open_edit(make_footage("footage.mp4", ["red", "blue"], seconds=2))
    expect_nothing_made_up()
    # Edit starts at the left edge, where a sidebar used to be.
    left = page.get_by_role("navigation", name="Tools").bounding_box()["x"]
    assert left < 60
    page.get_by_role("button", name="Preview film").click()
    expect_nothing_made_up()
    page.get_by_role("button", name="Edit Polish your film").click()
    page.get_by_role("button", name="Story", exact=True).click()
    expect_nothing_made_up()


def test_new_project_is_not_replaced_by_one_still_opening(
    page: Page, create_project: Callable[..., None]
) -> None:
    create_project()
    # An empty project says how to get footage, and its button does that.
    page.get_by_role("main").get_by_role("button", name="Add your footage").click()
    expect(page.get_by_text("Browse files")).to_be_visible()
    _top_bar(page).get_by_role("button", name="New project").click()
    name = page.get_by_role("textbox", name="PROJECT NAME")
    expect(name).to_have_value("")

    held: list[Route] = []
    page.route("**/api/projects/*/edit", held.append)
    _top_bar(page).get_by_role("button", name="All projects").click()
    with page.expect_request("**/api/projects/*/edit"):
        page.locator("button", has_text="Tiny film").last.click()
    page.get_by_role("button", name="Close project library").click()
    _top_bar(page).get_by_role("button", name="New project").click()
    name.fill("Second film")
    with page.expect_response("**/api/projects/*/edit"):
        held[0].continue_()

    page.wait_for_timeout(500)
    expect(name).to_have_value("Second film")
    expect(_top_bar(page)).not_to_contain_text("Tiny film")
