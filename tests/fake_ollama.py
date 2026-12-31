"""A stand-in for Ollama that answers over HTTP, so no AI model is needed.

The app's own requests, checks and retries still run. Tests can change how the server behaves
at any time:

    with FakeOllama() as ollama:
        ollama.delay_seconds = 5                    # slow
        ollama.stop()                               # stopped; start() brings it back
        ollama.missing_models.add("granite4.2:3b")  # model not pulled
        ollama.answer = "not JSON"                  # a bad answer
        ollama.version = "0.24.0"                   # an old Ollama
        ollama.failure = "out of memory"            # every chat fails with this error
        ollama.pull_seconds = 5                     # a model takes this long to download

It also stands in for the website that has the models, to ask how large they are.
"""

from __future__ import annotations

import json
import re
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

INSTALLED_MODELS = ("qwen3-vl:2b-instruct", "granite4.2:3b")
# In bytes, as on the website. Nothing of that size is ever sent.
MODEL_SIZES = {
    "qwen3-vl:2b-instruct": 1_930_568_531,
    "granite4.2:3b": 2_244_023_965,
    "gemma4:latest": 6_583_656_505,
}
_PULL_STEPS = 20


def _example(schema: dict) -> object:
    """Return a small value that fits a JSON schema."""
    if "enum" in schema:
        return schema["enum"][0]
    kind = schema["type"]
    if kind == "object":
        return {name: _example(value) for name, value in schema["properties"].items()}
    if kind == "array":
        return [_example(schema["items"]) for _ in range(schema.get("minItems", 0))]
    if kind == "number":
        return (schema.get("minimum", 0) + schema.get("maximum", 1)) / 2
    if kind == "string":
        return "Fake answer"
    raise ValueError(f"The fake Ollama server cannot make up a value of type {kind!r}")


class FakeOllama:
    """A fake Ollama server on a free local port."""

    def __init__(self) -> None:
        self.delay_seconds = 0.0
        self.missing_models: set[str] = set()
        # Models that are there besides the usual ones.
        self.extra_models: set[str] = set()
        # The model's reply to every chat. None makes up one that fits the requested schema.
        self.answer: str | None = None
        # The model's reply to the AI director, if it should differ from the one about Scenes.
        self.director_answer: str | None = None
        self.version = "0.40.16"
        # The error that every chat fails with, as when a model crashes.
        self.failure: str | None = None
        # Replies to give first, one for each chat.
        self.first_answers: list[str] = []
        # How large each model is. One that isn't here doesn't exist.
        self.model_sizes = dict(MODEL_SIZES)
        self.pull_seconds = 0.0
        # Errors that the next downloads end with, one for each, after a tenth of the model.
        self.pull_failures: list[str] = []
        # How much of each model has been downloaded. It is kept when a download is interrupted.
        self.pulled: dict[str, int] = {}
        # The models whose size was asked for.
        self.sizes_asked: list[str] = []
        # The folder that has the models, as Ollama tells it.
        self.models_folder = "/root/.ollama/models"
        # Every request received, as (path, payload).
        self.requests: list[tuple[str, dict]] = []
        self._port = 0
        self._server: ThreadingHTTPServer | None = None
        self._stopping = threading.Event()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self._port}"

    def start(self) -> None:
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                installed = {*INSTALLED_MODELS, *fake.extra_models} - fake.missing_models
                size = re.fullmatch(r"/v2/library/(.+)/manifests/(.+)", self.path)
                if size:
                    self._send_size(":".join(size.groups()))
                    return
                models = [{"name": name} for name in sorted(installed)]
                replies = {
                    "/api/tags": {"models": models},
                    "/api/ps": {"models": []},
                    "/api/version": {"version": fake.version},
                }
                content = json.dumps(replies.get(self.path, {})).encode()
                self.send_response(200 if self.path in replies else 404)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)

            def _send_size(self, model: str) -> None:
                fake.sizes_asked.append(model)
                size = fake.model_sizes.get(model)
                layers = [{"digest": "sha256:model", "size": (size or 0) - 100}]
                manifest = {"config": {"digest": "sha256:config", "size": 100}, "layers": layers}
                content = json.dumps(manifest if size else {"errors": []}).encode()
                self.send_response(200 if size else 404)
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)

            def _pull(self, model: str) -> None:
                """Send how far a download is, one line at a time, as Ollama does."""
                self.send_response(200)
                self.end_headers()
                try:
                    for line in fake._pull(model):
                        self.wfile.write(json.dumps(line).encode() + b"\n")
                except (BrokenPipeError, ConnectionResetError):
                    pass  # The app stopped the download.

            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers["Content-Length"]))
                payload = json.loads(body)
                fake.requests.append((self.path, payload))
                if fake._stopping.wait(fake.delay_seconds):
                    return  # Stopped while answering, so the connection drops.
                if self.path == "/api/pull":
                    self._pull(payload["model"])
                    return
                status, reply = fake._respond(self.path, payload)
                content = json.dumps(reply).encode()
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(content)))
                    self.end_headers()
                    self.wfile.write(content)
                except (BrokenPipeError, ConnectionResetError):
                    pass  # The app stopped waiting for a slow answer.

            def log_message(self, *_args) -> None:
                pass

        self._stopping.clear()
        self._server = ThreadingHTTPServer(("127.0.0.1", self._port), Handler)
        self._port = self._server.server_port  # Keep the same address after a restart.
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def stop(self) -> None:
        # Two threads can stop it at once.
        server, self._server = self._server, None
        if server is None:
            return
        self._stopping.set()
        server.shutdown()
        server.server_close()

    def __enter__(self) -> FakeOllama:
        self.start()
        return self

    def __exit__(self, *_exc) -> None:
        self.stop()

    def _pull(self, model: str) -> Iterator[dict]:
        model = model if ":" in model else f"{model}:latest"
        yield {"status": "pulling manifest"}
        size = self.model_sizes.get(model)
        if size is None:
            yield {"error": "pull model manifest: file does not exist"}
            return
        layer = {"status": "pulling model", "digest": "sha256:model", "total": size - 100}
        while True:
            done = self.pulled.get(model, 0)
            yield {**layer, "completed": done} if done else layer
            if self.pull_failures and done >= size / 10:
                yield {"error": self.pull_failures.pop(0)}
                return
            if done == size - 100:
                break
            if self._stopping.wait(self.pull_seconds / _PULL_STEPS):
                return  # Stopped, so the connection drops.
            self.pulled[model] = min(size - 100, done + size // _PULL_STEPS + 1)
        config = {"status": "pulling config", "digest": "sha256:config", "total": 100}
        yield {**config, "completed": 100}
        yield {"status": "verifying sha256 digest"}
        self.missing_models.discard(model)
        self.extra_models.add(model)
        yield {"status": "success"}

    def _respond(self, path: str, payload: dict) -> tuple[int, dict]:
        model = payload.get("model")
        if model in self.missing_models:
            return 404, {"error": f"model '{model}' not found"}
        if path == "/api/chat":
            if self.failure is not None:
                return 500, {"error": self.failure}
            describes_scene = "pictures" in payload["format"]["properties"]
            usual = self.answer if describes_scene else self.director_answer or self.answer
            answer = self.first_answers.pop(0) if self.first_answers else usual
            if answer is None:
                answer = json.dumps(_example(payload["format"]))
            message = {"role": "assistant", "content": answer}
            return 200, {"model": model, "message": message, "done": True}
        if path == "/api/show":
            modelfile = f"# A comment\nFROM {self.models_folder}/blobs/sha256-1\n"
            return 200, {"details": {}, "modelfile": modelfile}
        if path == "/api/generate":
            return 200, {"model": model, "response": "", "done": True}
        return 404, {"error": f"The fake Ollama server has no {path}"}
