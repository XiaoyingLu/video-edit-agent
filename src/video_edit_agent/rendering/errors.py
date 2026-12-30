"""Errors shared by the renderers and the modules they use."""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager

from ..media_runner import MediaError

# FFmpeg names the input that a step of its work read, such as "[vist#3:0/h264 @ 0x...]".
_FAILED_INPUT = re.compile(
    r"^\[(?:[av]ist|in)#(\d+)[:/].*(?:Task finished with error code|Error opening input)(.*)$",
    re.MULTILINE,
)


class RenderError(MediaError):
    """Raised when a reviewed timeline cannot safely be rendered or verified."""

    # The clip that caused it, counted from 0 in the film, if that is known.
    clip_index: int | None = None


@contextmanager
def caused_by_clip(index: int) -> Iterator[None]:
    """Blame a clip for whatever goes wrong meanwhile."""
    try:
        yield
    except RenderError as exc:
        exc.clip_index = index
        raise


def failed_input(error: MediaError) -> int | None:
    """The only input that FFmpeg couldn't read, or None if it failed for another reason."""
    failed = {
        int(number)
        for number, reason in _FAILED_INPUT.findall(error.output)
        # FFmpeg stops reading the other inputs too, once one has failed.
        if "Immediate exit requested" not in reason
    }
    return failed.pop() if len(failed) == 1 else None
