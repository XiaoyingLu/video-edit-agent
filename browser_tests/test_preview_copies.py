"""The live preview plays small copies in Safari, and of videos that a browser can't play."""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Callable
from pathlib import Path

from playwright.sync_api import Page, Route, expect

from browser_tests.test_live_preview import (
    LOOK,
    WATCH,
    _expect_color,
    _position,
    _screen_color,
    _trim,
)

# This Chromium can't play HEVC, which iPhones record.
COPY_TIMEOUT_MS = 60_000


def _hevc(video: Path) -> Path:
    """Turn a video into one that this Chromium can only play the sound of."""
    path = video.with_name("iphone.mov")
    command = ["ffmpeg", "-v", "error", "-i", str(video), "-c:v", "libx265", "-tag:v", "hvc1"]
    subprocess.run([*command, "-x265-params", "log-level=error", str(path)], check=True)
    return path


def _files(page: Page) -> set[str]:
    """The files that the two video players have open, without the project's address."""
    urls = page.locator(".film-screen video").evaluate_all("all => all.map(v => v.currentSrc)")
    return {url.split("/", 6)[-1] for url in urls if url}


def _count_copy_requests(page: Page) -> list[str]:
    requests: list[str] = []
    page.on(
        "request",
        lambda request: requests.append(request.url) if "/copies" in request.url else None,
    )
    return requests


def _hold_copies(page: Page, state: str = "making") -> Callable[[], None]:
    """Have the editor say that every copy is in this state, until told to go on."""
    holding = True

    def answer(route: Route) -> None:
        if holding:
            videos = json.loads(route.request.post_data)["videos"]
            route.fulfill(status=202, json={"copies": dict.fromkeys(videos, state)})
        else:
            route.continue_()

    def go_on() -> None:
        nonlocal holding
        holding = False

    page.route("**/copies", answer)
    return go_on


def _act_like_safari(page: Page) -> None:
    page.add_init_script(
        "Object.defineProperty(navigator, 'vendor', { value: 'Apple Computer, Inc.' })"
    )
    page.reload()


def test_a_playable_video_gets_no_copy(
    page: Page, make_footage: Callable[..., Path], open_edit: Callable[..., None]
) -> None:
    requests = _count_copy_requests(page)
    open_edit(make_footage("footage.mp4", ["red", "blue"], seconds=2))

    page.evaluate(WATCH)
    page.wait_for_timeout(3000)

    assert not requests
    assert _files(page) == {"media/source/footage.mp4"}


def test_a_video_that_cannot_be_played_gets_a_copy(
    page: Page, make_footage: Callable[..., Path], open_edit: Callable[..., None], tmp_path: Path
) -> None:
    go_on = _hold_copies(page)
    open_edit(_hevc(make_footage("footage.mp4", ["red", "blue"], seconds=3)))
    _trim(page, 1, 1, 2)
    _trim(page, 2, 4, 5)

    expect(page.get_by_role("alert")).to_have_text(
        "This browser can't play this video. The editor is making a copy that it can play."
    )
    go_on()
    _expect_color(page, "blue")
    expect(page.get_by_role("alert")).to_be_hidden()
    assert _files(page) == {"copies/source/iphone.mov"}
    page.get_by_role("slider", name="Position in the film").fill("0")
    _expect_color(page, "red")
    seen = page.evaluate(WATCH)
    if seen[0]["color"] == "blue":
        seen.pop(0)
    assert [clip["color"] for clip in seen] == ["red", "blue"]
    assert _position(page) == 2


def test_a_playable_clip_says_that_another_video_needs_a_copy(
    page: Page, make_footage: Callable[..., Path], open_edit: Callable[..., None]
) -> None:
    go_on = _hold_copies(page, "waiting")
    open_edit(
        make_footage("1-red.mp4", ["red"], seconds=2),
        _hevc(make_footage("2-blue.mp4", ["blue"], seconds=2)),
    )

    note = page.get_by_text("This browser can't play one of the videos in this film.")
    expect(note).to_be_visible()
    _expect_color(page, "red")
    page.get_by_role("button", name="Play", exact=True).click()
    expect(page.get_by_role("alert")).to_contain_text("as soon as its other work is done")
    assert _position(page) == 2
    go_on()
    _expect_color(page, "blue")
    expect(note).to_be_hidden()
    assert _position(page) == 2


def test_safari_changes_to_copies_without_losing_the_place(
    page: Page, make_footage: Callable[..., Path], open_edit: Callable[..., None]
) -> None:
    _act_like_safari(page)
    go_on = _hold_copies(page)
    open_edit(make_footage("footage.mp4", ["red", "blue"], seconds=3))
    page.get_by_role("slider", name="Position in the film").fill("4.5")
    _expect_color(page, "blue")
    assert _files(page) == {"media/source/footage.mp4"}

    # Watch every picture while the file changes.
    page.evaluate(
        """() => {
            window.shown = [];
            const look = () => {
                const [front] = [...document.querySelectorAll(".film-screen video")]
                    .filter(video => video.style.opacity === "1" && video.style.zIndex === "1");
                window.shown.push([front?.currentSrc.split("/").at(-3), front?.currentTime,
                    front?.readyState]);
                requestAnimationFrame(look);
            };
            look();
        }"""
    )
    go_on()
    page.wait_for_function("window.shown.at(-1)[0] === 'copies'", timeout=COPY_TIMEOUT_MS)
    page.wait_for_timeout(300)

    shown = page.evaluate("window.shown")
    assert {round(second, 2) for _, second, _ in shown} == {4.5}
    assert all(ready >= 2 for _, _, ready in shown), "The picture went blank"
    assert _screen_color(page) == "blue"
    assert _position(page) == 4.5


def test_safari_uses_a_copy_from_the_next_clip_while_playing(
    page: Page, make_footage: Callable[..., Path], open_edit: Callable[..., None]
) -> None:
    _act_like_safari(page)
    go_on = _hold_copies(page)
    red = make_footage("1-red.mp4", ["red"], seconds=8)
    open_edit(red, make_footage("2-blue.mp4", ["blue"], seconds=2))
    # Have the copies made, but don't tell the page yet.
    project = page.request.get("/api/projects").json()[0]["id"]
    videos = {"videos": ["source/1-red.mp4", "source/2-blue.mp4"]}
    for _ in range(300):
        answer = page.request.post(f"/api/projects/{project}/copies", data=videos).json()
        if set(answer["copies"].values()) == {"ready"}:
            break
        page.wait_for_timeout(200)
    else:
        raise AssertionError(f"The copies weren't made: {answer}")

    page.get_by_role("button", name="Play", exact=True).click()
    page.wait_for_timeout(500)
    go_on()
    _expect_color(page, "blue")

    assert "copies/source/2-blue.mp4" in _files(page)
    # The first Clip wasn't interrupted, so it still has its original.
    assert "media/source/1-red.mp4" in _files(page)
    expect(page.get_by_role("button", name="Play", exact=True)).to_be_visible(timeout=10_000)
    assert _position(page) == 7  # The first Clip shows 5 seconds of its video.


def test_a_failed_copy_is_shown_once_it_works(
    page: Page, make_footage: Callable[..., Path], open_edit: Callable[..., None]
) -> None:
    go_on = _hold_copies(page, "failed")
    open_edit(_hevc(make_footage("footage.mp4", ["blue"], seconds=2)))
    expect(page.get_by_role("alert")).to_contain_text("It will still be in the exported film.")
    page.wait_for_timeout(3000)

    go_on()

    page.wait_for_function(f"({LOOK})().color === 'blue'", timeout=COPY_TIMEOUT_MS)
    expect(page.get_by_role("alert")).to_be_hidden()


def test_a_copy_of_the_clip_before_does_not_disturb_the_message(
    page: Page, make_footage: Callable[..., Path], open_edit: Callable[..., None]
) -> None:
    ready: set[str] = set()

    def answer(route: Route) -> None:
        videos = json.loads(route.request.post_data)["videos"]
        copies = {video: "ready" if video in ready else "making" for video in videos}
        route.fulfill(status=202, json={"copies": copies})

    page.route("**/copies", answer)
    _act_like_safari(page)
    open_edit(
        make_footage("1-red.mp4", ["red"], seconds=6),
        _hevc(make_footage("2-blue.mp4", ["blue"], seconds=2)),
    )
    page.get_by_role("button", name=re.compile(r"^2\. ")).click()
    page.get_by_role("combobox", name="Transition into this Clip").select_option("Cross dissolve")
    page.get_by_role("slider", name="Position in the film").fill("0")
    _expect_color(page, "red")
    page.get_by_role("button", name="Play", exact=True).click()
    ready.add("source/1-red.mp4")

    message = page.get_by_role("alert")
    expect(message).to_contain_text("The editor is making a copy", timeout=15_000)
    disturbed = page.evaluate(
        """async () => {
            const seen = { opened: 0, gone: 0 };
            for (const video of document.querySelectorAll(".film-screen video")) {
                video.addEventListener("loadstart", () => { seen.opened += 1; });
            }
            const until = performance.now() + 2500;
            while (performance.now() < until) {
                if (!document.querySelector(".film-screen [role=alert]")) seen.gone += 1;
                await new Promise(requestAnimationFrame);
            }
            return seen;
        }"""
    )
    assert disturbed == {"opened": 0, "gone": 0}
