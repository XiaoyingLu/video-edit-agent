"""Dry-run films with real FFmpeg. FFmpeg 7.1, in the app's container, could freeze here (#221)."""

import shutil
import subprocess
from pathlib import Path

import pytest

from video_edit_agent.editing.schemas import ProjectTimeline, TimelineSegment, VideoTimeline
from video_edit_agent.editing.timeline_schemas import DraftTimelineClip, ProjectDraftTimeline
from video_edit_agent.rendering import (
    RenderError,
    render_approved_shot_timeline,
    render_project,
)

# A dry run takes well under a second; a frozen one never ends.
TIMEOUT_SECONDS = 15


@pytest.fixture(autouse=True)
def _needs_ffmpeg() -> None:
    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        pytest.skip("FFmpeg and ffprobe are required for the dry-run integration test")


def _silent_videos(folder: Path) -> list[str]:
    """Write two 2-second videos without sound: the freeze needs the silence FFmpeg adds."""
    names = ["first.mp4", "second.mp4"]
    for name in names:
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=2"]
            + ["-c:v", "libx264", "-pix_fmt", "yuv420p", str(folder / name)],
            check=True,
        )
    return names


def _write_timeline(folder: Path) -> None:
    """Keep two pieces of each of two silent videos."""
    timeline = ProjectTimeline(
        project_path=str(folder.resolve()),
        approved_cut_count=2,
        retained_duration_seconds=3.2,
        videos=[
            VideoTimeline(
                path=name,
                source_duration_seconds=2,
                retained_duration_seconds=1.6,
                segments=[
                    TimelineSegment(start_seconds=0, end_seconds=0.8),
                    TimelineSegment(start_seconds=1, end_seconds=1.8),
                ],
            )
            for name in _silent_videos(folder)
        ],
    )
    artifacts = folder / ".video-agent"
    artifacts.mkdir()
    (artifacts / "timeline.json").write_text(timeline.model_dump_json(), encoding="utf-8")


def test_render_dry_run_finishes_for_two_pieces_of_each_silent_video(tmp_path: Path) -> None:
    _write_timeline(tmp_path)

    assert render_project(tmp_path, dry_run=True, timeout_seconds=TIMEOUT_SECONDS) is None


def test_render_dry_run_reports_a_broken_filter_graph(tmp_path: Path) -> None:
    _write_timeline(tmp_path)
    subtitles = tmp_path / "broken.srt"
    subtitles.write_bytes(b"\x00not subtitles")

    with pytest.raises(RenderError, match="preflight failed with exit code"):
        render_project(
            tmp_path, dry_run=True, timeout_seconds=TIMEOUT_SECONDS, subtitle_path=subtitles
        )


def test_render_draft_dry_run_finishes_for_two_clips_of_each_silent_video(tmp_path: Path) -> None:
    clips = [
        DraftTimelineClip(
            clip_id=f"clip-{index}",
            sequence_index=index,
            video_path=name,
            source_start_seconds=start,
            source_end_seconds=start + 0.8,
            duration_seconds=0.8,
            combined_score=90,
            pacing_fit="within",
            pacing_note="Within pacing range.",
            decision="approved",
        )
        for index, (name, start) in enumerate(
            ((name, start) for name in _silent_videos(tmp_path) for start in (0, 1)), start=1
        )
    ]
    timeline = ProjectDraftTimeline(
        project_path=str(tmp_path.resolve()),
        style="cinematic",
        pacing="moderate",
        target_duration_seconds=3.2,
        proposed_duration_seconds=3.2,
        approved_duration_seconds=3.2,
        proposed_clip_count=len(clips),
        clips=clips,
        timeline_approved=True,
    )
    artifacts = tmp_path / ".video-agent"
    artifacts.mkdir()
    (artifacts / "optimized-timeline.json").write_text(timeline.model_dump_json(), encoding="utf-8")

    report = render_approved_shot_timeline(tmp_path, dry_run=True, timeout_seconds=TIMEOUT_SECONDS)

    assert report is None
