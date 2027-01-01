"""The AI models that people can download from the editor, and the downloads that are going on.

Ollama does the downloading. It keeps what it has when a download is interrupted, so asking for
the same model again goes on from there.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from . import ai_helper
from .ai_helper import AiHelperError, Trouble
from .atomic_io import write_json_atomic
from .config import DEFAULT_OLLAMA_MODEL, get_setting
from .disk_space import needed_and_free
from .editing.ollama_client import (
    CHECK_TIMEOUT_SECONDS,
    ModelClientError,
    OllamaClient,
    full_name,
    is_installed,
)
from .film_story import BEST_MODEL, SMALL_WRITER_MODEL, director_models

_LOGGER = logging.getLogger(__name__)

# The models to work at all, or the one that makes the director better.
OfferName = Literal["needed", "better_director"]
_OFFERS: tuple[OfferName, ...] = ("needed", "better_director")
# The downloads that people asked for, beside the projects, so that a restart goes on with them.
DOWNLOADS = ".ai-models.json"
RETRY_SECONDS = 3.0
_ATTEMPTS = 3
_GB = 1_000_000_000
# Known here, so that nothing is asked on the internet before the click. The real size, asked
# then, can differ a little.
_KNOWN_BYTES = {
    DEFAULT_OLLAMA_MODEL: 1_930_568_531,
    SMALL_WRITER_MODEL: 2_244_023_965,
    BEST_MODEL: 6_583_656_505,
}
# On a Mac, Ollama would choose a kind for MLX, which is larger and wasn't tried with the editor.
_RUNNERS = {BEST_MODEL: "llamacpp"}


class NotEnoughSpaceError(RuntimeError):
    """Raised when a download clearly doesn't fit on the disk."""


@dataclass
class Offer:
    """Models that can be downloaded together, and how far that is."""

    models: list[str]
    # None if it isn't known.
    total_bytes: int | None
    completed_bytes: int = 0
    # Waiting means for Ollama. It goes on by itself.
    status: Literal["missing", "downloading", "waiting", "failed"] = "missing"
    problem: Trouble | None = None


@dataclass(eq=False)
class _Download:
    models: list[str]
    sizes: dict[str, int | None]
    # How much of each part of each unfinished model is there, and how large the part is.
    parts: dict[str, dict[str, tuple[int, int]]]
    status: Literal["downloading", "waiting", "failed"] = "downloading"
    problem: Trouble | None = None
    finished: set[str] = field(default_factory=set)
    # Set when it should end, because the person or the server stops it.
    ended: threading.Event = field(default_factory=threading.Event)

    def _parts_of(self, model: str) -> list[tuple[int, int]]:
        # A copy, because the download goes on meanwhile.
        return list(self.parts.get(model, {}).values())

    def size(self, model: str) -> int | None:
        seen = sum(total for _done, total in self._parts_of(model))
        return max(self.sizes[model] or 0, seen) or None

    def completed(self) -> int:
        return sum(
            (self.size(model) or 0)
            if model in self.finished
            else sum(done for done, _total in self._parts_of(model))
            for model in self.models
        )

    def total(self) -> int | None:
        sizes = [self.size(model) for model in self.models if model not in self.finished]
        if None in sizes:
            return None
        return sum(self.size(model) or 0 for model in self.models)

    def remaining(self) -> int:
        """At least this much has yet to come."""
        return max(0, sum(self.size(model) or 0 for model in self.models) - self.completed())


class ModelDownloads:
    """Downloads each offer on a thread of its own, once a person asks for it."""

    def __init__(self, folder: Callable[[], Path]) -> None:
        """Take the folder that has the projects, which can be on the disk with the models."""
        self._folder = folder
        self._lock = threading.RLock()
        self._downloads: dict[OfferName, _Download] = {}
        # Kept when a download stops, because only the rest has to fit on the disk then.
        self._parts: dict[str, dict[str, tuple[int, int]]] = {}

    def offers(self) -> dict[OfferName, Offer | None]:
        """What can be downloaded or is being downloaded. None if there is nothing to do."""
        with self._lock:
            downloads = dict(self._downloads)
        while True:
            before = downloads
            try:
                missing = _missing_models()
            except ModelClientError:
                missing = {"needed": [], "better_director": []}
            with self._lock:
                downloads = dict(self._downloads)
            # If one ended meanwhile, its models may have been counted as missing. Ask again.
            if before.keys() <= downloads.keys():
                break
        offers: dict[OfferName, Offer | None] = {}
        for name, models in missing.items():
            download = downloads.get(name)
            if download and (download.status != "failed" or models):
                offers[name] = Offer(
                    download.models,
                    download.total(),
                    download.completed(),
                    download.status,
                    download.problem,
                )
            elif models:
                offers[name] = Offer(models, _sum([_size(model) for model in models]))
            else:
                offers[name] = None
        return offers

    def start(self, name: OfferName) -> None:
        """Download what is missing, or go on where it stopped.

        Raises AiHelperError without Ollama, and NotEnoughSpaceError if it clearly won't fit.
        """
        ai_helper.check()
        try:
            models = _missing_models()[name]
        except ModelClientError as exc:
            trouble = Trouble("The AI helper stopped answering. Try again.", str(exc))
            raise AiHelperError(trouble) from exc
        if not models:
            return
        sizes = {model: _size(model, look_up=True) for model in models}
        with self._lock:
            earlier = self._downloads.get(name)
            if earlier and earlier.status != "failed":
                return
            self._downloads[name] = download = _Download(models, sizes, self._parts)
            problem = self._find_space_problem()
            if problem:
                download.status, download.problem = "failed", problem
                raise NotEnoughSpaceError(problem.message)
            self._save()
            self._run(name, download)

    def stop(self, name: OfferName) -> None:
        """Stop a download. Ollama keeps what is there."""
        with self._lock:
            download = self._downloads.pop(name, None)
            if download:
                download.ended.set()
                self._save()

    def continue_after_restart(self) -> None:
        """Go on with the downloads that the server was stopped in."""
        try:
            saved = json.loads((self._folder() / DOWNLOADS).read_text(encoding="utf-8"))
            wanted: dict[OfferName, list[str]] = {
                name: [str(model) for model in saved[name]] for name in _OFFERS if saved.get(name)
            }
        except FileNotFoundError:
            return
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            _LOGGER.warning("Could not read which AI models to download: %s", exc)
            return
        with self._lock:
            for name, models in wanted.items():
                download = _Download(
                    models, {model: _known_size(model) for model in models}, self._parts
                )
                self._downloads[name] = download
                self._run(name, download)

    def close(self) -> None:
        """Interrupt the downloads. They go on when the server starts again."""
        with self._lock:
            for download in self._downloads.values():
                download.ended.set()
            self._downloads = {}

    def _save(self) -> None:
        wanted = {
            name: download.models
            for name, download in self._downloads.items()
            if download.status != "failed"
        }
        file = self._folder() / DOWNLOADS
        if wanted:
            write_json_atomic(file, wanted)
        else:
            file.unlink(missing_ok=True)

    def _run(self, name: OfferName, download: _Download) -> None:
        threading.Thread(
            target=self._work, args=(name, download), name="ai-models", daemon=True
        ).start()

    def _work(self, name: OfferName, download: _Download) -> None:
        try:
            problem = self._download_all(download)
        except Exception as exc:
            _LOGGER.exception("Could not download AI models")
            problem = Trouble("The download stopped. Try again.", str(exc))
        with self._lock:
            if download.ended.is_set():
                return  # Somebody else has already noted that.
            if problem:
                download.status, download.problem = "failed", problem
            else:
                self._downloads.pop(name, None)
            self._save()

    def _download_all(self, download: _Download) -> Trouble | None:
        """Download the models one after another. Return why it failed, if it did."""
        for model in download.models:
            attempts = furthest = 0
            while True:
                try:
                    self._pull(download, model)
                    break
                except ModelClientError as exc:
                    problem = ai_helper.find_problem()
                    if problem:
                        download.problem, download.status = problem, "waiting"
                    else:
                        reached = download.completed()
                        attempts = 1 if reached > furthest else attempts + 1
                        furthest = max(furthest, reached)
                        failure = self._explain(model, str(exc), attempts)
                        if failure:
                            return failure
                if download.ended.wait(RETRY_SECONDS):
                    return None
            if download.ended.is_set():
                return None
            download.sizes[model] = download.size(model)
            download.finished.add(model)
            download.parts.pop(model, None)
        return None

    def _pull(self, download: _Download, model: str) -> None:
        client = OllamaClient()
        if is_installed(model, client.installed_models()):
            return  # Asking again could bring a newer version.
        if download.sizes[model] is None:
            download.sizes[model] = _size(model, look_up=True)
        for line in client.pull(model, _RUNNERS.get(model)):
            if download.ended.is_set():
                return
            download.problem, download.status = None, "downloading"
            digest, total = line.get("digest"), line.get("total")
            if digest and total:
                parts = download.parts.setdefault(model, {})
                parts[digest] = (line.get("completed", 0), total)

    def _explain(self, model: str, error: str, attempts: int) -> Trouble | None:
        """Say why a download failed, or None if it is worth another attempt."""
        if "file does not exist" in error:
            return Trouble(
                f"There is no AI model called {model}. Check its name in your settings.", error
            )
        if re.search(r"requires ollama version|newer version of ollama", error, re.IGNORECASE):
            return Trouble(f"Update Ollama. This version is too old for {model}.", error)
        if "no space left" in error or "not enough space" in error:
            with self._lock:
                problem = self._find_space_problem()
            message = "The disk is full."
            if problem:
                message += f" {problem.message}"
            else:
                message += " Free up some space and try again. What is downloaded is kept."
            return Trouble(message, error)
        if attempts < _ATTEMPTS:
            return None
        return Trouble(
            "The download stopped. Check your internet connection and try again. "
            "What is downloaded is kept.",
            error,
        )

    def _find_space_problem(self) -> Trouble | None:
        """Say if what is being downloaded clearly doesn't fit. Needs the lock."""
        needed = sum(
            download.remaining()
            for download in self._downloads.values()
            if download.status != "failed"
        )
        free = free_bytes(self._folder())
        if free is None or free >= needed:
            return None
        needs, has = needed_and_free(needed, free)
        return Trouble(
            f"This needs {needs}, but only {has} is free. Free up some space and try again.",
            "",
        )


def _missing_models() -> dict[OfferName, list[str]]:
    installed = OllamaClient().installed_models(timeout_seconds=CHECK_TIMEOUT_SECONDS)
    # In the order that they are used. Footage is looked at before there is a story.
    looks_at_footage = [get_setting("OLLAMA_MODEL")] if ai_helper.is_used_for_analysis() else []
    models = dict.fromkeys([*looks_at_footage, *director_models(installed)])
    needed = [model for model in models if model and not is_installed(model, installed)]
    # It would only be used where people didn't choose another model.
    is_better = not (get_setting("VIDEO_STORY_MODEL") and get_setting("VIDEO_STORY_VISION_MODEL"))
    is_better = is_better and not is_installed(BEST_MODEL, {*installed, *needed})
    return {"needed": needed, "better_director": [BEST_MODEL] if is_better else []}


# Sizes that were looked up. They rarely change.
_looked_up: dict[str, int] = {}


def _known_size(model: str) -> int | None:
    return _looked_up.get(model) or _KNOWN_BYTES.get(model)


def _size(model: str, *, look_up: bool = False) -> int | None:
    """Return how large a model is, or None. The editor's own models are only looked up if asked."""
    if model not in _looked_up and (look_up or model not in _KNOWN_BYTES):
        try:
            _looked_up[model] = _look_up_size(model)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            _LOGGER.info("Could not look up the size of %s: %s", model, exc)
    return _known_size(model)


def _look_up_size(model: str) -> int:
    """Ask where Ollama gets its models. A name can start with another website."""
    *path, name = full_name(model).split("/")
    website = f"https://{path.pop(0)}" if len(path) > 2 else get_setting("OLLAMA_REGISTRY_URL")
    name, tag = name.split(":")
    request = Request(
        f"{website}/v2/{'/'.join([*(path or ['library']), name])}/manifests/{tag}",
        headers={"Accept": "application/vnd.docker.distribution.manifest.v2+json"},
    )
    with urlopen(request, timeout=CHECK_TIMEOUT_SECONDS) as response:
        manifest = json.loads(response.read())
    return manifest["config"]["size"] + sum(layer["size"] for layer in manifest["layers"])


def _sum(sizes: list[int | None]) -> int | None:
    known = [size for size in sizes if size is not None]
    return sum(known) if len(known) == len(sizes) else None


def free_bytes(projects: Path) -> int | None:
    """Return how much space is free on the disk that has Ollama's models, or None if unknown."""
    host = _host()
    models = _models_folder()
    # Unlike Path.is_dir(), this is False for a folder that only another user can open.
    if models and os.path.isdir(models):
        folder = Path(models)
    elif host == "host.docker.internal":
        # From inside Docker, only the shared projects folder is on the Mac's own disk.
        if (models or "").startswith("/Volumes/") or _is_on_external_disk(projects):
            return None
        folder = projects
    elif host == "ollama":
        folder = Path("/")  # Docker keeps this next to Ollama's volume.
    elif host in {"127.0.0.1", "localhost", "::1"}:
        folder = Path.home()
    else:
        return None  # It is on another computer.
    try:
        return shutil.disk_usage(folder).free
    except OSError:
        return None


def _host() -> str | None:
    return urlsplit(OllamaClient().base_url).hostname


def _models_folder() -> str | None:
    """Return where Ollama keeps its models. It only says so about one that is there."""
    client = OllamaClient()
    try:
        for model in sorted(client.installed_models(timeout_seconds=CHECK_TIMEOUT_SECONDS)):
            found = re.search(r"^FROM (/.+)/blobs/", client.modelfile(model), re.MULTILINE)
            if found:
                return found[1]
    except ModelClientError:
        pass
    return None


def _is_on_external_disk(folder: Path) -> bool:
    """Whether Docker got the folder from another disk of the Mac."""
    try:
        mounts = Path("/proc/self/mountinfo").read_text(encoding="utf-8").splitlines()
    except OSError:
        return False
    return any(
        "/Volumes" in line and folder.is_relative_to(line.split()[4])
        for line in mounts
        if line.split()[4] != "/"
    )
