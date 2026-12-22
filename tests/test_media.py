from pathlib import Path

import pytest

from video_edit_agent.media import discover_videos


def test_discover_videos_is_recursive_and_case_insensitive(tmp_path: Path) -> None:
    (tmp_path / "clip.MP4").touch()
    nested = tmp_path / "day-2"
    nested.mkdir()
    (nested / "coast.mov").touch()
    (nested / "notes.txt").touch()

    found = discover_videos(tmp_path)
    assert [path.name for path in found] == ["clip.MP4", "coast.mov"]


def _touch(root: Path, *names: str) -> None:
    for name in names:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).touch()


def _found(root: Path) -> list[str]:
    return [path.relative_to(root).as_posix() for path in discover_videos(root)]


def test_discover_videos_skips_generated_videos(tmp_path: Path) -> None:
    # A project stored below a .video-agent folder must still find its own footage.
    root = tmp_path / ".video-agent" / "project"
    _touch(
        root,
        "clip.mp4",
        ".video-agent/rendered.mp4",
        ".video-agent/render-cache/key.mp4",
        ".video-agent-render-abc.mp4",
    )

    assert _found(root) == ["clip.mp4"]


def test_discover_videos_skips_exports_only_in_web_projects(tmp_path: Path) -> None:
    _touch(tmp_path, "source/clip.mp4", "source/exports/drone.mp4", "exports/video-1.mp4")
    assert _found(tmp_path) == [
        "exports/video-1.mp4",
        "source/clip.mp4",
        "source/exports/drone.mp4",
    ]

    _touch(tmp_path, "project.json")
    assert _found(tmp_path) == ["source/clip.mp4", "source/exports/drone.mp4"]


def test_discover_videos_rejects_missing_folder(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        discover_videos(tmp_path / "missing")


def test_probe_video_reads_embedded_creation_timestamp(tmp_path: Path, monkeypatch) -> None:
    import json
    import subprocess

    from video_edit_agent.media import probe_video

    video = tmp_path / "clip.mp4"
    video.touch()
    monkeypatch.setattr("video_edit_agent.media.shutil.which", lambda name: "/usr/bin/ffprobe")
    payload = {
        "format": {
            "duration": "12.5",
            "tags": {"creation_time": "2026-06-12T09:30:00.000000Z"},
        },
        "streams": [
            {
                "codec_type": "video",
                "codec_name": "h264",
                "width": 1920,
                "height": 1080,
                "avg_frame_rate": "30/1",
            }
        ],
    }
    monkeypatch.setattr(
        "video_edit_agent.media_runner.subprocess.run",
        lambda command, **kwargs: subprocess.CompletedProcess(
            command, 0, stdout=json.dumps(payload), stderr=""
        ),
    )

    result = probe_video(video, tmp_path)

    assert result.capture_timestamp == "2026-06-12T09:30:00.000000Z"
    assert result.duration_seconds == 12.5
