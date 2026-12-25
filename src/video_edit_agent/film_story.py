"""Write stories for a film from footage that has already been analyzed.

Scene descriptions say what is there, which makes dull stories. So the AI first looks at each
Scene again for what is going on between the people or animals in it. It then writes one draft in
each of three voices: thoughtful, tender and funny. The app checks which Scenes each draft uses.
"""

from __future__ import annotations

import base64
import json
from collections.abc import Callable
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError

from .atomic_io import write_json_atomic
from .config import get_setting
from .editing.ollama_client import ModelClient, ModelClientError, OllamaClient
from .understanding.schemas import VideoScene

NOTES_PATH = Path(".video-agent") / "story-notes.json"
MIN_BEATS = 3
_CONTEXT_TOKENS = 8192
_MAX_SCENES = 40  # About as many notes as fit in the context.
# The best of the models tried, at both noticing what is going on and writing about it. It is a
# large download, so without it the footage model looks and a small model writes.
_BEST_MODEL = "gemma4:latest"
_SMALL_WRITER_MODEL = "granite4.2:3b"

_LOOK_PROMPT = """This is a moment from a home film called "{film}". \
A friend can't see it and asks "what are they up to?"
Answer in one or two short sentences, at most 35 words. Say how many there are, whether they are \
on land, in the water or under it, how they are standing, lying or moving, where they are \
looking, and who is apart from or different from the rest. Then say what it looks like in human \
terms, such as a couple arguing or a boss on a stage.
Don't mention the picture, the light or the scenery."""

# Without examples on purpose: small models copy them into every story.
_VOICES = {
    "thoughtful": (
        "The person who was there tells it as 'I', in the past tense, like a page from a diary. "
        "They compare what they saw to how people behave, and end on something they understood."
    ),
    "tender": (
        "Someone speaks softly to one of them, as 'you', about something true: missing someone, "
        "growing up, being looked after. Simple words, no jokes, no grand statements."
    ),
    "funny": (
        "A friend with a straight face tells us what each of them is thinking, as if they took "
        "everything far too seriously. They have small, silly worries that match what they are "
        "seen doing, and one of them gets a very ordinary first name. The last line is the joke."
    ),
}

_STORY_PROMPT = """Write the narration for a short home film called "{film}".{description} \
These are the only clips, and they can go in any order:

{clips}

Voice: {voice}

idea: one sentence: who it is about, what they want, and what gets in the way.
beats: 4 to 6 parts in playing order. For each, choose the clips first, then write the one line \
said over them (5 to 16 words), then a name for the part of 2 to 4 ordinary words.
title: 2 to 6 words that make someone curious. Not the name of the film.

- Follow the same one or two characters from start to end. Someone in a new clip can be the same \
character.
- The first line makes us wonder something. Things get harder or odder. The last line pays it \
off with a small surprise or a feeling.
- Each line fits what is seen in its clips, but says what the pictures can't: a thought, a \
reason, a grudge, a hope. Don't describe the picture.
- Don't claim an action that isn't in the notes. The notes can be wrong about small things, so \
keep to what they agree on.
- Use at least {minimum} clips, each only once.
- Concrete, everyday words. Never say "clip", "camera", "footage" or "tank"."""


class FilmStoryError(RuntimeError):
    """Raised when no story can be made from the footage."""


def choose_models(client: OllamaClient) -> tuple[str, str]:
    """Return the models that look at the footage and write the story."""
    installed = client.installed_models()
    best = _BEST_MODEL if _BEST_MODEL in installed else None
    vision = get_setting("VIDEO_STORY_VISION_MODEL") or best or get_setting("OLLAMA_MODEL")
    writer = get_setting("VIDEO_STORY_MODEL") or best or _SMALL_WRITER_MODEL
    assert vision is not None  # OLLAMA_MODEL has a default.
    for model in (vision, writer):
        if model not in installed:
            raise FilmStoryError(
                f"Stories need the AI model {model}. Install it with: ollama pull {model}"
            )
    return vision, writer


class FilmStoryBeat(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    line: str = Field(min_length=1, max_length=300)
    scene_ids: list[str] = Field(min_length=1)


class FilmStory(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    idea: str = Field(min_length=1, max_length=500)
    voice: str
    beats: list[FilmStoryBeat] = Field(min_length=MIN_BEATS)


def write_film_stories(
    root: Path,
    scenes: list[VideoScene],
    *,
    film_name: str,
    description: str,
    client: ModelClient,
    vision_model: str,
    writer_model: str,
    on_progress: Callable[[int, int], None] | None = None,
) -> list[FilmStory]:
    """Return the usable drafts, thoughtful first. Raises FilmStoryError if there are none."""
    if len(scenes) < MIN_BEATS:
        raise FilmStoryError(f"A story needs at least {MIN_BEATS} scenes. Add more footage first.")
    if len(scenes) > _MAX_SCENES:
        step = len(scenes) / _MAX_SCENES
        scenes = [scenes[int(index * step)] for index in range(_MAX_SCENES)]
    notes = _look_at_scenes(root, scenes, film_name, client, vision_model, on_progress)
    stories = []
    problem: Exception | None = None
    for voice, instructions in _VOICES.items():
        try:
            draft = client.chat_json(
                writer_model,
                [
                    {
                        "role": "user",
                        "content": _story_prompt(film_name, description, notes, instructions),
                    }
                ],
                _story_schema(len(scenes)),
                options={"temperature": 0.8, "num_ctx": _CONTEXT_TOKENS, "num_predict": 900},
                think=False,
            )
            stories.append(_check_story(draft, voice, scenes))
        except (ModelClientError, ValidationError, KeyError, TypeError) as exc:
            problem = exc
    if not stories:
        raise FilmStoryError("The AI could not make a story from this footage.") from problem
    return stories


def _look_at_scenes(
    root: Path,
    scenes: list[VideoScene],
    film_name: str,
    client: ModelClient,
    model: str,
    on_progress: Callable[[int, int], None] | None,
) -> list[str]:
    """Say what is going on in each Scene, keeping the answers for next time."""
    path = root / NOTES_PATH
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = {}
    notes = []
    for index, scene in enumerate(scenes, start=1):
        if on_progress is not None:
            on_progress(index, len(scenes))
        frames = [scene.observations[0].frame_path, scene.observations[-1].frame_path]
        key = f"{model}|{film_name}|{scene.scene_id}|{scene.start_seconds}|{scene.end_seconds}"
        if key not in saved:
            try:
                moments = [
                    _describe_moment(root / frame, film_name, client, model) for frame in frames
                ]
            except ModelClientError:
                notes.append(f"Clip {index}: {scene.observations[0].description}")
                continue
            saved[key] = f"At the start: {moments[0]} At the end: {moments[1]}"
            write_json_atomic(path, saved)
        notes.append(f"Clip {index}: {scene.observations[0].description} {saved[key]}")
    return notes


def _describe_moment(frame: Path, film_name: str, client: ModelClient, model: str) -> str:
    image = base64.b64encode(frame.read_bytes()).decode("ascii")
    answer = client.chat_json(
        model,
        [{"role": "user", "content": _LOOK_PROMPT.format(film=film_name), "images": [image]}],
        {
            "type": "object",
            "properties": {"moment": {"type": "string"}},
            "required": ["moment"],
        },
        options={"temperature": 0.2, "num_ctx": 4096, "num_predict": 150},
        think=False,
    )
    return " ".join(str(answer["moment"]).split())


def _story_prompt(film_name: str, description: str, notes: list[str], voice: str) -> str:
    wish = f' The person making it says: "{description.strip()}".' if description.strip() else ""
    return _STORY_PROMPT.format(
        film=film_name,
        description=wish,
        clips="\n".join(notes),
        voice=voice,
        minimum=max(1, round(len(notes) * 0.7)),
    )


def _story_schema(scene_count: int) -> dict:
    text = {"type": "string"}
    beat = {
        "type": "object",
        "properties": {
            "clips": {
                "type": "array",
                "minItems": 1,
                "maxItems": max(3, scene_count // 3),
                "items": {"type": "integer", "enum": list(range(1, scene_count + 1))},
            },
            "line": text,
            "name": text,
        },
        "required": ["clips", "line", "name"],
    }
    return {
        "type": "object",
        "properties": {
            "idea": text,
            "beats": {"type": "array", "minItems": 4, "maxItems": 6, "items": beat},
            "title": text,
        },
        "required": ["idea", "beats", "title"],
    }


def _check_story(draft: dict, voice: str, scenes: list[VideoScene]) -> FilmStory:
    """Drop repeated and invented Scenes, and beats left with none."""
    used: set[int] = set()
    beats = []
    for beat in draft["beats"]:
        numbers = []
        for number in beat["clips"]:
            if number not in used and 1 <= number <= len(scenes):
                used.add(number)
                numbers.append(number)
        if numbers:
            beats.append(
                FilmStoryBeat(
                    name=beat["name"].strip(),
                    line=beat["line"].strip(),
                    scene_ids=[scenes[number - 1].scene_id for number in numbers],
                )
            )
    return FilmStory(
        title=draft["title"].strip(), idea=draft["idea"].strip(), voice=voice, beats=beats
    )
