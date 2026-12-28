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
from .visual_analyzer import OllamaVisionAnalyzer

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
    """Describe detected Scenes, reusing finished ones and saving after each."""
    scenes: list[VideoScene] = []
    total = sum(len(intervals) for intervals in detected.values())
    durations: list[float] = []

    def report_scene(event: str, **details: Any) -> None:
        """Report with how far the whole analysis is."""
        left = total - len(scenes)
        average = sum(durations) / len(durations) if durations else 0
        report(
            event,
            completed_scenes=len(scenes),
            total_scenes=total,
            estimated_remaining_seconds=average * left,
            **details,
        )

    report_scene("scene_workload_ready")
    for video_path in videos:
        relative_path = video_path.relative_to(root).as_posix()
        intervals = detected[video_path]
        video_key = hashlib.sha256(relative_path.encode("utf-8")).hexdigest()[:12]
        frame_root = root / ".video-agent" / "frames" / video_key
        for scene_index, (start, end) in enumerate(intervals, start=1):
            scene_id = f"{video_key}-scene-{scene_index:04d}"
            place = {
                "video_path": relative_path,
                "scene_id": scene_id,
                "scene_index": scene_index,
                "scene_count": len(intervals),
            }
            report_scene("scene_started", start_seconds=start, end_seconds=end, **place)
            frame_dir = frame_root / _frame_folder(video_path, start, end, samples_per_scene)
            extraction_started = time.perf_counter()
            frames = extract_representative_frames(
                video_path, start, end, frame_dir, samples_per_scene=samples_per_scene
            )
            report_scene(
                "frame_extraction_completed",
                frame_count=len(frames),
                elapsed_seconds=time.perf_counter() - extraction_started,
                **place,
            )
            key = {"video_path": relative_path, "start_seconds": start, "end_seconds": end}
            pictures = {
                path.relative_to(root).as_posix(): {
                    "timestamp_seconds": timestamp,
                    "fingerprint": _frame_fingerprint(path),
                }
                for timestamp, path in frames
            }
            saved = _saved_scene(checkpoint["scenes"].get(scene_id), key, pictures)
            elapsed = 0.0
            if saved is not None:
                observations, dynamics = saved
            elif not frames:
                observations, dynamics = [], None
            else:
                report_scene("scene_description_started", frame_count=len(frames), **place)
                description_started = time.perf_counter()
                described = analyzer.describe_scene(frames)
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
                dynamics = (
                    SceneDynamics.model_validate(described["dynamics"])
                    if described["dynamics"]
                    else None
                )
                checkpoint["scenes"][scene_id] = {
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
            report_scene(
                "scene_completed", reused=saved is not None, elapsed_seconds=elapsed, **place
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
    """Detect Scenes and describe them, saving after each one.

    Scenes that were finished with the same model and settings are reused on reruns.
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
