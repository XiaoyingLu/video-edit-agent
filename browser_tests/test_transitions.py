"""The live preview shows each Transition as the export does."""

from __future__ import annotations

import re
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Page, Route, expect

TRANSITIONS = ["Cross dissolve", "Fade through black", "Wipe", "Slide"]
CLIP_SECONDS = 2
OVERLAP = 0.5
SIZE = (320, 180)

# Plays the film, and notes the film's time and both videos at every screen update.
WATCH = """async () => {
    const position = document.querySelector("[aria-label='Position in the film']");
    const videos = [...document.querySelectorAll(".film-screen video")];
    const seen = [];
    document.querySelector("[aria-label=Play]").click();
    const began = performance.now();
    await new Promise(resolve => {
        const next = () => {
            const [top, under] = videos.toSorted((a, b) => b.style.zIndex - a.style.zIndex)
                .map(video => ({
                    file: video.src.split("/").at(-1), second: video.currentTime,
                    volume: video.volume, paused: video.paused,
                }));
            seen.push({ at: Number(position.value), top, under });
            const time = performance.now() - began;
            if ((time > 1000 && document.querySelector("[aria-label=Play]")) || time > 30000) {
                resolve();
            } else requestAnimationFrame(next);
        };
        requestAnimationFrame(next);
    });
    return seen;
}"""


@pytest.fixture
def make_ramps(tmp_path: Path) -> Callable[[int], list[Path]]:
    """Make videos that differ in color, each brighter to one side so that movement shows."""

    def make(count: int) -> list[Path]:
        paths = []
        # Without all of these, browsers guess the colors of a small video differently.
        tagged = "format=yuv420p,setparams=colorspace=bt709:color_primaries=bt709:color_trc=bt709"
        for index in range(count):
            path = tmp_path / f"{index + 1}.mp4"
            ramp = "r='60+180*X/W':g=70:b=40" if index % 2 == 0 else "r=40:g='60+120*Y/H':b=210"
            subprocess.run(
                ["ffmpeg", "-v", "error", "-f", "lavfi", "-i"]
                + [f"color=black:size=320x180:rate=30:duration={CLIP_SECONDS}"]
                + ["-f", "lavfi", "-i", f"sine=frequency=440:duration={CLIP_SECONDS}"]
                + ["-vf", f"format=rgb24,geq={ramp},scale=out_color_matrix=bt709,{tagged}"]
                + ["-c:v", "libx264", "-crf", "5", "-c:a", "aac", str(path)],
                check=True,
            )
            paths.append(path)
        return paths

    return make


def _choose(page: Page, number: int, transition: str) -> None:
    page.get_by_role("button", name=re.compile(rf"^{number}\. ")).click()
    page.get_by_role("combobox", name="Transition into this Clip").select_option(transition)


def _pixels(command: list[str], picture: bytes | None = None) -> bytes:
    """Run an FFmpeg command that reads one picture, and return its colors at a small size."""
    scale = f"scale={SIZE[0]}:{SIZE[1]}:flags=area,format=rgb24"
    return subprocess.run(
        ["ffmpeg", "-v", "error", *command]
        + ["-frames:v", "1", "-vf", scale, "-f", "rawvideo", "-"],
        input=picture,
        check=True,
        capture_output=True,
    ).stdout


def _difference(one: bytes, other: bytes) -> float:
    return sum(abs(a - b) for a, b in zip(one, other, strict=True)) / len(one)


def _wait_for_picture(page: Page) -> None:
    page.wait_for_function(
        """() => [...document.querySelectorAll(".film-screen video")]
            .every(video => !video.seeking && video.readyState >= 2)"""
    )
    expect(page.get_by_text("Loading…")).to_be_hidden()
    page.evaluate(
        "() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))"
    )


def test_stills_match_the_export(
    page: Page,
    tmp_path: Path,
    results_dir: Path,
    make_ramps: Callable[[int], list[Path]],
    open_edit: Callable[..., None],
) -> None:
    open_edit(*make_ramps(len(TRANSITIONS) + 1))
    for number, transition in enumerate(TRANSITIONS, start=2):
        _choose(page, number, transition)
    expect(page.get_by_text("All changes saved")).to_be_visible()
    (project,) = (tmp_path / "projects").glob("*/project.json")
    url = f"/api/projects/{project.parent.name}"
    revision = page.request.get(f"{url}/edit").json()["revision"]
    settings = {"revision": revision, "resolution": "720p", "frame_rate": 30}
    response = page.request.post(f"{url}/exports", data=settings)
    assert response.ok, response.text()
    deadline = time.monotonic() + 120
    while (export := page.request.get(f"{url}/exports").json()["exports"][0])["status"] in {
        "waiting",
        "running",
    }:
        assert time.monotonic() < deadline, "The export took too long"
        page.wait_for_timeout(200)
    assert export["status"] == "completed", export
    film = tmp_path / "film.mp4"
    film.write_bytes(page.request.get(f"{url}/exports/{export['id']}/video").body())

    screen = page.locator(".film-screen")
    stills = []
    differences = {}
    for index, transition in enumerate(TRANSITIONS, start=1):
        start = index * (CLIP_SECONDS - OVERLAP)
        for frame in (3, 7, 12):
            at = start + frame / 30
            page.get_by_role("slider", name="Position in the film").fill(str(at))
            _wait_for_picture(page)
            preview = _pixels(["-f", "png_pipe", "-i", "-"], screen.screenshot())
            export = _pixels(["-ss", str(at - 0.01), "-i", str(film)])
            differences[transition, frame] = _difference(preview, export)
            stills += [preview, export]

    # Each row is one moment: the preview, then the export.
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24"]
        + ["-s", f"{SIZE[0]}x{SIZE[1]}", "-i", "-", "-frames:v", "1"]
        + ["-vf", f"tile=2x{len(stills) // 2}:padding=4", str(results_dir / "transitions.png")],
        input=b"".join(stills),
        check=True,
    )
    print("Average difference, of 255:", differences)
    # A fade's darkest moments differ most, because FFmpeg fades to a deeper black than video's.
    assert all(
        difference < (16 if transition == "Fade through black" else 4)
        for (transition, _), difference in differences.items()
    ), differences


def test_a_transition_shows_as_soon_as_it_is_chosen(
    page: Page, make_ramps: Callable[[int], list[Path]], open_edit: Callable[..., None]
) -> None:
    open_edit(*make_ramps(2))
    screen = page.locator(".film-screen")
    position = page.get_by_role("slider", name="Position in the film")

    looks = []
    for transition in TRANSITIONS:
        _choose(page, 2, transition)
        expect(position).to_have_value("1.75")
        _wait_for_picture(page)
        looks.append(_pixels(["-f", "png_pipe", "-i", "-"], screen.screenshot()))
    for index, look in enumerate(looks):
        assert all(_difference(look, other) > 10 for other in looks[index + 1 :])
    # Selecting the Clip shows it alone, and a Cut has nothing to show halfway.
    page.get_by_role("button", name=re.compile(r"^2\. ")).click()
    expect(position).to_have_value("2")
    page.get_by_role("combobox", name="Transition into this Clip").select_option("Cut")
    expect(position).to_have_value("2")
    expect(page.get_by_text("Transitions appear in the exported video")).to_have_count(0)


def test_transitions_play_with_both_clips_and_their_sound(
    page: Page, make_ramps: Callable[[int], list[Path]], open_edit: Callable[..., None]
) -> None:
    open_edit(*make_ramps(4))
    # The third Clip is as short as one with Transitions can be, so each lasts 0.1 seconds.
    page.get_by_role("button", name=re.compile(r"^3\. ")).click()
    page.get_by_role("spinbutton", name="OUT").fill("0.4")
    for number, transition in enumerate(["Slide", "Wipe", "Cross dissolve"], start=2):
        _choose(page, number, transition)
    starts = [0, 1.5, 3.4, 3.7]
    page.get_by_role("slider", name="Position in the film").fill("0")
    _wait_for_picture(page)

    seen = page.evaluate(WATCH)

    times = [moment["at"] for moment in seen]
    assert times == sorted(times), "The film went back"
    assert times[-1] == pytest.approx(5.7)
    order = []
    for moment in seen:
        if not order or order[-1] != moment["top"]["file"]:
            order.append(moment["top"]["file"])
            start = starts[len(order) - 1]
            assert moment["at"] == pytest.approx(start, abs=0.15)
            assert moment["top"]["second"] < 0.15, "The start was lost"
    assert order == ["1.mp4", "2.mp4", "3.mp4", "4.mp4"]

    # In the first Transition, both videos move and their sounds add up to one.
    joining = [moment for moment in seen if 1.6 < moment["at"] < 1.9]
    assert len(joining) >= 3
    for moment in joining:
        top, under = moment["top"], moment["under"]
        assert (top["file"], under["file"]) == ("2.mp4", "1.mp4")
        assert top["volume"] + under["volume"] == pytest.approx(1, abs=0.01)
        assert under["second"] - top["second"] == pytest.approx(1.5, abs=0.2)
    assert joining[-1]["top"]["volume"] > joining[0]["top"]["volume"]
    # Outside it, only the Clip on screen is heard.
    assert all(moment["under"]["volume"] == 0 for moment in seen if 2.1 < moment["at"] < 3.3)


@pytest.mark.parametrize(
    ("start_at", "late"),
    [(1.75, "3.mp4"), (0, "2.mp4")],
    ids=["from another Transition", "from a Clip alone"],
)
def test_a_whole_picture_stays_while_a_transition_loads(
    start_at: float,
    late: str,
    page: Page,
    make_ramps: Callable[[int], list[Path]],
    open_edit: Callable[..., None],
) -> None:
    held: list[Route] = []
    page.route(f"**/media/source/{late}", held.append)
    open_edit(*make_ramps(3))
    _choose(page, 2, "Slide")
    _choose(page, 3, "Slide")
    position = page.get_by_role("slider", name="Position in the film")
    position.fill(str(start_at))
    page.wait_for_timeout(1000)

    # One of the two videos for the second Transition doesn't load.
    position.fill("3.25")
    expect(page.get_by_text("Loading…")).to_be_visible()
    page.wait_for_timeout(1000)
    page.get_by_role("slider", name="Preview volume").fill("0.5")
    page.wait_for_timeout(200)

    screen = page.locator(".film-screen").screenshot()
    picture = _pixels(["-f", "png_pipe", "-i", "-"], screen)
    middle = picture[90 * SIZE[0] * 3 : 91 * SIZE[0] * 3]
    colors = [middle[x * 3 : x * 3 + 3] for x in range(SIZE[0])]
    assert all(max(color) > 50 for color in colors), "Part of the preview is black"
    for route in held:
        route.continue_()
    _wait_for_picture(page)
