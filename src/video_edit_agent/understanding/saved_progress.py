"""What an unfinished analysis has found and described, saved so that nothing is lost.

One thread finds Scenes while another one describes them, and both save here. The web API reads
the same file to show the Scenes found so far.
"""

from __future__ import annotations

import json
import threading
import warnings
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from ..atomic_io import write_json_atomic
from .scenes import FoundScene, build_scene
from .schemas import (
    FailedVideo,
    FrameObservation,
    SceneDynamics,
    VideoScene,
    VideoUnderstanding,
)

CHECKPOINT = Path(".video-agent") / "understanding-checkpoint.json"
_VERSION = 1
_SKIPPED = "The AI hasn't described it yet."


def source_fingerprint(path: Path) -> dict[str, int]:
    stat = path.stat()
    return {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns}


class SavedProgress:
    """The progress of one analysis. Each change is saved at once."""

    def __init__(self, path: Path, content: dict[str, Any]) -> None:
        self._path = path
        self._content = content
        self._lock = threading.Lock()

    @classmethod
    def load(
        cls,
        path: Path,
        *,
        root: Path,
        model: str,
        samples_per_scene: int,
        sources: dict[str, dict[str, int]],
        resume: bool,
    ) -> SavedProgress:
        """Load compatible progress, or start without any.

        Finished work is kept for each video that is unchanged, whichever others came or went.
        """
        empty: dict[str, Any] = {
            "version": _VERSION,
            "project_path": str(root),
            "model": model,
            "samples_per_scene": samples_per_scene,
            "sources": sources,
            "videos": {},
            "scenes": {},
        }
        if not resume:
            path.unlink(missing_ok=True)
            return cls(path, empty)
        if not path.is_file():
            return cls(path, empty)
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(
                f"Could not read understanding checkpoint {path}: {exc}. "
                "Move the checkpoint aside to start a fresh run."
            ) from exc
        expected = ("version", "project_path", "model", "samples_per_scene")
        if not isinstance(saved, dict) or any(saved.get(key) != empty[key] for key in expected):
            warnings.warn(
                "Existing understanding checkpoint does not match the current project inputs "
                "or settings; starting a fresh understanding run.",
                RuntimeWarning,
                stacklevel=3,
            )
            return cls(path, empty)
        if not isinstance(saved.get("scenes"), dict):
            raise ValueError(
                f"Understanding checkpoint {path} has an invalid scenes section. "
                "Move the checkpoint aside to start a fresh run."
            )
        earlier = saved.get("sources")
        if not isinstance(earlier, dict):
            return cls(path, empty)
        unchanged = {video for video, file in sources.items() if earlier.get(video) == file}
        scenes = {
            scene_id: scene
            for scene_id, scene in saved["scenes"].items()
            if isinstance(scene, dict) and scene.get("video_path") in unchanged
        }
        # Earlier versions saved only described Scenes. A video that failed is tried again.
        videos = {
            video: {**found, "scenes": [{**scene, "problem": None} for scene in found["scenes"]]}
            for video, found in (saved.get("videos") or {}).items()
            if video in unchanged and not found.get("failed")
        }
        return cls(path, {**empty, "videos": videos, "scenes": scenes})

    def save(self) -> None:
        with self._lock:
            self._write()

    def _write(self) -> None:
        write_json_atomic(self._path, self._content)

    def _video(self, video: str) -> dict[str, Any]:
        return self._content["videos"].setdefault(video, {"complete": False, "scenes": []})

    def found(self, video: str) -> tuple[list[tuple[float, float]], bool]:
        """Return the Scenes found in a video, and whether these are all."""
        saved = self._content["videos"].get(video, {"complete": False, "scenes": []})
        places = [(scene["start_seconds"], scene["end_seconds"]) for scene in saved["scenes"]]
        return places, saved["complete"]

    def start(self, video: str) -> None:
        """Say that a video's Scenes are being found."""
        with self._lock:
            self._video(video)
            self._write()

    def add_found(self, scene: FoundScene, pictures: Iterable[tuple[float, str]]) -> None:
        """Save a Scene. It replaces another one in its place, and those after that."""
        entry = {
            "scene_id": scene.scene_id,
            "start_seconds": scene.start,
            "end_seconds": scene.end,
            "pictures": [
                {"timestamp_seconds": timestamp, "frame_path": picture}
                for timestamp, picture in pictures
            ],
            "problem": None,
        }
        with self._lock:
            scenes = self._video(scene.relative_path)["scenes"]
            place = scene.index - 1
            if place < len(scenes) and _place(scenes[place]) == _place(entry):
                scenes[place] = entry
            else:
                scenes[place:] = [entry]
            self._write()

    def all_found(self, video: str, count: int) -> None:
        with self._lock:
            saved = self._video(video)
            saved["complete"] = True
            del saved["scenes"][count:]
            self._write()

    def add_failed(self, failed: FailedVideo) -> None:
        with self._lock:
            self._content["videos"][failed.path] = {
                "complete": True,
                "scenes": [],
                "failed": failed.model_dump(mode="json"),
            }
            self._write()

    def described(self, scene_id: str) -> object:
        """Return what was saved about a described Scene."""
        return self._content["scenes"].get(scene_id)

    def add_described(self, scene_id: str, description: dict[str, Any]) -> None:
        with self._lock:
            self._content["scenes"][scene_id] = description
            self._write()

    def add_problem(self, scene: FoundScene, problem: str) -> None:
        """Say why a Scene can't be described. It is tried again next time."""
        with self._lock:
            video = self._content["videos"].get(scene.relative_path, {"scenes": []})
            for saved in video["scenes"]:
                if saved["scene_id"] == scene.scene_id:
                    saved["problem"] = problem
            self._write()


def _place(scene: dict[str, Any]) -> tuple[float, float]:
    return scene["start_seconds"], scene["end_seconds"]


def analysis_so_far(root: Path, videos: Iterable[str]) -> dict[str, Any]:
    """Return the Scenes found so far in these videos, and how far each video is.

    While footage is analyzed again, the Scenes that the last finished analysis found are there
    until others replace them. A video's status says what comes next for it: "waiting", "finding",
    "describing", "done" or "failed".
    """
    saved = _read(root / CHECKPOINT) or {}
    finished = _read(root / ".video-agent" / "understanding.json") or {}
    failed_before = {failed["path"]: failed for failed in finished.get("failed_videos", [])}
    before: dict[str, list[VideoScene]] = {}
    for scene in finished.get("scenes", []):
        checked = VideoScene.model_validate(scene)
        before.setdefault(checked.source_video_path, []).append(checked)
    descriptions = saved.get("scenes", {})

    shown_videos, shown_scenes = [], []
    for video in videos:
        entry = saved.get("videos", {}).get(video)
        if entry is not None:
            scenes = [_as_scene(video, scene, descriptions) for scene in entry["scenes"]]
            complete, failed = entry["complete"], entry.get("failed")
        else:
            # A Scene that had no description can have one now.
            scenes = [
                _as_scene(video, _as_found(scene), descriptions) if scene.problem else scene
                for scene in before.get(video, [])
            ]
            complete = bool(scenes) and video not in finished.get("unfinished_videos", [])
            failed = failed_before.get(video)
        described = sum(_is_described(scene) for scene in scenes)
        settled = sum(_is_described(scene) or scene.problem is not None for scene in scenes)
        if failed:
            status = "failed"
        elif not complete:
            status = "finding" if entry is not None else "waiting"
        else:
            status = "done" if settled == len(scenes) else "describing"
        shown_videos.append(
            {
                "path": video,
                "status": status,
                "reason": failed["reason"] if failed else None,
                "detail": failed["detail"] if failed else None,
                "found_scenes": len(scenes),
                "described_scenes": described,
            }
        )
        shown_scenes += [
            {**scene.model_dump(mode="json"), "described": _is_described(scene)} for scene in scenes
        ]
    return {"videos": shown_videos, "scenes": shown_scenes}


def finish_without_ai(root: Path, videos: Iterable[str], model: str) -> VideoUnderstanding:
    """Return what an unfinished analysis has found as a finished one, described or not.

    Analyzing again describes the Scenes that this skips, and searches the rest of the footage.
    """
    found = analysis_so_far(root, videos)
    scenes = []
    for shown in found["scenes"]:
        is_described = shown.pop("described")
        scene = VideoScene.model_validate(shown)
        if not is_described and scene.problem is None:
            scene = scene.model_copy(update={"problem": _SKIPPED, "skipped": True})
        scenes.append(scene)
    by_status: dict[str, list[dict[str, Any]]] = {}
    for video in found["videos"]:
        by_status.setdefault(video["status"], []).append(video)
    unfinished = by_status.get("finding", []) + by_status.get("waiting", [])
    failed = [
        FailedVideo(path=video["path"], reason=video["reason"], detail=video["detail"])
        for video in by_status.get("failed", [])
    ]
    return VideoUnderstanding(
        project_path=str(root),
        video_count=len(found["videos"]) - len(failed),
        scene_count=len(scenes),
        scenes=scenes,
        model=model,
        failed_videos=failed,
        unfinished_videos=[video["path"] for video in unfinished],
    )


def _read(path: Path) -> dict[str, Any] | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None


def _is_described(scene: VideoScene) -> bool:
    return scene.problem is None and bool(scene.summary)


def _as_found(scene: VideoScene) -> dict[str, Any]:
    return {
        "scene_id": scene.scene_id,
        "start_seconds": scene.start_seconds,
        "end_seconds": scene.end_seconds,
        "pictures": [
            {"timestamp_seconds": seen.timestamp_seconds, "frame_path": seen.frame_path}
            for seen in scene.observations
        ],
        "problem": None if scene.skipped else scene.problem,
    }


def _as_scene(video: str, found: dict[str, Any], descriptions: dict[str, Any]) -> VideoScene:
    """Return a found Scene, with its description if there is one."""
    description = descriptions.get(found["scene_id"])
    if description and description["complete"] and _place(description) == _place(found):
        observations = [
            FrameObservation.model_validate(frame["observation"])
            for frame in description["frames"].values()
        ]
        dynamics = description["dynamics"]
        return build_scene(
            found["scene_id"],
            video,
            *_place(found),
            observations,
            SceneDynamics.model_validate(dynamics) if dynamics else None,
        )
    observations = [FrameObservation(**picture, description="") for picture in found["pictures"]]
    return build_scene(
        found["scene_id"], video, *_place(found), observations, None, found["problem"], waiting=True
    )
