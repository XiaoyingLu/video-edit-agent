"""Representative frame extraction through FFmpeg."""

import json
import shutil
from pathlib import Path

from ..atomic_io import write_json_atomic
from ..media import MediaToolError
from ..media_runner import run_ffmpeg


def extract_frame(video_path: Path, timestamp: float, destination: Path) -> bool:
    """Save one JPEG frame, reusing an existing one, and return whether there is a frame."""
    executable = shutil.which("ffmpeg")
    if executable is None:
        raise MediaToolError(
            "ffmpeg was not found. Install FFmpeg and ensure it is available on PATH."
        )
    destination.parent.mkdir(parents=True, exist_ok=True)
    source_stat = video_path.stat()
    source_fingerprint = {
        "size": source_stat.st_size,
        "mtime_ns": source_stat.st_mtime_ns,
    }
    timestamp_file = destination.with_suffix(".timestamp")
    if destination.is_file() and destination.stat().st_size > 0 and timestamp_file.is_file():
        try:
            cached = json.loads(timestamp_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            cached = {}
        if (
            isinstance(cached, dict)
            and isinstance(cached.get("timestamp_seconds"), (int, float))
            and abs(cached["timestamp_seconds"] - timestamp) < 0.001
            and cached.get("source") == source_fingerprint
        ):
            return True
    command = [
        executable,
        "-hide_banner",
        "-loglevel",
        "error",
        "-ss",
        f"{timestamp:.3f}",
        "-i",
        str(video_path),
        "-frames:v",
        "1",
        "-vf",
        # Taller portrait pictures would take the vision model much longer.
        "scale=1024:1024:force_original_aspect_ratio=decrease:force_divisible_by=2",
        "-pix_fmt",
        "yuvj420p",
        "-threads",
        "1",
        "-q:v",
        "3",
        "-y",
        str(destination),
    ]
    run_ffmpeg(
        command,
        timeout=60,
        label=f"Frame extraction at {timestamp:.2f}s from {video_path}",
        text=False,
        error_type=MediaToolError,
    )
    if not destination.exists() or not destination.stat().st_size:
        return False
    write_json_atomic(
        timestamp_file,
        {"timestamp_seconds": timestamp, "source": source_fingerprint},
    )
    return True


def extract_representative_frames(
    video_path: Path,
    start_seconds: float,
    end_seconds: float,
    output_dir: Path,
    samples_per_scene: int = 3,
) -> list[tuple[float, Path]]:
    """Extract evenly spaced JPEG frames without modifying the source video."""
    if samples_per_scene < 1:
        raise ValueError("samples_per_scene must be at least 1")
    if end_seconds <= start_seconds:
        return []

    duration = end_seconds - start_seconds
    fractions = (
        [0.5]
        if samples_per_scene == 1
        else [(index + 1) / (samples_per_scene + 1) for index in range(samples_per_scene)]
    )
    extracted: list[tuple[float, Path]] = []
    for index, fraction in enumerate(fractions, start=1):
        timestamp = start_seconds + duration * fraction
        destination = output_dir / f"frame-{index:02d}.jpg"
        if extract_frame(video_path, timestamp, destination):
            extracted.append((timestamp, destination))
    return extracted
