"""Export HDR footage and check its colors against what Chrome shows for the same footage."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from video_edit_agent import web_api
from video_edit_agent.editing.schemas import ProjectTimeline, TimelineSegment, VideoTimeline
from video_edit_agent.rendering import render_project
from video_edit_agent.rendering.hdr_color import bt709_filters

# HDR signal levels (red, green, blue), one per vertical bar of the generated footage.
BARS = {
    "shadow": (0.2, 0.2, 0.2),
    "grey": (0.5, 0.5, 0.5),
    "paper white": (0.75, 0.75, 0.75),
    "highlight": (0.9, 0.9, 0.9),
    "blue sky": (0.45, 0.58, 0.78),
    "skin": (0.62, 0.52, 0.45),
    "grass": (0.38, 0.48, 0.25),
    "red coat": (0.55, 0.22, 0.2),
}

# What Chrome 159 on an ordinary (SDR) display shows for each bar of _hdr_footage(), read back from
# the page. Measured, not calculated, so that these can disagree with the renderer.
CHROME_HLG = {
    "shadow": (31, 31, 31),
    "grey": (99, 100, 100),
    "paper white": (189, 189, 189),
    "highlight": (234, 234, 234),
    "blue sky": (52, 122, 191),
    "skin": (144, 102, 88),
    "grass": (61, 96, 40),
    "red coat": (125, 22, 32),
}
CHROME_PQ = {
    "shadow": (18, 18, 18),
    "grey": (132, 132, 132),
    "paper white": (255, 255, 255),
    "highlight": (255, 255, 255),
    "blue sky": (0, 114, 255),
    "skin": (248, 122, 86),
    "grass": (0, 126, 0),
    "red coat": (204, 0, 0),
}
# Ordinary footage shows the levels it was made with.
ORDINARY = {name: tuple(round(level * 255) for level in bar) for name, bar in BARS.items()}
# Too small a difference to notice, but room for H.264 compression.
TOLERANCE = 5


@pytest.fixture(autouse=True)
def _needs_ffmpeg() -> None:
    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        pytest.skip("FFmpeg and ffprobe are required for the export integration test")


def _hdr_footage(path: Path, transfer: str = "arib-std-b67") -> None:
    """Write a 2-second 10-bit HEVC video, marked like an iPhone's unless told otherwise."""
    pixels = b"".join(
        round(level * 65535).to_bytes(2, "little") for bar in BARS.values() for level in bar
    )
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb48le"]
        + ["-video_size", f"{len(BARS)}x1", "-framerate", "30", "-i", "-"]
        + [
            "-vf",
            "scale=640:360:flags=neighbor:out_color_matrix=bt2020:out_range=tv,"
            "format=yuv420p10le,tpad=stop_mode=clone:stop_duration=2,"
            f"setparams=range=tv:colorspace=bt2020nc:color_primaries=bt2020:color_trc={transfer}",
        ]
        + [
            "-color_range",
            "tv",
            "-colorspace",
            "bt2020nc",
            "-color_primaries",
            "bt2020",
            "-color_trc",
            transfer,
        ]
        + ["-c:v", "libx265", "-x265-params", "log-level=error", "-tag:v", "hvc1", str(path)],
        input=pixels,
        check=True,
    )


def _export(tmp_path: Path, monkeypatch, clips: list[tuple[str, str]]) -> Path:
    """Export a film of whole 2-second (source name, Transition) Clips through the web app."""
    monkeypatch.setattr(web_api, "PROJECTS_DIR", tmp_path)
    client = TestClient(web_api.app, base_url="http://localhost")
    project = tmp_path / client.post("/api/projects", json={"name": "HDR"}).json()["id"]
    for name in {name for name, _ in clips}:
        shutil.copy(tmp_path / name, project / "source" / name)
    scenes = [
        {
            "scene_id": name,
            "source_video_path": f"source/{name}",
            "start_seconds": 0,
            "end_seconds": 2,
        }
        for name, _ in clips
    ]
    web_api.write_json_atomic(project / ".video-agent" / "understanding.json", {"scenes": scenes})
    edit = {
        "revision": 0,
        "shape": "16:9",
        "clips": [
            {**scene, "clip_id": str(index), "included": True, "transition": transition}
            for index, (scene, (_, transition)) in enumerate(zip(scenes, clips, strict=True))
        ],
    }
    assert client.put(f"/api/projects/{project.name}/edit", json=edit).status_code == 200
    request = {"revision": 1, "resolution": "720p"}
    response = client.post(f"/api/projects/{project.name}/export", json=request)
    assert response.status_code == 200, response.text
    film = tmp_path / "film.mp4"
    film.write_bytes(response.content)
    return film


def _colors(film: Path, seconds: float) -> dict[str, tuple[int, ...]]:
    """Read the middle of each bar, decoding the film as ordinary bt709 video."""
    frame = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", str(seconds), "-i", str(film), "-frames:v", "1"]
        + ["-vf", "scale=1280:720:in_color_matrix=bt709:in_range=tv,format=rgb24"]
        + ["-f", "rawvideo", "-"],
        check=True,
        capture_output=True,
    ).stdout
    width, height = 1280, 720
    colors = {}
    for index, name in enumerate(BARS):
        start = 3 * (width * (height // 2) + int(width * (index + 0.5) / len(BARS)))
        colors[name] = tuple(frame[start : start + 3])
    return colors


def _assert_colors(
    actual: dict[str, tuple[int, ...]], expected: dict, tolerance: int = TOLERANCE
) -> None:
    assert actual == {name: pytest.approx(color, abs=tolerance) for name, color in expected.items()}


def _assert_marked_bt709(film: Path) -> None:
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v", "-of", "json", "-show_entries"]
        + ["stream=pix_fmt,color_range,color_space,color_transfer,color_primaries", str(film)],
        check=True,
        capture_output=True,
        text=True,
    )
    assert json.loads(probe.stdout)["streams"] == [
        {
            "pix_fmt": "yuv420p",
            "color_range": "tv",
            "color_space": "bt709",
            "color_transfer": "bt709",
            "color_primaries": "bt709",
        }
    ]


def test_iphone_only_film_exports_the_colors_chrome_shows(tmp_path, monkeypatch) -> None:
    _hdr_footage(tmp_path / "iphone.mov")

    film = _export(tmp_path, monkeypatch, [("iphone.mov", "Cut"), ("iphone.mov", "Cross dissolve")])

    _assert_marked_bt709(film)
    for seconds in (0.5, 1.75, 3):  # The first Clip, the Transition and the second Clip.
        _assert_colors(_colors(film, seconds), CHROME_HLG)


def test_hdr10_film_exports_the_colors_chrome_shows(tmp_path, monkeypatch) -> None:
    _hdr_footage(tmp_path / "camera.mp4", "smpte2084")

    film = _export(tmp_path, monkeypatch, [("camera.mp4", "Cut")])

    _assert_marked_bt709(film)
    # Several bars are too vivid for ordinary video, and rounding shows more where colors clip.
    _assert_colors(_colors(film, 1), CHROME_PQ, tolerance=8)


def _ordinary_footage(path: Path, matrix: str, *, tagged: bool = True) -> None:
    """Write a 2-second ordinary video showing the bars' levels as they are."""
    pixels = bytes(round(level * 255) for bar in BARS.values() for level in bar)
    tag = matrix if tagged else "unknown"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24"]
        + ["-video_size", f"{len(BARS)}x1", "-framerate", "30", "-i", "-"]
        + [
            "-vf",
            f"scale=640:360:flags=neighbor:out_color_matrix={matrix}:out_range=tv,"
            f"format=yuv420p,tpad=stop_mode=clone:stop_duration=2,"
            f"setparams=range=tv:colorspace={tag}:color_primaries={tag}:color_trc={tag}",
        ]
        + ["-c:v", "libx264", "-crf", "10", str(path)],
        input=pixels,
        check=True,
    )


@pytest.mark.parametrize("ordinary", ["bt709", "untagged", "smpte170m"])
@pytest.mark.parametrize("hdr_first", [True, False])
def test_mixed_film_keeps_every_clips_colors(tmp_path, monkeypatch, ordinary, hdr_first) -> None:
    _hdr_footage(tmp_path / "iphone.mov")
    matrix = "bt709" if ordinary == "untagged" else ordinary
    _ordinary_footage(tmp_path / "ordinary.mp4", matrix, tagged=ordinary != "untagged")
    names = ["iphone.mov", "ordinary.mp4"] if hdr_first else ["ordinary.mp4", "iphone.mov"]

    film = _export(tmp_path, monkeypatch, [(names[0], "Cut"), (names[1], "Cross dissolve")])

    _assert_marked_bt709(film)
    expected = {"iphone.mov": CHROME_HLG, "ordinary.mp4": ORDINARY}
    first, second = (expected[name] for name in names)
    _assert_colors(_colors(film, 0.5), first)
    _assert_colors(_colors(film, 3), second)
    # Halfway through the Transition, every color lies between the two.
    halfway = _colors(film, 1.75)
    for name, color in halfway.items():
        for actual, *ends in zip(color, first[name], second[name], strict=True):
            assert min(ends) - TOLERANCE <= actual <= max(ends) + TOLERANCE, name


def test_film_without_hdr_is_rendered_as_before() -> None:
    ordinary = {"color_space": "bt709", "color_transfer": "bt709"}

    with bt709_filters([ordinary, {}]) as filters:
        assert filters is None


def _write_timeline(root: Path, names: list[str]) -> None:
    """Keep two pieces of each video, so that a mix-up of pieces and videos would show."""
    pieces = [(0, 0.8), (1, 1.8)]
    timeline = ProjectTimeline(
        project_path=str(root.resolve()),
        approved_cut_count=1,
        retained_duration_seconds=1.6 * len(names),
        videos=[
            VideoTimeline(
                path=name,
                source_duration_seconds=2,
                retained_duration_seconds=1.6,
                segments=[TimelineSegment(start_seconds=a, end_seconds=b) for a, b in pieces],
            )
            for name in names
        ],
    )
    web_api.write_json_atomic(root / ".video-agent" / "timeline.json", timeline)


@pytest.mark.parametrize(
    "names",
    [["iphone.mov"], ["iphone.mov", "ordinary.mp4"], ["ordinary.mp4", "iphone.mov"]],
    ids=" then ".join,
)
def test_render_command_shows_the_colors_chrome_shows(tmp_path, names) -> None:
    _hdr_footage(tmp_path / "iphone.mov")
    _ordinary_footage(tmp_path / "ordinary.mp4", "bt709")
    _write_timeline(tmp_path, names)
    film = tmp_path / "film.mp4"

    render_project(tmp_path, output_path=film)

    _assert_marked_bt709(film)
    expected = {"iphone.mov": CHROME_HLG, "ordinary.mp4": ORDINARY}
    for index, name in enumerate(names):
        _assert_colors(_colors(film, 1.6 * index + 0.4), expected[name])
        _assert_colors(_colors(film, 1.6 * index + 1.2), expected[name])


def test_render_command_can_check_hdr_footage_without_rendering(tmp_path) -> None:
    _hdr_footage(tmp_path / "iphone.mov")
    _write_timeline(tmp_path, ["iphone.mov"])
    film = tmp_path / "film.mp4"

    assert render_project(tmp_path, output_path=film, dry_run=True) is None
    assert not film.exists()
