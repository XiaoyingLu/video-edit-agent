"""The exported film matches the examples that the browser's live preview is tested against."""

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
SIZES = {"16:9": (1280, 720), "9:16": (720, 1280), "1:1": (720, 720)}


def _export(
    tmp_path: Path, monkeypatch, clips: list[dict], shape: str, size: tuple[int, int], brightness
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
        + ["-vf", f"format=yuv420p,geq=lum='{brightness}':cb=128:cr=128"]
        + ["-c:v", "libx264", "-crf", "5", str(path / "source" / "clip.mp4")],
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
            }
            for clip in clips
        ],
    }
    assert client.put(f"/api/projects/{project_id}/edit", json=edit).status_code == 200
    request = {"revision": 1, "resolution": "720p", "frame_rate": 30}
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
