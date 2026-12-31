"""The AI director makes the first film by itself, once the footage has been analyzed."""

from __future__ import annotations

import json
import shutil
import signal
import subprocess
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from fake_ollama import FakeOllama
from fastapi.testclient import TestClient
from test_web_jobs import PROJECTS, Editor, wait_until
from test_web_scene_descriptions import ANSWER, Trip

from video_edit_agent import web_api


def _answer(*moments: int) -> str:
    """Answer every question, and with a story whose beats have one of these Scenes each."""
    beats = [{"moments": [n], "line": f"Line {n}.", "name": f"Part {n}"} for n in moments]
    why = {"moments": [moments[0]], "reason": "It yawns."}
    story = {"idea": "A nap.", "beats": beats, "why": why, "title": "Nap time"}
    return json.dumps({**ANSWER, "moment": "Asleep.", **story})


# The director can't use this.
NO_STORY = json.dumps({**ANSWER, "moment": "Asleep."})
A_STORY = _answer(3, 1, 4)


def _video(folder: Path, *colors: str) -> Path:
    """Make a video with one Scene of two seconds for each color."""
    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        pytest.skip("FFmpeg and ffprobe are required to analyze videos")
    video = folder / f"{'-'.join(colors)}.mp4"
    command = ["ffmpeg", "-v", "error"]
    for color in colors:
        command += ["-f", "lavfi", "-i", f"color={color}:size=320x180:rate=30:duration=2"]
    command += ["-filter_complex", f"concat=n={len(colors)}[v]", "-map", "[v]"]
    subprocess.run([*command, "-pix_fmt", "yuv420p", str(video)], check=True)
    return video


class FirstDraft(Trip):
    """A project with one video of four Scenes."""

    def make(self) -> dict:
        """Analyze the footage, and return the project once its first draft has ended."""
        assert self.analyze()["analysis_status"] == "completed"
        return self.ended()

    def ended(self) -> dict:
        wait_until(lambda: self.client.get(self.url).json().get("story_status") != "running", 20)
        return self.client.get(self.url).json()

    def edit(self) -> dict:
        return self.client.get(f"{self.url}/edit").json()

    def stories(self) -> dict:
        return self.client.get(f"{self.url}/stories").json()

    def describe(self, brief: str) -> None:
        assert self.client.patch(self.url, json={"brief": brief}).status_code == 200

    def in_film(self) -> list[int]:
        """Return the number of the Scene that each Clip in the film shows."""
        numbers = [scene["scene_id"] for scene in self.found()["scenes"]]
        clips = [clip for clip in self.edit()["clips"] if clip["included"]]
        return [numbers.index(clip["scene_id"]) + 1 for clip in clips]

    def story_prompts(self) -> list[str]:
        prompts = [request["messages"][0]["content"] for request in self.questions()]
        return [prompt for prompt in prompts if "You are the director" in prompt]

    def wait_for_story_prompt(self) -> None:
        wait_until(lambda: bool(self.story_prompts()), 20)


@pytest.fixture
def new_project(tmp_path: Path, monkeypatch) -> Iterator[Callable[..., FirstDraft]]:
    monkeypatch.setattr(web_api, "PROJECTS_DIR", tmp_path / "projects")
    monkeypatch.setenv("VISION_PROVIDER", "ollama")
    monkeypatch.setenv("OLLAMA_MIN_MEMORY_GB", "0.01")
    monkeypatch.delenv("OLLAMA_MODEL", raising=False)
    with FakeOllama() as ollama, TestClient(web_api.app, base_url="http://localhost") as client:
        monkeypatch.setenv("OLLAMA_BASE_URL", ollama.url)
        ollama.answer = A_STORY

        def make(*colors: str) -> FirstDraft:
            video = _video(tmp_path, *colors)
            project = FirstDraft(client, ollama, tmp_path, tmp_path / "projects")
            project.add_file(video.name, video.read_bytes())
            return project

        yield make


@pytest.fixture
def film(new_project) -> FirstDraft:
    return new_project("red", "blue", "green", "white")


def test_the_first_film_is_cut_from_the_directors_story(film) -> None:
    film.describe("A sleepy film")
    assert film.make()["story_status"] == "ready"

    edit = film.edit()
    assert (edit["story"]["title"], film.in_film()) == ("Nap time", [3, 1, 4])
    assert [clip.get("beat") for clip in edit["clips"]] == [0, 1, 2, None]
    assert edit["previous"] is None
    assert len(film.story_prompts()) == 1  # One story.
    assert "A sleepy film" in film.story_prompts()[0]


def test_without_a_description_the_story_comes_from_the_footage(film) -> None:
    film.make()
    assert film.edit()["story"]["title"] == "Nap time"
    assert "asks for this" not in film.story_prompts()[0]


def test_the_page_never_sees_a_finished_analysis_without_a_draft_coming(film) -> None:
    film.ollama.delay_seconds = 0.1
    project = film.analyze()
    assert (project["story_status"], film.edit()["clips"]) == ("running", [])
    # The Scenes can still be watched.
    scenes = film.client.get(f"{film.url}/analysis/so-far").json()["scenes"]
    assert [scene["described"] for scene in scenes] == [True] * 4
    film.ended()
    assert film.edit()["clips"]


def test_a_later_description_changes_nothing_but_can_be_noticed(film) -> None:
    film.describe("A sleepy film")
    film.ollama.delay_seconds = 0.1
    film.analyze()
    film.wait_for_story_prompt()
    film.describe("A fast film")
    film.ended()

    drafted = film.edit()
    assert drafted["story"]["title"] == "Nap time"
    assert film.stories()["description"] == "A sleepy film"
    film.client.post(f"{film.url}/open")
    assert film.edit() == drafted


def test_a_project_with_a_film_never_changes_by_itself(film) -> None:
    film.make()
    before = film.edit()
    film.ollama.requests.clear()
    film.make()
    assert (film.edit(), film.story_prompts()) == (before, [])


def test_a_story_that_fails_twice_leaves_a_simpler_draft(film) -> None:
    film.ollama.answer = NO_STORY
    film.describe("Penguins")

    assert film.make()["story_status"] == "failed"

    assert len(film.story_prompts()) == 2
    assert (film.in_film(), film.edit()["story"]) == ([1, 2, 3, 4], None)
    error = film.stories()["error"]
    assert "could not find a story" in error
    assert "simpler draft" in error and "words in your description" in error

    # "Try again" gives a story to look at. The film stays until it is used.
    before = film.edit()
    film.ollama.answer = A_STORY
    assert film.client.post(f"{film.url}/stories").status_code == 202
    film.ended()
    assert (film.stories()["status"], film.stories()["draft"]["title"]) == ("ready", "Nap time")
    assert film.edit() == before


def test_a_simpler_draft_without_a_description_does_not_mention_one(film) -> None:
    film.ollama.answer = NO_STORY
    film.make()
    assert "simpler draft" in film.stories()["error"]
    assert "description" not in film.stories()["error"]


def test_scenes_without_a_description_can_still_be_used_by_hand(new_project) -> None:
    film = new_project("red", "blue", "green", "white")
    film.ollama.first_answers = ["not JSON", "not JSON"]
    film.ollama.answer = _answer(3, 1, 2)  # Without Scene 1, these are Scenes 4, 2 and 3.
    film.make()
    assert (film.edit()["story"]["title"], film.in_film()) == ("Nap time", [4, 2, 3])
    assert [clip["included"] for clip in film.edit()["clips"]] == [True, True, True, False]


def test_a_few_scenes_become_a_film_without_a_story(new_project) -> None:
    film = new_project("red", "blue")
    project = film.analyze()
    assert (project.get("story_status"), film.in_film()) == (None, [1, 2])
    assert film.story_prompts() == []


def test_scenes_without_a_description_do_not_count(new_project) -> None:
    film = new_project("red", "blue", "green")
    film.ollama.first_answers = ["not JSON", "not JSON"]
    assert film.analyze().get("story_status") is None
    assert film.in_film() == [2, 3]


@pytest.mark.parametrize("problem", ["missing model", "stopped"])
def test_without_ollama_the_draft_waits_for_the_person(film, problem) -> None:
    if problem == "missing model":
        film.ollama.missing_models.add("granite4.2:3b")
        film.make()
        reason = "the model granite4.2:3b, which isn't downloaded yet"
    else:
        film.ollama.delay_seconds = 0.1
        film.analyze()
        film.wait_for_story_prompt()
        film.ollama.stop()
        film.ended()
        reason = "The AI helper isn't running"
    assert film.stories()["status"] == "failed"
    assert reason in film.stories()["error"]
    assert "simpler draft" not in film.stories()["error"]
    # Opening the project again keeps waiting.
    film.client.post(f"{film.url}/open")
    assert film.edit()["clips"] == []

    simple = film.client.post(f"{film.url}/draft/simple")

    assert simple.status_code == 200
    assert simple.json() == film.edit()
    assert film.in_film() == [1, 2, 3, 4]


def test_trying_again_makes_the_film_once_ollama_is_back(film) -> None:
    film.ollama.missing_models.add("granite4.2:3b")
    film.make()
    film.ollama.missing_models.clear()
    film.client.post(f"{film.url}/stories")
    film.ended()
    assert (film.edit()["story"]["title"], film.in_film()) == ("Nap time", [3, 1, 4])


def test_a_simple_draft_never_replaces_a_film(film) -> None:
    film.make()
    before = film.edit()
    assert film.client.post(f"{film.url}/draft/simple").json() == before
    assert film.edit() == before


def test_a_simple_draft_needs_analyzed_footage(film) -> None:
    assert film.client.post(f"{film.url}/draft/simple").status_code == 409


def test_a_shape_saved_by_a_page_that_misses_the_draft_keeps_its_story(film) -> None:
    film.make()
    drafted = film.edit()
    # The page still has no film, so it sends no Clips and no story.
    late = {"revision": 0, "shape": "9:16", "story": None, "previous": None}
    for _ in range(2):  # The answer to the first one was lost.
        assert film.client.put(f"{film.url}/edit", json=late).status_code == 200
    assert film.edit() == {**drafted, "shape": "9:16", "revision": 2, "is_first_draft": False}


@pytest.mark.parametrize("how", [signal.SIGKILL, signal.SIGTERM], ids=["killed", "stopped"])
def test_the_first_draft_continues_after_a_restart(tmp_path, how) -> None:
    video = _video(tmp_path, "red", "blue", "green", "white")
    with FakeOllama() as ollama:
        ollama.answer = A_STORY
        ollama.delay_seconds = 0.2
        editor = Editor(tmp_path, ollama)
        try:
            editor.start()
            project_id = editor.add("Trip", video)
            # Four questions for the analysis, and then the director watches.
            wait_until(lambda: editor.questions() >= 7)
            assert editor.project(project_id)["story_status"] == "running"
            editor.end(how)
            editor.start()
            wait_until(lambda: editor.project(project_id)["story_status"] == "ready")
            edit = editor.http.get(f"{PROJECTS}/{project_id}/edit").json()
        finally:
            editor.end(signal.SIGKILL)
    assert (edit["revision"], edit["story"]["title"]) == (1, "Nap time")
