"""The Clips tool and the strip change the film, using only the keyboard."""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Locator, Page, expect


@pytest.fixture
def film(page: Page, make_footage: Callable[..., Path], open_edit: Callable[..., None]) -> Page:
    """Three Clips of 3 seconds, open in Edit."""
    open_edit(make_footage("footage.mp4", ["red", "blue", "red"], seconds=3))
    return page


def _strip(page: Page) -> Locator:
    return page.get_by_role("group", name="Clips in your film")


def _tool(page: Page) -> Locator:
    return page.get_by_role("region", name="Clips", exact=True)


def _press(control: Locator, key: str = "Enter") -> None:
    control.focus()
    control.page.keyboard.press(key)


def _select(page: Page, number: int) -> None:
    _press(_strip(page).get_by_role("button", name=re.compile(rf"^{number}\. ")))
    expect(_open_clip(page)).to_contain_text(f"Clip {number}")


def _open_clip(page: Page) -> Locator:
    return _tool(page).get_by_role("button", expanded=True)


def _expect_times(page: Page, *times: str) -> None:
    """Check when each Clip starts, and the film's length after them and in the strip's header."""
    expect(_strip(page).locator("time")).to_have_text([times[-1], *times])


def _expect_trim(page: Page, start: str, end: str) -> None:
    expect(page.get_by_role("spinbutton", name="IN")).to_have_value(start)
    expect(page.get_by_role("spinbutton", name="OUT")).to_have_value(end)


def test_selecting_a_clip_opens_it_and_shows_it(film: Page) -> None:
    # Only tools that work are in the rail.
    expect(film.get_by_role("navigation", name="Tools").get_by_role("button")).to_have_text(
        ["Story", "Clips"]
    )
    position = film.get_by_role("slider", name="Position in the film")

    _select(film, 3)
    _expect_trim(film, "6", "9")
    expect(position).to_have_value("6")

    _press(_tool(film).get_by_role("button", name=re.compile("^Clip 2")))
    _expect_trim(film, "3", "6")
    expect(position).to_have_value("3")
    chosen = _strip(film).locator("[aria-current=true]")
    expect(chosen).to_have_text(re.compile(r"^2\. "))


def test_the_ruler_and_length_take_transitions_off(film: Page) -> None:
    _expect_times(film, "0:00.0", "0:03.0", "0:06.0", "0:09.0")
    transition = film.get_by_role("combobox", name="Transition into this Clip")
    # The first Clip always enters with a Cut.
    expect(transition).to_be_disabled()
    expect(transition).to_have_value("Cut")

    _select(film, 2)
    _press(transition, "ArrowDown")
    expect(transition).to_have_value("Cross dissolve")
    _expect_times(film, "0:00.0", "0:02.5", "0:05.5", "0:08.5")

    # As the first Clip it enters with a Cut, and gets its Transition back when it moves on.
    _press(_strip(film).get_by_role("button", name="Move earlier"))
    expect(_open_clip(film)).to_contain_text("Clip 1")
    expect(transition).to_have_value("Cut")
    _expect_times(film, "0:00.0", "0:03.0", "0:06.0", "0:09.0")
    _press(_tool(film).get_by_role("button", name="Move later"))
    expect(_open_clip(film)).to_contain_text("Clip 2")
    expect(transition).to_have_value("Cross dissolve")
    # The button keeps the focus, so it can be pressed again.
    film.keyboard.press("Enter")
    expect(_open_clip(film)).to_contain_text("Clip 3")
    _expect_times(film, "0:00.0", "0:03.0", "0:05.5", "0:08.5")


def test_the_trim_bar_shows_the_clip_in_its_scene(film: Page) -> None:
    _select(film, 2)
    start = film.get_by_role("slider", name="Start of the Clip")
    end = film.get_by_role("slider", name="End of the Clip")
    for side in (start, end):
        expect(side).to_have_attribute("min", "3")
        expect(side).to_have_attribute("max", "6")

    start.focus()
    for _ in range(5):
        film.keyboard.press("ArrowRight")
    end.focus()
    for _ in range(10):
        film.keyboard.press("ArrowLeft")
    _expect_trim(film, "3.5", "5")
    # The bar still covers the whole Scene, and the Clip fills half of it.
    bar = film.locator(".trim-bar").bounding_box()
    shown = film.locator(".trim-bar-clip").bounding_box()
    assert bar and shown
    assert (shown["x"] - bar["x"]) / bar["width"] == pytest.approx(1 / 6, abs=0.02)
    assert shown["width"] / bar["width"] == pytest.approx(1 / 2, abs=0.02)
    # Neither end can pass the other, or leave the Scene.
    _press(start, "End")
    _expect_trim(film, "4.9", "5")
    _press(start, "Home")
    _press(end, "End")
    _expect_trim(film, "3", "6")

    _press(film.get_by_role("button", name="Split at midpoint"))
    _expect_trim(film, "3", "4.5")
    _expect_times(film, "0:00.0", "0:03.0", "0:04.5", "0:06.0", "0:09.0")


def test_a_clip_left_out_comes_back_as_it_was(film: Page) -> None:
    _select(film, 2)
    _press(film.get_by_role("combobox", name="Transition into this Clip"), "ArrowDown")
    film.get_by_role("spinbutton", name="IN").fill("4")
    _press(film.get_by_role("button", name="Leave out"))

    # The next Clip is selected, focused and shown.
    _expect_times(film, "0:00.0", "0:03.0", "0:06.0")
    _expect_trim(film, "6", "9")
    expect(_open_clip(film)).to_be_focused()
    expect(film.get_by_role("slider", name="Position in the film")).to_have_value("3")
    expect(film.get_by_text("All changes saved")).to_be_visible()

    # It is still in the list after the project is opened again.
    film.goto("/")
    film.get_by_role("button", name="All projects").click()
    film.locator("button", has_text="Tiny film").last.click()
    film.get_by_role("button", name="Clips", exact=True).click()
    left_out = _tool(film).get_by_role("list", name="Left out")
    expect(left_out.get_by_role("listitem")).to_have_count(1)
    _press(left_out.get_by_role("button", name="Put back"))

    expect(_open_clip(film)).to_be_focused()
    expect(_open_clip(film)).to_contain_text("Clip 2")
    _expect_trim(film, "4", "6")
    expect(film.get_by_role("combobox", name="Transition into this Clip")).to_have_value(
        "Cross dissolve"
    )
    _expect_times(film, "0:00.0", "0:02.5", "0:04.5", "0:07.5")
    expect(left_out).to_have_count(0)


def test_every_clip_can_be_left_out_and_put_back(film: Page) -> None:
    for _ in range(3):
        _press(film.get_by_role("button", name="Leave out"))
    expect(film.get_by_text("No Clips to play yet")).to_be_visible()
    expect(_strip(film).locator("time")).to_have_text("0:00.0")

    put_back = _tool(film).get_by_role("button", name="Put back")
    expect(put_back).to_have_count(3)
    _press(put_back.nth(1))
    _expect_trim(film, "3", "6")
    _expect_times(film, "0:00.0", "0:03.0")
