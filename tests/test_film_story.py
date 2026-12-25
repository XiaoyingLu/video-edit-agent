"""The AI writes stories from the footage, and the app keeps them honest."""

from pathlib import Path

import pytest

from video_edit_agent.editing.ollama_client import ModelClientError
from video_edit_agent.film_story import FilmStoryError, write_film_stories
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


def _draft(title: str, *beats: list[int]) -> dict:
    return {
        "idea": "A penguin wants a nap.",
        "beats": [
            {"clips": clips, "line": f"Line {number}.", "name": f"Beat {number}"}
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

    def chat_json(self, model, messages, schema, **_options) -> dict:
        message = messages[-1]
        assert _options["think"] is False
        if "images" in message:
            if self.blind:
                raise ModelClientError("no answer")
            self.pictures += 1
            return {"moment": f"Moment {self.pictures}."}
        self.prompts.append(message["content"])
        return self.drafts.pop(0)


def _write(root: Path, model: FakeModel, **options):
    return write_film_stories(
        root,
        _scenes(root),
        film_name="Penguins",
        description=options.pop("description", ""),
        client=model,
        vision_model="see",
        writer_model="write",
        **options,
    )


GOOD = [[1, 2], [3], [4, 5]]


def test_three_stories_are_written_with_the_thoughtful_one_first(tmp_path) -> None:
    model = FakeModel([_draft("One", *GOOD), _draft("Two", *GOOD), _draft("Three", *GOOD)])

    stories = _write(tmp_path, model)

    assert [(story.title, story.voice) for story in stories] == [
        ("One", "thoughtful"),
        ("Two", "tender"),
        ("Three", "funny"),
    ]
    assert [beat.scene_ids for beat in stories[0].beats] == [
        ["scene-1", "scene-2"],
        ["scene-3"],
        ["scene-4", "scene-5"],
    ]
    assert stories[0].beats[0].line == "Line 1."


def test_repeated_and_invented_clips_are_removed_and_so_are_empty_beats(tmp_path) -> None:
    messy = _draft("Messy", [1, 1, 99], [2], [1], [3, 2])
    model = FakeModel([messy, _draft("Two", *GOOD), _draft("Three", *GOOD)])

    story = _write(tmp_path, model)[0]

    assert [beat.scene_ids for beat in story.beats] == [["scene-1"], ["scene-2"], ["scene-3"]]
    assert [beat.name for beat in story.beats] == ["Beat 1", "Beat 2", "Beat 4"]


def test_an_unusable_draft_is_left_out(tmp_path) -> None:
    model = FakeModel([_draft("Empty", [99]), _draft("Two", *GOOD), _draft("Three", *GOOD)])

    assert [story.title for story in _write(tmp_path, model)] == ["Two", "Three"]


def test_no_usable_draft_is_an_error(tmp_path) -> None:
    with pytest.raises(FilmStoryError, match="could not make a story"):
        _write(tmp_path, FakeModel([_draft("Empty", [99])] * 3))


def test_the_writer_is_given_the_notes_and_the_description(tmp_path) -> None:
    model = FakeModel([_draft(name, *GOOD) for name in "ABC"])

    _write(tmp_path, model, description="Make it about my grandmother")

    assert "Make it about my grandmother" in model.prompts[0]
    assert "Clip 1: Penguin 1. At the start: Moment 1. At the end: Moment 2." in model.prompts[0]


def test_footage_is_only_looked_at_once(tmp_path) -> None:
    first = FakeModel([_draft(name, *GOOD) for name in "ABC"])
    _write(tmp_path, first)
    second = FakeModel([_draft(name, *GOOD) for name in "DEF"])

    stories = _write(tmp_path, second)

    assert (first.pictures, second.pictures) == (10, 0)
    assert "Moment 1." in second.prompts[0]
    assert stories[0].title == "D"


def test_a_failed_look_falls_back_to_the_scene_description_and_is_tried_again(tmp_path) -> None:
    model = FakeModel([_draft(name, *GOOD) for name in "ABCDEF"])
    model.blind = True
    _write(tmp_path, model)
    assert "Clip 1: Penguin 1.\nClip 2: Penguin 2." in model.prompts[0]

    model.blind = False
    _write(tmp_path, model)
    assert model.pictures == 10


def test_too_few_scenes_is_explained_without_asking_the_model(tmp_path) -> None:
    model = FakeModel([])
    with pytest.raises(FilmStoryError, match="at least 3 scenes"):
        write_film_stories(
            tmp_path,
            _scenes(tmp_path, 2),
            film_name="Penguins",
            description="",
            client=model,
            vision_model="see",
            writer_model="write",
        )
    assert model.pictures == 0
