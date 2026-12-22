"""Shared request filtering for the local browser-review servers."""

from __future__ import annotations

from http.server import SimpleHTTPRequestHandler
from pathlib import Path

_MEDIA_SUFFIXES = {
    ".aac",
    ".avi",
    ".flac",
    ".jpeg",
    ".jpg",
    ".m4a",
    ".m4v",
    ".mkv",
    ".mov",
    ".mp3",
    ".mp4",
    ".ogg",
    ".png",
    ".wav",
    ".webm",
    ".webp",
}
_BLOCKED_PARTS = {".git", ".venv", "venv", "__pycache__", "node_modules"}
_LOCAL_HOSTNAMES = {"127.0.0.1", "localhost"}


class LocalReviewRequestHandler(SimpleHTTPRequestHandler):
    """Serve only review artifacts and media, and only to pages opened on a local address.

    Checking the Host header stops a website from reading project files by pointing its
    own domain name at this server (DNS rebinding).
    """

    def __init__(self, *args, directory, **kwargs):
        self.root = Path(directory).resolve()
        super().__init__(*args, directory=str(self.root), **kwargs)

    def parse_request(self) -> bool:
        if not super().parse_request():
            return False
        hostname = self.headers.get("Host", "").lower().partition(":")[0]
        if hostname not in _LOCAL_HOSTNAMES:
            self.send_error(403, "Invalid host")
            return False
        return True

    def translate_path(self, path):
        blocked = str(self.root / "__video_agent_not_found__")
        translated = Path(super().translate_path(path)).resolve()
        try:
            parts = translated.relative_to(self.root).parts
        except ValueError:
            return blocked
        if any(part in _BLOCKED_PARTS or part.startswith(".env") for part in parts):
            return blocked
        if ".video-agent" not in parts and translated.suffix.lower() not in _MEDIA_SUFFIXES:
            return blocked
        return str(translated)

    def list_directory(self, path):
        self.send_error(404, "Not found")
        return None

    def log_message(self, _format, *args):
        # Do not log request paths or query strings, which may contain the session token.
        return
