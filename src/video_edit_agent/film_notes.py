"""The AI director follows a note, such as "make the ending calmer".

Models that are asked for the whole changed film mostly copy the one they get. So the director
only lists the changes that the note asks for and picks the Scenes they are about. The rules in
film_changes.py then make them. Issue #278 has the notes that this was tried with.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import get_args

from pydantic import BaseModel, Field, ValidationError

from .config import get_setting
from .editing.ollama_client import ModelClient, ModelClientError, OllamaClient, is_installed
from .film_changes import ABOUT_FOOTAGE, Change, ChangedFilm, ChangeKind
from .film_story import BEST_MODEL, FilmStoryError, ModelMissingError, look_at_scenes
from .understanding.schemas import VideoScene

# How many Scenes the model reads at a time. With more, it loses track of them.
_GROUP = 10
_ATTEMPTS = 2
_CONTEXT_TOKENS = 8192

_READ_PROMPT = """A person watches the short film they made and gives the editor a note. Write \
down what the note asks for, as a list of changes. Usually it is one change.

The film "{film}" has these parts:
{parts}

do: the kind of change:
- "show more": more of something, or put something in
- "show less": less of something
- "leave out": remove something completely
- "show only": nothing but something
- "begin with": the film should begin with something
- "end with": the film should end with something
- "move part": change the order of the parts
- "join parts": make two or more parts into one
- "slower": slower, calmer, longer shots
- "faster": faster, livelier, shorter shots
- "shorter film": the whole film should take less time
- "longer film": the whole film should take more time
- "new words": change the written words of the film, which are its title, the names of the parts \
and their lines, or the mood of these words
- "other": anything else, such as music, sound, voices, colors, effects or text on the picture
what: the thing to see, in a few words as the note says it, such as "the cake". Empty if the note \
isn't about something to see.
parts: the numbers of the parts it is about. The beginning is part 1, the ending is part {last}. \
Empty for the whole film.
after: only for "move part": the number of the part that it should come after, or 0 for the start \
of the film.

Examples from another film, which has 6 parts:
"more cake and less dancing" -> show more "the cake"; show less "dancing"
"finish on the kiss" -> end with "the kiss"
"get rid of the car park" -> leave out "the car park"
"the start is boring, speed it up" -> faster, parts [1]
"add my grandma" -> show more "grandma"
"part 5 should come first" -> move part, parts [5], after 0
"I want a voice telling the story" -> other
"make the text more romantic" -> new words
"30 seconds is enough" -> shorter film

The note: "{note}\""""

_PICK_PROMPT = """These are moments from a home film called "{film}":

{moments}

Which of these moments show {what}? Give only the numbers of moments where it can clearly be seen, \
and an empty list if there are none."""

_CHECK_PROMPT = """These are moments from a home film called "{film}":

{moments}

Someone asks for "{what}". For each moment, answer "yes" if the text says that this can be seen \
in it, or "no" if the text doesn't mention it."""

_WORDS_PROMPT = """You are the director of a short home film called "{film}". Its title is \
"{title}", and this is its idea: "{idea}". A line is said over each of its parts:

{parts}

The person who made the film gave you this note: "{note}"

Write the name and the line of {which}, in this order.
{rules}
- A name is 2 to 4 ordinary words. A line is one sentence of 5 to 16 words, in the voice of the \
other lines. It fits what is seen, but says what the pictures can't.
- Never say "clip", "camera" or "footage"."""


class PartWords(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    line: str = Field(max_length=300)


class NotePlan(BaseModel):
    """What the director made of a note, to be done to the film once a page opens it."""

    note: str
    changes: list[Change]
    # For the parts that need words, in playing order.
    words: list[PartWords] = Field(default_factory=list)
    # Only if the note is about the words of the whole film.
    title: str | None = Field(default=None, max_length=120)
    idea: str | None = Field(default=None, max_length=500)


def choose_note_models(client: OllamaClient) -> tuple[str, str]:
    """Return the models that look at the footage and follow a note.

    Smaller ones understand only about six in ten notes, and then change the wrong thing.
    """
    installed = client.installed_models()
    vision = get_setting("VIDEO_STORY_VISION_MODEL") or BEST_MODEL
    writer = get_setting("VIDEO_STORY_MODEL") or BEST_MODEL
    for model in (vision, writer):
        if not is_installed(model, installed):
            raise ModelMissingError(
                f"To follow notes, the AI director needs the model {model}, which isn't "
                "downloaded yet. Smaller ones often misunderstand them."
            )
    return vision, writer


def plan_note(
    note: str,
    story: dict,
    root: Path,
    scenes: list[VideoScene],
    *,
    film_name: str,
    client: ModelClient,
    vision_model: str,
    writer_model: str,
    try_out: Callable[[NotePlan], ChangedFilm],
    on_progress: Callable[[int, int], None],
) -> NotePlan:
    """Return what to change in a film for a note.

    try_out makes the changes to a copy of the film. on_progress is called before each request,
    so that it can stop the work. Raises FilmStoryError if the director's answers can't be used.
    """
    scenes = [scene for scene in scenes if scene.problem is None]
    director = _Director(film_name, client, writer_model, lambda: on_progress(0, 0))
    plan = NotePlan(note=note, changes=director.read(note, story))
    about = [change for change in plan.changes if change.do in ABOUT_FOOTAGE]
    if about:
        seen = look_at_scenes(root, scenes, film_name, client, vision_model, on_progress)
        for change in about:
            if change.what.strip():
                numbers = director.pick(change.what, seen)
                change.scene_ids = [scenes[number - 1].scene_id for number in numbers]
    changed = try_out(plan)
    if any(part.needs_words for part in changed.parts):
        seen_in = {scene.scene_id: scene.observations[0].description for scene in scenes}
        director.write_words(plan, story, changed, seen_in)
    return plan


class _Director:
    """Asks the model one small question at a time."""

    def __init__(self, film: str, client: ModelClient, model: str, pause: Callable[[], None]):
        self._film, self._client, self._model, self._pause = film, client, model, pause

    def _ask(self, prompt: str, answer: dict, tokens: int, temperature: float = 0.1) -> dict:
        self._pause()
        return self._client.chat_json(
            self._model,
            [{"role": "user", "content": prompt}],
            {"type": "object", "properties": answer, "required": list(answer)},
            options={
                "temperature": temperature,
                "num_ctx": _CONTEXT_TOKENS,
                "num_predict": tokens,
            },
            think=False,
        )

    def read(self, note: str, story: dict) -> list[Change]:
        """Return the changes that a note asks for."""
        count = len(story["beats"])
        parts = "\n".join(
            f'Part {number}, "{beat["name"]}": {beat["line"]}'
            for number, beat in enumerate(story["beats"], start=1)
        )
        change = {
            "do": {"type": "string", "enum": list(get_args(ChangeKind))},
            "what": {"type": "string"},
            "parts": {
                "type": "array",
                "maxItems": count,
                "items": {"type": "integer", "enum": list(range(1, count + 1))},
            },
            "after": {"type": "integer", "enum": list(range(count + 1))},
        }
        items = {"type": "object", "properties": change, "required": list(change)}
        prompt = _READ_PROMPT.format(film=self._film, parts=parts, last=count, note=note)
        problem: Exception | None = None
        for _attempt in range(_ATTEMPTS):
            try:
                answer = self._ask(
                    prompt,
                    {"changes": {"type": "array", "minItems": 1, "maxItems": 3, "items": items}},
                    300,
                )
                changes = [Change.model_validate(item) for item in answer["changes"][:3]]
            except (ModelClientError, ValidationError, KeyError, TypeError) as exc:
                problem = exc
                continue
            for item in changes:
                item.scene_ids = []
                item.parts = [n for n in dict.fromkeys(item.parts) if 1 <= n <= count]
            if changes:
                return changes
        raise FilmStoryError(
            "The AI director could not make sense of this note. Try other words."
        ) from problem

    def pick(self, what: str, seen: list[str]) -> list[int]:
        """Return the numbers of the moments that show something."""
        found: list[int] = []
        for start in range(0, len(seen), _GROUP):
            moments = seen[start : start + _GROUP]
            numbers = list(range(start + 1, start + len(moments) + 1))
            words = {"film": self._film, "moments": "\n".join(moments), "what": what}
            picked = {
                "type": "array",
                "maxItems": len(numbers),
                "items": {"type": "integer", "enum": numbers},
            }
            try:
                answer = self._ask(_PICK_PROMPT.format(**words), {"moments": picked}, 80)
                some = [number for number in numbers if number in answer["moments"]]
                # Picking most of them can mean that the model didn't tell them apart.
                if len(some) > 1 and len(some) * 2 > len(numbers):
                    yes_or_no = {"type": "string", "enum": ["yes", "no"]}
                    answer = self._ask(
                        _CHECK_PROMPT.format(**words),
                        {str(number): yes_or_no for number in numbers},
                        200,
                        0,
                    )
                    some = [number for number in some if answer.get(str(number)) == "yes"]
            except (ModelClientError, KeyError, TypeError) as exc:
                raise FilmStoryError(
                    "The AI director could not find out which Scenes your note is about. Try again."
                ) from exc
            found += some
        return found

    def write_words(
        self, plan: NotePlan, story: dict, changed: ChangedFilm, seen_in: dict[str, str]
    ) -> None:
        """Give words to the parts that need them, and to the film if the note is about these."""
        wanted = [number for number, part in enumerate(changed.parts, 1) if part.needs_words]
        rewords = [change for change in plan.changes if change.do == "new words"]
        whole_film = any(not change.parts for change in rewords)
        parts = "\n".join(
            f'Part {number}, "{part.name}": "{part.line}" Seen in it: '
            + " ".join(seen_in.get(scene_id, "") for scene_id in part.scene_ids[:4])
            for number, part in enumerate(changed.parts, 1)
        )
        text = {"type": "string"}
        item = {
            "type": "object",
            "properties": {"name": text, "line": text},
            "required": ["name", "line"],
        }
        many = {"minItems": len(wanted), "maxItems": len(wanted)}
        answer_format: dict = {"parts": {"type": "array", **many, "items": item}}
        if whole_film:
            answer_format |= {"title": text, "idea": text}
        prompt = _WORDS_PROMPT.format(
            film=self._film,
            title=story["title"],
            idea=story["idea"],
            parts=parts,
            note=plan.note,
            which=("part " if len(wanted) == 1 else "parts ")
            + ", ".join(map(str, wanted))
            + (", and the title and the idea of the film" if whole_film else ""),
            rules=(
                "- Change only the words that the note asks to change, and repeat all others "
                "exactly as they are."
                if rewords
                else "- These parts are new, so give them words of their own that fit between the "
                "others. Don't repeat a name or a line from above."
            ),
        )
        problem: Exception | None = None
        for _attempt in range(_ATTEMPTS):
            try:
                answer = self._ask(prompt, answer_format, 900, 0.6)
                words = [
                    PartWords(
                        name=" ".join(str(part["name"]).split()),
                        line=" ".join(str(part["line"]).split()),
                    )
                    for part in answer["parts"]
                ]
                if len(words) != len(wanted):
                    raise ValueError("The number of parts is wrong")
                if not rewords:
                    for given_words, number in zip(words, wanted, strict=True):
                        # The person's own words say best what is in it.
                        if changed.parts[number - 1].is_new:
                            given_words.name = changed.parts[number - 1].name
                if not rewords and any(
                    new.line == part.line
                    for new in words
                    for part in changed.parts
                    if not part.needs_words
                ):
                    raise ValueError("A new part has the words of another one")
                title = " ".join(str(answer["title"]).split()) if whole_film else ""
                idea = " ".join(str(answer["idea"]).split()) if whole_film else ""
                given = NotePlan(note="", changes=[], title=title or None, idea=idea or None)
            except (ModelClientError, ValueError, KeyError, TypeError) as exc:
                problem = exc
                continue
            plan.words, plan.title, plan.idea = words, given.title, given.idea
            return
        if rewords:
            raise FilmStoryError(
                "The AI director could not write new words. Try again."
            ) from problem
        # A new part has a name from the note, and can go without a line.
        plan.words = [
            PartWords(name=part.name, line=part.line) for part in changed.parts if part.needs_words
        ]
