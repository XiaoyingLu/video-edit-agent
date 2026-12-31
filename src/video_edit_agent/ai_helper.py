"""Says in plain words when the AI helper, Ollama, can't do the editor's AI work.

People see "the AI helper", because the name Ollama only matters when they have to open or
update it.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from urllib.parse import urlsplit

from .config import DEFAULT_OLLAMA_MODEL, get_setting
from .editing.ollama_client import ModelClientError, OllamaClient
from .resource_manager import ResourceError, ensure_memory_available, required_vision_memory_gb

# The oldest version that runs both default models. 0.24.0, the release before it, runs
# granite4.2:3b but crashes on qwen3-vl:2b-instruct. Checked again when a default model changes.
OLDEST_OLLAMA = (0, 30, 0)
_DOWNLOAD = "ollama.com/download"


@dataclass(frozen=True)
class Trouble:
    """What is wrong and what to do about it, with the technical error kept apart."""

    message: str
    details: str


class AiHelperError(RuntimeError):
    """Raised before AI work that can't succeed now."""

    def __init__(self, trouble: Trouble) -> None:
        super().__init__(trouble.message)
        self.trouble = trouble


def find_problem() -> Trouble | None:
    """Ask Ollama whether it can work now."""
    try:
        version = OllamaClient().version()
    except ModelClientError as exc:
        how = (
            f"Open Ollama from your Applications folder, or download it from {_DOWNLOAD} "
            "and then open it."
            if _runs_on_a_mac()
            else "Restart the editor to start it again."
        )
        message = f"The AI helper isn't running. You can still edit and export. {how}"
        return Trouble(message, str(exc))
    if not _is_too_old(version):
        return None
    how = (
        f"Download the latest version from {_DOWNLOAD}."
        if _runs_on_a_mac()
        else 'Run "docker compose pull ollama", and then restart the editor.'
    )
    oldest = ".".join(map(str, OLDEST_OLLAMA))
    return Trouble(
        "Update Ollama. This version is too old for the AI helper. "
        f"You can still edit and export. {how}",
        f"Ollama is version {version}. {DEFAULT_OLLAMA_MODEL} needs {oldest} or newer.",
    )


def find_warning() -> Trouble | None:
    """Say if there may be too little memory. The estimate can be wrong, so AI work goes on.

    On a Mac only Docker's memory can be seen, and Ollama doesn't use that.
    """
    if _runs_on_a_mac():
        return None
    model = get_setting("OLLAMA_MODEL") or DEFAULT_OLLAMA_MODEL
    try:
        if OllamaClient().has_loaded_model():
            return None  # Its memory is already taken, so what is left says nothing.
        ensure_memory_available(required_vision_memory_gb(model), f"the model {model}")
    except ModelClientError:
        return None
    except ResourceError as exc:
        return Trouble(
            "Your computer may not have enough free memory for the AI helper. You can go on. "
            "If it fails, close some apps and try again.",
            str(exc),
        )
    return None


def check() -> None:
    """Raise AiHelperError if AI work would fail now."""
    problem = find_problem()
    if problem is not None:
        raise AiHelperError(problem)


def find_analysis_problem() -> Trouble | None:
    """Ask Ollama whether it can describe Scenes now, which also needs the vision model."""
    problem = find_problem()
    if problem is not None:
        return problem
    model = get_setting("OLLAMA_MODEL") or DEFAULT_OLLAMA_MODEL
    try:
        if OllamaClient().has_model(model):
            return None
    except ModelClientError:
        return find_problem()  # It stopped just now, or else it is too busy to say.
    return Trouble(
        "Analysis needs an AI model that isn't downloaded yet. You can still edit and export.",
        f"Ollama at {OllamaClient().base_url} doesn't have {model}.",
    )


def is_used_for_analysis() -> bool:
    """Whether Ollama describes the Scenes. Another program can do that instead."""
    return (get_setting("VISION_PROVIDER") or "ollama").strip().lower() == "ollama"


def check_for_analysis() -> None:
    """Raise AiHelperError if no Scene could be described now."""
    problem = find_analysis_problem()
    if problem is not None:
        raise AiHelperError(problem)


def explain(error: BaseException) -> Trouble | None:
    """Say what happened to the AI helper, if that is why something failed."""
    for cause in _causes(error):
        if isinstance(cause, AiHelperError):
            return cause.trouble
        if not isinstance(cause, ModelClientError):
            continue
        if cause.out_of_memory:
            return Trouble(
                "Your computer ran out of memory. Close some apps and try again.", str(cause)
            )
        problem = find_problem()
        if problem is not None:
            return Trouble(problem.message, f"{cause}\n{problem.details}")
        if cause.status_code is None and not cause.is_bad_answer:
            return Trouble("The AI helper stopped answering. Try again.", str(cause))
    return None


def _causes(error: BaseException) -> Iterator[BaseException]:
    cause: BaseException | None = error
    while cause is not None:
        yield cause
        cause = cause.__cause__


def _runs_on_a_mac() -> bool:
    """Whether Ollama is an app on a Mac. Elsewhere it runs in Docker, with the editor."""
    host = urlsplit(OllamaClient().base_url).hostname
    if host == "host.docker.internal":  # As docker-compose.yml sets it for Macs.
        return True
    return host in {"127.0.0.1", "localhost", "::1"} and sys.platform == "darwin"


def _is_too_old(version: str) -> bool:
    if (get_setting("OLLAMA_MODEL") or DEFAULT_OLLAMA_MODEL) != DEFAULT_OLLAMA_MODEL:
        return False  # Another model can need less.
    numbers = re.match(r"(\d+)\.(\d+)\.(\d+)", version)
    if numbers is None:
        return False
    known = tuple(map(int, numbers.groups()))
    return (0, 0, 0) < known < OLDEST_OLLAMA  # 0.0.0 is one that somebody built themselves.
