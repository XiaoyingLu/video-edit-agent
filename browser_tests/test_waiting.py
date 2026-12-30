"""What people see and do while the computer works on their footage."""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

from playwright.sync_api import Page, expect

from browser_tests.test_make_a_film import _preview_color
from tests.fake_ollama import FakeOllama


def _questions(ollama: FakeOllama) -> int:
    """Count how often the model was asked to describe a Scene."""
    return sum(
        "pictures" in payload["format"]["properties"]
        for path, payload in ollama.requests
        if path == "/api/chat"
    )


def test_an_analysis_waits_while_another_project_is_open(
    page: Page,
    ollama: FakeOllama,
    make_footage: Callable[..., Path],
    create_project: Callable[..., None],
    results_dir: Path,
) -> None:
    ollama.delay_seconds = 2
    footage = make_footage("a.mp4", ["red", "blue", "green", "white"], seconds=2)
    create_project(footage)
    expect(page.get_by_role("progressbar", name="Analysis")).to_be_visible()
    expect(page.get_by_role("heading", name="of 4")).to_be_visible(timeout=30_000)

    other = page.context.new_page()
    other.goto("/")
    other.get_by_role("textbox", name="PROJECT NAME").fill("Second film")
    other.locator("input[type=file]").set_input_files(footage)
    other.get_by_role("button", name="Create project").click()

    expect(page.get_by_role("heading", name="Waiting for its turn")).to_be_visible(timeout=30_000)
    expect(page).to_have_title("Waiting · Tiny film")
    page.screenshot(path=results_dir / "waiting.png")
    expect(other.locator(".strip-clip")).to_have_count(4, timeout=90_000)
    expect(page.locator(".strip-clip")).to_have_count(0)

    # The first one continues without anybody pressing anything.
    expect(page.locator(".strip-clip")).to_have_count(4, timeout=90_000)
    # Each film has four Scenes, and none was asked about twice.
    assert _questions(ollama) == 8


def test_an_analysis_is_paused_while_a_film_exports(
    page: Page,
    ollama: FakeOllama,
    make_footage: Callable[..., Path],
    open_edit: Callable[..., None],
    results_dir: Path,
) -> None:
    footage = make_footage("a.mp4", ["red", "blue", "green", "white"], seconds=3)
    open_edit(footage)
    asked = _questions(ollama)
    ollama.delay_seconds = 1
    other = page.context.new_page()
    other.goto("/")
    other.get_by_role("textbox", name="PROJECT NAME").fill("Second film")
    other.locator("input[type=file]").set_input_files(footage)
    other.get_by_role("button", name="Create project").click()
    expect(other.get_by_role("heading", name="of 4")).to_be_visible(timeout=30_000)

    page.get_by_role("button", name="Export Preview & export").click()
    page.get_by_role("combobox", name="RESOLUTION").select_option("4k")
    page.get_by_role("combobox", name="FRAME RATE").select_option("60")
    page.get_by_role("button", name="Export video").click()

    paused = other.get_by_role("heading", name="Paused while your film exports")
    expect(paused).to_be_visible(timeout=30_000)
    expect(other).to_have_title("Paused · Second film")
    other.screenshot(path=results_dir / "paused-for-export.png")
    expect(page.get_by_role("link", name="Download")).to_be_visible(timeout=240_000)
    expect(paused).to_be_hidden(timeout=10_000)
    expect(other.locator(".strip-clip")).to_have_count(4, timeout=90_000)
    # Each Scene was asked about once.
    assert _questions(ollama) == asked + 4


def test_people_watch_scenes_and_can_stop_and_continue(
    page: Page,
    ollama: FakeOllama,
    make_footage: Callable[..., Path],
    create_project: Callable[..., None],
    tmp_path: Path,
    results_dir: Path,
) -> None:
    ollama.delay_seconds = 3
    create_project(make_footage("a.mp4", ["red", "blue", "green", "white"], seconds=3))
    expect(
        page.get_by_text(
            "You can close this tab. Keep your computer awake, and Docker and Ollama open."
        )
    ).to_be_visible()

    # The Scenes appear before they are described, and can be watched.
    scenes = page.get_by_role("list", name="Scenes found so far").get_by_role("button")
    expect(scenes).to_have_count(4, timeout=30_000)
    expect(scenes.last).to_contain_text("Not described yet")
    scenes.nth(1).click()
    expect(page.get_by_role("button", name="Pause", exact=True)).to_be_visible()
    picture = tmp_path / "scene.png"
    assert _preview_color(page, picture) == "blue"
    expect(page.get_by_role("button", name="Play", exact=True)).to_be_visible(timeout=20_000)
    position = page.get_by_role("slider", name="Position in the scene")
    assert abs(float(position.input_value()) - 3) < 0.1
    assert _preview_color(page, picture) == "blue"  # Not the next Scene's first picture.
    scenes.nth(2).click()
    expect(page.get_by_role("button", name="Pause", exact=True)).to_be_visible()
    assert _preview_color(page, picture) == "green"

    # The description can be changed meanwhile.
    page.get_by_role("textbox", name="What's the story?").fill("A calm film about colors.")
    expect(page.get_by_text("All changes saved")).to_be_visible()
    expect(page).to_have_title(re.compile(r"^\d+% · Tiny film$"))
    page.screenshot(path=results_dir / "progress.png")

    page.get_by_role("button", name="Stop", exact=True).click()
    expect(page.get_by_role("heading", name="Stopped")).to_be_visible()
    expect(page).to_have_title("Stopped · Tiny film")
    page.wait_for_timeout(4000)  # The Scene that was being described is still finished.
    asked = _questions(ollama)
    assert asked < 4
    expect(scenes.filter(has_text="Fake answer")).to_have_count(asked)
    page.screenshot(path=results_dir / "stopped.png")

    # It stays stopped when the project is opened again, and continues from there.
    page.reload()
    page.get_by_role("button", name="All projects").click()
    page.get_by_text("Tiny film").first.click()
    expect(page.get_by_role("heading", name="Stopped")).to_be_visible()
    expect(scenes).to_have_count(4)
    expect(page.get_by_role("textbox", name="What's the story?")).to_have_value(
        "A calm film about colors."
    )
    assert _questions(ollama) == asked
    ollama.delay_seconds = 0
    page.get_by_role("button", name="Continue", exact=True).click()
    expect(page.locator(".strip-clip")).to_have_count(4, timeout=60_000)
    assert _questions(ollama) == 4
    expect(page).to_have_title("Draft ready · Tiny film")


def test_analyzing_added_footage_does_not_cover_the_film(
    page: Page,
    ollama: FakeOllama,
    make_footage: Callable[..., Path],
    open_edit: Callable[..., None],
    results_dir: Path,
) -> None:
    open_edit(make_footage("a.mp4", ["red", "blue"], seconds=2))
    (project,) = page.request.get("/api/projects").json()
    added = make_footage("b.mp4", ["green", "white", "red"], seconds=2)
    upload = {"name": "b.mp4", "mimeType": "video/mp4", "buffer": added.read_bytes()}
    url = f"/api/projects/{project['id']}"
    ollama.delay_seconds = 3
    assert page.request.post(f"{url}/media", multipart={"files": upload}).status == 201
    assert page.request.post(f"{url}/analyze").status == 202

    page.reload()
    page.get_by_role("button", name="All projects").click()
    page.get_by_text("Tiny film").first.click()
    expect(page.get_by_role("progressbar", name="Analysis")).to_be_visible()
    expect(page.locator(".strip-clip")).to_have_count(2)
    expect(page.get_by_role("group", name="Film preview")).to_be_in_viewport()
    strip = page.locator(".clip-strip").bounding_box()
    preview = page.get_by_role("group", name="Film preview").bounding_box()
    assert preview["y"] + preview["height"] <= strip["y"]
    page.screenshot(path=results_dir / "film-and-progress.png")
    page.get_by_role("button", name="Clips", exact=True).click()
    page.get_by_role("spinbutton", name="OUT").fill("1.5")
    expect(page.get_by_text("All changes saved")).to_be_visible()

    page.get_by_role("button", name="Stop", exact=True).click()
    expect(page.get_by_role("heading", name="Stopped")).to_be_visible()
    expect(page.locator(".strip-clip small")).to_have_text(["1.5s", "2.0s"])
    ollama.delay_seconds = 0
    page.get_by_role("button", name="Continue", exact=True).click()
    expect(page.get_by_text("Your film stays as it was")).to_be_visible(timeout=60_000)
    expect(page.locator(".strip-clip small")).to_have_text(["1.5s", "2.0s"])
