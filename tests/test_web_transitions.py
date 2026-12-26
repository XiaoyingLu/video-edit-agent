import json
import shutil
import subprocess
from fractions import Fraction
from itertools import accumulate
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from video_edit_agent import web_api
from video_edit_agent.editing.timeline_schemas import ProjectDraftTimeline
from video_edit_agent.editing.web_transitions import plan_transitions

EXAMPLES = json.loads(
    (Path(__file__).parent / "fixtures" / "web_transitions.json").read_text(encoding="utf-8")
)


@pytest.mark.parametrize("example", EXAMPLES, ids=lambda example: example["name"])
def test_transition_timing_matches_the_web_editor(example) -> None:
    planned = plan_transitions(example["clips"])

    assert [overlap for _, overlap in planned] == example["overlaps"]
    assert all((name == "cut") == (overlap == 0) for name, overlap in planned)
    film = sum(duration for duration, _ in example["clips"]) - sum(example["overlaps"])
    assert film == pytest.approx(example["film_seconds"])
    ends = accumulate(
        duration - overlap
        for (duration, _), overlap in zip(example["clips"], example["overlaps"], strict=True)
    )
    starts = [end - duration for end, (duration, _) in zip(ends, example["clips"], strict=True)]
    assert starts == pytest.approx(example["starts"])


def _project(tmp_path: Path, monkeypatch) -> tuple[TestClient, str, Path]:
    monkeypatch.setattr(web_api, "PROJECTS_DIR", tmp_path)
    client = TestClient(web_api.app, base_url="http://localhost")
    project_id = client.post("/api/projects", json={"name": "Transitions"}).json()["id"]
    path = tmp_path / project_id
    scene = {
        "scene_id": "scene-1",
        "source_video_path": "source/clip.mp4",
        "start_seconds": 0,
        "end_seconds": 12,
    }
    web_api.write_json_atomic(path / ".video-agent" / "understanding.json", {"scenes": [scene]})
    return client, f"/api/projects/{project_id}", path


def _clip(index: int, transition: str, *, length: float = 2, included: bool = True) -> dict:
    return {
        "clip_id": str(index),
        "scene_id": "scene-1",
        "source_video_path": "source/clip.mp4",
        "start_seconds": index * 2,
        "end_seconds": index * 2 + length,
        "included": included,
        "transition": transition,
    }


def test_export_plans_transitions_between_included_clips(tmp_path, monkeypatch) -> None:
    client, url, path = _project(tmp_path, monkeypatch)
    (path / "source" / "clip.mp4").write_bytes(b"video")
    monkeypatch.setattr(
        web_api,
        "render_approved_shot_timeline",
        lambda *_args, output_path, **_kwargs: output_path.write_bytes(b"mp4"),
    )
    clips = [
        _clip(0, "Cut", included=False),
        _clip(1, "Slide"),
        _clip(2, "Wipe", included=False),
        _clip(3, "Fade"),
        _clip(4, "Wipe", length=0.3),
    ]

    assert (
        client.post(url + "/export", json={"revision": _save(client, url, clips)}).status_code
        == 200
    )

    timeline = ProjectDraftTimeline.model_validate_json(
        (path / ".video-agent" / "web-export-timeline.json").read_text(encoding="utf-8")
    )
    assert [
        (clip.clip_id, clip.transition_in, clip.transition_duration_seconds)
        for clip in timeline.clips
    ] == [("1", "cut", 0), ("3", "fadeblack", 0.5), ("4", "cut", 0)]
    saved = client.get(url + "/edit").json()["clips"]
    assert [clip["transition"] for clip in saved] == [
        "Cut",
        "Slide",
        "Wipe",
        "Fade through black",
        "Wipe",
    ]


def _save(client: TestClient, url: str, clips: list[dict]) -> int:
    """Save the film and return its revision."""
    revision = client.get(url + "/edit").json()["revision"]
    saved = client.put(url + "/edit", json={"revision": revision, "shape": "16:9", "clips": clips})
    assert saved.status_code == 200, saved.text
    return saved.json()["revision"]


def _footage(path: Path) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None or shutil.which("ffprobe") is None:
        pytest.skip("FFmpeg and ffprobe are required for the export integration test")
    subprocess.run(
        [ffmpeg, "-v", "error", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=30:duration=12"]
        + ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=12"]
        + ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac"]
        + [str(path / "source" / "clip.mp4")],
        check=True,
    )


def _export(
    client: TestClient, url: str, film: Path, clips: list[dict], **settings
) -> dict[str, dict]:
    """Export a film and return its probed streams by type."""
    revision = _save(client, url, clips)
    request = {"revision": revision, "resolution": "720p", **settings}
    response = client.post(url + "/export", json=request)
    assert response.status_code == 200, response.text
    film.write_bytes(response.content)
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-of", "json", "-show_entries"]
        + ["stream=codec_type,duration,avg_frame_rate", str(film)],
        check=True,
        capture_output=True,
        text=True,
    )
    return {stream["codec_type"]: stream for stream in json.loads(probe.stdout)["streams"]}


def test_export_renders_every_transition_with_real_ffmpeg(tmp_path, monkeypatch) -> None:
    client, url, path = _project(tmp_path, monkeypatch)
    _footage(path)
    names = ["Cut", "Cross dissolve", "Cut", "Fade through black", "Wipe", "Slide"]
    clips = [_clip(index, name) for index, name in enumerate(names)]

    streams = _export(client, url, tmp_path / "film.mp4", clips=clips, frame_rate=24)

    # Six 2-second clips, less four overlaps of 0.5 seconds.
    assert float(streams["video"]["duration"]) == pytest.approx(10, abs=0.15)
    assert float(streams["audio"]["duration"]) == pytest.approx(10, abs=0.15)


def test_export_uses_the_chosen_frame_rate_with_real_ffmpeg(tmp_path, monkeypatch) -> None:
    client, url, path = _project(tmp_path, monkeypatch)
    _footage(path)
    clips = [_clip(0, "Cut"), _clip(1, "Cross dissolve")]

    # The same film each time, so a cached render at another rate must not be reused.
    for frame_rate in (24, 30, 60):
        film = tmp_path / f"film-{frame_rate}.mp4"
        video = _export(client, url, film, clips=clips, frame_rate=frame_rate)["video"]
        assert Fraction(video["avg_frame_rate"]) == pytest.approx(frame_rate, abs=0.01)
        assert float(video["duration"]) == pytest.approx(3.5, abs=0.1)

    rejected = client.post(url + "/export", json={"revision": 1, "frame_rate": 25})
    assert rejected.status_code == 422
