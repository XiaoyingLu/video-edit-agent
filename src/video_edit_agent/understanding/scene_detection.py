"""Content-based scene boundary detection using PySceneDetect."""

import logging
import time
from collections.abc import Callable, Iterable
from itertools import pairwise
from pathlib import Path
from typing import Any

from ..media import MediaToolError

_LOGGER = logging.getLogger(__name__)


def _open_video(video_path: Path):
    """Prefer PyAV/FFmpeg decoding, falling back to OpenCV when it cannot open a clip."""
    from scenedetect import open_video

    try:
        video = open_video(str(video_path), backend="pyav", threading_mode="auto")
    except TypeError:
        # Older PySceneDetect versions do not accept backend selection arguments.
        _LOGGER.warning(
            "PySceneDetect does not support explicit backend selection; falling back to OpenCV."
        )
        return open_video(str(video_path))
    except Exception as pyav_error:
        _LOGGER.warning(
            "PyAV could not open %s; falling back to OpenCV: %s",
            video_path,
            pyav_error,
        )
        try:
            return open_video(str(video_path), backend="opencv")
        except Exception as opencv_error:
            raise RuntimeError(
                f"PyAV failed to open the video ({pyav_error}); "
                f"OpenCV fallback also failed ({opencv_error})."
            ) from opencv_error

    actual_backend = getattr(video, "BACKEND_NAME", "pyav")
    if actual_backend != "pyav":
        close = getattr(video, "close", None)
        if close is not None:
            close()
        _LOGGER.warning(
            "PySceneDetect selected %s instead of PyAV for %s; reopening with OpenCV.",
            actual_backend,
            video_path,
        )
        return open_video(str(video_path), backend="opencv")

    return video


def _as_intervals(
    detected: Iterable[tuple[Any, Any]], duration_seconds: float
) -> list[tuple[float, float]]:
    """Turn detected Scenes into seconds. The first one starts with the video."""
    intervals = [
        (max(0.0, start.get_seconds()), min(duration_seconds, end.get_seconds()))
        for start, end in detected
        if end.get_seconds() > start.get_seconds()
    ]
    intervals = [(start, end) for start, end in intervals if end - start >= 0.05]
    if intervals and intervals[0][0] > 0.05:
        intervals.insert(0, (0.0, intervals[0][0]))
    return intervals


def detect_scenes(
    video_path: Path,
    duration_seconds: float,
    threshold: float = 27.0,
    min_scene_seconds: float = 1.0,
    show_progress: bool = False,
    progress_callback: Callable[[dict[str, Any]], None] | None = None,
    on_scene: Callable[[tuple[float, float]], None] | None = None,
    check_stop: Callable[[], None] | None = None,
) -> list[tuple[float, float]]:
    """Return scene intervals in seconds, falling back to the whole clip.

    PyAV is the preferred decoder because it is substantially faster for the project's
    footage. OpenCV is used if PyAV cannot open a particular video.

    When requested, report frame-level progress approximately once per second.
    The wrapper delegates all detection work to ContentDetector unchanged.

    on_scene gets each Scene as soon as the next one begins, so all but the last. The detector
    never takes a cut back. check_stop is called for every picture, and can raise to stop.
    """
    try:
        from scenedetect import ContentDetector, SceneManager
    except ImportError as exc:
        raise MediaToolError(
            "PySceneDetect is required. Install project dependencies with "
            'python -m pip install -e ".[dev]".'
        ) from exc

    if duration_seconds <= 0:
        return []

    video = None
    try:
        video = _open_video(video_path)
        manager = SceneManager()
        detector_options = {
            "threshold": threshold,
            "min_scene_len": max(1, round(min_scene_seconds * video.frame_rate)),
        }
        if progress_callback is None and on_scene is None and check_stop is None:
            detector = ContentDetector(**detector_options)
        else:
            total_frames = int(video.duration.frame_num) if video.duration is not None else 0
            report_interval = max(1, round(video.frame_rate))
            detection_started = time.perf_counter()
            # Where the Scenes found so far begin and end.
            edges: list[Any] = []
            given = 0

            def give_scenes(position: Any, cuts: list[Any]) -> None:
                nonlocal given
                if not edges:
                    edges.append(position)
                if on_scene is None or not cuts:
                    return
                edges.extend(cuts)
                found = _as_intervals(pairwise(edges), duration_seconds)
                for interval in found[given:]:
                    on_scene(interval)
                given = len(found)

            class ProgressContentDetector(ContentDetector):
                """ContentDetector that says how far it is, without changing results."""

                def process_frame(self, *args, **kwargs):
                    if check_stop is not None:
                        check_stop()
                    cuts = super().process_frame(*args, **kwargs)
                    frame_position = args[0] if args else kwargs.get("frame_num")
                    give_scenes(frame_position, cuts)
                    if progress_callback is None:
                        return cuts
                    if hasattr(frame_position, "get_frames"):
                        frames_processed = int(frame_position.get_frames()) + 1
                    else:
                        frames_processed = int(frame_position) + 1
                    if frames_processed % report_interval == 0 or (
                        total_frames and frames_processed >= total_frames
                    ):
                        elapsed = time.perf_counter() - detection_started
                        frames_per_second = frames_processed / elapsed if elapsed else 0.0
                        remaining = (
                            max(total_frames - frames_processed, 0) / frames_per_second
                            if frames_per_second and total_frames
                            else None
                        )
                        progress_callback(
                            {
                                "frames_processed": min(frames_processed, total_frames)
                                if total_frames
                                else frames_processed,
                                "total_frames": total_frames,
                                "elapsed_seconds": round(elapsed, 1),
                                "frames_per_second": round(frames_per_second, 1),
                                "estimated_remaining_seconds": (
                                    round(remaining, 1) if remaining is not None else None
                                ),
                            }
                        )
                    return cuts

            detector = ProgressContentDetector(**detector_options)

        manager.add_detector(detector)
        manager.detect_scenes(video=video, show_progress=show_progress)
        detected = manager.get_scene_list(start_in_scene=True)
    except Exception as exc:
        raise MediaToolError(f"Scene detection failed for {video_path}: {exc}") from exc
    finally:
        if video is not None:
            close = getattr(video, "close", None)
            if close is not None:
                close()

    intervals = _as_intervals(detected, duration_seconds)
    if not intervals:
        return [(0.0, duration_seconds)]
    if duration_seconds - intervals[-1][1] > 0.05:
        intervals.append((intervals[-1][1], duration_seconds))
    return intervals
