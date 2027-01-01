"""Orchestration for local, resumable scene-level video understanding."""

import hashlib
import json
import queue
import shutil
import threading
import time
import warnings
from collections import Counter
from collections.abc import Callable, Iterator
from itertools import chain, takewhile
from pathlib import Path
from typing import Any, Self

from pydantic import ValidationError

from ..config import get_setting
from ..media import MediaToolError, discover_videos, probe_video
from .frame_sampler import extract_frame, extract_representative_frames
from .provider import create_vision_analyzer
from .saved_progress import CHECKPOINT, SavedProgress, source_fingerprint
from .scene_detection import detect_scenes
from .scenes import FoundScene, build_scene
from .schemas import FailedVideo, FrameObservation, SceneDynamics, VideoScene, VideoUnderstanding
from .visual_analyzer import OllamaVisionAnalyzer, SceneNotDescribedError, VisionModelError

# Finding Scenes took about a tenth of the time of describing them (#259).
_FINDING_SHARE = 0.1
# How much footage must be searched to say how many Scenes there will be.
_ENOUGH_SEARCHED = 0.25
# How long to wait before asking again whether the model can work.
_CHECK_AGAIN_SECONDS = 3


def _frame_fingerprint(path: Path) -> dict[str, int]:
    stat = path.stat()
    return {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns}


def _frame_folder(video_path: Path, start: float, end: float, samples_per_scene: int) -> str:
    """Name a folder after the pictures in it, so that other pictures never replace them.

    The last finished analysis keeps using its pictures while another one runs or after it fails.
    """
    content = [source_fingerprint(video_path), start, end, samples_per_scene]
    return hashlib.sha256(json.dumps(content, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def _saved_scene(
    saved: object, key: dict[str, Any], frames: dict[str, dict[str, Any]]
) -> tuple[list[FrameObservation], SceneDynamics | None] | None:
    """Return what was saved about a finished Scene, unless the Scene or its pictures changed."""
    if not isinstance(saved, dict) or not saved.get("complete"):
        return None
    if any(saved.get(name) != value for name, value in key.items()):
        return None
    seen = saved.get("frames")
    if not isinstance(seen, dict) or set(seen) != set(frames):
        return None
    try:
        if any(seen[name][part] != frames[name][part] for name in frames for part in frames[name]):
            return None
        observations = [FrameObservation.model_validate(seen[n]["observation"]) for n in frames]
        dynamics = saved.get("dynamics")
        return observations, SceneDynamics.model_validate(dynamics) if dynamics else None
    except (KeyError, TypeError, ValidationError):
        return None


def _video_key(relative_path: str) -> str:
    return hashlib.sha256(relative_path.encode("utf-8")).hexdigest()[:12]


def _take_pictures(
    root: Path, scene: FoundScene, samples_per_scene: int
) -> list[tuple[float, Path]]:
    """Save a Scene's representative pictures, or find those saved before."""
    folder = _frame_folder(scene.video_path, scene.start, scene.end, samples_per_scene)
    frame_dir = root / ".video-agent" / "frames" / _video_key(scene.relative_path) / folder
    return extract_representative_frames(
        scene.video_path, scene.start, scene.end, frame_dir, samples_per_scene=samples_per_scene
    )


class _FindingStopped(BaseException):
    """Ends the search for Scenes because the analysis has ended. Nothing should catch it."""


class _SceneFinder:
    """Finds the Scenes of videos in its own thread, and hands over each one straight away.

    Finding mostly uses the processor and describing the GPU, so they can go on side by side.
    """

    def __init__(
        self,
        root: Path,
        videos: list[Path],
        progress: SavedProgress,
        samples_per_scene: int,
        report: Callable[..., None],
        *,
        show_progress: bool,
    ) -> None:
        self._root, self._videos, self._progress = root, videos, progress
        self._samples_per_scene, self._report = samples_per_scene, report
        self._show_progress = show_progress
        # Scenes to describe, then None once there are no more.
        self._queue: queue.SimpleQueue[FoundScene | None] = queue.SimpleQueue()
        self._stop = threading.Event()
        self._error: BaseException | None = None
        self._thread = threading.Thread(target=self._work, name="find-scenes", daemon=True)
        self.handed_over = 0
        self.is_finding = True
        # How much of the footage has been searched, from 0 to 1. Larger files take longer.
        self.searched = 0.0
        self._sizes = [video.stat().st_size for video in videos]
        # Complete once the thread is done. These count, whatever was handed over before.
        self.scenes: list[FoundScene] = []
        self.failed_videos: list[FailedVideo] = []

    def __enter__(self) -> Self:
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._stop.set()
        self._thread.join()

    def __iter__(self) -> Iterator[FoundScene | None]:
        """Give each Scene, or None while there isn't one yet. Raises what went wrong."""
        while True:
            try:
                scene = self._queue.get(timeout=0.5)
            except queue.Empty:
                yield None
                continue
            if scene is None or self._error is not None:
                break
            yield scene
        if self._error is not None:
            raise self._error

    def _check_stop(self) -> None:
        if self._stop.is_set():
            raise _FindingStopped

    def _work(self) -> None:
        try:
            for index, video in enumerate(self._videos):
                self._check_stop()
                self._set_searched(index)
                found = self._find(video, index)
                if isinstance(found, FailedVideo):
                    self.failed_videos.append(found)
                    self._progress.add_failed(found)
                else:
                    self.scenes += found
            self.searched = 1.0
            self.is_finding = False
            self._report("scene_workload_ready")
        except _FindingStopped:
            pass
        except BaseException as exc:  # The other thread raises it, even if the server is stopping.
            self._error = exc
        finally:
            self.is_finding = False
            self._queue.put(None)

    def _set_searched(self, index: int, share: float = 0) -> None:
        """Note that the videos before this one were searched, and a share of this one."""
        done = sum(self._sizes[:index]) + self._sizes[index] * min(share, 1)
        self.searched = done / max(1, sum(self._sizes))

    def _find(self, video_path: Path, index: int) -> list[FoundScene] | FailedVideo:
        """Return the Scenes of a video, or why it can't be read."""
        relative_path = video_path.relative_to(self._root).as_posix()
        given: list[FoundScene] = []

        def give(interval: tuple[float, float]) -> None:
            number = len(given) + 1
            scene = FoundScene(
                scene_id=f"{_video_key(relative_path)}-scene-{number:04d}",
                video_path=video_path,
                relative_path=relative_path,
                start=interval[0],
                end=interval[1],
                index=number,
            )
            given.append(scene)
            if scene in handed_over:
                return
            try:
                pictures = _take_pictures(self._root, scene, self._samples_per_scene)
            except MediaToolError:
                pictures = []  # The Scene gets this problem when it is described.
            self._progress.add_found(
                scene,
                [(time, path.relative_to(self._root).as_posix()) for time, path in pictures],
            )
            handed_over.add(scene)
            self.handed_over += 1
            self._queue.put(scene)

        # What an interrupted analysis found can be described straight away.
        handed_over: set[FoundScene] = set()
        saved, complete = self._progress.found(relative_path)
        for interval in saved:
            give(interval)
        if complete:
            return given
        given.clear()

        if shutil.which("ffprobe") is None:
            raise MediaToolError("ffprobe was not found. Install FFmpeg, which includes it.")
        try:
            video = probe_video(video_path, self._root)
        except MediaToolError as exc:
            reason = "The file is damaged, or it isn't a video."
            return FailedVideo(path=relative_path, reason=reason, detail=str(exc))
        if not video.has_video:
            return FailedVideo(path=relative_path, reason="It has no picture.")
        if video.duration_seconds <= 0:
            reason = "It has no length, so it may be cut short."
            return FailedVideo(path=relative_path, reason=reason)

        def report_progress(details: dict[str, Any]) -> None:
            if details["total_frames"]:
                self._set_searched(index, details["frames_processed"] / details["total_frames"])
            self._report("scene_detection_progress", video_path=relative_path, **details)

        self._progress.start(relative_path)
        self._report("scene_detection_started", video_path=relative_path)
        started = time.perf_counter()
        try:
            intervals = detect_scenes(
                video_path,
                video.duration_seconds,
                show_progress=self._show_progress,
                progress_callback=report_progress,
                on_scene=give,
                check_stop=self._check_stop,
            )
        except MediaToolError as exc:
            reason = "The file is damaged, so its picture can't be read."
            return FailedVideo(path=relative_path, reason=reason, detail=str(exc))
        # Only the last Scene is new here, unless the others turned out differently.
        same = len(
            list(
                takewhile(
                    lambda pair: (pair[0].start, pair[0].end) == pair[1],
                    zip(given, intervals, strict=False),
                )
            )
        )
        del given[same:]
        for interval in intervals[same:]:
            give(interval)
        self._progress.all_found(relative_path, len(intervals))
        self._report(
            "scene_detection_completed",
            video_path=relative_path,
            scene_count=len(intervals),
            elapsed_seconds=time.perf_counter() - started,
        )
        return given


class _Readiness:
    """Knows whether the model can work now, without asking before every Scene."""

    def __init__(self, check: Callable[[], None] | None) -> None:
        """Take a function that raises an error while the model can't work."""
        self._check = check
        self._checked_at: float | None = None
        self.error: Exception | None = None

    def is_ready(self) -> bool:
        """Ask before the first Scene, and every few seconds while the model can't work."""
        if self._checked_at is None:
            return self.ask()
        if self.error is None:
            return True
        waited = time.monotonic() - self._checked_at
        return waited >= _CHECK_AGAIN_SECONDS and self.ask()

    def ask(self) -> bool:
        error = None
        if self._check is not None:
            try:
                self._check()
            except Exception as exc:
                error = exc
        self.error, self._checked_at = error, time.monotonic()
        return self.error is None


class _SceneDescriber:
    """Describes Scenes, reusing finished ones and saving after each.

    A Scene that can't be described says why in its problem, and the others carry on.
    """

    def __init__(
        self,
        root: Path,
        analyzer: Any,
        progress: SavedProgress,
        samples_per_scene: int,
        report: Callable[..., None],
        readiness: _Readiness,
    ) -> None:
        self._root, self._analyzer, self._progress = root, analyzer, progress
        self._samples_per_scene, self._report = samples_per_scene, report
        self._readiness = readiness

    def describe(self, scene: FoundScene) -> tuple[VideoScene, dict[str, Any]] | None:
        """Return the described Scene, and what to report about it.

        Returns None if the model can't work now. That isn't a problem of the Scene.
        """
        place = {
            "video_path": scene.relative_path,
            "scene_id": scene.scene_id,
            "scene_index": scene.index,
        }
        self._report("scene_started", start_seconds=scene.start, end_seconds=scene.end, **place)
        extraction_started = time.perf_counter()
        problem: str | None = None
        frames: list[tuple[float, Path]] = []
        try:
            frames = _take_pictures(self._root, scene, self._samples_per_scene)
        except MediaToolError as exc:
            problem = f"Its pictures could not be read from the video. {exc}"
        if not frames and problem is None:
            problem = "Its pictures could not be read from the video."
        self._report(
            "frame_extraction_completed",
            frame_count=len(frames),
            elapsed_seconds=time.perf_counter() - extraction_started,
            **place,
        )
        key = {
            "video_path": scene.relative_path,
            "start_seconds": scene.start,
            "end_seconds": scene.end,
        }
        pictures = {
            path.relative_to(self._root).as_posix(): {
                "timestamp_seconds": timestamp,
                "fingerprint": _frame_fingerprint(path),
            }
            for timestamp, path in frames
        }
        saved = _saved_scene(self._progress.described(scene.scene_id), key, pictures)
        elapsed = 0.0
        observations: list[FrameObservation] = []
        dynamics: SceneDynamics | None = None
        if saved is not None:
            observations, dynamics = saved
        elif problem is None:
            if not self._readiness.is_ready():
                return None
            self._report("scene_description_started", frame_count=len(frames), **place)
            description_started = time.perf_counter()
            try:
                described = self._analyzer.describe_scene(frames)
            except SceneNotDescribedError as exc:
                if not self._readiness.ask():
                    return None
                problem = str(exc)
                described = {"observations": [{"description": ""} for _ in frames]}
            except VisionModelError:
                if not self._readiness.ask():
                    return None
                raise
            elapsed = time.perf_counter() - description_started
            observations = [
                FrameObservation(
                    timestamp_seconds=picture["timestamp_seconds"], frame_path=name, **seen
                )
                for (name, picture), seen in zip(
                    pictures.items(), described["observations"], strict=True
                )
            ]
            if described.get("dynamics"):
                dynamics = SceneDynamics.model_validate(described["dynamics"])
        if problem is not None:
            self._progress.add_problem(scene, problem)
        elif saved is None:
            description = {
                **key,
                "frames": {
                    seen.frame_path: {
                        **pictures[seen.frame_path],
                        "observation": seen.model_dump(mode="json"),
                    }
                    for seen in observations
                },
                "dynamics": dynamics.model_dump(mode="json") if dynamics else None,
                "complete": True,
            }
            self._progress.add_described(scene.scene_id, description)
        outcome = {
            "reused": saved is not None,
            "described": problem is None,
            "elapsed_seconds": elapsed,
            **place,
        }
        finished = build_scene(
            scene.scene_id,
            scene.relative_path,
            scene.start,
            scene.end,
            observations,
            dynamics,
            problem,
        )
        return finished, outcome


def _scenes_to_describe_again(root: Path, scenes: list[VideoScene]) -> list[FoundScene]:
    """Return the Scenes without a description, where an earlier analysis found them."""
    places = Counter[str]()
    again = []
    for scene in scenes:
        path = scene.source_video_path
        places[path] += 1
        if scene.problem is not None:
            again.append(
                FoundScene(
                    scene_id=scene.scene_id,
                    video_path=root / path,
                    relative_path=path,
                    start=scene.start_seconds,
                    end=scene.end_seconds,
                    index=places[path],
                )
            )
    return again


def understand_folder(
    folder: Path,
    model: str | None = None,
    samples_per_scene: int = 3,
    provider: str = "ollama",
    *,
    checkpoint_path: Path | None = None,
    resume: bool = True,
    extend: VideoUnderstanding | None = None,
    progress_callback: Callable[[str, dict[str, Any]], None] | None = None,
    check_memory: bool = True,
    check_model: Callable[[], None] | None = None,
) -> VideoUnderstanding:
    """Detect Scenes and describe them at the same time, saving after each one.

    Scenes that were finished with the same model and settings are reused on reruns.
    Pass resume=False to intentionally discard prior progress and start over.
    Pass an earlier result as extend to keep what it described and analyze only the rest: the
    other videos, those that couldn't be read, and the Scenes without a description.
    Pass check_memory=False to try Ollama even if there seems to be too little memory for it.
    Pass check_model, which raises an error while the model can't work, to find all Scenes and
    their pictures even then. If it still can't work after that, its error ends the analysis.

    A video or Scene that fails is named in the result. Raises an error if nothing worked.
    """
    root = folder.expanduser().resolve()
    videos = discover_videos(root)
    sources = {path.relative_to(root).as_posix(): source_fingerprint(path) for path in videos}
    # The saved progress has the Scenes of a video that wasn't searched to its end.
    kept = (
        [
            scene
            for scene in extend.scenes
            if scene.source_video_path in sources
            and scene.source_video_path not in extend.unfinished_videos
        ]
        if extend
        else []
    )
    known = {scene.source_video_path for scene in kept}
    new_videos = [path for path in videos if path.relative_to(root).as_posix() not in known]
    checkpoint_file = (
        checkpoint_path.expanduser().resolve() if checkpoint_path is not None else root / CHECKPOINT
    )
    analyzer = (
        OllamaVisionAnalyzer(model=model or get_setting("OLLAMA_MODEL"), check_memory=check_memory)
        if provider.strip().lower() == "ollama"
        else create_vision_analyzer(provider, model)
    )
    model_identity = getattr(analyzer, "model_id", getattr(analyzer, "model", model or ""))
    progress = SavedProgress.load(
        checkpoint_file,
        root=root,
        model=(
            str(model_identity)
            if provider.strip().lower() == "ollama"
            else f"{provider}:{model_identity}"
        ),
        samples_per_scene=samples_per_scene,
        sources=sources,
        resume=resume,
    )

    again = _scenes_to_describe_again(root, kept)
    kept = [scene for scene in kept if scene.problem is None]
    described: dict[FoundScene, VideoScene] = {}
    # Scenes that can't be described until the model works again.
    waiting: list[FoundScene] = []
    readiness = _Readiness(check_model)
    # How long the model took for each of the Scenes described now.
    durations: list[float] = []
    share_done = 0.0

    def report(event: str, **details: Any) -> None:
        """Report with how far the whole analysis is. Both threads do."""
        nonlocal share_done
        if progress_callback is None:
            return
        took = list(durations)  # Before counting, because a Scene can be done meanwhile.
        total, done = len(again) + finder.handed_over, len(described)
        searched, is_finding = finder.searched, finder.is_finding
        # The rest of the footage probably has as many Scenes as what was searched.
        expected = max(total, len(again) + finder.handed_over / searched) if searched else total
        described_share = done / expected if expected else 1 - float(is_finding)
        share = _FINDING_SHARE * searched + (1 - _FINDING_SHARE) * described_share
        share_done = max(share_done, min(share, 1))
        seconds_left = None
        if done == total and not is_finding:
            seconds_left = 0.0
        elif readiness.error is not None:
            pass  # Nobody knows when the model will work again.
        elif len(took) >= 2 and (not is_finding or searched >= _ENOUGH_SEARCHED):
            seconds_left = sum(took) / len(took) * (expected - done)
        counts: dict[str, Any] = {
            "completed_scenes": done,
            "total_scenes": total,
            # More Scenes can follow.
            "is_finding": is_finding,
            # False while the model can't work.
            "is_describing": readiness.error is None,
            # From 0 to 1, and never less than before.
            "share_done": share_done,
            # None until there is enough to estimate from.
            "seconds_left": seconds_left,
        }
        progress_callback(event, {**counts, **details})

    finder = _SceneFinder(
        root,
        new_videos,
        progress,
        samples_per_scene,
        report,
        show_progress=progress_callback is not None,
    )
    describer = _SceneDescriber(root, analyzer, progress, samples_per_scene, report, readiness)

    def describe(scene: FoundScene) -> bool:
        """Describe a Scene, unless the model can't work now."""
        result = describer.describe(scene)
        if result is None:
            return False
        described[scene], outcome = result
        # Only now, so that the time left never counts a Scene that is done.
        if outcome["elapsed_seconds"]:
            durations.append(outcome["elapsed_seconds"])
        report("scene_completed", **outcome)
        return True

    try:
        progress.save()
        with finder:
            for scene in chain(again, finder):
                if scene is None:
                    report("waiting_for_scene")  # Other work can go first meanwhile.
                elif not describe(scene):
                    waiting.append(scene)
                while waiting and readiness.is_ready() and describe(waiting[0]):
                    waiting.pop(0)
        if waiting and readiness.error is not None:
            raise readiness.error
        failed_videos = finder.failed_videos
        if failed_videos and len(failed_videos) == len(videos):
            named = " ".join(f"{Path(video.path).name}: {video.reason}" for video in failed_videos)
            raise MediaToolError(f"None of the videos could be read. {named}")

        # Keep the order that analyzing every video together would give.
        order = {relative_path: index for index, relative_path in enumerate(sources)}
        scenes = [described[scene] for scene in again + finder.scenes]
        problems = [scene.problem for scene in scenes if scene.problem is not None]
        if problems and len(problems) == len(scenes) and not kept:
            count = "The only Scene" if len(scenes) == 1 else f"None of the {len(scenes)} Scenes"
            could = "couldn't" if len(scenes) == 1 else "could"
            raise VisionModelError(f"{count} {could} be described. {problems[-1]}")
        # Frames are a cache that can be cleaned up, so kept scenes may need theirs again.
        for scene in kept:
            for seen in scene.observations:
                if not (root / seen.frame_path).is_file():
                    extract_frame(
                        root / scene.source_video_path,
                        seen.timestamp_seconds,
                        root / seen.frame_path,
                    )
        scenes = sorted(
            kept + scenes, key=lambda scene: (order[scene.source_video_path], scene.start_seconds)
        )
        return VideoUnderstanding(
            project_path=str(root),
            video_count=len(videos) - len(failed_videos),
            scene_count=len(scenes),
            scenes=scenes,
            model=str(model_identity),
            failed_videos=failed_videos,
        )
    finally:
        if not analyzer.unload_model():
            warnings.warn(
                f"Could not unload Ollama model '{model}'; it may remain resident in memory.",
                RuntimeWarning,
                stacklevel=2,
            )
