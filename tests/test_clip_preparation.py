"""Films whose originals don't fit in memory together have their Clips prepared one at a time."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from video_edit_agent.editing.timeline_schemas import DraftTimelineClip, ProjectDraftTimeline
from video_edit_agent.media_runner import MediaError, run_ffmpeg
from video_edit_agent.rendering import clip_preparation, shot_renderer
from video_edit_agent.rendering.clip_preparation import too_big_to_open_together

IPHONE_HDR = {"width": 3840, "height": 2160, "pix_fmt": "yuv420p10le"}
FULL_HD = {"width": 1920, "height": 1080, "pix_fmt": "yuv420p"}


def test_only_films_that_need_too_much_memory_are_prepared() -> None:
    assert not too_big_to_open_together([IPHONE_HDR])
    assert too_big_to_open_together([IPHONE_HDR] * 9)
    assert not too_big_to_open_together([FULL_HD] * 9)
    assert too_big_to_open_together([FULL_HD] * 60)


def _render(root: Path, output: Path, on_progress=None) -> Path:
    timeline = json.loads((root / "timeline.json").read_text(encoding="utf-8"))
    shot_renderer.render_approved_shot_timeline(
        root,
        timeline_path=root / "timeline.json",
        output_path=output,
        output_aspect_ratio=timeline["aspect_ratio"],
        output_resolution="720p",
        output_frame_rate=24,
        on_progress=on_progress,
    )
    return output


def _stream_durations(film: Path) -> list[float]:
    report = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=duration", "-of", "csv=p=0", str(film)],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return [float(line) for line in report.split()]


def test_a_prepared_film_matches_one_made_in_a_single_pass(tmp_path, monkeypatch) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None or shutil.which("ffprobe") is None:
        pytest.skip("FFmpeg and ffprobe are required for the export integration test")
    (tmp_path / "source").mkdir()
    subprocess.run(
        [ffmpeg, "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=30:duration=8"]
        + ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=8"]
        + ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac"]
        + [str(tmp_path / "source" / "clip.mp4")],
        check=True,
    )
    transitions = ["cut", "cut", "crossfade", "fadeblack"]
    clips = [
        DraftTimelineClip(
            clip_id=str(index),
            sequence_index=index + 1,
            video_path="source/clip.mp4",
            source_start_seconds=index * 2,
            source_end_seconds=index * 2 + 1.37,
            duration_seconds=1.37,
            combined_score=100,
            scene_summary="",
            pacing_target_seconds=1.37,
            transition_in=transition,
            transition_duration_seconds=0 if transition == "cut" else 0.3,
            pacing_fit="within",
            pacing_note="",
            decision="approved",
            review_required=False,
        )
        for index, transition in enumerate(transitions)
    ]
    seconds = sum(clip.duration_seconds - clip.transition_duration_seconds for clip in clips)
    timeline = ProjectDraftTimeline(
        project_path=str(tmp_path),
        source_selection="test",
        style="cinematic",
        aspect_ratio="16:9",
        pacing="moderate",
        target_duration_seconds=seconds,
        proposed_duration_seconds=seconds,
        approved_duration_seconds=seconds,
        proposed_clip_count=len(clips),
        clips=clips,
        timeline_approved=True,
    )
    (tmp_path / "timeline.json").write_text(timeline.model_dump_json(), encoding="utf-8")
    single_pass = _render(tmp_path, tmp_path / "single.mp4")

    shutil.rmtree(tmp_path / ".video-agent" / "render-cache", ignore_errors=True)
    monkeypatch.setattr(clip_preparation, "MEMORY_LIMIT_BYTES", 0)
    opened: list[int] = []

    def watch(command, *args, **kwargs):
        opened.append(sum(str(part).endswith("clip.mp4") for part in command))
        return run_ffmpeg(command, *args, **kwargs)

    monkeypatch.setattr(clip_preparation, "run_ffmpeg", watch)
    monkeypatch.setattr(shot_renderer, "run_ffmpeg", watch)
    progress: list[float] = []
    prepared = _render(tmp_path, tmp_path / "prepared.mp4", progress.append)

    assert opened.count(1) == len(clips)
    assert max(opened) == 1
    # Preparing the Clips counts too, and the progress never goes back.
    assert progress == sorted(progress)
    assert progress[-1] == 1
    assert any(0 < share < 0.5 for share in progress)
    assert _stream_durations(prepared) == pytest.approx(_stream_durations(single_pass), abs=0.01)
    comparison = subprocess.run(
        [
            ffmpeg,
            "-i",
            str(single_pass),
            "-i",
            str(prepared),
            "-lavfi",
            "[0:v][1:v]ssim=stats_file=-",
        ]
        + ["-f", "null", "-"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    # Every picture matches, so no Clip or Transition has moved by even one frame.
    likeness = [float(line.split("All:")[1].split()[0]) for line in comparison.splitlines()]
    assert len(likeness) > 100
    assert min(likeness) > 0.95
    assert not list(tmp_path.rglob("prepared-*.mov"))


def test_a_killed_ffmpeg_is_explained() -> None:
    with pytest.raises(MediaError, match="ran out of memory") as error:
        run_ffmpeg(
            [sys.executable, "-c", "import os, signal; os.kill(os.getpid(), signal.SIGKILL)"],
            timeout=30,
            label="FFmpeg shot render",
        )
    assert "exit code" not in str(error.value)
