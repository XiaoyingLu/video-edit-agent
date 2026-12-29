"""The AI director writes a story from the footage, and the app keeps it honest."""

from pathlib import Path

import pytest

from video_edit_agent.editing.ollama_client import ModelClientError
from video_edit_agent.film_story import FilmStoryError, StoryIdea, write_film_story
from video_edit_agent.understanding.schemas import FrameObservation, SceneDynamics, VideoScene


def _scenes(root: Path, count: int = 5) -> list[VideoScene]:
    scenes = []
    for index in range(1, count + 1):
        observations = []
        for moment in ("first", "middle", "last"):
            frame = f"frames/{index}-{moment}.jpg"
            (root / "frames").mkdir(exist_ok=True)
            (root / frame).write_bytes(f"{index} {moment}".encode())
            observations.append(
                FrameObservation(
                    timestamp_seconds=index, frame_path=frame, description=f"Penguin {index}."
                )
            )
        scenes.append(
            VideoScene(
                scene_id=f"scene-{index}",
                source_video_path="source/zoo.mp4",
                start_seconds=index * 10,
                end_seconds=index * 10 + 8,
                summary="A penguin.",
                story_function="establishing",
                dominant_mood="serene",
                observations=observations,
                dynamics=SceneDynamics(subject_motion="stationary", camera_motion="static"),
            )
        )
    return scenes


def _draft(title: str, *beats: list[int], why: list[int] | None = None) -> dict:
    return {
        "why": {"moments": why or [], "reason": "They look tired."},
        "idea": "A penguin wants a nap.",
        "beats": [
            {"moments": clips, "line": f"Line {number}.", "name": f"Beat {number}"}
            for number, clips in enumerate(beats, start=1)
        ],
        "title": title,
    }


class FakeModel:
    """Answers like Ollama: one note per picture, then the given drafts."""

    def __init__(self, drafts: list[dict]) -> None:
        self.drafts = list(drafts)
        self.pictures = 0
        self.blind = False
        self.prompts: list[str] = []
        # The answer to the request for names. Without one, that request fails.
        self.names: list[str] | None = None
        self.name_prompts: list[str] = []

    def chat_json(self, model, messages, schema, **_options) -> dict:
        message = messages[-1]
        assert _options["think"] is False
        if "images" in message:
            if self.blind:
                raise ModelClientError("no answer")
            self.pictures += 1
            return {"moment": f"Moment {self.pictures}."}
        if "names" in schema["properties"]:
            self.name_prompts.append(message["content"])
            if self.names is None:
                raise ModelClientError("no answer")
            return {"names": self.names}
        self.prompts.append(message["content"])
        return self.drafts.pop(0)


def _write(root: Path, model: FakeModel, **options):
    return write_film_story(
        root,
        options.pop("scenes", None) or _scenes(root),
        film_name="Penguins",
        description=options.pop("description", ""),
        client=model,
        vision_model="see",
        writer_model="write",
        **options,
    )


GOOD = [[1, 2], [3], [4, 5]]


def test_the_director_writes_one_story(tmp_path) -> None:
    story = _write(tmp_path, FakeModel([_draft("One", *GOOD)]))

    assert story.title == "One"
    assert [beat.scene_ids for beat in story.beats] == [
        ["scene-1", "scene-2"],
        ["scene-3"],
        ["scene-4", "scene-5"],
    ]
    assert story.beats[0].line == "Line 1."


def test_the_reason_points_only_to_scenes_in_the_story(tmp_path) -> None:
    draft = _draft("One", [1], [2], [4], why=[4, 3, 99, 4])

    story = _write(tmp_path, FakeModel([draft]))

    assert story.why == "They look tired."
    assert story.why_scene_ids == ["scene-4"]


def test_the_reason_doesnt_number_the_moments(tmp_path) -> None:
    draft = _draft("One", *GOOD)
    draft["why"]["reason"] = "I noticed them swimming (moments 2, 5, and 7) and napping (3)."

    assert _write(tmp_path, FakeModel([draft])).why == "I noticed them swimming and napping."


def test_repeated_and_invented_clips_are_removed_and_so_are_empty_beats(tmp_path) -> None:
    messy = _draft("Messy", [1, 1, 99], [2], [1], [3, 2])

    story = _write(tmp_path, FakeModel([messy]))

    assert [beat.scene_ids for beat in story.beats] == [["scene-1"], ["scene-2"], ["scene-3"]]
    assert [beat.name for beat in story.beats] == ["Beat 1", "Beat 2", "Beat 4"]


@pytest.mark.parametrize("name", [" }, { ", "Too few beats? The prompt says " * 5])
def test_a_beat_without_a_real_name_gets_a_plain_one(tmp_path, name) -> None:
    draft = _draft("One", *GOOD)
    draft["beats"][1]["name"] = name

    story = _write(tmp_path, FakeModel([draft]))

    assert [beat.name for beat in story.beats] == ["Beat 1", "Part 2", "Beat 3"]


def test_beats_are_named_after_the_scenes_they_ended_up_with(tmp_path) -> None:
    model = FakeModel([_draft("One", [1, 2], [2, 99], [3], [4, 5])])
    model.names = ["Two arrive", " A cold  swim ", "Nap time"]

    story = _write(tmp_path, model)

    assert [beat.name for beat in story.beats] == ["Two arrive", "A cold swim", "Nap time"]
    [prompt] = model.name_prompts
    parts = [line for line in prompt.splitlines() if line.startswith("Part ")]
    assert parts[1] == "Part 2: Penguin 3. At the start: Moment 5. At the end: Moment 6."
    assert len(parts) == 3


@pytest.mark.parametrize("names", [["One"], ["Same", "same", "Other"], ["A", "B", ", {"], None])
def test_a_story_keeps_its_own_names_if_the_new_ones_are_unusable(tmp_path, names) -> None:
    model = FakeModel([_draft("One", *GOOD)])
    model.names = names
    assert [b.name for b in _write(tmp_path, model).beats] == ["Beat 1", "Beat 2", "Beat 3"]


def test_an_unusable_story_is_tried_once_more(tmp_path) -> None:
    model = FakeModel([_draft("Empty", [99]), _draft("Two", *GOOD)])
    assert _write(tmp_path, model).title == "Two"

    model = FakeModel([_draft("Empty", [99])] * 2 + [_draft("Too late", *GOOD)])
    with pytest.raises(FilmStoryError, match="AI director could not find a story"):
        _write(tmp_path, model)


def test_asking_again_gives_a_different_story(tmp_path) -> None:
    told = StoryIdea(title="One", idea="A penguin wants a nap.")
    model = FakeModel([_draft("one ", *GOOD), _draft("Two", *GOOD)])

    story = _write(tmp_path, model, earlier=[told])

    assert story.title == "Two"
    assert "One: A penguin wants a nap." in model.prompts[0]


def test_the_director_is_given_the_notes_and_the_description(tmp_path) -> None:
    model = FakeModel([_draft("A", *GOOD)])

    _write(tmp_path, model, description="Make it about my grandmother")

    assert "Make it about my grandmother" in model.prompts[0]
    assert "Moment 1: Penguin 1. At the start: Moment 1. At the end: Moment 2." in model.prompts[0]


def test_beats_can_be_in_any_order(tmp_path) -> None:
    model = FakeModel([_draft("A", [4, 5], [1], [3, 2])])
    story = _write(tmp_path, model, description="A funny film about naps, in any order you like")
    assert [beat.name for beat in story.beats] == ["Beat 1", "Beat 2", "Beat 3"]
    assert "they can go in any order" in model.prompts[0]


@pytest.mark.parametrize(
    "description",
    [
        "Tell it in the order things happened",
        "Our day, in chronological order.",
        "The race from start to finish",
    ],
)
def test_the_description_can_ask_for_the_order_things_happened(tmp_path, description) -> None:
    # Moment 2 is in a beat with later ones, so it moves to the beat that it falls in.
    model = FakeModel([_draft("A", [4, 5, 2], [1], [3])])

    story = _write(tmp_path, model, description=description)

    assert [(beat.name, beat.scene_ids) for beat in story.beats] == [
        ("Beat 2", ["scene-1", "scene-2"]),
        ("Beat 3", ["scene-3"]),
        ("Beat 1", ["scene-4", "scene-5"]),
    ]
    assert "any order" not in model.prompts[0]


def test_footage_is_only_looked_at_once(tmp_path) -> None:
    first = FakeModel([_draft("A", *GOOD)])
    _write(tmp_path, first)
    second = FakeModel([_draft("B", *GOOD)])

    story = _write(tmp_path, second)

    assert (first.pictures, second.pictures) == (10, 0)
    assert "Moment 1." in second.prompts[0]
    assert story.title == "B"


def test_a_failed_look_falls_back_to_the_scene_description_and_is_tried_again(tmp_path) -> None:
    model = FakeModel([_draft("A", *GOOD), _draft("B", *GOOD)])
    model.blind = True
    _write(tmp_path, model)
    assert "Moment 1: Penguin 1.\nMoment 2: Penguin 2." in model.prompts[0]

    model.blind = False
    _write(tmp_path, model)
    assert model.pictures == 10


def test_too_few_scenes_is_explained_without_asking_the_model(tmp_path) -> None:
    model = FakeModel([])
    with pytest.raises(FilmStoryError, match="at least 3 Scenes"):
        write_film_story(
            tmp_path,
            _scenes(tmp_path, 2),
            film_name="Penguins",
            description="",
            client=model,
            vision_model="see",
            writer_model="write",
        )
    assert model.pictures == 0


def test_scenes_without_a_description_are_left_out(tmp_path) -> None:
    scenes = _scenes(tmp_path)
    scenes[1] = scenes[1].model_copy(update={"summary": "", "problem": "No answer."})
    model = FakeModel([_draft("One", [1], [2], [3, 4])])

    story = _write(tmp_path, model, scenes=scenes)

    assert [beat.scene_ids for beat in story.beats] == [
        ["scene-1"],
        ["scene-3"],
        ["scene-4", "scene-5"],
    ]
    assert model.pictures == 8


def test_too_few_described_scenes_is_an_error(tmp_path) -> None:
    scenes = [scene.model_copy(update={"problem": "No answer."}) for scene in _scenes(tmp_path)]

    with pytest.raises(FilmStoryError, match="at least 3 Scenes with a description"):
        _write(tmp_path, FakeModel([]), scenes=scenes)
