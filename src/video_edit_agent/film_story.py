"""The AI director: writes the story of a film from footage that has already been analyzed.

Scene descriptions say what is there, which makes dull stories. So the director first looks at
each Scene again for what is going on between the people or animals in it. It then writes the one
story it thinks is best. The app checks which Scenes the story uses.
"""

from __future__ import annotations

import base64
import json
import re
from collections.abc import Callable, Collection, Sequence
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError

from .atomic_io import write_json_atomic
from .config import get_setting
from .editing.ollama_client import ModelClient, ModelClientError, OllamaClient, is_installed
from .film_pace import asks_for_filming_order
from .understanding.schemas import VideoScene

NOTES_PATH = Path(".video-agent") / "story-notes.json"
MIN_BEATS = 3
_CONTEXT_TOKENS = 8192
_MAX_SCENES = 40  # About as many notes as fit in the context.
# The best of the models tried, at both noticing what is going on and writing about it. It is a
# large download, so without it the footage model looks and a small model writes.
BEST_MODEL = "gemma4:latest"
SMALL_WRITER_MODEL = "granite4.2:3b"

_LOOK_PROMPT = """This is a moment from a home film called "{film}". \
A friend can't see it and asks "what are they up to?"
Answer in one or two short sentences, at most 35 words. Say how many there are, whether they are \
on land, in the water or under it, how they are standing, lying or moving, where they are \
looking, and who is apart from or different from the rest. Then say what it looks like in human \
terms, such as a couple arguing or a boss on a stage.
Don't mention the picture, the light or the scenery."""

# Without examples on purpose: small models copy them into every story.
_STORY_PROMPT = """You are the director of a short home film called "{film}". Find the one best \
story in it and write its narration.{description} These are the only \
moments in it, {order}:

{moments}

idea: one sentence of at most 25 words: who it is about, what they want, and what gets in the way.
beats: 4 to 6 parts in playing order, which together use at least {minimum} of the moments. For \
each, choose the moments first, then write the one line said over them (5 to 16 words), then a \
name for the part of 2 to 4 ordinary words.
why: list the 1 to 3 moments that gave you the story. For the reason, tell the person who filmed \
them why you chose it, in one or two plain sentences of at most 35 words. Start with "I noticed" \
and what someone in them does, in words and without numbers.
title: 2 to 6 words that make someone curious. Not the name of the film.

- {mood}
- Tell the whole film in one voice.
- Follow the same one or two characters from start to end. Someone in a new moment can be the same \
character.
- The first line makes us wonder something. Things get harder or odder. The last line pays it \
off with a small surprise or a feeling.
- Each line fits what is seen in its moments, but says what the pictures can't: a thought, a \
reason, a grudge, a hope. Don't describe the picture.
- Don't claim an action that isn't in the notes. The notes can be wrong about small things, so \
keep to what they agree on.
- Use each moment only once.
- Concrete, everyday words. Never say "clip", "camera", "footage" or "tank".{earlier}"""

_NAME_PROMPT = """A short home film called "{film}" has {count} parts. This is what is seen in each:

{parts}

Give each part a name, as on a chapter list: 2 to 4 ordinary words with spaces between them, that \
say what is seen in that part and not in the others. No two names are the same."""

# Models like to point at moments by number, which means nothing to the person reading.
_NUMBERED = re.compile(r"\s*\((?:moments? )?\d+(?:(?:, and |, | and )\d+)*\)", re.IGNORECASE)

_ATTEMPTS = 2
_LONGEST_NAME = 60


class FilmStoryError(RuntimeError):
    """Raised when the AI director can't make a story from the footage."""


class ModelMissingError(FilmStoryError):
    """Raised when the AI director needs a model that isn't downloaded."""


def director_models(installed: Collection[str]) -> tuple[str, str]:
    """Return the models that should look at the footage and write the story.

    That depends on what is installed, because the best one is optional.
    """
    best = BEST_MODEL if BEST_MODEL in installed else None
    vision = get_setting("VIDEO_STORY_VISION_MODEL") or best or get_setting("OLLAMA_MODEL")
    writer = get_setting("VIDEO_STORY_MODEL") or best or SMALL_WRITER_MODEL
    assert vision is not None  # OLLAMA_MODEL has a default.
    return vision, writer


def choose_models(client: OllamaClient) -> tuple[str, str]:
    """Return the models that look at the footage and write the story."""
    installed = client.installed_models()
    vision, writer = director_models(installed)
    for model in (vision, writer):
        if not is_installed(model, installed):
            raise ModelMissingError(
                f"The AI director needs the model {model}, which isn't downloaded yet."
            )
    return vision, writer


class FilmStoryBeat(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    line: str = Field(min_length=1, max_length=300)
    scene_ids: list[str] = Field(min_length=1)


class StoryIdea(BaseModel):
    """What a story is about, without its beats."""

    title: str = Field(min_length=1, max_length=120)
    idea: str = Field(max_length=500)

    def is_same_as(self, other: StoryIdea) -> bool:
        return self._words() == other._words()

    def _words(self) -> list[str]:
        return f"{self.title} {self.idea}".casefold().split()


class FilmStory(StoryIdea):
    idea: str = Field(min_length=1, max_length=500)
    # Why the director chose it, and the Scenes that this is about.
    why: str = Field(min_length=1, max_length=600)
    why_scene_ids: list[str]
    beats: list[FilmStoryBeat] = Field(min_length=MIN_BEATS)


def write_film_story(
    root: Path,
    scenes: list[VideoScene],
    *,
    film_name: str,
    description: str,
    client: ModelClient,
    vision_model: str,
    writer_model: str,
    earlier: Sequence[StoryIdea] = (),
    on_progress: Callable[[int, int], None] | None = None,
) -> FilmStory:
    """Return the director's story, different from the earlier ones.

    on_progress is called before each request for the story too, so that it can stop the work.
    Raises FilmStoryError if there is none.
    """
    if len(scenes) < MIN_BEATS:
        raise FilmStoryError(
            f"The AI director needs at least {MIN_BEATS} Scenes for a story. "
            "Add more footage first."
        )
    scenes = [scene for scene in scenes if scene.problem is None]
    if len(scenes) < MIN_BEATS:
        raise FilmStoryError(
            f"The AI director needs at least {MIN_BEATS} Scenes with a description. "
            "Try describing the others again, or add more footage."
        )
    if len(scenes) > _MAX_SCENES:
        step = len(scenes) / _MAX_SCENES
        scenes = [scenes[int(index * step)] for index in range(_MAX_SCENES)]
    notes = look_at_scenes(root, scenes, film_name, client, vision_model, on_progress)
    prompt = _story_prompt(film_name, description, notes, earlier)
    problem: Exception | None = None
    repeated = False
    for _attempt in range(_ATTEMPTS):
        if on_progress is not None:
            on_progress(len(scenes), len(scenes))
        try:
            answer = client.chat_json(
                writer_model,
                [{"role": "user", "content": prompt}],
                _story_schema(len(scenes)),
                options={"temperature": 0.8, "num_ctx": _CONTEXT_TOKENS, "num_predict": 1100},
                think=False,
            )
            story = _check_story(answer, scenes)
            if asks_for_filming_order(description):
                story = _in_filming_order(story, scenes)
        except (ModelClientError, ValidationError, KeyError, TypeError) as exc:
            problem, repeated = exc, False
            continue
        repeated = any(story.is_same_as(idea) for idea in earlier)
        if not repeated:
            if on_progress is not None:
                on_progress(len(scenes), len(scenes))
            seen = {scene.scene_id: note for scene, note in zip(scenes, notes, strict=True)}
            return _name_beats(story, seen, film_name, client, writer_model)
    raise FilmStoryError(
        "The AI director could not find a different story in this footage."
        if repeated
        else "The AI director could not find a story in this footage."
    ) from problem


def look_at_scenes(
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
                notes.append(f"Moment {index}: {scene.observations[0].description}")
                continue
            saved[key] = f"At the start: {moments[0]} At the end: {moments[1]}"
            write_json_atomic(path, saved)
        notes.append(f"Moment {index}: {scene.observations[0].description} {saved[key]}")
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


def _story_prompt(
    film_name: str, description: str, notes: list[str], earlier: Sequence[StoryIdea]
) -> str:
    wish = " ".join(description.split())
    told = "".join(f"\n{story.title}: {story.idea}" for story in earlier)
    return _STORY_PROMPT.format(
        film=film_name,
        description=f' The person who made it asks for this: "{wish}".' if wish else "",
        mood=(
            "What they ask for comes first, even if you notice something else: the idea, the title "
            f'and every line must show this, in the mood they ask for: "{wish}".'
            if wish
            else "Choose the mood that suits what is seen best."
        ),
        order=(
            "in the order they happened. The beats must keep that order"
            if asks_for_filming_order(description)
            else "and they can go in any order"
        ),
        moments="\n".join(notes),
        minimum=max(1, round(len(notes) * 0.7)),
        earlier=(
            "\n\nThey have already heard these stories. Tell another one, about something else "
            f"that happens or someone else in it, with a new title:{told}"
            if earlier
            else ""
        ),
    )


def _story_schema(scene_count: int) -> dict:
    text = {"type": "string"}
    moment = {"type": "integer", "enum": list(range(1, scene_count + 1))}
    beat = {
        "type": "object",
        "properties": {
            "moments": {
                "type": "array",
                "minItems": 1,
                "maxItems": max(3, scene_count // 3),
                "items": moment,
            },
            "line": text,
            "name": text,
        },
        "required": ["moments", "line", "name"],
    }
    return {
        "type": "object",
        "properties": {
            "idea": text,
            "beats": {"type": "array", "minItems": 4, "maxItems": 6, "items": beat},
            "why": {
                "type": "object",
                "properties": {
                    "moments": {"type": "array", "minItems": 1, "maxItems": 3, "items": moment},
                    "reason": text,
                },
                "required": ["moments", "reason"],
            },
            "title": text,
        },
        "required": ["idea", "beats", "why", "title"],
    }


def _check_story(draft: dict, scenes: list[VideoScene]) -> FilmStory:
    """Drop repeated and invented Scenes, and beats left with none."""
    used: set[int] = set()
    beats = []
    for beat in draft["beats"]:
        numbers = []
        for number in beat["moments"]:
            if number not in used and 1 <= number <= len(scenes):
                used.add(number)
                numbers.append(number)
        if numbers:
            name = beat["name"].strip()
            if not _is_name(name):
                name = f"Part {len(beats) + 1}"
            beats.append(
                FilmStoryBeat(
                    name=name,
                    line=beat["line"].strip(),
                    scene_ids=[scenes[number - 1].scene_id for number in numbers],
                )
            )
    reasons = [number for number in dict.fromkeys(draft["why"]["moments"]) if number in used]
    return FilmStory(
        title=draft["title"].strip(),
        idea=draft["idea"].strip(),
        why=_NUMBERED.sub("", draft["why"]["reason"]).strip(),
        why_scene_ids=[scenes[number - 1].scene_id for number in reasons],
        beats=beats,
    )


def _is_name(text: str) -> bool:
    """Small models sometimes answer with punctuation, or with their thoughts."""
    return len(text) <= _LONGEST_NAME and any(letter.isalnum() for letter in text)


def _name_beats(
    story: FilmStory, seen: dict[str, str], film_name: str, client: ModelClient, model: str
) -> FilmStory:
    """Name each beat after what is in its Scenes, which are only certain now."""
    parts = [
        f"Part {number}: "
        + " ".join(seen[scene_id].partition(": ")[2] for scene_id in beat.scene_ids)
        for number, beat in enumerate(story.beats, start=1)
    ]
    count = len(parts)
    names = {"type": "array", "minItems": count, "maxItems": count, "items": {"type": "string"}}
    prompt = _NAME_PROMPT.format(film=film_name, count=count, parts="\n".join(parts))
    try:
        answer = client.chat_json(
            model,
            [{"role": "user", "content": prompt}],
            {"type": "object", "properties": {"names": names}, "required": ["names"]},
            options={"temperature": 0.2, "num_ctx": _CONTEXT_TOKENS, "num_predict": 150},
            think=False,
        )
        given = [" ".join(str(name).split()) for name in answer["names"]]
    except (ModelClientError, KeyError, TypeError):
        return story  # The names that came with the story will do.
    usable = len(given) == count == len({name.casefold() for name in given}) and all(
        _is_name(name) for name in given
    )
    if not usable:
        return story
    beats = [
        beat.model_copy(update={"name": name})
        for beat, name in zip(story.beats, given, strict=True)
    ]
    return story.model_copy(update={"beats": beats})


def _in_filming_order(story: FilmStory, scenes: list[VideoScene]) -> FilmStory:
    """Put the beats in the order things happened.

    A Scene filmed during another beat moves there. Beats keep a Scene of their own if they can.
    """
    filmed = {scene.scene_id: index for index, scene in enumerate(scenes)}

    def middle(beat: FilmStoryBeat) -> int:
        places = sorted(filmed[scene_id] for scene_id in beat.scene_ids)
        return places[len(places) // 2]

    beats = sorted(story.beats, key=middle)
    beat_of = {scene_id: index for index, beat in enumerate(beats) for scene_id in beat.scene_ids}
    in_order = sorted(beat_of, key=filmed.__getitem__)

    def worth(run: list[str]) -> tuple[int, int]:
        return len({beat_of[scene_id] for scene_id in run}), len(run)

    # Some Scenes stay in their beat: a run whose beats never go back, with the most beats.
    runs: list[list[str]] = []
    for scene_id in in_order:
        longer = [[*run, scene_id] for run in runs if beat_of[run[-1]] <= beat_of[scene_id]]
        runs.append(max(longer, key=worth, default=[scene_id]))
    staying = set(max(runs, key=worth))
    scene_ids: list[list[str]] = [[] for _ in beats]
    current = min(beat_of[scene_id] for scene_id in staying)
    for scene_id in in_order:
        if scene_id in staying:
            current = beat_of[scene_id]
        scene_ids[current].append(scene_id)
    kept = [
        beat.model_copy(update={"scene_ids": ids})
        for beat, ids in zip(beats, scene_ids, strict=True)
        if ids
    ]
    return FilmStory.model_validate({**story.model_dump(), "beats": [b.model_dump() for b in kept]})
