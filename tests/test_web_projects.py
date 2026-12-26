"""Projects are named by the person, and never carry the old sample description."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from video_edit_agent import web_api

OLD_SAMPLE = (
    "A relaxed, cinematic travel film with a sense of discovery. "
    "Let the landscapes breathe, with a few energetic moments."
)


@pytest.fixture
def client(tmp_path: Path, monkeypatch) -> TestClient:
    monkeypatch.setattr(web_api, "PROJECTS_DIR", tmp_path)
    return TestClient(web_api.app, base_url="http://localhost")


def _create(client: TestClient, **details: str) -> dict:
    response = client.post("/api/projects", json={"name": "Trip", **details})
    assert response.status_code == 201
    return response.json()


def test_a_project_can_be_renamed(client: TestClient) -> None:
    project = _create(client, brief="Two days in Oslo")

    response = client.patch(f"/api/projects/{project['id']}", json={"name": "  Oslo  "})

    assert response.status_code == 200
    assert response.json()["name"] == "Oslo"
    saved = client.get(f"/api/projects/{project['id']}").json()
    assert (saved["name"], saved["brief"]) == ("Oslo", "Two days in Oslo")


@pytest.mark.parametrize("name", ["", "   ", "x" * 101])
def test_a_project_needs_a_name(client: TestClient, name: str) -> None:
    project = _create(client)

    assert client.post("/api/projects", json={"name": name}).status_code == 422
    assert client.patch(f"/api/projects/{project['id']}", json={"name": name}).status_code == 422

    assert [item["name"] for item in client.get("/api/projects").json()] == ["Trip"]


def test_renaming_a_missing_project_fails(client: TestClient) -> None:
    assert client.patch(f"/api/projects/{'0' * 32}", json={"name": "Oslo"}).status_code == 404


def test_the_description_is_optional(client: TestClient) -> None:
    assert _create(client)["brief"] == ""


def test_an_older_project_with_the_sample_description_has_none(
    client: TestClient, tmp_path: Path
) -> None:
    old, own = _create(client), _create(client)
    for project, brief in ((old, OLD_SAMPLE), (own, OLD_SAMPLE + " In Oslo.")):
        path = tmp_path / project["id"] / "project.json"
        path.write_text(json.dumps({**project, "brief": brief}), encoding="utf-8")

    briefs = {item["id"]: item["brief"] for item in client.get("/api/projects").json()}

    assert briefs == {old["id"]: "", own["id"]: OLD_SAMPLE + " In Oslo."}
    assert client.get(f"/api/projects/{old['id']}").json()["brief"] == ""


def test_renaming_allows_frontend_cors_preflight(client: TestClient) -> None:
    response = client.options(
        "/api/projects/example",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "PATCH",
            "Access-Control-Request-Headers": "content-type",
        },
    )

    assert response.status_code == 200
