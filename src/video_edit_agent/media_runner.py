"""Shared subprocess execution for FFmpeg and ffprobe operations."""

from __future__ import annotations

import os
import re
import signal
import subprocess
import tempfile
import time
from collections.abc import Callable, Sequence
from typing import IO, Any

# How much of what a watched command printed is kept. Damaged footage can fill many megabytes.
_KEPT_BYTES = 64 * 1024


class MediaError(RuntimeError):
    """Raised when a media command cannot be started or completes unsuccessfully."""

    # Everything that is known of what the command printed, which the message can cut short.
    output = ""
    out_of_memory = False


def run_ffmpeg(
    cmd: Sequence[str],
    timeout: float,
    label: str,
    *,
    text: bool = True,
    error_type: type[MediaError] = MediaError,
    watch: Callable[[float], None] | None = None,
) -> subprocess.CompletedProcess[Any]:
    """Run an FFmpeg/ffprobe command with consistent timeout and error handling.

    Set text=False to preserve binary stdout for commands that decode raw media.
    Domain-specific error subclasses can be supplied for backwards-compatible
    exception handling; all such errors share the MediaError base.

    ``watch`` is called about ten times a second with how many seconds of the output FFmpeg has
    made. Whatever it raises ends FFmpeg. Only commands that write their output to a file can be
    watched.
    """
    command = list(cmd)
    try:
        if watch:
            result = _run_watched(command, timeout, watch)
        else:
            result = subprocess.run(
                command,
                capture_output=True,
                text=text,
                timeout=timeout,
                check=False,
            )
    except subprocess.TimeoutExpired as exc:
        raise error_type(f"{label} timed out after {timeout:g} seconds.") from exc
    except OSError as exc:
        executable = command[0] if command else "media command"
        raise error_type(f"{label} could not start ({executable}): {exc}") from exc

    if result.returncode == -signal.SIGKILL:
        error = error_type(
            f"{label} was stopped by the system, most likely because it ran out of memory. "
            "Close other apps or give Docker more memory, then try again."
        )
        error.out_of_memory = True
        raise error
    if result.returncode != 0:
        stderr = result.stderr or ""
        if isinstance(stderr, bytes):
            stderr = stderr.decode("utf-8", errors="replace")
        detail = str(stderr).strip()[-4000:] or "no diagnostic output"
        error = error_type(f"{label} failed with exit code {result.returncode}: {detail}")
        error.output = str(stderr)
        raise error
    return result


def _run_watched(
    command: list[str], timeout: float, watch: Callable[[float], None]
) -> subprocess.CompletedProcess[str]:
    command = [command[0], "-nostats", "-progress", "pipe:1", *command[1:]]
    deadline = time.monotonic() + timeout
    # Files, because nobody has to empty them for FFmpeg to carry on.
    with tempfile.TemporaryFile() as progress, tempfile.TemporaryFile() as errors:
        process = subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=progress, stderr=errors
        )
        try:
            while process.poll() is None:
                watch(_seconds_made(_end_of(progress)))
                if time.monotonic() > deadline:
                    raise subprocess.TimeoutExpired(command, timeout)
                try:
                    process.wait(timeout=0.1)
                except subprocess.TimeoutExpired:
                    continue
        finally:
            process.kill()
            process.wait()
        return subprocess.CompletedProcess(
            command, process.returncode, _end_of(progress), _end_of(errors)
        )


def _end_of(file: IO[bytes]) -> str:
    """The end of a file that a command writes to, without moving the place it writes at."""
    size = os.fstat(file.fileno()).st_size
    end = os.pread(file.fileno(), _KEPT_BYTES, max(0, size - _KEPT_BYTES))
    return end.decode("utf-8", errors="replace")


def _seconds_made(progress: str) -> float:
    """How much FFmpeg has made, by its last report. It has none before the first picture."""
    reported = re.findall(r"^out_time_us=(\d+)$", progress, re.MULTILINE)
    return int(reported[-1]) / 1_000_000 if reported else 0.0
