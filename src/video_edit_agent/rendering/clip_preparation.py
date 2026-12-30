"""Prepare Clips one at a time when their originals need too much memory together.

FFmpeg opens every input at once, and each one holds decoded pictures while it waits its turn.
Nine 4K HDR videos need about 8 GB, which is all Docker usually has. Prepared Clips are already
at the film's size and frame rate, so joining them needs far less.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any

from ..media_runner import run_ffmpeg
from .errors import RenderError, failed_input

# Measured with FFmpeg 7.1: a waiting 4K HDR video needs about 0.8 GB.
_PICTURES_HELD = 32
MEMORY_LIMIT_BYTES = 2_000_000_000

ClipInput = tuple[Path, float, float, bool, str, float]


def too_big_to_open_together(video_streams: list[dict[str, Any]]) -> bool:
    """Whether opening these probed video streams at once could run out of memory."""
    needed = 0.0
    for stream in video_streams:
        sample_bytes = 2 if "10" in str(stream.get("pix_fmt")) else 1
        pixels = int(stream.get("width") or 0) * int(stream.get("height") or 0)
        needed += pixels * 1.5 * sample_bytes * _PICTURES_HELD
    return needed > MEMORY_LIMIT_BYTES


def _watch_clip(watch: Callable[[float], None], done: float, seconds: float, made: float) -> None:
    watch(done + min(made, seconds))


def prepare_clips(
    clips: list[ClipInput],
    build_command: Callable[[int, Path], list[str]],
    folder: Path,
    timeout_seconds: float,
    watch: Callable[[float], None] | None = None,
) -> list[ClipInput]:
    """Render each Clip to its own temporary file, and return the Clips that use those files.

    ``build_command`` gives the FFmpeg command that would render one Clip as a film of its own.
    ``watch`` is called while FFmpeg works, with how many seconds of the Clips are prepared.
    """
    folder.mkdir(parents=True, exist_ok=True)
    prepared: list[ClipInput] = []
    done = 0.0
    for index, (_, start, end, _, transition, overlap) in enumerate(clips):
        output = folder / f"prepared-{index}.mov"
        command = build_command(index, output)
        # Nearly lossless, because the finished film is compressed again. Whole pictures only
        # (-g 1), so that joining many Clips holds few of them in memory.
        encoding = ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "8", "-g", "1"]
        encoding += ["-pix_fmt", "yuv420p", "-c:a", "pcm_s16le", str(output)]
        try:
            run_ffmpeg(
                command[: command.index("-c:v")] + encoding,
                timeout=timeout_seconds,
                label=f"FFmpeg preparation of clip {index + 1}",
                error_type=RenderError,
                watch=watch and partial(_watch_clip, watch, done, end - start),
            )
        except RenderError as exc:
            # A full disk, for example, isn't the Clip's fault.
            exc.clip_index = index if failed_input(exc) == 0 else None
            raise
        done += end - start
        prepared.append((output, 0.0, end - start, True, transition, overlap))
    return prepared
