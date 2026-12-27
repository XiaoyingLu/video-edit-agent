"""The live preview plays the whole film, one Clip after another."""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

from playwright.sync_api import Locator, Page, Route, expect

# The video in the middle of the preview, and its color there.
LOOK = """() => {
    const box = document.querySelector(".film-screen").getBoundingClientRect();
    const video = document.elementsFromPoint(box.x + box.width / 2, box.y + box.height / 2)
        .find(element => element.tagName === "VIDEO");
    if (!video) return {};  // The first picture isn't ready yet.
    const pixel = document.createElement("canvas").getContext("2d");
    pixel.drawImage(video, 0, 0, 1, 1);
    const [red, , blue] = pixel.getImageData(0, 0, 1, 1).data;
    return { color: blue > red ? "blue" : "red", second: video.currentTime, video };
}"""

# Plays the film, and notes when each color was on screen and which footage it showed.
WATCH = f"""async () => {{
    const look = {LOOK};
    const playButton = () => document.querySelector("[aria-label=Play]");
    const seen = [];
    playButton().click();
    const began = performance.now();
    await new Promise(resolve => {{
        const next = now => {{
            const {{ color, second }} = look();
            if (seen.at(-1)?.color !== color) seen.push({{ color, from: now, start: second }});
            // The first picture may not be there yet.
            if (seen.length) Object.assign(seen.at(-1), {{ until: now, end: second }});
            const time = now - began;
            if ((time > 1000 && playButton()) || time > 30000) resolve();
            else requestAnimationFrame(next);
        }};
        requestAnimationFrame(next);
    }});
    return seen;
}}"""


def _position(page: Page) -> float:
    return float(page.get_by_role("slider", name="Position in the film").input_value())


def _select(page: Page, number: int) -> None:
    page.get_by_role("button", name=re.compile(rf"^{number}\. ")).click()


def _trim(page: Page, number: int, start: float, end: float) -> None:
    _select(page, number)
    page.get_by_role("spinbutton", name="IN").fill(str(start))
    page.get_by_role("spinbutton", name="OUT").fill(str(end))


def _play(page: Page) -> Locator:
    page.get_by_role("button", name="Play", exact=True).click()
    pause = page.get_by_role("button", name="Pause", exact=True)
    expect(pause).to_be_visible()
    return pause


def test_short_clips_in_a_row_are_shown_in_full(
    page: Page, make_footage: Callable[..., Path], open_edit: Callable[..., None]
) -> None:
    open_edit(make_footage("footage.mp4", ["red", "blue", "red", "blue"], seconds=3))
    trims = [(1, 2), (4, 5), (7, 8), (10, 11)]
    for number, (start, end) in enumerate(trims, start=1):
        _trim(page, number, start, end)

    # Play twice: pressing Play after the end starts the film again.
    page.get_by_role("slider", name="Position in the film").fill("0")
    _expect_color(page, "red")
    for _ in range(2):
        seen = page.evaluate(WATCH)
        # The last picture of an earlier play can stay until the first one is ready.
        if seen[0]["color"] == "blue":
            seen.pop(0)

        assert [clip["color"] for clip in seen] == ["red", "blue", "red", "blue"]
        for clip, (start, end) in zip(seen, trims, strict=True):
            assert clip["start"] < start + 0.1, f"The start was lost: {seen}"
            assert end - 0.1 < clip["end"] < end + 0.1, f"The end is wrong: {seen}"
            assert clip["until"] - clip["from"] > 850, f"A Clip was cut short: {seen}"
        assert _position(page) == 4


def test_a_late_clip_waits_without_losing_the_picture(
    page: Page, make_footage: Callable[..., Path], open_edit: Callable[..., None]
) -> None:
    held: list[Route] = []
    late = True
    page.route(
        "**/media/source/2-blue.mp4",
        lambda route: held.append(route) if late else route.continue_(),
    )
    open_edit(
        make_footage("1-red.mp4", ["red"], seconds=2),
        make_footage("2-blue.mp4", ["blue"], seconds=2),
    )

    pause = _play(page)
    expect(page.get_by_text("Loading…")).to_be_visible(timeout=10_000)
    page.wait_for_timeout(500)
    assert _position(page) == 2
    assert _screen_color(page) == "red"
    expect(pause).to_be_visible()
    # An edit made while waiting doesn't lose the place.
    page.get_by_role("button", name="Split at midpoint").click()
    page.wait_for_timeout(500)
    assert _position(page) == 2
    assert _screen_color(page) == "red"

    late = False
    for route in held:
        route.continue_()
    expect(page.get_by_text("Loading…")).to_be_hidden(timeout=10_000)
    page.wait_for_timeout(500)
    assert _screen_color(page) == "blue"
    expect(page.get_by_role("button", name="Play", exact=True)).to_be_visible(timeout=10_000)
    assert _position(page) == 4


def test_the_preview_follows_edits_and_the_person(
    page: Page, make_footage: Callable[..., Path], open_edit: Callable[..., None]
) -> None:
    open_edit(make_footage("footage.mp4", ["red", "blue", "red"], seconds=3))
    position = page.get_by_role("slider", name="Position in the film")

    # Moving to any point shows it.
    position.fill("4")
    _expect_color(page, "blue")
    # Trimming an earlier Clip keeps the picture and moves its place in the film.
    page.get_by_role("spinbutton", name="OUT").fill("2")
    expect(position).to_have_value("3")
    assert _screen_color(page) == "blue"
    # Leaving the Clip out shows what comes next.
    _select(page, 2)
    _expect_color(page, "blue")
    page.get_by_role("button", name="Leave out").click()
    _expect_color(page, "red")
    assert page.evaluate(f"({LOOK})().second") >= 6

    # The volume is only the player's: it isn't saved, and only the video on screen is heard.
    expect(page.get_by_text("All changes saved")).to_be_visible()
    saves: list[str] = []
    page.on(
        "request", lambda request: saves.append(request.url) if request.method == "PUT" else None
    )
    page.get_by_role("slider", name="Preview volume").fill("0.3")
    volumes = page.locator(".film-screen video").evaluate_all("all => all.map(v => v.volume)")
    assert sorted(volumes) == [0, 0.3]
    page.wait_for_timeout(1000)
    assert not saves

    # Hiding the tab pauses the film.
    position.fill("0")
    _play(page)
    page.evaluate(
        """() => {
            Object.defineProperty(document, "hidden", { value: true, configurable: true });
            document.dispatchEvent(new Event("visibilitychange"));
        }"""
    )
    expect(page.get_by_role("button", name="Play", exact=True)).to_be_visible()
    assert page.locator(".film-screen video").evaluate_all("all => all.every(v => v.paused)")

    # Full screen opens and closes. Browsers close it on Esc themselves, but not when headless.
    page.get_by_role("button", name="Full screen", exact=True).click()
    close = page.get_by_role("button", name="Close full screen")
    expect(close).to_be_visible()
    assert page.evaluate("document.fullscreenElement.className") == "film-preview"
    close.click()
    expect(page.get_by_role("button", name="Full screen", exact=True)).to_be_visible()


def test_typing_a_trim_stays_on_the_clip(
    page: Page, make_footage: Callable[..., Path], open_edit: Callable[..., None]
) -> None:
    open_edit(make_footage("footage.mp4", ["red", "blue", "red"], seconds=3))
    _select(page, 2)
    _expect_color(page, "blue")

    # Halfway through typing 5.5, the Clip would end before it starts.
    out = page.get_by_role("spinbutton", name="OUT")
    out.fill("1")
    page.wait_for_timeout(500)
    out.fill("5.5")

    page.wait_for_timeout(500)
    assert _screen_color(page) == "blue"
    assert _position(page) == 3


def test_media_keys_control_the_whole_film(
    page: Page, make_footage: Callable[..., Path], open_edit: Callable[..., None]
) -> None:
    open_edit(make_footage("footage.mp4", ["red", "blue"], seconds=3))
    pause = _play(page)

    # Media keys pause and play the video element itself, not the film.
    page.evaluate(f"({LOOK})().video.pause()")
    expect(page.get_by_role("button", name="Play", exact=True)).to_be_visible()
    page.evaluate(f"({LOOK})().video.play()")
    expect(pause).to_be_visible()
    _expect_color(page, "blue")


def _screen_color(page: Page) -> str:
    return page.evaluate(f"({LOOK})().color")


def _expect_color(page: Page, color: str) -> None:
    page.wait_for_function(f"({LOOK})().color === '{color}'", timeout=10_000)
