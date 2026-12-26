"""Export says what is in the film, plays it, and explains an export that fails."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Locator, Page, expect


@pytest.fixture
def film(page: Page, make_footage: Callable[..., Path], open_edit: Callable[..., None]) -> Page:
    """Three 3-second Clips, open in the Clips tool."""
    open_edit(make_footage("footage.mp4", ["red", "blue", "white"], seconds=3))
    return page


def _show_export(page: Page) -> None:
    page.get_by_role("button", name="Export Preview & export").click()


def _summary(page: Page) -> Locator:
    return page.get_by_role("region", name="What's in your film").get_by_role("listitem")


def _expect_summary(page: Page, length: str, clips: str, left_out: str, shape: str) -> None:
    rows = [("Length", length), ("Clips", clips), ("Left out", left_out), ("Shape", shape)]
    expect(_summary(page)).to_have_text(
        [re.compile(f"^{name}{re.escape(value)} Change$") for name, value in rows]
    )


def _current_step(page: Page) -> Locator:
    return page.get_by_role("navigation", name="Steps").locator("[aria-current=step]")


def test_the_summary_is_true_and_leads_to_where_each_part_is_changed(film: Page) -> None:
    _show_export(film)
    _expect_summary(film, "0:09.0", "3", "None", "16:9")

    # The length takes off the Transition, as the exported film does.
    film.get_by_role("button", name="Change the length").click()
    expect(film.locator("[data-clip][aria-expanded=true]")).to_be_focused()
    strip = film.get_by_role("group", name="Clips in your film")
    strip.get_by_role("button", name=re.compile(r"^2\. ")).click()
    film.get_by_role("combobox", name="Transition into this Clip").select_option("Cross dissolve")
    strip.get_by_role("button", name=re.compile(r"^3\. ")).click()
    film.get_by_role("button", name="Leave out").click()
    film.get_by_role("button", name="Story", exact=True).click()
    _show_export(film)
    _expect_summary(film, "0:05.5", "2", "1", "16:9")

    film.get_by_role("button", name="Change the Clips", exact=True).click()
    expect(film.get_by_role("region", name="Clips", exact=True)).to_be_visible()
    expect(film.locator("[data-clip][aria-expanded=true]")).to_be_focused()

    _show_export(film)
    film.get_by_role("button", name="Change the Clips left out").click()
    put_back = film.get_by_role("button", name=re.compile("^Put back"))
    expect(put_back).to_be_focused()
    expect(put_back).to_be_in_viewport()

    _show_export(film)
    film.get_by_role("combobox", name="SHAPE").select_option("1:1")
    _expect_summary(film, "0:05.5", "2", "1", "1:1")
    film.get_by_role("button", name="Change the shape").click()
    expect(_current_step(film)).to_have_text(re.compile("^Create"))
    shape = film.get_by_role("combobox", name="SHAPE")
    expect(shape).to_be_focused()
    expect(shape).to_have_value("1:1")


def test_the_whole_film_plays_and_nothing_is_made_up(film: Page) -> None:
    _show_export(film)
    position = film.get_by_role("slider", name="Position in the film")
    expect(position).to_have_value("0")
    film.get_by_role("button", name="Play", exact=True).click()
    expect(film.get_by_role("button", name="Pause", exact=True)).to_be_visible()
    expect(film.get_by_role("button", name="Play", exact=True)).to_be_visible(timeout=30_000)
    assert float(position.input_value()) == pytest.approx(9)

    page = film.locator(".export-layout")
    expect(page).not_to_contain_text(re.compile(r"estimated|file size|\d\s*[KMG]B\b", re.I))
    expect(page.locator(".lucide-check, input[type=checkbox]")).to_have_count(0)


def test_each_export_has_its_own_resolution_and_frame_rate(film: Page, tmp_path: Path) -> None:
    asked: list[dict] = []

    def answer(route) -> None:
        asked.append(route.request.post_data_json)
        route.fulfill(status=200, content_type="video/mp4", body=b"film")

    film.route("**/api/projects/*/export", answer)
    _show_export(film)
    for resolution, frame_rate in (("720p", "30"), ("4k", "60")):
        film.get_by_role("combobox", name="RESOLUTION").select_option(resolution)
        film.get_by_role("combobox", name="FRAME RATE").select_option(frame_rate)
        with film.expect_download():
            film.get_by_role("button", name="Render & download MP4").click()

    chosen = [(item["resolution"], item["frame_rate"]) for item in asked]
    assert chosen == [("720p", 30), ("4k", 60)]
    (edit,) = (tmp_path / "projects").glob("*/edit.json")
    assert not {"resolution", "frame_rate"} & json.loads(edit.read_text()).keys()


def test_a_failed_export_says_why_and_keeps_the_film(film: Page, tmp_path: Path) -> None:
    film.get_by_role("spinbutton", name="OUT").fill("2.5")
    expect(film.get_by_text("All changes saved")).to_be_visible()
    (edit,) = (tmp_path / "projects").glob("*/edit.json")
    (video,) = (edit.parent / "source").iterdir()
    before = json.loads(edit.read_text())
    footage = video.read_bytes()
    _show_export(film)
    problem = film.get_by_role("alert").filter(has_text="Nothing was exported")
    export = film.get_by_role("button", name="Render & download MP4")

    def expect_failure(reason: str) -> None:
        export.click()
        expect(problem).to_contain_text(reason, timeout=60_000)
        expect(problem).to_contain_text("your film is as you left it")
        expect(export).to_be_enabled()
        problem.get_by_role("button", name="Dismiss notification").click()

    # The video can't be read any more.
    video.write_bytes(b"not a video")
    expect_failure("Invalid data found")
    # It is gone.
    video.unlink()
    expect_failure(f"{video.name} is missing")
    video.write_bytes(footage)
    # The web API breaks without saying why, or doesn't answer.
    film.route("**/export", lambda route: route.fulfill(status=500, body="Internal Server Error"))
    expect_failure("Something went wrong.")
    film.route("**/export", lambda route: route.abort())
    expect_failure("The editor isn't responding.")
    film.unroute("**/export")

    after = json.loads(edit.read_text())
    assert (after["shape"], after["clips"]) == (before["shape"], before["clips"])
    assert not list((edit.parent / "exports").glob("*"))
    _expect_summary(film, "0:08.5", "3", "None", "16:9")
    with film.expect_download(timeout=120_000):
        export.click()


def test_the_page_fits_a_narrow_window(film: Page) -> None:
    _show_export(film)
    film.set_viewport_size({"width": 400, "height": 900})
    expect(_summary(film)).to_have_count(4)
    assert film.evaluate("document.documentElement.scrollWidth") <= 400
