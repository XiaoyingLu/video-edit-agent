"""A project's details can be changed after it is created, and never change its film."""

from __future__ import annotations

import base64
import json
import re
from collections.abc import Callable
from pathlib import Path

from playwright.sync_api import Locator, Page, Route, expect

from tests.fake_ollama import FakeOllama


def _projects(tmp_path: Path) -> list[dict]:
    return [json.loads(path.read_text()) for path in tmp_path.glob("projects/*/project.json")]


def _name(page: Page) -> Locator:
    return page.get_by_role("textbox", name="PROJECT NAME")


def _description(page: Page) -> Locator:
    return page.get_by_role("textbox", name="WHAT'S THE STORY?")


def _length(page: Page) -> Locator:
    return page.get_by_role("combobox", name="TARGET LENGTH")


def _shape(page: Page) -> Locator:
    return page.get_by_role("combobox", name="SHAPE")


def _show_create(page: Page) -> None:
    page.get_by_role("button", name="Create Add your footage").click()


def _open_project(page: Page, name: str = "Tiny film") -> None:
    page.goto("/")
    page.get_by_role("button", name="All projects").click()
    page.locator("button", has_text=name).last.click()
    expect(page.get_by_role("banner")).to_contain_text(name)


def _drop(page: Page, *files: Path) -> None:
    """Drop files on the page, away from the box that asks for them."""
    contents = [[file.name, base64.b64encode(file.read_bytes()).decode()] for file in files]
    transfer = page.evaluate_handle(
        """files => {
            const transfer = new DataTransfer();
            for (const [name, content] of files) {
                const bytes = Uint8Array.from(atob(content), letter => letter.charCodeAt(0));
                transfer.items.add(new File([bytes], name));
            }
            return transfer;
        }""",
        contents,
    )
    for event in ("dragover", "drop"):
        page.locator("h1").dispatch_event(event, {"dataTransfer": transfer})


def test_details_are_shown_and_save_by_themselves(
    page: Page, tmp_path: Path, create_project: Callable[..., None]
) -> None:
    _description(page).fill("Two days in Oslo")
    _length(page).select_option("2–3 minutes")
    _shape(page).select_option("9:16")
    create_project()
    expect(page.get_by_role("banner")).to_contain_text("Tiny film")

    _show_create(page)
    expect(_name(page)).to_have_value("Tiny film")
    expect(_description(page)).to_have_value("Two days in Oslo")
    expect(_length(page)).to_have_value("2–3 minutes")
    expect(_shape(page)).to_have_value("9:16")
    expect(page.get_by_role("button", name="Create project")).to_have_count(0)

    _name(page).fill("Oslo")
    _description(page).fill("Three days in Oslo")
    _length(page).select_option("30–60 seconds")
    expect(page.get_by_text("Saving changes…")).to_be_visible()
    expect(page.get_by_text("All changes saved")).to_be_visible()
    expect(page.get_by_role("banner")).to_contain_text("Oslo")

    page.get_by_role("button", name="Continue to edit").click()
    expect(_name(page)).to_have_count(0)
    _open_project(page, "Oslo")
    _show_create(page)
    expect(_name(page)).to_have_value("Oslo")
    expect(_description(page)).to_have_value("Three days in Oslo")
    expect(_length(page)).to_have_value("30–60 seconds")
    expect(_shape(page)).to_have_value("9:16")
    assert len(_projects(tmp_path)) == 1


def test_a_new_description_or_length_does_not_change_the_film(
    page: Page, make_footage: Callable[..., Path], open_edit: Callable[..., None]
) -> None:
    # The first draft takes 75 of the 80 seconds. A shorter film would take fewer.
    open_edit(make_footage("footage.mp4", ["red", "blue"], seconds=40))
    clips = page.locator(".shot-duration")
    page.get_by_role("button", name="Storyboard Review the story").click()
    before = clips.all_inner_texts()
    assert sum(float(text.rstrip("s")) for text in before) > 70

    _show_create(page)
    _length(page).select_option("30–60 seconds")
    _description(page).fill("Only the blue part")
    expect(page.get_by_text("All changes saved")).to_be_visible()

    # Nobody has changed this film, but it still opens as it was.
    _open_project(page)
    expect(clips).to_have_text(before)
    _show_create(page)
    expect(_length(page)).to_have_value("30–60 seconds")
    # The main button opens the film in Edit.
    page.get_by_role("button", name="Continue to edit").click()
    expect(page.get_by_role("spinbutton", name="OUT")).to_be_visible()


def test_a_first_draft_is_kept_when_only_the_shape_was_saved_before_it(
    page: Page,
    ollama: FakeOllama,
    make_footage: Callable[..., Path],
    create_project: Callable[..., None],
) -> None:
    ollama.delay_seconds = 1.5  # Leave time to change the shape during the analysis.
    create_project(make_footage("footage.mp4", ["red", "blue"], seconds=40))
    expect(page.get_by_text("ANALYSIS IN PROGRESS")).to_be_visible()
    _show_create(page)
    _shape(page).select_option("9:16")
    expect(page.get_by_text("All changes saved")).to_be_visible()
    page.get_by_role("button", name="Storyboard Review the story").click()
    expect(page.get_by_role("article")).to_have_count(2, timeout=120_000)
    clips = page.locator(".shot-duration")
    before = clips.all_inner_texts()

    _show_create(page)
    _length(page).select_option("30–60 seconds")
    expect(page.get_by_text("Saving changes…")).to_be_visible()
    expect(page.get_by_text("All changes saved")).to_be_visible()

    _open_project(page)
    expect(clips).to_have_text(before)


def test_the_shape_is_the_same_in_create_and_export(
    page: Page, create_project: Callable[..., None]
) -> None:
    create_project()
    export = page.get_by_role("button", name="Export Preview & export")
    _show_create(page)
    _shape(page).select_option("9:16")
    export.click()
    expect(_shape(page)).to_have_value("9:16")
    _shape(page).select_option("1:1")
    expect(page.get_by_text("All changes saved")).to_be_visible()

    _open_project(page)
    _show_create(page)
    expect(_shape(page)).to_have_value("1:1")
    export.click()
    expect(_shape(page)).to_have_value("1:1")

    # The next project doesn't take it over.
    page.get_by_role("button", name="New project").click()
    expect(_shape(page)).to_have_value("16:9")


def test_details_that_are_not_saved_are_not_lost(
    page: Page, tmp_path: Path, create_project: Callable[..., None]
) -> None:
    create_project()
    _show_create(page)

    def lose_answer(route: Route) -> None:
        if route.request.method == "PATCH":
            route.fetch()
            route.abort()
        else:
            route.fallback()

    page.route("**/api/projects/*", lose_answer)
    _description(page).fill("Two days in Oslo")
    try_again = page.get_by_role("button", name="Try again")
    expect(try_again).to_be_visible()
    page.get_by_role("button", name="New project").click()
    expect(page.get_by_role("alert")).to_contain_text("aren't saved")
    expect(_description(page)).to_have_value("Two days in Oslo")

    # The editor may have saved it before the answer was lost, so taking it back is a change.
    page.unroute("**/api/projects/*")
    _description(page).fill("")
    expect(page.get_by_text("All changes saved")).to_be_visible()
    assert [project["brief"] for project in _projects(tmp_path)] == [""]

    # A project can't lose its name.
    _name(page).fill(" ")
    expect(page.get_by_text("A project needs a name")).to_be_visible()
    expect(page.get_by_role("banner")).to_contain_text("Tiny film")
    _name(page).fill("Oslo")
    expect(page.get_by_text("All changes saved")).to_be_visible()
    assert [project["name"] for project in _projects(tmp_path)] == ["Oslo"]


def test_renaming_the_open_project_in_all_projects_changes_create_too(
    page: Page, tmp_path: Path, create_project: Callable[..., None]
) -> None:
    create_project()
    _show_create(page)
    page.get_by_role("button", name="All projects").click()
    page.get_by_role("button", name="Rename Tiny film").click()
    new_name = page.get_by_role("textbox", name="New name for Tiny film")
    new_name.fill("Oslo")
    new_name.press("Enter")
    expect(page.get_by_role("button", name="Rename Oslo")).to_be_visible()
    page.get_by_role("button", name="Close project library").click()

    expect(_name(page)).to_have_value("Oslo")
    _description(page).fill("Two days")
    expect(page.get_by_text("All changes saved")).to_be_visible()
    assert [(item["name"], item["brief"]) for item in _projects(tmp_path)] == [("Oslo", "Two days")]


def test_dropped_videos_make_exactly_one_project(
    page: Page, tmp_path: Path, make_footage: Callable[..., Path]
) -> None:
    red = make_footage("red.mp4", ["red"], seconds=2)
    blue = make_footage("blue.mp4", ["blue"], seconds=2)
    notes = tmp_path / "notes.txt"
    notes.write_text("Not a video")
    _drop(page, red, notes)
    expect(page.get_by_role("alert")).to_contain_text("notes.txt")
    _drop(page, blue)
    expect(page.get_by_text("2 video file(s) selected")).to_be_visible()

    # The project is made, but its videos don't arrive.
    page.route("**/api/projects/*/media", lambda route: route.abort())
    _name(page).fill("Tiny film")
    page.get_by_role("button", name="Create project").dblclick()
    expect(page.get_by_role("alert")).to_contain_text("videos could not be added")
    expect(page.get_by_role("button", name="Create project")).to_have_count(0)

    # The same videos can be sent again, to the same project.
    page.unroute("**/api/projects/*/media")
    page.get_by_role("button", name="Add footage").click()
    expect(page.get_by_role("article")).to_have_count(2, timeout=120_000)
    (project,) = _projects(tmp_path)
    assert sorted(video["name"] for video in project["media"]) == ["blue.mp4", "red.mp4"]

    # Adding more footage comes later, so nothing asks for it.
    _show_create(page)
    expect(page.get_by_text("Browse files")).to_have_count(0)
    expect(page.get_by_text(re.compile("video file.* selected"))).to_have_count(0)


def test_an_upload_whose_answer_was_lost_is_not_sent_again(
    page: Page,
    tmp_path: Path,
    make_footage: Callable[..., Path],
    create_project: Callable[..., None],
) -> None:
    def lose_answer(route: Route) -> None:
        route.fetch()
        route.abort()

    page.route("**/api/projects/*/media", lose_answer)
    create_project(make_footage("red.mp4", ["red"], seconds=2))

    # Playwright leaves out the video's content here, so it is never analyzed.
    expect(page.get_by_text("Project created with 1 video")).to_be_visible()
    (project,) = _projects(tmp_path)
    assert [video["name"] for video in project["media"]] == ["red.mp4"]
