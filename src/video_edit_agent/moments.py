"""Rate the moments of a video by how sharp, steady and well lit they are.

A video is measured once, and the measurements are kept in the project. They belong to times in
the video, so they stay right when analyzing the footage again moves its Scenes.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import av
import cv2
import numpy as np

from .atomic_io import write_json_atomic

_LOGGER = logging.getLogger(__name__)

MOMENTS = Path(".video-agent") / "moments.json"
SHORTEST_MOMENT_SECONDS = 1.5
# A long stretch of good footage is searched for its best parts of up to this length.
LONGEST_MOMENT_SECONDS = 8.0

# Often enough to see a hand shake, which repeats a few times a second.
_SAMPLE_SECONDS = 0.12
_PICTURE_WIDTH = 640
# Shaking this fast, in picture widths a second, halves a moment's rating.
_SHAKE = 0.25
# Detail this faint can be compression noise, which is all that is left of a very blurred picture.
_NOISE = 20.0
# Below this part of the best rating, a moment is only used if there is nothing better.
_GOOD = 0.5
# Ratings this close are equal.
_SAME = 0.97

# A stretch of a video, from its start to its end in seconds.
Stretch = tuple[float, float]
# What was measured in each video, by its path in the project.
Ratings = Mapping[str, dict[str, Any]]


def _file_key(source: Path) -> str:
    """Tell a video from another one that replaces it under the same name."""
    found = source.stat()
    return f"{found.st_size}-{found.st_mtime_ns}"


def _load(root: Path) -> dict[str, dict[str, Any]]:
    try:
        return json.loads((root / MOMENTS).read_text(encoding="utf-8"))["videos"]
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, LookupError) as exc:
        _LOGGER.warning("Measuring the footage of project %s again: %s", root.name, exc)
        return {}


def read_ratings(root: Path) -> dict[str, dict[str, Any]]:
    """Return what is known about the project's videos as they are now."""
    ratings = {}
    for video, measured in _load(root).items():
        try:
            if measured["file"] == _file_key(root / video):
                ratings[video] = measured
        except OSError:
            continue  # The video is missing.
    return ratings


def unmeasured(root: Path, videos: Iterable[str]) -> list[str]:
    """Return the videos that still have to be measured."""
    known = read_ratings(root)
    return [
        video for video in dict.fromkeys(videos) if video not in known and (root / video).is_file()
    ]


def measure_videos(
    root: Path,
    videos: Iterable[str],
    *,
    pause_point: Callable[[], None] = lambda: None,
    on_video: Callable[[str, int, int], None] = lambda _video, _done, _total: None,
) -> None:
    """Measure the videos that haven't been, and save each one when it is done."""
    waiting = unmeasured(root, videos)
    for index, video in enumerate(waiting):
        on_video(video, index, len(waiting))
        key = _file_key(root / video)
        try:
            measured = _measure(root / video, pause_point)
        except (OSError, ValueError, av.FFmpegError, cv2.error) as exc:
            # The draft can do without. Trying again would fail again.
            _LOGGER.warning("Could not rate the moments of %s: %s", video, exc)
            measured = {"times": [], "sharpness": [], "light": [], "shake": []}
        # Read it again, because another job may have saved a video meanwhile.
        saved = {**_load(root), video: {"file": key, **measured}}
        write_json_atomic(root / MOMENTS, {"format_version": 1, "videos": saved})


def _measure(source: Path, pause_point: Callable[[], None]) -> dict[str, list[float]]:
    # Skipping the pictures that no others are built on is several times faster. Phones leave
    # enough of the others, but some videos have too few.
    measured = _read_pictures(source, "BIDIR", pause_point)
    times = measured["times"]
    if len(times) < 3 or float(np.median(np.diff(times))) > 3 * _SAMPLE_SECONDS:
        measured = _read_pictures(source, "DEFAULT", pause_point)
    return measured


def _read_pictures(
    source: Path, skip: str, pause_point: Callable[[], None]
) -> dict[str, list[float]]:
    times: list[float] = []
    sharpness: list[float] = []
    light: list[float] = []
    shake: list[float] = []
    before: np.ndarray | None = None
    speed = np.zeros(2)
    with av.open(str(source)) as container:
        stream = container.streams.video[0]
        stream.thread_type = "AUTO"
        stream.codec_context.skip_frame = skip  # type: ignore[assignment]
        begins = (container.start_time or 0) / av.time_base
        for frame in container.decode(stream):
            if frame.time is None:
                continue
            time = float(frame.time) - begins
            if time < 0 or (times and time < times[-1] + _SAMPLE_SECONDS):
                continue
            pause_point()
            width = min(_PICTURE_WIDTH, frame.width)
            height = max(2, round(frame.height * width / frame.width))
            picture = frame.reformat(
                width=width, height=height, format="gray", interpolation="AREA"
            ).to_ndarray()
            small = cv2.resize(picture, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
            small = small.astype(np.float32)
            moved = speed
            if before is not None and before.shape == small.shape:
                shift = _camera_shift(before, small)
                # Too little to compare, such as a dark picture, says nothing about shaking.
                if shift is not None:
                    moved = shift / small.shape[1] / (time - times[-1])
            # A smooth pan keeps its speed. A shaking hand changes it all the time.
            shake.append(round(float(np.hypot(*(moved - speed))), 4))
            before, speed = small, moved
            times.append(round(time, 3))
            sharpness.append(round(_sharpness(picture, small), 4))
            seen = float(np.logical_and(picture > 16, picture < 245).mean())
            light.append(round(seen * min(1.0, float(picture.mean()) / 70), 4))
    return {"times": times, "sharpness": sharpness, "light": light, "shake": shake}


def _camera_shift(before: np.ndarray, after: np.ndarray) -> np.ndarray | None:
    """Return how far the picture moved, in pixels, or None if that can't be told.

    It is compared in nine parts, and the middle answer counts. Something that crosses the
    picture moves only a few of them, so it isn't mistaken for the camera.
    """
    height, width = after.shape[0] // 3, after.shape[1] // 3
    edges = cv2.createHanningWindow((width, height), cv2.CV_32F)
    shifts = []
    for top in range(0, 3 * height, height):
        for left in range(0, 3 * width, width):
            part = np.s_[top : top + height, left : left + width]
            shift, sure = cv2.phaseCorrelate(before[part], after[part], edges)
            if sure > 0.1:
                shifts.append(shift)
    if len(shifts) < 4:
        return None
    middle = np.median(shifts, axis=0)
    # If most parts disagree, such as in moving water, it isn't the camera either.
    apart = np.hypot(*(np.array(shifts) - middle).T)
    return middle if np.median(apart) < 0.02 * after.shape[1] else None


def _sharpness(picture: np.ndarray, half_size: np.ndarray) -> float:
    """Compare the fine detail in a picture with the coarse detail.

    Blur removes only the fine detail. A smooth subject, such as water, has little of either, so
    it isn't mistaken for blur. A fast pan blurs one direction, so the worse one counts.
    """

    def compare(across: int, down: int) -> float:
        fine = float(cv2.Sobel(picture, cv2.CV_32F, across, down, ksize=1).var())
        coarse = float(cv2.Sobel(half_size, cv2.CV_32F, across, down, ksize=1).var())
        return fine / (coarse + _NOISE)

    return min(compare(2, 0), compare(0, 2))


@dataclass(frozen=True)
class _Rated:
    """The ratings of one stretch, from 0 to 1, compared with its own best moments."""

    times: np.ndarray
    scores: np.ndarray

    def of(self, start: float, end: float) -> float:
        inside = self.scores[(self.times >= start) & (self.times <= end)]
        # One bad moment spoils a Clip, even among good ones.
        return float(inside.mean() + inside.min()) / 2 if len(inside) else 0.0


def _rate(measured: dict[str, Any] | None, start: float, end: float) -> _Rated | None:
    if not measured:
        return None
    times = np.array(measured["times"])
    inside = (times >= start) & (times < end)
    if inside.sum() < 3:
        return None

    def compared(name: str) -> np.ndarray:
        values = np.array(measured[name])[inside]
        best = np.percentile(values, 90)
        return np.clip(values / best, 0, 1) if best > 0 else np.ones(len(values))

    shake = np.array(measured["shake"])[inside]
    # The first two compare with pictures from before the stretch, which can be another Scene.
    shake[:2] = shake[2]
    # What is seen changes the sharpness too, so it counts for less.
    scores = np.sqrt(compared("sharpness")) * compared("light") / (1 + (shake / _SHAKE) ** 2)
    # Smooth over about half a second, so that one picture doesn't decide.
    padded = np.pad(scores, 2, mode="edge")
    smooth = np.median(np.lib.stride_tricks.sliding_window_view(padded, 5), axis=1)
    return _Rated(times[inside], smooth)


def best_window(
    measured: dict[str, Any] | None, start: float, end: float, seconds: float
) -> Stretch:
    """Return the best part of a stretch with this length, or its middle if all are as good."""
    if seconds >= end - start:
        return start, end
    middle = start + (end - start - seconds) / 2
    rated = _rate(measured, start, end)
    if rated is None:
        return middle, middle + seconds
    first = _best_start(rated, [(start, end)], seconds, middle)
    return first, first + seconds


def _best_start(rated: _Rated, stretches: list[Stretch], seconds: float, middle: float) -> float:
    """Return where the best window begins. Of equal ones, it is the one nearest the middle."""
    starts = [
        first
        for start, end in stretches
        for first in [*np.arange(start, end - seconds, 0.25).tolist(), end - seconds]
    ]
    starts += [middle for start, end in stretches if start <= middle <= end - seconds]
    ratings = [rated.of(first, first + seconds) for first in starts]
    enough = max(ratings) * _SAME
    equal = [first for first, rating in zip(starts, ratings, strict=True) if rating >= enough]
    return min(equal, key=lambda first: abs(first - middle))


def _without(stretches: list[Stretch], used: Stretch) -> list[Stretch]:
    """Take a part out of some stretches. What is left can be too short to use."""
    left = []
    for start, end in stretches:
        for piece in ((start, min(end, used[0])), (max(start, used[1]), end)):
            if piece[1] - piece[0] > 1e-6:
                left.append(piece)
    return left


def best_moments(
    measured: dict[str, Any] | None,
    start: float,
    end: float,
    seconds: float,
    taken: Iterable[Stretch] = (),
) -> list[Stretch]:
    """Choose the best moments of a Scene, up to this many seconds in all, in filming order.

    Blurred, shaking and badly lit parts are left out, so there can be less. Nothing in taken is
    used again. Without measurements, it is the beginning.
    """
    free = [(start, end)]
    for used in taken:
        free = _without(free, used)
    if not free:
        return []
    rated = _rate(measured, start, end)
    if rated is None:
        first, last = max(free, key=lambda stretch: stretch[1] - stretch[0])
        return [(first, min(last, first + seconds))]

    good = [piece for stretch in free for piece in _good_parts(rated, *stretch)]
    if not good:
        first, last = max(free, key=lambda stretch: stretch[1] - stretch[0])
        length = min(seconds, SHORTEST_MOMENT_SECONDS, last - first)
        good = [best_window(measured, first, last, length)]
    if sum(last - first for first, last in good) <= seconds:
        return good

    chosen: list[Stretch] = []
    left = seconds
    while good and (left >= SHORTEST_MOMENT_SECONDS or not chosen):
        length = min(left, LONGEST_MOMENT_SECONDS, max(last - first for first, last in good))
        long_enough = [piece for piece in good if piece[1] - piece[0] >= length - 1e-6]
        first = _best_start(rated, long_enough, length, (start + end - length) / 2)
        chosen.append((first, first + length))
        left -= length
        good = [
            piece
            for piece in _without(good, chosen[-1])
            if piece[1] - piece[0] >= SHORTEST_MOMENT_SECONDS
        ]
    return _joined(chosen)


def _good_parts(rated: _Rated, start: float, end: float) -> list[Stretch]:
    """Return the parts of a stretch that are good enough and long enough for a Clip."""
    wanted = rated.scores >= _GOOD * rated.scores.max()
    parts: list[Stretch] = []
    begins: float | None = start if wanted[0] else None
    for index in range(1, len(wanted)):
        if wanted[index] == wanted[index - 1]:
            continue
        # Change sides between the two pictures.
        change = float(rated.times[index - 1] + rated.times[index]) / 2
        if wanted[index]:
            begins = change
        elif begins is not None:
            parts.append((begins, change))
            begins = None
    if begins is not None:
        parts.append((begins, float("inf")))
    inside = [(max(first, start), min(last, end)) for first, last in parts]
    return [piece for piece in inside if piece[1] - piece[0] >= SHORTEST_MOMENT_SECONDS]


def _joined(stretches: list[Stretch]) -> list[Stretch]:
    """Sort stretches, and join those that touch, because a Cut between them wouldn't be seen."""
    joined: list[Stretch] = []
    for start, end in sorted(stretches):
        if joined and start - joined[-1][1] < 1e-3:
            joined[-1] = (joined[-1][0], end)
        else:
            joined.append((start, end))
    return joined
