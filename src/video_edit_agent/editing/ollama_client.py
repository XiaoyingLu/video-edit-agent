"""Shared model-client interface and Ollama HTTP implementation.

A hosted provider can implement ModelClient without changing editing workflows.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Collection, Iterator
from http.client import HTTPException
from typing import Protocol
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from ..config import get_setting

CHAT_TIMEOUT_SECONDS = 300
LONG_CONTEXT_CHAT_TIMEOUT_SECONDS = 600
EMBED_TIMEOUT_SECONDS = 180
CONTROL_TIMEOUT_SECONDS = 30
CHECK_TIMEOUT_SECONDS = 5
# Ollama says nothing while it checks a large model that it has downloaded.
PULL_TIMEOUT_SECONDS = 300
MAX_RETRIES = 1
RETRY_DELAY_SECONDS = 0.5
_RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}
# How Ollama and its engines say it. Linux kills a program that uses too much memory.
_OUT_OF_MEMORY = re.compile(
    r"out ?of ?memory|insufficient memory|more system memory|unable to allocate|signal: killed",
    re.IGNORECASE,
)


def full_name(model: str) -> str:
    """Return a model's name as Ollama lists it, with a version."""
    return model if ":" in model.rsplit("/", 1)[-1] else f"{model}:latest"


def is_installed(model: str, installed: Collection[str]) -> bool:
    """Whether a model is in Ollama's list, however it is written."""
    return full_name(model) in installed


class ModelClientError(RuntimeError):
    """Raised when Ollama cannot return a valid model response."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        endpoint: str | None = None,
        is_bad_answer: bool = False,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.endpoint = endpoint
        # The model answered, but not with the JSON that was asked for.
        self.is_bad_answer = is_bad_answer

    @property
    def out_of_memory(self) -> bool:
        """Whether the computer had too little memory for the model."""
        is_failure = self.status_code is not None and self.status_code >= 500
        return is_failure and _OUT_OF_MEMORY.search(str(self)) is not None


# Kept as an alias for callers that name the concrete Ollama implementation.
OllamaClientError = ModelClientError


class ModelClient(Protocol):
    """Provider-neutral interface used by model-backed application workflows."""

    def chat_json(
        self,
        model: str,
        messages: list[dict],
        schema: dict,
        *,
        options: dict | None = None,
        timeout_seconds: int = CHAT_TIMEOUT_SECONDS,
        keep_alive: str | int | None = None,
        think: bool | None = None,
    ) -> dict: ...

    def generate(
        self,
        model: str,
        prompt: str = "",
        *,
        options: dict | None = None,
        timeout_seconds: int = CONTROL_TIMEOUT_SECONDS,
        keep_alive: str | int | None = None,
    ) -> dict: ...

    def embed(
        self,
        model: str,
        texts: list[str],
        *,
        timeout_seconds: int = EMBED_TIMEOUT_SECONDS,
    ) -> list[list[float]]: ...


class OllamaClient:
    """Ollama implementation with centralized configuration, parsing, and retries."""

    def __init__(
        self,
        base_url: str | None = None,
        keep_alive: str | int | None = None,
        *,
        max_retries: int = MAX_RETRIES,
    ) -> None:
        if max_retries < 0:
            raise ValueError("max_retries must not be negative")
        self.base_url = (base_url or get_setting("OLLAMA_BASE_URL")).rstrip("/")
        self.keep_alive = keep_alive if keep_alive is not None else get_setting("OLLAMA_KEEP_ALIVE")
        self.max_retries = max_retries

    def _request(self, endpoint: str, payload: dict, timeout_seconds: int) -> dict:
        request = Request(
            f"{self.base_url}{endpoint}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        for attempt in range(self.max_retries + 1):
            try:
                with urlopen(request, timeout=timeout_seconds) as response:
                    result = json.loads(response.read().decode("utf-8"))
                if not isinstance(result, dict):
                    raise ModelClientError(
                        f"Ollama returned a non-object response from {endpoint}.",
                        endpoint=endpoint,
                    )
                return result
            except HTTPError as exc:
                detail = exc.read().decode("utf-8", errors="replace")
                if exc.code in _RETRYABLE_STATUS_CODES and attempt < self.max_retries:
                    time.sleep(RETRY_DELAY_SECONDS)
                    continue
                raise ModelClientError(
                    f"Ollama returned HTTP {exc.code} from {endpoint}: {detail}",
                    status_code=exc.code,
                    endpoint=endpoint,
                ) from exc
            except (URLError, TimeoutError, OSError) as exc:
                if attempt < self.max_retries:
                    time.sleep(RETRY_DELAY_SECONDS)
                    continue
                raise ModelClientError(
                    f"Could not reach Ollama at {self.base_url}{endpoint}: {exc}",
                    endpoint=endpoint,
                ) from exc
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                raise ModelClientError(
                    f"Ollama returned invalid JSON from {endpoint}: {exc}",
                    endpoint=endpoint,
                ) from exc
        raise ModelClientError(f"Ollama request failed: {endpoint}", endpoint=endpoint)

    def chat_json(
        self,
        model: str,
        messages: list[dict],
        schema: dict,
        *,
        options: dict | None = None,
        timeout_seconds: int = CHAT_TIMEOUT_SECONDS,
        keep_alive: str | int | None = None,
        think: bool | None = None,
    ) -> dict:
        """Call /api/chat with JSON-schema output and parse message.content.

        Pass think=False with a small num_predict: a thinking model can use it all up
        before it starts to answer.
        """
        request = {
            "model": model,
            "keep_alive": self.keep_alive if keep_alive is None else keep_alive,
            "stream": False,
            "format": schema,
            "messages": messages,
            "options": options or {},
        }
        if think is not None:
            request["think"] = think
        payload = self._request("/api/chat", request, timeout_seconds)
        content = None
        try:
            content = payload["message"]["content"]
            text = content
            if isinstance(text, str) and text.strip().startswith("```"):
                lines = text.strip().splitlines()[1:]
                if lines and lines[-1].strip() == "```":
                    lines = lines[:-1]
                text = "\n".join(lines).strip()
            result = json.loads(text)
        except (KeyError, TypeError, json.JSONDecodeError) as exc:
            preview = " ".join(content.split())[:240] if isinstance(content, str) else repr(content)
            raise ModelClientError(
                f"Ollama returned an invalid structured chat response: {exc}. "
                f"Response preview: {preview!r}",
                endpoint="/api/chat",
                is_bad_answer=True,
            ) from exc
        if not isinstance(result, dict):
            raise ModelClientError(
                "Ollama returned structured JSON, but it was not an object.",
                endpoint="/api/chat",
                is_bad_answer=True,
            )
        return result

    def version(self) -> str:
        """Return Ollama's version, or raise ModelClientError soon if it doesn't answer."""
        return str(self._look_up("/api/version", "version"))

    def has_loaded_model(self) -> bool:
        """Whether a model is in memory."""
        return bool(self._look_up("/api/ps", "models"))

    def has_model(self, model: str) -> bool:
        """Whether a model has been downloaded, or ModelClientError soon without an answer."""
        request = Request(
            f"{self.base_url}/api/show",
            data=json.dumps({"model": model}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urlopen(request, timeout=CHECK_TIMEOUT_SECONDS):
                return True
        except HTTPError as exc:
            return exc.code != 404  # Another error doesn't say that it is missing.
        except OSError as exc:
            raise ModelClientError(
                f"Could not reach Ollama at {self.base_url}/api/show: {exc}", endpoint="/api/show"
            ) from exc

    def modelfile(self, model: str) -> str:
        """Return Ollama's description of a model, which names the files it is in."""
        return str(self._request("/api/show", {"model": model}, CHECK_TIMEOUT_SECONDS)["modelfile"])

    def pull(self, model: str, runner: str | None = None) -> Iterator[dict]:
        """Download a model, and yield what Ollama says about how far it is.

        Leaving the loop interrupts the download. Raises ModelClientError if it fails.
        """
        payload = {"model": model, **({"runner": runner} if runner else {})}
        request = Request(
            f"{self.base_url}/api/pull",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urlopen(request, timeout=PULL_TIMEOUT_SECONDS) as response:
                for content in response:
                    line = json.loads(content)
                    if "error" in line:
                        raise ModelClientError(
                            f"Ollama could not download {model}: {line['error']}",
                            endpoint="/api/pull",
                        )
                    yield line
                    if line.get("status") == "success":
                        return
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise ModelClientError(
                f"Ollama could not download {model}: {detail}",
                status_code=exc.code,
                endpoint="/api/pull",
            ) from exc
        except (OSError, HTTPException, ValueError) as exc:
            raise ModelClientError(
                f"Could not reach Ollama at {self.base_url}/api/pull: {exc}", endpoint="/api/pull"
            ) from exc
        raise ModelClientError(f"Ollama stopped while it downloaded {model}.", endpoint="/api/pull")

    def _look_up(self, endpoint: str, name: str) -> object:
        try:
            with urlopen(f"{self.base_url}{endpoint}", timeout=CHECK_TIMEOUT_SECONDS) as response:
                return json.loads(response.read())[name]
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise ModelClientError(
                f"Could not reach Ollama at {self.base_url}{endpoint}: {exc}", endpoint=endpoint
            ) from exc

    def installed_models(self, *, timeout_seconds: int = CONTROL_TIMEOUT_SECONDS) -> set[str]:
        """Return the names of the models that have been downloaded."""
        try:
            with urlopen(f"{self.base_url}/api/tags", timeout=timeout_seconds) as response:
                return {model["name"] for model in json.loads(response.read())["models"]}
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise ModelClientError(
                f"Could not reach Ollama at {self.base_url}. Check that it is running.",
                endpoint="/api/tags",
            ) from exc

    def generate(
        self,
        model: str,
        prompt: str = "",
        *,
        options: dict | None = None,
        timeout_seconds: int = CONTROL_TIMEOUT_SECONDS,
        keep_alive: str | int | None = None,
    ) -> dict:
        """Call /api/generate; also supports keep_alive=0 model eviction."""
        payload = {
            "model": model,
            "keep_alive": self.keep_alive if keep_alive is None else keep_alive,
        }
        if prompt:
            payload["prompt"] = prompt
            payload["stream"] = False
        if options is not None:
            payload["options"] = options
        return self._request("/api/generate", payload, timeout_seconds)

    def embed(
        self,
        model: str,
        texts: list[str],
        *,
        timeout_seconds: int = EMBED_TIMEOUT_SECONDS,
    ) -> list[list[float]]:
        """Call /api/embed and validate a complete, consistent vector batch."""
        if not texts:
            return []
        payload = self._request(
            "/api/embed",
            {"model": model, "input": texts, "keep_alive": self.keep_alive},
            timeout_seconds,
        )
        vectors = payload.get("embeddings")
        if (
            not isinstance(vectors, list)
            or len(vectors) != len(texts)
            or any(
                not isinstance(vector, list)
                or not vector
                or any(
                    isinstance(value, bool) or not isinstance(value, (int, float))
                    for value in vector
                )
                for vector in vectors
            )
        ):
            raise ModelClientError(
                f"Ollama embedding model '{model}' returned an invalid vector batch.",
                endpoint="/api/embed",
            )
        dimensions = {len(vector) for vector in vectors}
        if len(dimensions) != 1:
            raise ModelClientError(
                "Ollama returned embeddings with inconsistent dimensions.",
                endpoint="/api/embed",
            )
        return [[float(value) for value in vector] for vector in vectors]
