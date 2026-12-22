"""File exposure and host checks shared by every local review server."""

import threading
from http.client import HTTPConnection
from pathlib import Path

import pytest

from video_edit_agent.editing.footage_review_server import start_footage_review_server
from video_edit_agent.editing.review_server import create_review_server
from video_edit_agent.editing.timeline_review_server import start_timeline_review_server


@pytest.fixture(params=["workspace", "footage", "timeline"])
def server(request, tmp_path: Path):
    (tmp_path / ".env").write_text("TOKEN=do-not-serve", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("private", encoding="utf-8")
    (tmp_path / "clip.mp4").write_bytes(b"video")
    artifacts = tmp_path / ".video-agent"
    artifacts.mkdir()
    (artifacts / "page.html").write_text("<h1>Review</h1>", encoding="utf-8")
    if request.param == "workspace":
        running = create_review_server(tmp_path)
        threading.Thread(target=running.serve_forever, daemon=True).start()
    elif request.param == "footage":
        running = start_footage_review_server(tmp_path, artifacts / "selections.json")[0]
    else:
        running = start_timeline_review_server(tmp_path, artifacts / "edits.json")[0]
    yield running
    running.shutdown()
    running.server_close()


def _status(server, path: str, *, method: str = "GET", host: str | None = None) -> int:
    port = server.server_address[1]
    connection = HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        connection.request(method, path, headers={"Host": host or f"127.0.0.1:{port}"})
        return connection.getresponse().status
    finally:
        connection.close()


@pytest.mark.parametrize("method", ["GET", "HEAD"])
def test_review_servers_only_serve_artifacts_and_media(server, method):
    assert _status(server, "/.video-agent/page.html", method=method) == 200
    assert _status(server, "/clip.mp4", method=method) == 200
    for path in ("/.env", "/notes.txt", "/", "/.video-agent/", "/.video-agent/../.env"):
        assert _status(server, path, method=method) == 404


@pytest.mark.parametrize("method", ["GET", "HEAD", "POST"])
def test_review_servers_reject_foreign_hosts(server, method):
    path = "/.video-agent/page.html"
    assert _status(server, path, method=method, host="evil.example") == 403
    assert _status(server, "/clip.mp4", host="localhost") == 200
