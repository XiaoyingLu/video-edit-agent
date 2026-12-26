"""The main path through the editor, from uploading footage to a finished film."""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Locator, Page, expect

ANALYSIS_TIMEOUT_MS = 120_000
EXPORT_TIMEOUT_MS = 180_000
GREEN_SIDES = (
    "[0:v][1:v][2:v]concat=n=3,"
    "drawbox=w=40:color=lime:t=fill,drawbox=x=iw-40:w=40:color=lime:t=fill[v]"
)


def _run(*command: str | Path) -> subprocess.CompletedProcess[bytes]:
    result = subprocess.run([str(part) for part in command], capture_output=True, check=False)
    assert result.returncode == 0, result.stderr.decode()
    return result


@pytest.fixture
def footage(tmp_path: Path) -> Path:
    """Four seconds each of red, blue and white, with a steady tone and green down both sides."""
    path = tmp_path / "footage.mp4"
    inputs = []
    for source in (
        "color=red:size=320x180:rate=30:duration=4",
        "color=blue:size=320x180:rate=30:duration=4",
        "color=white:size=320x180:rate=30:duration=4",
        "sine=frequency=440:duration=12",
    ):
        inputs += ["-f", "lavfi", "-i", source]
    _run(
        *("ffmpeg", "-v", "error", *inputs),
        *("-filter_complex", GREEN_SIDES, "-map", "[v]", "-map", "3:a"),
        *("-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", path),
    )
    return path


def _wait_for(page: Page, result: Locator, timeout_ms: int) -> None:
    """Wait for a slow result, but stop as soon as the editor reports a problem."""
    problem = page.get_by_role("alert")
    expect(result.or_(problem).first).to_be_visible(timeout=timeout_ms)
    assert not problem.is_visible(), f"The editor reported: {problem.inner_text()}"


def _color_at(film: Path, seconds: float, across: float = 0.5) -> str:
    """Name the strongest color halfway down the picture, and part of the way across it."""
    pixel = _run(
        *("ffmpeg", "-v", "error", "-ss", str(seconds), "-i", film, "-frames:v", "1"),
        *(
            "-vf",
            f"crop=16:16:(iw-16)*{across},scale=1:1",
            "-pix_fmt",
            "rgb24",
            "-f",
            "rawvideo",
            "-",
        ),
    ).stdout
    red, green, blue = pixel
    strongest = max(red, green, blue)
    assert strongest > 100, f"The picture is dark at {seconds} seconds: {tuple(pixel)}"
    return {red: "red", green: "green", blue: "blue"}[strongest]


def _mean_volume_db(film: Path, start: float, end: float) -> float:
    report = _run(
        *("ffmpeg", "-ss", str(start), "-to", str(end), "-i", film),
        *("-map", "0:a", "-af", "volumedetect", "-f", "null", "-"),
    )
    match = re.search(r"mean_volume: (\S+) dB", report.stderr.decode())
    assert match, "The film has no sound to measure"
    return float(match[1])


def _seconds_played_to_the_end(browser: Browser, film: Path) -> float:
    """Play the film in the browser and return where it ended."""
    page = browser.new_page()
    page.goto(film.as_uri())
    ended_at = page.locator("video").evaluate(
        """video => new Promise((resolve, reject) => {
            const fail = () => reject(new Error("Could not play: " + video.error?.message));
            if (video.error) fail();
            video.addEventListener("error", fail);
            video.addEventListener("ended", () => resolve(video.currentTime));
            setTimeout(() => reject(new Error("Stopped at " + video.currentTime)), 25000);
            video.muted = true;
            video.currentTime = 0;
            video.play().catch(reject);
        })"""
    )
    page.close()
    return ended_at


def _preview_color(page: Page, picture: Path, across: float = 0.5) -> str:
    page.locator(".film-screen").screenshot(path=picture)
    return _color_at(picture, 0, across)


def test_make_a_film_from_uploaded_footage(
    page: Page,
    browser: Browser,
    footage: Path,
    tmp_path: Path,
    create_project: Callable[..., None],
) -> None:
    # Create a project and upload footage. Analysis starts by itself, in Edit.
    create_project(footage)

    # The first draft has a Clip from each Scene, described by the model.
    clips = page.get_by_role("list", name="Script").get_by_role("button")
    _wait_for(page, clips.first, ANALYSIS_TIMEOUT_MS)
    expect(clips).to_have_count(3)
    expect(clips.first).to_contain_text("Fake answer")
    expect(clips.first).to_contain_text("4.0 sec")

    # Trim the first Clip from 4 seconds to 2.5.
    page.get_by_role("button", name="Clips", exact=True).click()
    page.get_by_role("spinbutton", name="OUT").fill("2.5")
    expect(page.get_by_text("All changes saved")).to_be_visible()

    # Move the blue Clip to the start, and leave the white one out.
    strip = page.get_by_role("group", name="Clips in your film")
    strip.get_by_role("button", name=re.compile(r"^2\. ")).click()
    strip.get_by_role("button", name="Move earlier").click()
    strip.get_by_role("button", name=re.compile(r"^3\. ")).click()
    page.get_by_role("button", name="Leave out").click()
    expect(strip.get_by_text("Film length")).to_contain_text("0:06.5")
    expect(page.get_by_text("All changes saved")).to_be_visible()

    # The live preview plays both Clips, one after the other.
    picture = tmp_path / "preview.png"
    position = page.get_by_role("slider", name="Position in the film")
    position.fill("0")
    page.get_by_role("button", name="Play", exact=True).click()
    expect(page.get_by_role("button", name="Pause", exact=True)).to_be_visible()
    assert _preview_color(page, picture) == "blue"
    expect(page.get_by_role("button", name="Play", exact=True)).to_be_visible(timeout=20_000)
    assert float(position.input_value()) == pytest.approx(6.5)
    assert _preview_color(page, picture) == "red"
    assert _preview_color(page, picture, across=0) == "green"

    # Export with settings that differ from the defaults.
    page.get_by_role("button", name="Preview film").click()
    page.get_by_role("combobox").filter(has_text="720p").select_option("720p")
    page.get_by_role("combobox").filter(has_text="9:16").select_option(label="9:16")
    # The preview takes the film's new shape, which leaves out the green sides, as the film does.
    page.wait_for_timeout(500)
    assert _preview_color(page, picture, across=0) == "blue"
    with page.expect_download(timeout=EXPORT_TIMEOUT_MS) as download:
        page.get_by_role("button", name="Render & download MP4").click()
        _wait_for(page, page.get_by_text("rendered and downloaded"), EXPORT_TIMEOUT_MS)
    assert download.value.suggested_filename == "Tiny-film.mp4"
    film = tmp_path / "film.mp4"
    download.value.save_as(film)

    # The finished film has the chosen size, and 4 seconds of blue before 2.5 seconds of red.
    probe = _run("ffprobe", "-v", "error", "-show_streams", "-of", "json", film)
    streams = {stream["codec_type"]: stream for stream in json.loads(probe.stdout)["streams"]}
    assert (streams["video"]["width"], streams["video"]["height"]) == (720, 1280)
    assert float(streams["video"]["duration"]) == pytest.approx(6.5, abs=0.15)
    assert float(streams["audio"]["duration"]) == pytest.approx(6.5, abs=0.15)
    assert _color_at(film, 0.2) == "blue"
    assert _color_at(film, 3.7) == "blue"
    assert _color_at(film, 3.7, across=0) == "blue"
    assert _color_at(film, 4.3) == "red"
    assert _color_at(film, 6.2) == "red"
    assert _mean_volume_db(film, 0, 3.9) > -40
    assert _mean_volume_db(film, 4.1, 6.4) > -40
    assert _seconds_played_to_the_end(browser, film) == pytest.approx(6.5, abs=0.15)
