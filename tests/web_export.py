"""Export films through the web API, as the page does."""

from __future__ import annotations

import time

from fastapi.testclient import TestClient

from video_edit_agent import web_api


def start_export(client: TestClient, url: str, **request) -> str:
    """Ask for an export, and return its ID."""
    web_api._exports.start()  # A test that stopped the server before this one closed the line.
    response = client.post(f"{url}/exports", json=request)
    assert response.status_code == 202, response.text
    return response.json()["exports"][0]["id"]


def ended_export(client: TestClient, url: str, export_id: str, seconds: float = 300) -> dict:
    """Wait until an export has ended, however it did."""
    deadline = time.monotonic() + seconds
    while True:
        exports = client.get(f"{url}/exports").json()["exports"]
        export = next(export for export in exports if export["id"] == export_id)
        if export["status"] not in {"waiting", "running"}:
            return export
        assert time.monotonic() < deadline, "The export took too long"
        time.sleep(0.02)


def export_film(client: TestClient, url: str, **request) -> bytes:
    """Export the saved film, and return the finished video."""
    export = ended_export(client, url, start_export(client, url, **request))
    assert export["status"] == "completed", export
    response = client.get(f"{url}/exports/{export['id']}/video")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "video/mp4"
    return response.content
