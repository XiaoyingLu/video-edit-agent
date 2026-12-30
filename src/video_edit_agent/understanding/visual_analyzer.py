"""Local Ollama vision-model adapter."""

import base64
import json
import math
from pathlib import Path
from typing import Any

from ..config import get_setting
from ..editing.ollama_client import ModelClientError, OllamaClient
from ..resource_manager import ResourceError, ensure_memory_available, required_vision_memory_gb


class VisionModelError(RuntimeError):
    """Raised when the configured local vision model cannot analyze a frame."""


class SceneNotDescribedError(VisionModelError):
    """Raised when the model works but can't describe one Scene, so others are worth trying."""


# The labels a Scene can have. The model must choose one of each.
_LOOKS = {
    "shot_scale": (
        "extreme_wide",
        "wide",
        "medium",
        "close_up",
        "extreme_close_up",
        "aerial",
        "unknown",
    ),
    "camera_angle": ("eye_level", "low_angle", "high_angle", "birds_eye", "worms_eye", "unknown"),
    "composition": (
        "centered",
        "rule_of_thirds",
        "leading_lines",
        "symmetrical",
        "layered_depth",
        "negative_space",
        "unknown",
    ),
    "lighting": (
        "golden_hour",
        "blue_hour",
        "daylight",
        "overcast",
        "low_light",
        "artificial",
        "backlit",
        "mixed",
        "unknown",
    ),
    "mood": (
        "serene",
        "energetic",
        "dramatic",
        "romantic",
        "mysterious",
        "joyful",
        "contemplative",
        "tense",
        "unknown",
    ),
    "visual_role": (
        "establishing",
        "action",
        "detail",
        "reaction",
        "transition",
        "portrait",
        "scenic_breath",
        "unknown",
    ),
}
_MOTION = {
    "subject_motion": (
        "approaching",
        "receding",
        "crossing",
        "stationary",
        "interacting",
        "mixed",
        "unknown",
    ),
    "camera_motion": (
        "static",
        "pan",
        "tilt",
        "zoom",
        "tracking",
        "handheld",
        "mixed",
        "unknown",
    ),
}

# Room for the pictures, the question and the answer. Three pictures take about 3,400 tokens.
_CONTEXT_TOKENS = 8192
_PICTURES_PER_CONTEXT = 4


_STORYBOARD_MATCH_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "match": {"type": "string", "enum": ["match", "partial", "mismatch", "uncertain"]},
        "score": {"type": "number", "minimum": 0, "maximum": 1},
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        "evidence": {"type": "string", "maxLength": 240},
        "suggestion": {"type": "string", "maxLength": 240},
    },
    "required": ["match", "score", "confidence", "evidence", "suggestion"],
    "additionalProperties": False,
}


def _enum_value(value: Any, allowed: tuple[str, ...]) -> str:
    """Normalize optional editorial labels; unknown values never leak into artifacts."""
    return value if isinstance(value, str) and value in allowed else "unknown"


def _short_text(value: Any) -> str:
    """Keep optional scene labels bounded and safe for downstream prompts/UI."""
    return value.strip()[:100] if isinstance(value, str) else ""


def _parse_observation(content: Any, frame_path: Path) -> dict[str, Any]:
    """Parse and validate model content, including common Markdown-wrapped JSON."""
    if not isinstance(content, str) or not content.strip():
        raise VisionModelError(
            f"The vision model returned empty or non-text output for {frame_path}."
        )

    text = content.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()

    try:
        observation = json.loads(text)
    except json.JSONDecodeError as exc:
        preview = " ".join(content.split())[:240]
        ending = " ".join(content.split())[-240:]
        raise VisionModelError(
            f"The vision model returned invalid JSON for {frame_path} "
            f"({exc.msg}, line {exc.lineno}, column {exc.colno}). "
            f"Response preview: {preview!r}; response ending: {ending!r}"
        ) from exc

    if not isinstance(observation, dict):
        raise VisionModelError(f"The vision model response for {frame_path} must be a JSON object.")

    description = observation.get("description")
    objects = observation.get("objects")
    activities = observation.get("activities")
    confidence = observation.get("confidence")

    if not isinstance(description, str) or not description.strip():
        raise VisionModelError(
            f"The vision model response for {frame_path} is missing a non-empty description."
        )
    if len(description) > 200:
        raise VisionModelError(
            f"The vision model description for {frame_path} exceeds 200 characters."
        )
    if not isinstance(objects, list) or not all(isinstance(item, str) for item in objects):
        raise VisionModelError(
            f"The vision model response for {frame_path} must contain an objects string array."
        )
    if len(objects) > 8:
        raise VisionModelError(
            f"The vision model response for {frame_path} contains more than 8 objects."
        )
    if not isinstance(activities, list) or not all(isinstance(item, str) for item in activities):
        raise VisionModelError(
            f"The vision model response for {frame_path} must contain an activities string array."
        )
    if len(activities) > 4:
        raise VisionModelError(
            f"The vision model response for {frame_path} contains more than 4 activities."
        )
    if (
        isinstance(confidence, bool)
        or not isinstance(confidence, (int, float))
        or not math.isfinite(confidence)
        or not 0 <= confidence <= 1
    ):
        raise VisionModelError(
            f"The vision model response for {frame_path} must contain confidence between 0 and 1."
        )

    return {
        "description": description.strip(),
        "objects": objects,
        "activities": activities,
        "confidence": float(confidence),
        **{name: _enum_value(observation.get(name), labels) for name, labels in _LOOKS.items()},
        "setting": _short_text(observation.get("setting")),
        "primary_subject": _short_text(observation.get("primary_subject")),
    }


def _object(properties: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def _texts(longest: int, most: int) -> dict[str, Any]:
    return {
        "type": "array",
        "items": {"type": "string", "maxLength": longest},
        "maxItems": most,
    }


def _scene_schema(picture_count: int) -> dict[str, Any]:
    """What the model answers about a Scene.

    The labels are asked for once: the model gives every picture of a Scene the same ones, and
    repeating them takes about 8 seconds.
    """
    picture = _object({"description": {"type": "string", "maxLength": 200}})
    movement = {
        "temporal_summary": {"type": "string", "maxLength": 200},
        "action_progression": _texts(60, picture_count),
        **{name: {"type": "string", "enum": list(kinds)} for name, kinds in _MOTION.items()},
    }
    return _object(
        {
            "setting": {"type": "string", "maxLength": 60},
            "primary_subject": {"type": "string", "maxLength": 60},
            "objects": _texts(40, 6),
            "activities": _texts(40, 3),
            **{name: {"type": "string", "enum": list(labels)} for name, labels in _LOOKS.items()},
            "pictures": {
                "type": "array",
                "items": picture,
                "minItems": picture_count,
                "maxItems": picture_count,
            },
            **(movement if picture_count > 1 else {}),
            "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        }
    )


def _scene_prompt(frames: list[tuple[float, Path]]) -> str:
    times = ", ".join(f"{timestamp:.2f}s" for timestamp, _ in frames)
    lines = [
        f"These pictures are in order from one continuous shot in a travel or home video, at "
        f"{times}. Describe the shot as a film editor, as JSON that fits the schema.",
        "- Describe only what is visible. Never guess a place name, a person's identity or an "
        "event.",
        "- setting, primary_subject, objects and activities: one to three words each, like "
        "'harbor', 'ferry' or 'waving'. Don't repeat any.",
        "- The labels are about the whole shot. Choose the one that fits best. visual_role is "
        "what the shot is good for in a film.",
        "- pictures: one entry for each picture, in the same order. Its description is one "
        "short factual sentence of at most 20 words. It must make sense without the "
        "others, so don't mention the other pictures.",
    ]
    if len(frames) > 1:
        lines.append(
            "- temporal_summary is one short sentence, and action_progression a few words for each "
            "step: only what changes between the pictures. Don't invent what happens in between. "
            "subject_motion is how the subject moves, and "
            "camera_motion how the camera moves. A different subject alone is not camera "
            "movement, so use unknown unless the viewpoint clearly changes."
        )
    return "\n".join(lines)


_SHORTER = (
    "\nKeep it short: at most 100 characters for each description, 5 objects, 2 activities and "
    "a few words for everything else."
)


def _parse_scene(answer: dict[str, Any], frames: list[tuple[float, Path]]) -> dict[str, Any]:
    """Return the observation of each picture and the movement, or raise VisionModelError."""
    pictures = answer.get("pictures")
    if not isinstance(pictures, list) or len(pictures) != len(frames):
        raise VisionModelError(f"The vision model did not describe all {len(frames)} pictures.")
    observations = []
    for picture, (_, path) in zip(pictures, frames, strict=True):
        description = picture.get("description") if isinstance(picture, dict) else None
        observations.append(
            _parse_observation(json.dumps({**answer, "description": description}), path)
        )
    if len(frames) == 1:
        return {"observations": observations, "dynamics": None}
    summary, progression = answer.get("temporal_summary"), answer.get("action_progression")
    if not isinstance(summary, str) or not isinstance(progression, list):
        raise VisionModelError("The vision model did not describe the movement.")
    dynamics = {
        "temporal_summary": summary.strip()[:300],
        "action_progression": [str(item).strip()[:100] for item in progression[:6]],
        **{name: _enum_value(answer.get(name), kinds) for name, kinds in _MOTION.items()},
        "confidence": observations[0]["confidence"],
    }
    return {"observations": observations, "dynamics": dynamics}


class OllamaVisionAnalyzer:
    """Analyze images with a locally running Ollama multimodal model."""

    def __init__(
        self,
        model: str | None = None,
        base_url: str | None = None,
        timeout_seconds: int = 600,
        check_memory: bool = True,
    ) -> None:
        self.model = model or get_setting("OLLAMA_MODEL")
        self.base_url = (base_url or get_setting("OLLAMA_BASE_URL")).rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.keep_alive = get_setting("OLLAMA_KEEP_ALIVE")
        self.client = OllamaClient(base_url=self.base_url, keep_alive=self.keep_alive)
        self._memory_checked = not check_memory
        self._model_used = False

    def _check_memory(self) -> None:
        if self._memory_checked:
            return
        try:
            ensure_memory_available(
                required_vision_memory_gb(self.model), f"Ollama vision model '{self.model}'"
            )
        except ResourceError as exc:
            raise VisionModelError(str(exc)) from exc
        self._memory_checked = True

    def describe_scene(self, frames: list[tuple[float, Path]]) -> dict[str, Any]:
        """Describe a Scene's pictures and movement in one request.

        Returns "observations", one for each picture, and "dynamics", which is None for a single
        picture. An answer that can't be used is asked for once more, in fewer words. Raises
        SceneNotDescribedError if that fails too, and VisionModelError if no Scene would work.
        """
        self._check_memory()
        images = [base64.b64encode(path.read_bytes()).decode("ascii") for _, path in frames]
        prompt = _scene_prompt(frames)
        options = {
            "temperature": 0,
            "num_ctx": _CONTEXT_TOKENS * math.ceil(len(frames) / _PICTURES_PER_CONTEXT),
            "num_predict": 400 + 80 * len(frames),
        }
        problem: Exception | None = None
        for question in (prompt, prompt + _SHORTER):
            try:
                answer = self.client.chat_json(
                    self.model,
                    [{"role": "user", "content": question, "images": images}],
                    _scene_schema(len(frames)),
                    options=options,
                    timeout_seconds=self.timeout_seconds,
                )
                self._model_used = True
                return _parse_scene(answer, frames)
            except VisionModelError as exc:
                problem = exc
            except ModelClientError as exc:
                if exc.status_code == 404:
                    raise VisionModelError(
                        f"Analysis needs the model {self.model}. "
                        f"Install it with: ollama pull {self.model}"
                    ) from exc
                if exc.out_of_memory:
                    raise VisionModelError(f"The vision model ran out of memory: {exc}") from exc
                if exc.status_code is not None and exc.status_code >= 500:
                    # Ollama runs, but the model failed on this Scene. The client tried twice.
                    raise SceneNotDescribedError(f"The vision model failed: {exc}") from exc
                if not exc.is_bad_answer:
                    raise VisionModelError(f"The Ollama vision request failed: {exc}") from exc
                self._model_used = True
                problem = exc
        raise SceneNotDescribedError(
            f"The vision model gave two answers that can't be used. {problem}"
        ) from problem

    def compare_frame_to_storyboard(
        self,
        frame_path: Path,
        *,
        purpose: str,
        visual_description: str,
        primary_subject: str = "",
        expected_role: str = "unknown",
        expected_scale: str = "unknown",
    ) -> dict[str, Any]:
        """Compare one rendered frame with its intended storyboard shot."""
        self._check_memory()
        image = base64.b64encode(frame_path.read_bytes()).decode("ascii")
        prompt = (
            "Act as a careful travel-film continuity editor. Compare the supplied rendered "
            "video frame with the intended storyboard shot below. Judge only whether the visible "
            "content supports the intended subject, action, setting, shot purpose, and broad "
            "composition. Do not penalize harmless differences in lighting, framing, or exact "
            "camera angle. Do not assume the image shows events outside this single frame. "
            "Use 'uncertain' and low confidence when evidence is ambiguous or the frame is a "
            "transition. A scenic establishing shot can satisfy a scenic purpose without people. "
            "Return concise, evidence-based JSON; never invent details.\n"
            f"Purpose: {purpose[:240]}\n"
            f"Intended visual: {visual_description[:600]}\n"
            f"Primary subject: {primary_subject[:100] or 'not specified'}\n"
            f"Expected editorial role: {expected_role}\n"
            f"Expected shot scale: {expected_scale}"
        )
        try:
            assessment = self.client.chat_json(
                self.model,
                [{"role": "user", "content": prompt, "images": [image]}],
                _STORYBOARD_MATCH_SCHEMA,
                options={"temperature": 0, "num_predict": 180},
                timeout_seconds=self.timeout_seconds,
            )
            self._model_used = True
        except ModelClientError as exc:
            raise VisionModelError(
                f"Ollama storyboard comparison failed at {self.base_url}: {exc}"
            ) from exc

        if not isinstance(assessment, dict):
            raise VisionModelError("Storyboard comparison must be a JSON object.")
        match = assessment.get("match")
        score = assessment.get("score")
        confidence = assessment.get("confidence")
        evidence = assessment.get("evidence")
        suggestion = assessment.get("suggestion")
        if (
            not isinstance(match, str)
            or match not in {"match", "partial", "mismatch", "uncertain"}
            or isinstance(score, bool)
            or not isinstance(score, (int, float))
            or not math.isfinite(score)
            or not 0 <= score <= 1
            or isinstance(confidence, bool)
            or not isinstance(confidence, (int, float))
            or not math.isfinite(confidence)
            or not 0 <= confidence <= 1
            or not isinstance(evidence, str)
            or len(evidence) > 240
            or not isinstance(suggestion, str)
            or len(suggestion) > 240
        ):
            raise VisionModelError("Ollama returned invalid storyboard comparison fields.")
        return {
            "match": match,
            "score": float(score),
            "confidence": float(confidence),
            "evidence": evidence.strip(),
            "suggestion": suggestion.strip(),
        }

    def unload_model(self) -> bool:
        """Ask Ollama to evict this model from VRAM/RAM after the vision phase."""
        if not self._model_used:
            return True
        try:
            self.client.generate(
                self.model,
                timeout_seconds=min(self.timeout_seconds, 30),
                keep_alive=0,
            )
            return True
        except ModelClientError:
            # A completed analysis must not be discarded just because best-effort eviction failed.
            return False
