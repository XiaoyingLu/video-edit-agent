"""Orchestration for local, resumable scene-level video understanding."""

import hashlib
import json
import time
import warnings
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from ..atomic_io import write_json_atomic
from ..config import get_setting
from ..media import analyze_folder, discover_videos
from .frame_sampler import extract_frame, extract_representative_frames
from .provider import create_vision_analyzer
from .scene_detection import detect_scenes
from .schemas import FrameObservation, SceneDynamics, VideoScene, VideoUnderstanding
from .visual_analyzer import OllamaVisionAnalyzer, VisionModelError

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
    if not descriptions:
        return "No representative frames could be extracted."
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


def _understand_detected_scenes(
    root: Path,
    videos: list[Path],
    detected: dict[Path, list[tuple[float, float]]],
    analyzer,
    checkpoint: dict[str, Any],
    checkpoint_file: Path,
    samples_per_scene: int,
    report: Callable[..., None],
) -> list[VideoScene]:
    """Analyze detected scenes, reusing cached frames and checkpointing each request."""
    scenes: list[VideoScene] = []
    total_frames = sum(len(intervals) * samples_per_scene for intervals in detected.values())
    completed_frames = 0
    frame_durations: list[float] = []
    report(
        "frame_workload_ready",
        total_frames=total_frames,
        cached_frames=0,
    )
    for video_path in videos:
        relative_path = video_path.relative_to(root).as_posix()
        intervals = detected[video_path]
        video_key = hashlib.sha256(relative_path.encode("utf-8")).hexdigest()[:12]
        frame_root = root / ".video-agent" / "frames" / video_key
        for scene_index, (start, end) in enumerate(intervals, start=1):
            scene_id = f"{video_key}-scene-{scene_index:04d}"
            report(
                "scene_started",
                video_path=relative_path,
                scene_id=scene_id,
                scene_index=scene_index,
                scene_count=len(intervals),
                start_seconds=start,
                end_seconds=end,
            )
            frame_dir = frame_root / _frame_folder(video_path, start, end, samples_per_scene)
            extraction_started = time.perf_counter()
            frames = extract_representative_frames(
                video_path, start, end, frame_dir, samples_per_scene=samples_per_scene
            )
            report(
                "frame_extraction_completed",
                scene_id=scene_id,
                frame_count=len(frames),
                elapsed_seconds=time.perf_counter() - extraction_started,
            )
            existing = checkpoint["scenes"].get(scene_id, {})
            if not isinstance(existing, dict):
                existing = {}
            if (
                existing.get("video_path") != relative_path
                or existing.get("start_seconds") != start
                or existing.get("end_seconds") != end
            ):
                existing = {
                    "video_path": relative_path,
                    "start_seconds": start,
                    "end_seconds": end,
                    "frames": {},
                    "dynamics": None,
                    "complete": False,
                }
                checkpoint["scenes"][scene_id] = existing

            if not isinstance(existing.get("frames"), dict):
                existing["frames"] = {}
                existing["complete"] = False
                existing["dynamics"] = None
            expected_frame_keys = {
                frame_path.relative_to(root).as_posix() for _, frame_path in frames
            }
            if set(existing["frames"]) != expected_frame_keys:
                existing["frames"] = {
                    key: frame
                    for key, frame in existing["frames"].items()
                    if key in expected_frame_keys
                }
                existing["complete"] = False
                existing["dynamics"] = None

            observations_by_path: dict[str, FrameObservation] = {}
            for frame_index, (timestamp, frame_path) in enumerate(frames, start=1):
                frame_key = frame_path.relative_to(root).as_posix()
                fingerprint = _frame_fingerprint(frame_path)
                cached = existing["frames"].get(frame_key)
                observation = None
                if (
                    isinstance(cached, dict)
                    and cached.get("timestamp_seconds") == timestamp
                    and cached.get("fingerprint") == fingerprint
                ):
                    try:
                        observation = FrameObservation.model_validate(cached["observation"])
                    except (KeyError, ValidationError):
                        observation = None
                if observation is None:
                    existing["complete"] = False
                    existing["dynamics"] = None
                    report(
                        "frame_started",
                        scene_id=scene_id,
                        frame_index=frame_index,
                        frame_count=len(frames),
                        frame_path=frame_key,
                    )
                    frame_started = time.perf_counter()
                    result = analyzer.analyze_frame(frame_path)
                    frame_elapsed = time.perf_counter() - frame_started
                    observation = FrameObservation(
                        timestamp_seconds=timestamp,
                        frame_path=frame_key,
                        **result,
                    )
                    existing["frames"][frame_key] = {
                        "timestamp_seconds": timestamp,
                        "fingerprint": fingerprint,
                        "observation": observation.model_dump(mode="json"),
                    }
                    _save_checkpoint(checkpoint_file, checkpoint)
                    frame_durations.append(frame_elapsed)
                    completed_frames += 1
                    average_seconds = sum(frame_durations) / len(frame_durations)
                    report(
                        "frame_completed",
                        scene_id=scene_id,
                        frame_index=frame_index,
                        frame_count=len(frames),
                        elapsed_seconds=frame_elapsed,
                        completed_frames=completed_frames,
                        total_frames=total_frames,
                        estimated_remaining_seconds=average_seconds
                        * max(total_frames - completed_frames, 0),
                    )
                else:
                    completed_frames += 1
                    report(
                        "frame_cached",
                        scene_id=scene_id,
                        frame_index=frame_index,
                        frame_count=len(frames),
                        completed_frames=completed_frames,
                        total_frames=total_frames,
                    )
                observations_by_path[frame_key] = observation

            observations = [
                observations_by_path[frame_path.relative_to(root).as_posix()]
                for _, frame_path in frames
            ]
            dynamics = None
            cached_dynamics = existing.get("dynamics") if existing.get("complete") else None
            if cached_dynamics is not None:
                try:
                    dynamics = SceneDynamics.model_validate(cached_dynamics)
                except ValidationError:
                    dynamics = None
            if dynamics is None and len(frames) >= 2:
                report("temporal_analysis_started", scene_id=scene_id, frame_count=len(frames))
                temporal_started = time.perf_counter()
                try:
                    dynamics = SceneDynamics.model_validate(analyzer.analyze_scene(frames))
                    report(
                        "temporal_analysis_completed",
                        scene_id=scene_id,
                        elapsed_seconds=time.perf_counter() - temporal_started,
                    )
                except (VisionModelError, ValidationError) as exc:
                    warnings.warn(
                        f"Temporal analysis failed for scene {scene_id}: {exc}",
                        RuntimeWarning,
                        stacklevel=2,
                    )
            elif dynamics is not None:
                report("temporal_analysis_cached", scene_id=scene_id)
            existing["dynamics"] = (
                dynamics.model_dump(mode="json") if dynamics is not None else None
            )
            existing["complete"] = True
            _save_checkpoint(checkpoint_file, checkpoint)
            report(
                "scene_completed",
                scene_id=scene_id,
                scene_index=scene_index,
                scene_count=len(intervals),
                frame_count=len(frames),
            )

            scenes.append(
                VideoScene(
                    scene_id=scene_id,
                    source_video_path=relative_path,
                    start_seconds=start,
                    end_seconds=end,
                    summary=_scene_summary(observations),
                    story_function=_dominant_label(observations, "visual_role"),
                    dominant_mood=_dominant_label(observations, "mood"),
                    observations=observations,
                    dynamics=dynamics,
                )
            )

    return scenes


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
    """Detect scenes and describe frames, checkpointing each completed vision request.

    Existing compatible frame observations and temporal scene analysis are reused on reruns.
    Pass resume=False to intentionally discard prior progress and start over.
    Pass an earlier result as extend to keep its scenes and analyze only the other videos.
    """
    root = folder.expanduser().resolve()
    media = analyze_folder(root)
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
        detected: dict[Path, list[tuple[float, float]]] = {}
        for video_path in new_videos:
            relative_path = video_path.relative_to(root).as_posix()
            video_info = next(item for item in media.videos if item.path == relative_path)
            report("scene_detection_started", video_path=relative_path)
            detection_started = time.perf_counter()
            intervals = detect_scenes(
                video_path,
                video_info.duration_seconds,
                show_progress=progress_callback is not None,
                progress_callback=(
                    lambda details, relative_path=relative_path: (
                        report(
                            "scene_detection_progress",
                            video_path=relative_path,
                            **details,
                        )
                        if progress_callback is not None
                        else None
                    )
                ),
            )
            detected[video_path] = intervals
            report(
                "scene_detection_completed",
                video_path=relative_path,
                scene_count=len(intervals),
                elapsed_seconds=time.perf_counter() - detection_started,
            )

        scenes = _understand_detected_scenes(
            root,
            new_videos,
            detected,
            analyzer,
            checkpoint,
            checkpoint_file,
            samples_per_scene,
            report,
        )
        # Frames are a cache that can be cleaned up, so kept scenes may need theirs again.
        for scene in kept:
            for seen in scene.observations:
                if not (root / seen.frame_path).is_file():
                    extract_frame(
                        root / scene.source_video_path,
                        seen.timestamp_seconds,
                        root / seen.frame_path,
                    )
        # Keep the order that analyzing every video together would give.
        order = {relative_path: index for index, relative_path in enumerate(sources)}
        scenes = sorted(kept + scenes, key=lambda scene: order[scene.source_video_path])
        return VideoUnderstanding(
            project_path=str(root),
            video_count=media.video_count,
            scene_count=len(scenes),
            scenes=scenes,
            model=str(model_identity),
        )
    finally:
        if not analyzer.unload_model():
            warnings.warn(
                f"Could not unload Ollama model '{model}'; it may remain resident in memory.",
                RuntimeWarning,
                stacklevel=2,
            )
