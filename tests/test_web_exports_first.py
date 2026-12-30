"""An export goes ahead of analysis, which continues where it was. Stories run beside it."""

from __future__ import annotations

import json
import signal
from pathlib import Path

import pytest
from test_web_exports import QUICK, SLOW, Film
from test_web_exports import footage as film_footage  # noqa: F401
from test_web_jobs import (  # noqa: F401
    PROJECTS,
    QUESTIONS,
    Editor,
    editor,
    footage,
    wait_until,
)
from web_export import ended_export


@pytest.fixture
def film(editor, film_footage) -> Film:  # noqa: F811
    return Film(editor.http, editor.projects, film_footage)


def _is_paused(editor: Editor, project_id: str) -> bool:  # noqa: F811
    progress = editor.project(project_id)["analysis_progress"]
    return progress["event"] == "waiting" and progress.get("waits_for_export", False)


def _pause(editor: Editor, film: Film, footage: Path) -> tuple[list[str], str]:  # noqa: F811
    """Start an export while one project is analyzed and another one waits."""
    editor.ollama.delay_seconds = 0.3
    projects = [editor.add(name, footage) for name in ("One", "Two")]
    wait_until(lambda: editor.questions() > 0)
    export_id = film.export(SLOW)
    wait_until(lambda: all(_is_paused(editor, project_id) for project_id in projects))
    assert film.status(export_id) in {"waiting", "running"}
    return projects, export_id


def _expect_all_analyzed(editor: Editor, projects: list[str]) -> None:  # noqa: F811
    wait_until(lambda: all(editor.status(project_id) == "completed" for project_id in projects))
    # No finished Scene was described again.
    assert editor.questions() == QUESTIONS * len(projects)


def test_analysis_pauses_in_every_project_until_the_exports_are_done(
    editor,  # noqa: F811
    film,
    footage,  # noqa: F811
) -> None:
    projects, first = _pause(editor, film, footage)
    last = film.export(QUICK)
    asked = editor.questions()

    while film.status(last) in {"waiting", "running"}:
        paused = [_is_paused(editor, project_id) for project_id in projects]
        if film.status(last) in {"waiting", "running"}:
            assert all(paused)
            assert editor.questions() == asked

    assert film.status(first) == film.status(last) == "completed"
    _expect_all_analyzed(editor, projects)


def test_analysis_continues_when_an_export_is_cancelled_or_fails(
    editor,  # noqa: F811
    film,
    footage,  # noqa: F811
) -> None:
    projects, running = _pause(editor, film, footage)
    failing = film.export(QUICK)
    (film.root / "source" / "1.mp4").rename(film.root / "source" / "gone.mp4")

    film.cancel(running)

    assert ended_export(film.http, film.url, failing)["status"] == "failed"
    _expect_all_analyzed(editor, projects)


@pytest.mark.parametrize("how", [signal.SIGKILL, signal.SIGTERM], ids=["killed", "stopped"])
def test_the_export_still_goes_first_after_a_restart(editor, film, footage, how) -> None:  # noqa: F811
    projects, export_id = _pause(editor, film, footage)
    asked = editor.questions()

    editor.end(how)
    editor.start()

    while film.status(export_id) in {"waiting", "running"}:
        paused = [_is_paused(editor, project_id) for project_id in projects]
        if film.status(export_id) in {"waiting", "running"}:
            assert all(paused)
            assert editor.questions() == asked
    assert film.status(export_id) == "completed"
    _expect_all_analyzed(editor, projects)


def test_a_paused_analysis_can_be_stopped_and_continued(editor, film, footage) -> None:  # noqa: F811
    projects, export_id = _pause(editor, film, footage)
    url = f"{PROJECTS}/{projects[0]}"
    assert editor.http.post(f"{url}/analysis/stop").status_code == 200
    assert editor.status(projects[0]) == "stopped"

    film.cancel(export_id)

    wait_until(lambda: editor.status(projects[1]) == "completed")
    assert editor.status(projects[0]) == "stopped"
    assert editor.http.post(f"{url}/analyze").status_code == 202
    _expect_all_analyzed(editor, projects)


def test_a_story_is_written_beside_an_export(editor, film, footage) -> None:  # noqa: F811
    project_id = editor.add("Trip", footage)
    wait_until(lambda: editor.status(project_id) == "completed")
    analysis = editor.projects / project_id / ".video-agent" / "understanding.json"
    found = json.loads(analysis.read_text())
    found["scenes"] = [{**found["scenes"][0], "scene_id": f"scene-{n}"} for n in range(1, 5)]
    analysis.write_text(json.dumps(found))
    beats = [{"moments": [n], "line": f"Line {n}.", "name": f"Part {n}"} for n in (2, 1, 4)]
    why = {"moments": [4], "reason": "It yawns."}
    story = {"idea": "A nap.", "beats": beats, "title": "Nap", "why": why, "moment": "Asleep."}
    editor.ollama.answer = json.dumps(story)
    export_id = film.export(SLOW)
    film.wait_until_running(export_id)

    assert editor.http.post(f"{PROJECTS}/{project_id}/stories").status_code == 202

    stories = f"{PROJECTS}/{project_id}/stories"
    wait_until(lambda: editor.http.get(stories).json()["status"] == "ready")
    assert film.status(export_id) == "running"
