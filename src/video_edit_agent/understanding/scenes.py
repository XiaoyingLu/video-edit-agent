"""A Scene as it is found, and what its described pictures say about it."""

from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from .schemas import FrameObservation, SceneDynamics, VideoScene


@dataclass(frozen=True)
class FoundScene:
    """A Scene to describe."""

    scene_id: str
    video_path: Path
    relative_path: str
    start: float
    end: float
    # Its place among the Scenes of its video, from 1.
    index: int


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


def build_scene(
    scene_id: str,
    video: str,
    start: float,
    end: float,
    observations: list[FrameObservation],
    dynamics: SceneDynamics | None,
    problem: str | None = None,
    *,
    waiting: bool = False,
) -> VideoScene:
    """Return a Scene with the labels and the summary that its pictures give it."""
    return VideoScene(
        scene_id=scene_id,
        source_video_path=video,
        start_seconds=start,
        end_seconds=end,
        summary="" if problem or waiting else _scene_summary(observations),
        story_function=_dominant_label(observations, "visual_role"),
        dominant_mood=_dominant_label(observations, "mood"),
        observations=observations,
        dynamics=dynamics,
        problem=problem,
    )
