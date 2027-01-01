"""Docker's shared folder on a Mac can cut a file short that is read while it is replaced."""

from __future__ import annotations

import json
import threading
from collections import Counter
from pathlib import Path

import pytest
from test_web_first_draft import new_project as new_project  # A fixture.
from web_export import export_film


@pytest.fixture
def cut_short(tmp_path: Path, monkeypatch) -> Counter[str]:
    """Cut every saved file short the first time a thread reads it, and every other time after."""
    reads: Counter[tuple[int, Path]] = Counter()
    cut: Counter[str] = Counter()

    def sometimes(read):
        def cut_or_whole(path: Path, *args, **kwargs):
            content = read(path, *args, **kwargs)
            if path.suffix != ".json" or not path.is_relative_to(tmp_path):
                return content
            reader = (threading.get_ident(), path)
            reads[reader] += 1
            if reads[reader] % 2 == 0:
                return content
            cut[path.name] += 1
            return content[: len(content) // 2]

        return cut_or_whole

    monkeypatch.setattr(Path, "read_text", sometimes(Path.read_text))
    monkeypatch.setattr(Path, "read_bytes", sometimes(Path.read_bytes))
    return cut


def test_a_film_is_made_changed_and_exported_although_reads_are_cut_short(
    new_project, cut_short
) -> None:
    project = new_project("red", "blue", "green", "white")
    assert project.make()["story_status"] == "ready"
    assert project.in_film() == [3, 1, 4]

    edit = project.edit()
    edit["clips"][0]["end_seconds"] -= 0.5
    edit = {key: edit[key] for key in ("shape", "clips", "story", "revision")}
    saved = project.client.put(f"{project.url}/edit", json=edit)
    assert saved.status_code == 200, saved.text
    assert export_film(
        project.client, project.url, revision=saved.json()["revision"], resolution="720p"
    )
    assert {"project.json", "edit.json", "understanding.json"} <= set(cut_short)


def test_a_stopped_analysis_keeps_its_work_although_reads_are_cut_short(
    new_project, cut_short
) -> None:
    project = new_project("red", "blue", "green", "white")
    assert project.analyze_until_ollama_stops()["analysis_status"] == "stopped"
    project.ollama.delay_seconds = 0
    assert project.make()["story_status"] == "ready"
    assert cut_short["understanding-checkpoint.json"]
    # The Scene that was already described isn't asked about again.
    questions = [asked["format"]["properties"] for asked in project.questions()]
    assert len([asked for asked in questions if "pictures" in asked]) == 3


def test_a_damaged_film_is_still_reported(new_project) -> None:
    project = new_project("red")
    project.make()
    (project.root / "edit.json").write_text('{"format_version": 1, "cli')
    with pytest.raises(json.JSONDecodeError):
        project.edit()
