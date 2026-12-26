"""The exported film matches the examples that the browser's live preview is tested against."""

import array
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from video_edit_agent import web_api

EXAMPLES = json.loads(
    (Path(__file__).parent / "fixtures" / "web_preview.json").read_text(encoding="utf-8")
)
SOURCE_SECONDS = 12
TRANSITION_EXAMPLES = json.loads(
    (Path(__file__).parent / "fixtures" / "web_transitions.json").read_text(encoding="utf-8")
)
# Heard on the left before this second of the footage, and on the right after it.
SOUND_MOVES_AT = 4
SIZES = {"16:9": (1280, 720), "9:16": (720, 1280), "1:1": (720, 720)}


def _export(
    tmp_path: Path,
    monkeypatch,
    clips: list[dict],
    shape: str,
    size: tuple[int, int],
    brightness: str,
    frame_rate: int = 30,
) -> Path:
    """Export clips of generated footage whose brightness follows an FFmpeg expression."""
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None or shutil.which("ffprobe") is None:
        pytest.skip("FFmpeg and ffprobe are required for the export integration test")
    monkeypatch.setattr(web_api, "PROJECTS_DIR", tmp_path)
    client = TestClient(web_api.app, base_url="http://localhost")
    project_id = client.post("/api/projects", json={"name": "Preview"}).json()["id"]
    path = tmp_path / project_id
    scene = {
        "scene_id": "scene-1",
        "source_video_path": "source/clip.mp4",
        "start_seconds": 0,
        "end_seconds": SOURCE_SECONDS,
    }
    web_api.write_json_atomic(path / ".video-agent" / "understanding.json", {"scenes": [scene]})
    width, height = size
    subprocess.run(
        [ffmpeg, "-v", "error", "-f", "lavfi", "-i"]
        + [f"color=gray:size={width}x{height}:rate=30:duration={SOURCE_SECONDS}"]
        + ["-f", "lavfi", "-i"]
        + [
            f"aevalsrc=0.5*sin(2*PI*440*t)*lt(t\\,{SOUND_MOVES_AT})"
            f"|0.5*sin(2*PI*440*t)*gte(t\\,{SOUND_MOVES_AT}):s=48000:d={SOURCE_SECONDS}"
        ]
        + ["-vf", f"format=yuv420p,geq=lum='{brightness}':cb=128:cr=128"]
        + [
            "-c:v",
            "libx264",
            "-crf",
            "5",
            "-c:a",
            "aac",
            "-b:a",
            "256k",
            str(path / "source" / "clip.mp4"),
        ],
        check=True,
    )
    edit = {
        "revision": 0,
        "shape": shape,
        "clips": [
            {
                "clip_id": str(clip["id"]),
                "scene_id": "scene-1",
                "source_video_path": "source/clip.mp4",
                "start_seconds": clip["start"],
                "end_seconds": clip["end"],
                "included": clip.get("included", True),
                "transition": clip.get("transition", "Cut"),
            }
            for clip in clips
        ],
    }
    assert client.put(f"/api/projects/{project_id}/edit", json=edit).status_code == 200
    request = {"revision": 1, "resolution": "720p", "frame_rate": frame_rate}
    response = client.post(f"/api/projects/{project_id}/export", json=request)
    assert response.status_code == 200, response.text
    film = tmp_path / "film.mp4"
    film.write_bytes(response.content)
    return film


def _brightness(film: Path, at: float, shape: str) -> list[bytes]:
    """The rows of brightness values in the film's picture at a moment."""
    width, height = SIZES[shape]
    picture = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", str(at), "-i", str(film), "-frames:v", "1"]
        + ["-vf", "extractplanes=y", "-pix_fmt", "gray", "-f", "rawvideo", "-"],
        check=True,
        capture_output=True,
    ).stdout
    assert len(picture) == width * height
    return [picture[row * width : (row + 1) * width] for row in range(height)]


def _loudness(film: Path, at: float) -> list[float]:
    """How loud the left and right are around a moment, from 0 to 1."""
    sound = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(film), "-vn"]
        + ["-af", f"atrim=start={at - 0.01}:end={at + 0.01}", "-f", "f32le", "-ac", "2", "-"],
        check=True,
        capture_output=True,
    ).stdout
    samples = array.array("f", sound)
    return [max(abs(sample) for sample in samples[side::2]) / 0.5 for side in (0, 1)]


@pytest.mark.parametrize("example", EXAMPLES["timing"], ids=lambda example: example["name"])
def test_export_shows_each_moment_when_the_preview_does(example, tmp_path, monkeypatch) -> None:
    # The footage gets steadily brighter, so brightness tells which moment is shown.
    film = _export(tmp_path, monkeypatch, example["clips"], "16:9", (320, 180), "20+16*T")

    duration = subprocess.run(
        ["ffprobe", "-v", "error", "-of", "csv=p=0", "-select_streams", "v"]
        + ["-show_entries", "stream=duration", str(film)],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    assert float(duration) == pytest.approx(example["film_seconds"], abs=0.05)
    for moment in example["moments"]:
        middle = _brightness(film, moment["at"], "16:9")[360][640]
        assert (middle - 20) / 16 == pytest.approx(moment["source"], abs=0.1), moment


@pytest.mark.parametrize("example", EXAMPLES["framing"], ids=lambda example: example["name"])
def test_export_crops_the_picture_like_the_preview(example, tmp_path, monkeypatch) -> None:
    # Brightness follows the distance from the left, then from the top after one second.
    film = _export(
        tmp_path,
        monkeypatch,
        [{"id": 1, "start": 0, "end": 2}],
        example["shape"],
        example["source"],
        "if(lt(T,1),20+200*X/W,20+200*Y/H)",
    )

    across = [(value - 20) / 200 for value in _brightness(film, 0.5, example["shape"])[100]]
    down = [(row[100] - 20) / 200 for row in _brightness(film, 1.5, example["shape"])]
    visible = example["visible"]
    assert across[0] == pytest.approx(visible["left"], abs=0.015)
    assert across[-1] == pytest.approx(visible["left"] + visible["width"], abs=0.015)
    assert down[0] == pytest.approx(visible["top"], abs=0.015)
    assert down[-1] == pytest.approx(visible["top"] + visible["height"], abs=0.015)


@pytest.mark.parametrize(
    "example", EXAMPLES["looks"]["transitions"], ids=lambda example: example["transition"]
)
def test_export_joins_clips_like_the_preview(example, tmp_path, monkeypatch) -> None:
    # Both Clips get brighter from left to right. The incoming one is brighter throughout.
    outgoing_clip, incoming_clip = EXAMPLES["looks"]["clips"]
    clips = [outgoing_clip, {**incoming_clip, "transition": example["transition"]}]
    ramp = f"if(lt(T,{SOUND_MOVES_AT}),40+60*X/W,140+80*X/W)"
    film = _export(tmp_path, monkeypatch, clips, "16:9", (320, 180), ramp, frame_rate=60)

    # FFmpeg's fadeblack fades to 0, although black in video is 16. Browsers show both as black,
    # so in the middle of the fade the export is slightly darker than the preview.
    black = 0 if example["transition"] == "Fade through black" else 16
    for moment in example["moments"]:
        # Ask for a time just before the frame, because FFmpeg gives the first one after it.
        row = _brightness(film, moment["at"] - 0.004, "16:9")[360]
        for place in (0.05, 0.15, 0.3, 0.5, 0.7, 0.85, 0.95):
            expected = black
            for look, (low, rise) in [
                (moment["outgoing"], (40, 60)),
                (moment["incoming"], (140, 80)),
            ]:
                source = place - look["left"]
                if place >= look["from"] and 0 <= source < 1:
                    picture = low + rise * source
                    expected += (picture - expected) * look["opacity"]
            assert row[int(place * 1280)] == pytest.approx(expected, abs=3), (moment["at"], place)
        volumes = [moment["outgoing"]["volume"], moment["incoming"]["volume"]]
        assert _loudness(film, moment["at"]) == pytest.approx(volumes, abs=0.06), moment["at"]


@pytest.mark.parametrize("frame_rate", [24, 30])
@pytest.mark.parametrize(
    "example",
    [example for example in TRANSITION_EXAMPLES if example["name"].startswith("many short clips")],
    ids=lambda example: example["name"],
)
def test_every_clip_starts_on_time_in_a_long_export(
    example, frame_rate, tmp_path, monkeypatch
) -> None:
    # Clips come from a dark and a bright part in turn, so each start is a jump in brightness.
    clips = [
        {"id": index + 1, "start": first, "end": first + seconds, "transition": transition}
        for index, (seconds, transition) in enumerate(example["clips"])
        for first in [1 if index % 2 == 0 else 6]
    ]
    dark_then_bright = f"if(lt(T,{SOUND_MOVES_AT}),40,200)"
    film = _export(
        tmp_path, monkeypatch, clips, "16:9", (320, 180), dark_then_bright, frame_rate=frame_rate
    )

    # At the right-hand edge, where a Wipe shows the incoming Clip first.
    picture = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(film)]
        + ["-vf", "extractplanes=y,crop=2:2:1276:360", "-f", "rawvideo", "-"],
        check=True,
        capture_output=True,
    ).stdout[::4]
    bright = [value > 120 for value in picture]
    starts = [0] + [index for index in range(1, len(bright)) if bright[index] != bright[index - 1]]
    assert len(starts) == len(clips)
    for start, expected in zip(starts, example["starts"], strict=True):
        assert start / frame_rate == pytest.approx(expected, abs=2 / frame_rate)
    assert len(bright) / frame_rate == pytest.approx(example["film_seconds"], abs=2 / frame_rate)

    # Each Clip's sound starts with its picture.
    for index, start in enumerate(example["starts"]):
        left, right = _loudness(film, start + 0.3)
        assert (left > 0.8, right > 0.8) == (index % 2 == 0, index % 2 == 1), index
        if index and example["overlaps"][index] == 0:
            before = _loudness(film, start - 0.05)
            assert before[(index - 1) % 2] > 0.8 > 0.2 > before[index % 2], index
