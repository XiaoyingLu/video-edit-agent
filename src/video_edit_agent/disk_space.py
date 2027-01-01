"""Whether something fits on the disk, and what people read when it doesn't."""

from __future__ import annotations

import errno
import math
import shutil
from pathlib import Path

FULL = "Your disk is full. Free up some space and try again."

# The most that real footage needed with the settings in shot_renderer.py and clip_preparation.py.
# A film's size hardly depends on its frame rate. A prepared Clip's does, because it has whole
# pictures only.
_FILM_BITS_PER_PIXEL_SECOND = 7.5
_PREPARED_BITS_PER_PIXEL = 2.8
_SOUND_BITS_PER_SECOND = 192_000
_PREPARED_SOUND_BITS_PER_SECOND = 1_536_000


def free_bytes(folder: Path) -> int | None:
    """Return how much space is free on the disk that has a folder, or None if unknown."""
    existing = next((path for path in (folder, *folder.parents) if path.exists()), None)
    try:
        return shutil.disk_usage(existing).free if existing else None
    except OSError:
        return None


def is_full(exc: BaseException | None) -> bool:
    """Whether something failed because the disk, or this person's share of it, is full."""
    while exc is not None:
        if isinstance(exc, OSError) and exc.errno in {errno.ENOSPC, errno.EDQUOT}:
            return True
        # FFmpeg only says so in its messages.
        if any(sign in str(exc) for sign in ("No space left on device", "Disk quota exceeded")):
            return True
        exc = exc.__cause__
    return False


def export_bytes(
    seconds: float, width: int, height: int, frame_rate: int, *, prepared_seconds: float = 0
) -> int:
    """Estimate the most space that making a video takes, for footage with much detail.

    Prepared Clips are temporary, but they are there at the same time as the finished video.
    """
    pixels = width * height
    film = pixels * _FILM_BITS_PER_PIXEL_SECOND + _SOUND_BITS_PER_SECOND
    prepared = pixels * frame_rate * _PREPARED_BITS_PER_PIXEL + _PREPARED_SOUND_BITS_PER_SECOND
    return round((seconds * film + prepared_seconds * prepared) / 8)


def _size(size: int, rounded) -> str:
    # Rounded apart, so that what is needed never reads the same as what is free.
    if size >= 1_000_000_000:
        return f"{rounded(size / 100_000_000) / 10:.1f} GB"
    return f"{rounded(size / 1_000_000)} MB"


def needed_and_free(needed: int, free: int) -> tuple[str, str]:
    """Return both sizes as text."""
    return _size(needed, math.ceil), _size(free, math.floor)
