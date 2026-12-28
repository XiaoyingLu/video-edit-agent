"""Orchestration for local, resumable scene-level video understanding."""

import hashlib
import json
import shutil
import time
import warnings
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from ..atomic_io import write_json_atomic
from ..config import get_setting
from ..media import MediaToolError, discover_videos, probe_video
from .frame_sampler import extract_frame, extract_representative_frames
from .provider import create_vision_analyzer
from .scene_detection import detect_scenes
from .schemas import FailedVideo, FrameObservation, SceneDynamics, VideoScene, VideoUnderstanding
from .visual_analyzer import OllamaVisionAnalyzer, SceneNotDescribedError, VisionModelError

_CHECKPOINT_VERSION = 1
_CHECKPOINT_NAME = "understanding-checkpoint.json"


def _dominant_label(observations: list[FrameObservation], field: str) -> str:
    """Return the most common non-unknown editorial label, preserving first-seen ties."""
    labels = [getattr(item, field) for item in observations]
    counts = Counter(label for label in labels if label != "unknown")
    return counts.most_common(1)[0][0] if counts else "unknown"


def _scene_summary(observations: list[FrameObservation]) -> str:
    """Combine concise frame descriptions with grounded editorial context."""
    descriptions = [item.description for item in observations]
    unique_descriptions = list(dict.fromkeys(descriptions))
    return " ".join(unique_descriptions)


def _source_fingerprint(path: Path) -> dict[str, int]:
    stat = path.stat()
    return {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns}


def _frame_fingerprint(path: Path) -> dict[str, int]:
    stat = path.stat()
    return {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns}


def _frame_folder(video_path: Path, start: float, end: float, samples_per_scene: int) -> str:
    """Name a folder after the pictures in it, so that other pictures never replace them.

    The last finished analysis keeps using its pictures while another one runs or after it fails.
    """
    content = [_source_fingerprint(video_path), start, end, samples_per_scene]
    return hashlib.sha256(json.dumps(content, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def _load_checkpoint(
    path: Path,
    *,
    root: Path,
    model: str,
    samples_per_scene: int,
    sources: dict[str, dict[str, int]],
    resume: bool,
) -> dict[str, Any]:
    """Load compatible progress, or initialize a fresh checkpoint.

    Finished work is kept for each video that is unchanged, whichever others came or went.
    """
    empty: dict[str, Any] = {
        "version": _CHECKPOINT_VERSION,
        "project_path": str(root),
        "model": model,
        "samples_per_scene": samples_per_scene,
        "sources": sources,
        "scenes": {},
    }
    if not resume:
        path.unlink(missing_ok=True)
        return empty
    if not path.is_file():
        return empty
    try:
        checkpoint = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(
            f"Could not read understanding checkpoint {path}: {exc}. "
            "Move the checkpoint aside to start a fresh run."
        ) from exc
    expected = ("version", "project_path", "model", "samples_per_scene")
    if not isinstance(checkpoint, dict) or any(
        checkpoint.get(key) != empty[key] for key in expected
    ):
        warnings.warn(
            "Existing understanding checkpoint does not match the current project inputs "
            "or settings; starting a fresh understanding run.",
            RuntimeWarning,
            stacklevel=2,
        )
        return empty
    if not isinstance(checkpoint.get("scenes"), dict):
        raise ValueError(
            f"Understanding checkpoint {path} has an invalid scenes section. "
            "Move the checkpoint aside to start a fresh run."
        )
    earlier = checkpoint.get("sources")
    if not isinstance(earlier, dict):
        return empty
    unchanged = {
        video for video, fingerprint in sources.items() if earlier.get(video) == fingerprint
    }
    scenes = {
        scene_id: scene
        for scene_id, scene in checkpoint["scenes"].items()
        if isinstance(scene, dict) and scene.get("video_path") in unchanged
    }
    return {**empty, "scenes": scenes}


def _save_checkpoint(path: Path, checkpoint: dict[str, Any]) -> None:
    """Atomically persist progress so interruption loses at most one model request."""
    write_json_atomic(path, checkpoint)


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


@dataclass(frozen=True)
class _FoundScene:
    """A Scene to describe."""

    scene_id: str
    video_path: Path
    relative_path: str
    start: float
    end: float
    # Its place among the Scenes of its video, from 1.
    index: int
    count: int


def _video_key(relative_path: str) -> str:
    return hashlib.sha256(relative_path.encode("utf-8")).hexdigest()[:12]


def _describe_scenes(
    root: Path,
    found: list[_FoundScene],
    analyzer,
    checkpoint: dict[str, Any],
    checkpoint_file: Path,
    samples_per_scene: int,
    report: Callable[..., None],
) -> list[VideoScene]:
    """Describe Scenes, reusing finished ones and saving after each.

    A Scene that can't be described says why in its problem, and the others carry on.
    """
    scenes: list[VideoScene] = []
    durations: list[float] = []

    def report_scene(event: str, **details: Any) -> None:
        """Report with how far the whole analysis is."""
        average = sum(durations) / len(durations) if durations else 0
        report(
            event,
            completed_scenes=len(scenes),
            total_scenes=len(found),
            estimated_remaining_seconds=average * (len(found) - len(scenes)),
            **details,
        )

    report_scene("scene_workload_ready")
    for scene in found:
        place = {
            "video_path": scene.relative_path,
            "scene_id": scene.scene_id,
            "scene_index": scene.index,
            "scene_count": scene.count,
        }
        report_scene("scene_started", start_seconds=scene.start, end_seconds=scene.end, **place)
        folder = _frame_folder(scene.video_path, scene.start, scene.end, samples_per_scene)
        frame_dir = root / ".video-agent" / "frames" / _video_key(scene.relative_path) / folder
        extraction_started = time.perf_counter()
        problem: str | None = None
        frames: list[tuple[float, Path]] = []
        try:
            frames = extract_representative_frames(
                scene.video_path,
                scene.start,
                scene.end,
                frame_dir,
                samples_per_scene=samples_per_scene,
            )
        except MediaToolError as exc:
            problem = f"Its pictures could not be read from the video. {exc}"
        if not frames and problem is None:
            problem = "Its pictures could not be read from the video."
        report_scene(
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
            path.relative_to(root).as_posix(): {
                "timestamp_seconds": timestamp,
                "fingerprint": _frame_fingerprint(path),
            }
            for timestamp, path in frames
        }
        saved = _saved_scene(checkpoint["scenes"].get(scene.scene_id), key, pictures)
        elapsed = 0.0
        observations: list[FrameObservation] = []
        dynamics: SceneDynamics | None = None
        if saved is not None:
            observations, dynamics = saved
        elif problem is None:
            report_scene("scene_description_started", frame_count=len(frames), **place)
            description_started = time.perf_counter()
            try:
                described = analyzer.describe_scene(frames)
            except SceneNotDescribedError as exc:
                problem = str(exc)
                described = {"observations": [{"description": ""} for _ in frames]}
            elapsed = time.perf_counter() - description_started
            durations.append(elapsed)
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
        if saved is None and problem is None:
            checkpoint["scenes"][scene.scene_id] = {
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
            _save_checkpoint(checkpoint_file, checkpoint)
        scenes.append(
            VideoScene(
                scene_id=scene.scene_id,
                source_video_path=scene.relative_path,
                start_seconds=scene.start,
                end_seconds=scene.end,
                summary="" if problem else _scene_summary(observations),
                story_function=_dominant_label(observations, "visual_role"),
                dominant_mood=_dominant_label(observations, "mood"),
                observations=observations,
                dynamics=dynamics,
                problem=problem,
            )
        )
        report_scene(
            "scene_completed",
            reused=saved is not None,
            described=problem is None,
            elapsed_seconds=elapsed,
            **place,
        )

    return scenes


def _find_scenes(
    root: Path, video_path: Path, report: Callable[..., None], *, show_progress: bool
) -> list[_FoundScene] | FailedVideo:
    """Return the Scenes of a video, or why it can't be read."""
    relative_path = video_path.relative_to(root).as_posix()
    if shutil.which("ffprobe") is None:
        raise MediaToolError("ffprobe was not found. Install FFmpeg, which includes it.")
    try:
        video = probe_video(video_path, root)
    except MediaToolError as exc:
        reason = "The file is damaged, or it isn't a video."
        return FailedVideo(path=relative_path, reason=reason, detail=str(exc))
    if not video.has_video:
        return FailedVideo(path=relative_path, reason="It has no picture.")
    if video.duration_seconds <= 0:
        return FailedVideo(path=relative_path, reason="It has no length, so it may be cut short.")

    def report_progress(details: dict[str, Any]) -> None:
        report("scene_detection_progress", video_path=relative_path, **details)

    report("scene_detection_started", video_path=relative_path)
    started = time.perf_counter()
    try:
        intervals = detect_scenes(
            video_path,
            video.duration_seconds,
            show_progress=show_progress,
            progress_callback=report_progress,
        )
    except MediaToolError as exc:
        reason = "The file is damaged, so its picture can't be read."
        return FailedVideo(path=relative_path, reason=reason, detail=str(exc))
    report(
        "scene_detection_completed",
        video_path=relative_path,
        scene_count=len(intervals),
        elapsed_seconds=time.perf_counter() - started,
    )
    return [
        _FoundScene(
            scene_id=f"{_video_key(relative_path)}-scene-{index:04d}",
            video_path=video_path,
            relative_path=relative_path,
            start=start,
            end=end,
            index=index,
            count=len(intervals),
        )
        for index, (start, end) in enumerate(intervals, start=1)
    ]


def _scenes_to_describe_again(root: Path, scenes: list[VideoScene]) -> list[_FoundScene]:
    """Return the Scenes without a description, where an earlier analysis found them."""
    places = Counter[str]()
    again = []
    for scene in scenes:
        path = scene.source_video_path
        places[path] += 1
        if scene.problem is not None:
            again.append((scene, places[path]))
    return [
        _FoundScene(
            scene_id=scene.scene_id,
            video_path=root / scene.source_video_path,
            relative_path=scene.source_video_path,
            start=scene.start_seconds,
            end=scene.end_seconds,
            index=index,
            count=places[scene.source_video_path],
        )
        for scene, index in again
    ]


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
) -> VideoUnderstanding:
    """Detect Scenes and describe them, saving after each one.

    Scenes that were finished with the same model and settings are reused on reruns.
    Pass resume=False to intentionally discard prior progress and start over.
    Pass an earlier result as extend to keep what it described and analyze only the rest: the
    other videos, those that couldn't be read, and the Scenes without a description.

    A video or Scene that fails is named in the result. Raises an error if nothing worked.
    """
    root = folder.expanduser().resolve()
    videos = discover_videos(root)
    sources = {path.relative_to(root).as_posix(): _source_fingerprint(path) for path in videos}
    kept = (
        [scene for scene in extend.scenes if scene.source_video_path in sources] if extend else []
    )
    known = {scene.source_video_path for scene in kept}
    new_videos = [path for path in videos if path.relative_to(root).as_posix() not in known]
    checkpoint_file = (
        checkpoint_path.expanduser().resolve()
        if checkpoint_path is not None
        else root / ".video-agent" / _CHECKPOINT_NAME
    )
    analyzer = (
        OllamaVisionAnalyzer(model=model or get_setting("OLLAMA_MODEL"))
        if provider.strip().lower() == "ollama"
        else create_vision_analyzer(provider, model)
    )
    model_identity = getattr(analyzer, "model_id", getattr(analyzer, "model", model or ""))
    checkpoint = _load_checkpoint(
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

    def report(event: str, **details: Any) -> None:
        if progress_callback is not None:
            progress_callback(event, details)

    try:
        again = _scenes_to_describe_again(root, kept)
        kept = [scene for scene in kept if scene.problem is None]
        found: list[_FoundScene] = []
        failed_videos: list[FailedVideo] = []
        for video_path in new_videos:
            result = _find_scenes(
                root, video_path, report, show_progress=progress_callback is not None
            )
            if isinstance(result, FailedVideo):
                failed_videos.append(result)
            else:
                found.extend(result)
        if failed_videos and len(failed_videos) == len(videos):
            named = " ".join(f"{Path(video.path).name}: {video.reason}" for video in failed_videos)
            raise MediaToolError(f"None of the videos could be read. {named}")

        # Keep the order that analyzing every video together would give.
        order = {relative_path: index for index, relative_path in enumerate(sources)}
        found = sorted(again + found, key=lambda scene: order[scene.relative_path])
        scenes = _describe_scenes(
            root, found, analyzer, checkpoint, checkpoint_file, samples_per_scene, report
        )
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
