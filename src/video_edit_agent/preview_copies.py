"""Make small copies of videos for the live preview (ADR-0003).

Safari plays small copies more smoothly than 4K originals, and any browser can play them. Exports
always use the originals. Copies are kept inside the project, so they are deleted with it.

Copies are made one at a time in this process. The page keeps asking for those it needs, so
nothing is lost when the server stops: the next request starts the copy again.
"""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
import tempfile
import threading
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

from .media_runner import MediaError
from .rendering.hdr_color import bt709_filters
from .rendering.renderer import _run_probe

_LOGGER = logging.getLogger(__name__)

COPIES_DIR = Path(".video-agent") / "preview-copies"
# The shorter side of a copy's picture.
_SIZE = 720

# A failure may pass, such as a full disk, so a copy is tried again. A bad video never works, so
# the wait doubles each time.
FIRST_RETRY_SECONDS = 30
LONGEST_RETRY_SECONDS = 15 * 60

CopyState = Literal["waiting", "making", "ready", "failed"]


def copy_path(project: Path, source: Path) -> Path:
    """Where the copy of a project's video belongs, whether or not it has been made.

    The name says which file it was made from, so a video replaced by another one with the same
    name has no copy. Raises OSError if the video is missing.
    """
    return project / COPIES_DIR / source.relative_to(project).parent / _copy_name(source)


def _copy_name(source: Path) -> str:
    found = source.stat()
    return f"{source.name}.{found.st_size}-{found.st_mtime_ns}.mp4"


def _still_wanted(source: Path, copy: Path) -> bool:
    """Whether a video is still the file that this copy is for."""
    try:
        return _copy_name(source) == copy.name
    except OSError:
        return False


def _remove_older_copies(source: Path, copy: Path) -> None:
    older = re.compile(re.escape(source.name) + r"\.\d+-\d+\.mp4")
    for path in copy.parent.iterdir():
        if path != copy and older.fullmatch(path.name):
            path.unlink(missing_ok=True)


def _copy_command(ffmpeg: str, source: Path, color_filter: str | None, output: Path) -> list[str]:
    shrink = f"min(1,{_SIZE}/min(iw,ih))"
    # Even sizes, which H.264 and the color conversion need.
    picture = f"scale=w='2*round(iw*{shrink}/2)':h='2*round(ih*{shrink}/2)'"
    if color_filter:
        picture += f",{color_filter}"
    command = [ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-y", "-i", str(source)]
    command += ["-map", "0:v:0", "-map", "0:a:0?", "-vf", picture]
    # Each picture keeps its exact time, even in an iPhone's uneven frame rate.
    command += ["-fps_mode", "passthrough", "-enc_time_base", "demux"]
    # A whole picture every 15 frames makes jumps quick.
    command += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-g", "15"]
    command += ["-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k", "-ac", "2"]
    return [*command, "-movflags", "+faststart", "-f", "mp4", str(output)]


def _run_until(stop: threading.Event, command: list[str]) -> bool:
    """Run FFmpeg, and return whether it finished before it was told to stop."""
    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=errors)
        try:
            while process.poll() is None:
                if stop.wait(0.1):
                    return False
        finally:
            process.kill()
            process.wait()
        if process.returncode:
            errors.seek(0)
            detail = errors.read().decode("utf-8", errors="replace").strip()[-4000:]
            raise MediaError(f"FFmpeg failed with exit code {process.returncode}: {detail}")
    return True


def _make_copy(source: Path, copy: Path, stop: threading.Event) -> bool:
    """Make a copy, or return False if told to stop first.

    Only a whole copy gets its name, and only if the video wasn't replaced meanwhile.
    """
    ffmpeg, ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if ffmpeg is None or ffprobe is None:
        raise MediaError("ffmpeg and ffprobe must be installed and available on PATH")
    streams = _run_probe(ffprobe, source).get("streams", [])
    video = next((stream for stream in streams if stream.get("codec_type") == "video"), None)
    if video is None:
        raise MediaError(f"There is no picture in {source.name}")
    copy.parent.mkdir(parents=True, exist_ok=True)
    partial = copy.with_suffix(".partial")
    try:
        with bt709_filters([video]) as filters:
            command = _copy_command(ffmpeg, source, filters[0] if filters else None, partial)
            if not _run_until(stop, command):
                return False
        if _still_wanted(source, copy):
            partial.replace(copy)
            _remove_older_copies(source, copy)
        return True
    finally:
        partial.unlink(missing_ok=True)


class CopyMaker:
    """Makes the copies that pages ask for, one at a time, while nothing more important runs."""

    def __init__(self) -> None:
        self._changed = threading.Condition()
        # The original of each copy still to make, in the order to make them.
        self._waiting: dict[Path, Path] = {}
        self._making: Path | None = None
        # How often each copy has failed, and when it can be tried again.
        self._failed: dict[Path, tuple[int, float]] = {}
        # Set to end the copy being made. It stays in line.
        self._stop = threading.Event()
        self._pauses = 0
        self._worker: threading.Thread | None = None

    def ask(self, project: Path, videos: Mapping[str, Path]) -> dict[str, CopyState]:
        """Put the copies that don't exist yet first in line, and say how each one is doing.

        Takes the file of each video by the name the page knows it by.
        """
        copies = {}
        missing: dict[str, CopyState] = {}
        for video, source in videos.items():
            try:
                copies[video] = copy_path(project, source)
            except OSError:
                missing[video] = "failed"
        with self._changed:
            wanted = {
                copy: videos[video]
                for video, copy in copies.items()
                if not self._has_failed(copy) and not copy.is_file()
            }
            self._waiting = {**wanted, **self._waiting}
            if self._waiting and self._worker is None:
                self._worker = threading.Thread(target=self._work, daemon=True)
                self._worker.start()
            self._changed.notify_all()
            return {**{video: self._state(copy) for video, copy in copies.items()}, **missing}

    def _has_failed(self, copy: Path) -> bool:
        """Whether a copy failed, and it is too early to try again."""
        _, retry_at = self._failed.get(copy, (0, 0.0))
        return time.monotonic() < retry_at

    def _state(self, copy: Path) -> CopyState:
        if copy in self._waiting:
            return "making" if copy == self._making else "waiting"
        return "ready" if copy.is_file() else "failed"

    @contextmanager
    def paused(self) -> Iterator[None]:
        """Make no copies meanwhile. The one being made is started again afterwards."""
        with self._changed:
            self._pauses += 1
            self._stop.set()
        try:
            yield
        finally:
            with self._changed:
                self._pauses -= 1
                self._changed.notify_all()

    def close(self) -> None:
        """Stop working, so that no FFmpeg is left behind when the server stops."""
        with self._changed:
            self._waiting.clear()
            self._stop.set()
            self._changed.wait_for(lambda: self._making is None, timeout=5)

    def _work(self) -> None:
        while True:
            with self._changed:
                self._changed.wait_for(lambda: self._waiting and not self._pauses)
                copy, source = next(iter(self._waiting.items()))
                self._making = copy
                self._stop.clear()
            failed = False
            try:
                finished = not _still_wanted(source, copy) or _make_copy(source, copy, self._stop)
            except Exception as exc:
                _LOGGER.warning("Could not make a small copy of %s: %s", source, exc)
                finished = True
                # A video that went away or was replaced isn't a bad one.
                failed = _still_wanted(source, copy)
            with self._changed:
                self._making = None
                if failed:
                    times, _ = self._failed.get(copy, (0, 0.0))
                    wait = min(FIRST_RETRY_SECONDS * 2**times, LONGEST_RETRY_SECONDS)
                    self._failed[copy] = (times + 1, time.monotonic() + wait)
                if finished:
                    self._waiting.pop(copy, None)
                self._changed.notify_all()
