"""Timing rules for transitions chosen in the web editor.

web/src/edits.ts applies the same rules to show the film's length. Both are tested
against tests/fixtures/web_transitions.json.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Literal

TRANSITION_SECONDS = 0.5
MIN_CLIP_SECONDS = 0.4
MAX_CLIP_SHARE = 0.25
# Absorbs floating-point noise in durations calculated as end minus start.
_EPSILON = 1e-6

RenderTransition = Literal["cut", "crossfade", "fadeblack", "wipeleft", "slideleft"]
_RENDER_TRANSITIONS: dict[str, RenderTransition] = {
    "Cut": "cut",
    "Cross dissolve": "crossfade",
    "Fade through black": "fadeblack",
    "Wipe": "wipeleft",
    "Slide": "slideleft",
}


def plan_transitions(clips: Sequence[tuple[float, str]]) -> list[tuple[RenderTransition, float]]:
    """Return how each clip enters and its overlap, given (duration, transition) in play order."""
    planned: list[tuple[RenderTransition, float]] = []
    previous: float | None = None
    for duration, name in clips:
        transition = _RENDER_TRANSITIONS[name]
        overlap = 0.0
        if previous is not None and transition != "cut":
            shorter = min(previous, duration)
            if shorter >= MIN_CLIP_SECONDS - _EPSILON:
                limit = min(TRANSITION_SECONDS, shorter * MAX_CLIP_SHARE)
                overlap = math.floor(limit * 1000 + _EPSILON) / 1000
        planned.append((transition, overlap) if overlap > 0 else ("cut", 0.0))
        previous = duration
    return planned
