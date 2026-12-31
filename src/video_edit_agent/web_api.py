"""Small HTTP API for the local-first web editor.

The API manages project folders and source-media ingestion. Editing and analysis
remain delegated to the existing video-agent pipeline.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import tempfile
import threading
import uuid
from collections import Counter
from collections.abc import Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal, get_args

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import (
    BaseModel,
    Field,
    StringConstraints,
    ValidationError,
    field_validator,
    model_validator,
)

from . import ai_helper
from .ai_helper import AiHelperError, Trouble
from .ai_models import ModelDownloads, NotEnoughSpaceError, Offer, OfferName
from .atomic_io import write_json_atomic
from .config import get_setting
from .disk_space import FULL, free_bytes, is_full, needed_and_free
from .editing.ollama_client import ModelClientError, OllamaClient
from .editing.timeline_schemas import DraftTimelineClip, ProjectDraftTimeline
from .editing.web_transitions import plan_transitions
from .film_changes import NO_DIFFERENCE, ChangedFilm, change_film
from .film_draft import Cut, cut_of, cut_story, first_draft, short_of_footage, usable_beats
from .film_notes import NotePlan, choose_note_models, plan_note
from .film_story import (
    MIN_BEATS,
    FilmStoryError,
    ModelMissingError,
    StoryIdea,
    choose_models,
    write_film_story,
)
from .jobs import JobKind, Jobs, JobStopped, Watch, made_progress
from .media import discover_videos, probe_video
from .media_runner import MediaError
from .moments import measure_videos, read_ratings, unmeasured
from .preview_copies import CopyMaker, copy_path
from .rendering.shot_renderer import (
    RenderError,
    estimate_render_bytes,
    render_approved_shot_timeline,
)
from .runtime_capabilities import probe_runtime_capabilities
from .storage_cleanup import remove_unused_frames
from .understanding.pipeline import understand_folder
from .understanding.saved_progress import analysis_so_far, finish_without_ai
from .understanding.schemas import VideoScene, VideoUnderstanding
from .uploads import ArrivedFile, UploadError, receive_files

_LOGGER = logging.getLogger(__name__)

PROJECTS_DIR = Path(os.environ.get("VIDEO_PROJECTS_DIR", "/workspace/projects")).resolve()
MAX_UPLOAD_BYTES = 20 * 1024 * 1024 * 1024
# In the names of the folders that uploads arrive in, beside the projects.
UPLOAD_FOLDER = "-upload-"
VIDEO_EXTENSIONS = {".mp4", ".mov", ".m4v", ".mkv", ".avi", ".webm"}

# A video can be replaced by another one with the same name, so browsers must ask before
# playing one that they kept.
CHECK_FOR_CHANGES = {"Cache-Control": "no-cache"}

# Each film waiting to be exported, as it was when that was asked for.
EXPORTED_FILMS = Path(".video-agent") / "exports"

ACTIVE_ANALYSIS_STATUSES = {"queued", "running"}
# How often to look whether the AI helper can go on with the analyses that wait for it.
CHECK_PAUSED_SECONDS = 3
# The export allows the same, because a video's length is rounded.
VIDEO_END_TOLERANCE = 0.01
EDIT = "edit.json"
OLD_EDIT = Path(".video-agent") / "edit-decisions.json"
# Raise this when an older editor could no longer read the file without losing something.
EDIT_FORMAT_VERSION = 2
DIRECTOR_STORY = Path(".video-agent") / "director-story.json"
# What the director made of a note, until a page opens the changed film.
DIRECTOR_NOTE = Path(".video-agent") / "director-note.json"
# How many of the director's stories to remember, so that asking again gives another one.
REMEMBERED_STORIES = 6
# Before format 2, the story in use was saved here instead of in the Edit.
OLD_STORY = Path(".video-agent") / "story-accepted.json"

# The editor used to fill this in, so projects have it without anyone having written it.
OLD_SAMPLE_BRIEF = (
    "A relaxed, cinematic travel film with a sense of discovery. "
    "Let the landscapes breathe, with a few energetic moments."
)

# Jobs run in this process, so in-process state is enough to coordinate them.
# Hold the lock only for short project.json updates, never during uploads or jobs, and never
# while adding a job.
_project_lock = threading.RLock()
_active_uploads: Counter[str] = Counter()
# Projects whose analysis waits for the AI helper. It has no job meanwhile, so it holds up nothing.
_paused_analyses: set[str] = set()
# Projects whose first draft waits for Ollama or for a model to be downloaded.
_waiting_drafts: set[str] = set()
_model_downloads = ModelDownloads(lambda: PROJECTS_DIR)
_copies = CopyMaker()
# Exports have their own line, because a story can be written beside one. The oldest always goes
# first. Analysis waits until there are none, so that the film is ready sooner.
_exports = Jobs(lambda project_id, change: _note(_project_path(project_id), change))
_jobs = Jobs(lambda project_id, change: _note(_project_path(project_id), change), ahead=_exports)
_paused_watch = Watch(lambda: _continue_waiting_work(), lambda: CHECK_PAUSED_SECONDS)


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    _jobs.start()
    _exports.start()
    _continue_jobs()
    _model_downloads.continue_after_restart()
    _paused_watch.start()
    yield
    _paused_watch.close()
    _model_downloads.close()
    _jobs.close()
    _exports.close()
    _copies.close()


app = FastAPI(title="Video Edit Agent API", version="0.1.0", lifespan=_lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH"],
    allow_headers=["*"],
)
# Reject other host names so a website cannot reach this API through DNS rebinding.
# "web-api" is the Compose service name that the Vite development proxy sends.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "web-api"])


@app.exception_handler(OSError)
async def _say_if_the_disk_is_full(_request: Request, exc: OSError) -> JSONResponse:
    if not is_full(exc):
        raise exc
    return JSONResponse({"detail": FULL}, status_code=507)


class EditClip(BaseModel):
    clip_id: str = Field(min_length=1, max_length=100)
    # The Scene it came from or overlapped most when saved. It doesn't limit the Clip.
    scene_id: str = Field(min_length=1, max_length=100)
    source_video_path: str = Field(min_length=1, max_length=500)
    start_seconds: float = Field(ge=0)
    end_seconds: float = Field(gt=0)
    included: bool = True
    transition: Literal["Cut", "Cross dissolve", "Fade through black", "Wipe", "Slide"] = "Cut"
    # The part of the accepted story this clip belongs to, counted from 0.
    beat: int | None = Field(default=None, ge=0, le=20)

    @field_validator("transition", mode="before")
    @classmethod
    def rename_legacy_fade(cls, value: object) -> object:
        """Accept the earlier name for a fade through black."""
        return "Fade through black" if value == "Fade" else value

    @model_validator(mode="after")
    def validate_interval(self):
        if self.end_seconds <= self.start_seconds:
            raise ValueError("end_seconds must be greater than start_seconds")
        return self


Shape = Literal["16:9", "9:16", "1:1"]


class AcceptedBeat(BaseModel):
    name: str = Field(max_length=120)
    line: str = Field(max_length=300)


class FollowedNote(BaseModel):
    """A note to the AI director that made this film what it is."""

    note: str = Field(max_length=500)
    # What changed.
    reply: str = Field(max_length=5000)
    # The Scenes it took out, so that later notes don't bring them back.
    left_out: list[str] = Field(default=[], max_length=2000)


class AcceptedStory(BaseModel):
    """The story in use, in the person's own words."""

    title: str = Field(max_length=120)
    idea: str = Field(max_length=500)
    beats: list[AcceptedBeat] = Field(max_length=20)
    # Why the AI director chose it, and the Scenes that this is about.
    why: str | None = Field(default=None, max_length=600)
    why_scene_ids: list[str] | None = Field(default=None, max_length=2000)
    # The notes that changed the film, oldest first.
    notes: list[FollowedNote] | None = Field(default=None, max_length=1000)


class PreviousFilm(BaseModel):
    """The film that "Go back" returns to. The shape isn't part of it."""

    clips: list[EditClip] = Field(min_length=1, max_length=2000)
    story: AcceptedStory | None = None


class Edit(BaseModel):
    """What the person chose for the film. Clips are in the order they play."""

    shape: Shape
    clips: list[EditClip] = Field(max_length=2000)
    story: AcceptedStory | None = None
    previous: PreviousFilm | None = None


class EditSave(Edit):
    # A page without Clips leaves them out, so that it can't remove a draft it doesn't know about.
    clips: list[EditClip] = Field(default=[], max_length=2000)
    # The saved revision these changes were made to. 0 means nothing was saved yet.
    revision: int = Field(ge=0)


class DirectorBeat(AcceptedBeat):
    scene_ids: list[str] = Field(max_length=2000)


class DirectorStory(AcceptedStory):
    """A story that the AI director wrote, with the Scenes of each beat."""

    beats: list[DirectorBeat] = Field(max_length=20)


class DraftRequest(BaseModel):
    # The saved revision that the draft replaces.
    revision: int = Field(ge=0)
    # Without a story, the words in the description choose the Scenes.
    story: DirectorStory | None = None
    # Cut every Clip again, instead of keeping those that the person changed.
    start_over: bool = False
    # Change the film as the director planned for this note, instead of cutting another one.
    note: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def _check(self) -> DraftRequest:
        if self.story is None and not self.start_over and self.note is None:
            raise ValueError("A draft without a story starts over")
        return self


class NoteRequest(BaseModel):
    note: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


Resolution = Literal["720p", "1080p", "4k"]
FrameRate = Literal[24, 30, 60]


class ExportRequest(BaseModel):
    # The saved revision to export, so that the film is the one the person sees.
    revision: int = Field(ge=0)
    resolution: Resolution = "1080p"
    frame_rate: FrameRate = 30


ProjectName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


Brief = Annotated[str, StringConstraints(max_length=5000)]
TargetDuration = Annotated[str, StringConstraints(max_length=40)]


class ProjectCreate(BaseModel):
    name: ProjectName
    brief: Brief = ""
    target_duration: TargetDuration = "60–90 seconds"
    # The film's first shape. Once the Edit is saved, its shape is the one that counts.
    format: str = Field(default="16:9", max_length=40)


class CopyRequest(BaseModel):
    # Paths such as "source/clip.mov", those needed first at the start.
    videos: list[str] = Field(max_length=2000)


class ProjectChange(BaseModel):
    """The details to change. Those left out stay as they are, so the defaults are never used."""

    name: ProjectName = ""
    brief: Brief = ""
    target_duration: TargetDuration = ""


def _project_path(project_id: str) -> Path:
    if not re.fullmatch(r"[a-f0-9]{32}", project_id):
        raise HTTPException(status_code=404, detail="Project not found")
    path = (PROJECTS_DIR / project_id).resolve()
    if not path.is_relative_to(PROJECTS_DIR):
        raise HTTPException(status_code=404, detail="Project not found")
    return path


def _read_project(path: Path) -> dict:
    metadata = path / "project.json"
    if not metadata.is_file():
        raise HTTPException(status_code=404, detail="Project not found")
    project = json.loads(metadata.read_text(encoding="utf-8"))
    if project.get("brief") == OLD_SAMPLE_BRIEF:
        project["brief"] = ""
    return project


def _write_project(path: Path, project: dict) -> None:
    write_json_atomic(path / "project.json", project)


def _update_project(path: Path, change: Callable[[dict], None]) -> dict:
    """Apply a change to the latest saved project so concurrent updates are kept."""
    with _project_lock:
        project = _read_project(path)
        change(project)
        project["updated_at"] = datetime.now(UTC).isoformat()
        _write_project(path, project)
        return project


def _note(path: Path, change: Callable[[dict], None]) -> None:
    """Save something about the app's own work. It isn't a change to the project."""
    with _project_lock:
        project = _read_project(path)
        change(project)
        _write_project(path, project)


def _continue_jobs() -> None:
    """Continue what the server was doing when it stopped."""
    if not PROJECTS_DIR.is_dir():
        return
    _remove_unfinished_uploads()
    projects = {}
    for directory in PROJECTS_DIR.iterdir():
        if (directory / "project.json").is_file():
            try:
                projects[directory.name] = _read_project(directory)
            except (OSError, ValueError) as exc:
                _LOGGER.warning("Could not check project %s at startup: %s", directory.name, exc)
    with _project_lock:
        _paused_analyses.clear()
        _paused_analyses.update(
            name for name, project in projects.items() if project.get("analysis_status") == "paused"
        )
        _waiting_drafts.clear()
        _waiting_drafts.update(
            name for name, project in projects.items() if project.get("story_waits_for")
        )
    # Exports first, so that no analysis begins only to wait for them.
    exporting = {name: _waiting_exports(project) for name, project in projects.items()}
    asked = {name: exports[0]["created_at"] for name, exports in exporting.items() if exports}
    for project_id in sorted(asked, key=lambda name: asked[name]):
        try:
            _exports.continue_after_restart(EXPORT, project_id, projects[project_id])
        except (OSError, ValueError, HTTPException) as exc:
            _LOGGER.warning("Could not continue exports of project %s: %s", project_id, exc)
    # The one opened last goes first, then the others in the order they last changed.
    opened = max(projects, key=lambda name: projects[name].get("opened_at", ""), default=None)
    if opened:
        _jobs.open_project(opened)
    waiting = sorted(projects, key=lambda name: projects[name].get("updated_at", ""))
    for project_id in sorted(waiting, key=lambda name: name != opened):
        for kind in (STORY, ANALYSIS, RATE_MOMENTS):
            try:
                _jobs.continue_after_restart(kind, project_id, projects[project_id])
            except (OSError, ValueError, HTTPException) as exc:
                _LOGGER.warning("Could not continue project %s: %s", project_id, exc)


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/api/ai-helper")
def get_ai_helper() -> dict[str, Trouble | None]:
    """Say what keeps the AI from working now, or else what may go wrong. Editing always works."""
    problem = ai_helper.find_problem()
    return {"problem": problem, "warning": None if problem else ai_helper.find_warning()}


@app.get("/api/ai-models")
def get_ai_models() -> dict[OfferName, Offer | None]:
    """Say which AI models can be downloaded, how large they are and how far a download is."""
    return _model_downloads.offers()


@app.post("/api/ai-models/{offer}/download", status_code=202)
def download_ai_models(offer: OfferName) -> dict[OfferName, Offer | None]:
    """Start a download, or continue one. It goes on without the page."""
    PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
    try:
        _model_downloads.start(offer)
    except AiHelperError as exc:
        raise HTTPException(status_code=409, detail=exc.trouble.message) from exc
    except NotEnoughSpaceError as exc:
        raise HTTPException(status_code=507, detail=str(exc)) from exc
    return _model_downloads.offers()


@app.post("/api/ai-models/{offer}/stop")
def stop_ai_models(offer: OfferName) -> dict[OfferName, Offer | None]:
    """Stop a download. The next one goes on from there."""
    _model_downloads.stop(offer)
    return _model_downloads.offers()


@app.get("/api/projects/{project_id}/capabilities")
def get_runtime_capabilities(project_id: str) -> dict:
    """Expose the project-specific, secret-free tool and skill allowlists."""
    path = _project_path(project_id)
    _read_project(path)
    return probe_runtime_capabilities(path).prompt_context()


@app.get("/api/projects")
def list_projects() -> list[dict]:
    PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
    projects = []
    for directory in PROJECTS_DIR.iterdir():
        if directory.is_dir() and (directory / "project.json").is_file():
            try:
                projects.append(_for_page(_read_project(directory)))
            except (OSError, json.JSONDecodeError):
                continue
    return sorted(projects, key=lambda item: item["updated_at"], reverse=True)


@app.post("/api/projects", status_code=201)
def create_project(request: ProjectCreate) -> dict:
    PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
    project_id = uuid.uuid4().hex
    path = PROJECTS_DIR / project_id
    (path / "source").mkdir(parents=True)
    now = datetime.now(UTC).isoformat()
    project = {
        "id": project_id,
        "name": request.name,
        "brief": request.brief,
        "target_duration": request.target_duration,
        "format": request.format,
        "media": [],
        "analysis_status": "not_started",
        "analysis_progress": {},
        "opened_at": now,
        "created_at": now,
        "updated_at": now,
    }
    _write_project(path, project)
    _jobs.open_project(project_id)
    return project


def _check_upload(file: ArrivedFile) -> None:
    """Refuse a file as soon as it is clear that it can't be added."""
    if not file.name or Path(file.name).suffix.lower() not in VIDEO_EXTENSIONS:
        name = file.name or "unnamed file"
        raise HTTPException(status_code=400, detail=f"Unsupported video file: {name}")
    if file.size > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail=f"{file.name} exceeds the 20 GB upload limit")


def _upload_problem(size: int) -> str | None:
    """Say so if videos of this size clearly don't fit."""
    free = free_bytes(PROJECTS_DIR)
    if free is None or free >= size:
        return None
    needs, has = needed_and_free(size, free)
    return (
        f"These videos need {needs}, but only {has} is free. "
        "Free up some space, or choose fewer videos."
    )


@app.get("/api/disk-space")
def check_disk_space(upload_bytes: Annotated[int, Query(ge=0)]) -> dict:
    """Say whether videos of this size fit, before anybody waits for their upload."""
    message = _upload_problem(upload_bytes)
    return {"problem": Trouble(message, "") if message else None}


async def _save_uploads(project_id: str, path: Path, request: Request) -> dict:
    """Add a batch of videos to the project, or leave the project unchanged."""
    source_dir = path / "source"
    source_dir.mkdir(parents=True, exist_ok=True)
    promoted: list[Path] = []
    try:
        # Stage the complete batch outside the project folder so analysis cannot
        # discover partially uploaded media. Promote files only after every
        # upload has passed validation and its size limit.
        with tempfile.TemporaryDirectory(
            prefix=f".{project_id}{UPLOAD_FOLDER}", dir=PROJECTS_DIR
        ) as staging_directory:
            content_type = request.headers.get("content-type", "")
            files = await receive_files(
                content_type, request.stream(), Path(staging_directory), _check_upload
            )
            if not files:
                raise HTTPException(status_code=400, detail="Choose at least one video file")
            saved = []
            for file in files:
                destination = source_dir / file.name
                while True:
                    try:
                        # Hard-link promotion is atomic and fails rather than
                        # overwriting a filename created by a concurrent upload.
                        os.link(file.path, destination)
                        break
                    except FileExistsError:
                        name = Path(file.name)
                        unique = f"{name.stem}-{uuid.uuid4().hex[:8]}{name.suffix.lower()}"
                        destination = source_dir / unique
                promoted.append(destination)
                file.path.unlink()
                saved.append(
                    {
                        "name": destination.name,
                        "size_bytes": file.size,
                        "path": str(destination),
                    }
                )

            def add_media(project: dict) -> None:
                project["media"].extend(saved)
                project["analysis_status"] = "not_started"
                project["analysis_progress"] = {}

            return _update_project(path, add_media)
    except Exception as exc:
        # If promotion or metadata persistence fails, leave neither orphaned
        # source files nor a partially committed upload batch.
        for destination in promoted:
            destination.unlink(missing_ok=True)
        if isinstance(exc, UploadError):
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if is_full(exc):
            detail = "Your disk filled up, so these videos weren't added. "
            detail += "Free up some space and try again."
            raise HTTPException(status_code=507, detail=detail) from exc
        raise


def _remove_unfinished_uploads() -> None:
    """Remove what is left of uploads that ended with the server."""
    for folder in PROJECTS_DIR.iterdir():
        if re.match(rf"\.[0-9a-f]{{32}}{UPLOAD_FOLDER}", folder.name):
            shutil.rmtree(folder, ignore_errors=True)


@app.post("/api/projects/{project_id}/media", status_code=201)
async def upload_media(project_id: str, request: Request) -> dict:
    """Add videos, sent as the "files" of a form. They are saved while they arrive."""
    path = _project_path(project_id)
    # Register the upload under the lock so that analysis cannot start part-way through it.
    with _project_lock:
        if _read_project(path).get("analysis_status") in ACTIVE_ANALYSIS_STATUSES:
            raise HTTPException(
                status_code=409, detail="Wait for analysis to finish before adding footage"
            )
        size = request.headers.get("content-length", "")
        problem = _upload_problem(int(size)) if size.isdigit() else None
        if problem:
            raise HTTPException(status_code=507, detail=problem)
        _active_uploads[project_id] += 1
    try:
        return await _save_uploads(project_id, path, request)
    finally:
        with _project_lock:
            _active_uploads[project_id] -= 1
            if not _active_uploads[project_id]:
                del _active_uploads[project_id]


def _for_page(project: dict) -> dict:
    """Add what its work is waiting for, which isn't saved because it can change at any time."""
    progress = project.get("analysis_progress") or {}
    if progress.get("event") != "waiting" or not _exports.is_busy():
        return project
    return {**project, "analysis_progress": {**progress, "waits_for_export": True}}


@app.get("/api/projects/{project_id}")
def get_project(project_id: str) -> dict:
    return _for_page(_read_project(_project_path(project_id)))


@app.post("/api/projects/{project_id}/open")
def open_project(project_id: str) -> dict:
    """Return a project that the person is opening, and put its work before other projects'."""
    path = _project_path(project_id)
    with _project_lock:
        project = {**_read_project(path), "opened_at": datetime.now(UTC).isoformat()}
        _write_project(path, project)  # Opening isn't a change, so updated_at stays.
    if project.get("analysis_status") == "completed":
        # Earlier editors saved a first draft only once the person changed it. If the AI director
        # is making it, or could not, there will be one later.
        if project.get("story_status") not in {"running", "failed"}:
            _save_simple_draft(path)
        _rate_moments_if_needed(project_id)
    _jobs.open_project(project_id)
    return _for_page(project)


@app.patch("/api/projects/{project_id}")
def change_project(project_id: str, request: ProjectChange) -> dict:
    changes = request.model_dump(exclude_unset=True)
    return _update_project(_project_path(project_id), lambda project: project.update(changes))


def _analysis_to_extend(path: Path) -> VideoUnderstanding | None:
    """Return the last finished analysis if some footage isn't in it, so only that is analyzed.

    The footage may have been added since, or have failed. Otherwise the person asked for all of
    it to be analyzed again.
    """
    try:
        finished = VideoUnderstanding.model_validate_json(
            (path / ".video-agent" / "understanding.json").read_bytes()
        )
    except FileNotFoundError:
        return None
    except ValidationError as exc:
        _LOGGER.warning("Analyzing all footage of project %s again: %s", path.name, exc)
        return None
    known = {scene.source_video_path for scene in finished.scenes}
    videos = {video.relative_to(path).as_posix() for video in discover_videos(path)}
    return finished if videos - known or not finished.is_complete else None


@_copies.paused()
def _run_project_analysis(project_id: str, pause_point: Callable[[], None]) -> None:
    """Run the existing resumable understanding pipeline as a job."""
    path = _project_path(project_id)
    started = _read_project(path)
    run, without_ai = started.get("analysis_run"), started.get("analysis_without_ai", False)

    def check_wanted(project: dict) -> None:
        """End the job if the person stopped this analysis, even if they continued it since."""
        is_active = project.get("analysis_status") in ACTIVE_ANALYSIS_STATUSES
        if not is_active or project.get("analysis_run") != run:
            raise JobStopped

    def set_analysis(
        status: str,
        progress: dict,
        error: str | None = None,
        *,
        details: str | None = None,
        saved_work: bool = False,
        ask_director: bool = False,
    ) -> None:
        def change(project: dict) -> None:
            check_wanted(project)
            if ask_director:
                _start_story(project)
            if saved_work:
                made_progress(project, ANALYSIS.name)
            project["analysis_status"] = status
            project["analysis_progress"] = progress
            project["analysis_error"] = error
            project["analysis_error_details"] = details
            if status == "paused":
                _paused_analyses.add(project_id)

        _update_project(path, change)

    def report(event: str, details: dict) -> None:
        pause_point()
        if event == "waiting_for_scene":
            check_wanted(_read_project(path))
            return
        saved_work = event == "scene_detection_completed" or (
            event == "scene_completed" and details["described"] and not details["reused"]
        )
        set_analysis("running", {"event": event, **details}, saved_work=saved_work)

    set_analysis("running", {"event": "starting"})
    try:
        if without_ai:
            model = get_setting("OLLAMA_MODEL") or ""
            result = finish_without_ai(path, _videos_in(path), model)
        else:
            result = _understand(path, report)
        # Before the result is saved, so that a restart meanwhile continues from the checkpoint.
        measure_videos(
            path,
            [scene.source_video_path for scene in result.scenes],
            pause_point=pause_point,
            on_video=lambda video, done, total: report(
                "rating_moments",
                {"video_path": video, "completed_videos": done, "total_videos": total},
            ),
        )
        check_wanted(_read_project(path))
        artifact = path / ".video-agent" / "understanding.json"
        write_json_atomic(artifact, result.model_dump(mode="json"))
        if not result.unfinished_videos:  # Searching them goes on from there.
            (path / ".video-agent" / "understanding-checkpoint.json").unlink(missing_ok=True)
        remove_unused_frames(path)
        director_makes_draft = not without_ai and _director_makes_first_draft(path)
        if not director_makes_draft:
            _save_simple_draft(path)
        # Saved together, so that the page and a restarted server know that a draft is coming.
        set_analysis(
            "completed",
            {
                "event": "completed",
                "video_count": result.video_count,
                "scene_count": result.scene_count,
            },
            ask_director=director_makes_draft,
        )
        if director_makes_draft:
            _jobs.add(STORY, project_id)
    except AiHelperError as exc:
        # The Scenes are found. The rest continues once the AI helper can work.
        progress = {**_read_project(path).get("analysis_progress", {}), "event": "paused"}
        set_analysis("paused", progress, exc.trouble.message, details=exc.trouble.details)
    except Exception as exc:
        remove_unused_frames(path)
        known = Trouble(FULL, str(exc)) if is_full(exc) else ai_helper.explain(exc)
        trouble = known or Trouble(str(exc), "")
        set_analysis(
            "failed", {"event": "failed"}, trouble.message, details=trouble.details or None
        )


def _understand(path: Path, report: Callable[[str, dict], None]) -> VideoUnderstanding:
    capabilities = probe_runtime_capabilities(path)
    capabilities.require("inspect_media", "scene_understanding", "visual_analysis")
    return understand_folder(
        path,
        provider=get_setting("VISION_PROVIDER") or "ollama",
        extend=_analysis_to_extend(path),
        progress_callback=report,
        check_memory=False,
        check_model=ai_helper.check_for_analysis if ai_helper.is_used_for_analysis() else None,
    )


def _videos_in(path: Path) -> list[str]:
    return [video.relative_to(path).as_posix() for video in discover_videos(path)]


def _queue_analysis(project: dict, *, without_ai: bool = False) -> None:
    project["analysis_status"] = "queued"
    # Whether to finish with the Scenes found so far.
    project["analysis_without_ai"] = without_ai
    if without_ai:
        _choose_simple_draft(project)
    project["analysis_run"] = uuid.uuid4().hex
    project["analysis_error"] = None
    project["analysis_error_details"] = None
    project["analysis_progress"] = {"event": "queued"}


def _continue_waiting_work() -> None:
    _continue_paused_analyses()
    _continue_waiting_drafts()


def _continue_waiting_drafts() -> None:
    """Make the first drafts that waited for Ollama or for a model, once the director can work."""
    if not _waiting_drafts or ai_helper.find_problem() or _missing_for_director():
        return
    for project_id in list(_waiting_drafts):
        try:
            path = _project_path(project_id)
            with _project_lock:
                _waiting_drafts.discard(project_id)
                project = _read_project(path)
                # The person may have tried again, or chosen a simple draft.
                waits = project.get("story_waits_for") and project.get("story_status") == "failed"
                can_start = waits and project.get("analysis_status") == "completed"
                if not can_start or not _director_makes_first_draft(path):
                    continue
                _update_project(path, _start_story)
            _jobs.add(STORY, project_id)
        except (OSError, ValueError, HTTPException) as exc:
            _LOGGER.warning("Could not make a draft for project %s: %s", project_id, exc)


def _continue_paused_analyses() -> None:
    """Continue the analyses that wait for the AI helper, once it can work."""
    if not _paused_analyses:
        return
    problem = ai_helper.find_analysis_problem() if ai_helper.is_used_for_analysis() else None
    for project_id in list(_paused_analyses):
        try:
            _continue_paused_analysis(project_id, problem)
        except (OSError, ValueError, HTTPException) as exc:
            _LOGGER.warning("Could not continue project %s: %s", project_id, exc)


def _continue_paused_analysis(project_id: str, problem: Trouble | None) -> None:
    path = _project_path(project_id)
    with _project_lock:
        project = _read_project(path)
        if project.get("analysis_status") != "paused":
            _paused_analyses.discard(project_id)  # The person stopped it or started it again.
            return
        if problem is not None:
            if project.get("analysis_error") != problem.message:
                trouble = {
                    "analysis_error": problem.message,
                    "analysis_error_details": problem.details,
                }
                _note(path, lambda project: project.update(trouble))
            return
        if project_id in _active_uploads or project.get("story_status") == "running":
            return  # It continues after that.
        _update_project(path, _queue_analysis)
        _paused_analyses.discard(project_id)
    _jobs.add(ANALYSIS, project_id)


@app.post("/api/projects/{project_id}/analyze", status_code=202)
def start_project_analysis(project_id: str) -> dict:
    path = _project_path(project_id)

    with _project_lock:
        project = _read_project(path)
        if project.get("analysis_status") in ACTIVE_ANALYSIS_STATUSES:
            return project
        if project_id in _active_uploads:
            raise HTTPException(
                status_code=409, detail="Wait for the upload to finish before analysis"
            )
        if project.get("story_status") == "running":
            raise HTTPException(status_code=409, detail="Wait for the AI director to finish first")
        if not project.get("media"):
            raise HTTPException(status_code=400, detail="Upload at least one video before analysis")
        _update_project(path, _queue_analysis)
    _jobs.add(ANALYSIS, project_id)
    return _read_project(path)


@app.post("/api/projects/{project_id}/analysis/without-ai", status_code=202)
def finish_analysis_without_ai(project_id: str) -> dict:
    """Go on with the Scenes found so far, described or not. A first film has no story then.

    Analyzing again describes the others later, and leaves the film as it is.
    """
    path = _project_path(project_id)
    with _project_lock:
        project = _read_project(path)
        if project.get("analysis_status") not in {"paused", "stopped"}:
            raise HTTPException(status_code=409, detail="The analysis isn't waiting any more")
        if project_id in _active_uploads:
            raise HTTPException(status_code=409, detail="Wait for the upload to finish first")
        if not analysis_so_far(path, _videos_in(path))["scenes"]:
            raise HTTPException(
                status_code=409,
                detail="There are no Scenes yet. Continue the analysis to find some.",
            )
        _update_project(path, lambda project: _queue_analysis(project, without_ai=True))
        _paused_analyses.discard(project_id)
    _jobs.add(ANALYSIS, project_id)
    return _read_project(path)


@app.post("/api/projects/{project_id}/analysis/stop")
def stop_project_analysis(project_id: str) -> dict:
    """Stop an analysis and keep what is finished. Analyzing again carries on from there.

    A Scene that the model is describing is still finished and kept, but nothing after it.
    """

    def stop(project: dict) -> None:
        if project.get("analysis_status") in {*ACTIVE_ANALYSIS_STATUSES, "paused"}:
            project["analysis_status"] = "stopped"
            project["analysis_progress"] = {
                **project.get("analysis_progress", {}),
                "event": "stopped",
            }

    return _update_project(_project_path(project_id), stop)


def _show_analysis_waiting(project: dict) -> None:
    if project.get("analysis_status") in ACTIVE_ANALYSIS_STATUSES:  # It may have been stopped.
        progress = project.get("analysis_progress", {})
        if progress.get("event") != "waiting":
            progress = {**progress, "event": "waiting", "event_before": progress.get("event")}
        project["analysis_status"] = "queued"
        project["analysis_progress"] = progress


def _show_analysis_running(project: dict) -> None:
    progress = project.get("analysis_progress", {})
    if (
        project.get("analysis_status") in ACTIVE_ANALYSIS_STATUSES
        and progress.get("event") == "waiting"
    ):
        event = progress.get("event_before") or "starting"
        project["analysis_status"] = "running"
        project["analysis_progress"] = {**progress, "event": event}


def _give_up_analysis(project: dict) -> None:
    project["analysis_status"] = "failed"
    project["analysis_progress"] = {"event": "failed"}
    project["analysis_error"] = (
        "The editor stopped unexpectedly each time it analyzed this footage. "
        "What was finished is kept. Retry to continue."
    )
    project["analysis_error_details"] = None


ANALYSIS = JobKind(
    name="analysis",
    order=1,
    run=lambda project_id, pause_point: _run_project_analysis(project_id, pause_point),
    is_active=lambda project: project.get("analysis_status") in ACTIVE_ANALYSIS_STATUSES,
    show_waiting=_show_analysis_waiting,
    give_up=_give_up_analysis,
    show_running=_show_analysis_running,
    gives_way=True,
)


def _used_videos(path: Path) -> list[str]:
    return [scene["source_video_path"] for scene in _found_scenes(path)]


def _rate_moments_if_needed(project_id: str) -> None:
    """Rate the moments of a project that an earlier editor analyzed."""
    path = _project_path(project_id)
    try:
        if not unmeasured(path, _used_videos(path)):
            return
    except (OSError, ValueError, LookupError) as exc:
        _LOGGER.warning("Could not check the moments of project %s: %s", project_id, exc)
        return
    with _project_lock:
        if _read_project(path).get("moments_status") == "running":
            return
        _note(path, lambda project: project.update(moments_status="running"))
    _jobs.add(RATE_MOMENTS, project_id)


def _rate_moments(project_id: str, pause_point: Callable[[], None]) -> None:
    path = _project_path(project_id)
    try:
        measure_videos(path, _used_videos(path), pause_point=pause_point)
    except Exception:
        _LOGGER.exception("Could not rate the moments of project %s", project_id)
    _note(path, lambda project: project.update(moments_status="done"))


# Nobody waits for this, because drafts work without it.
RATE_MOMENTS = JobKind(
    name="moments",
    order=2,
    run=lambda project_id, pause_point: _rate_moments(project_id, pause_point),
    is_active=lambda project: project.get("moments_status") == "running",
    show_waiting=lambda _project: None,
    give_up=lambda project: project.update(moments_status="failed"),
    gives_way=True,
)


def _director_story(path: Path) -> dict:
    """Return the director's last story as "draft", and every one it "told", newest last."""
    try:
        return json.loads((path / DIRECTOR_STORY).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"draft": None, "told": []}


def _usable_story(path: Path) -> dict | None:
    """Return the director's last story, unless it uses Scenes that no longer exist."""
    draft = _director_story(path)["draft"]
    try:
        understanding = json.loads(
            (path / ".video-agent" / "understanding.json").read_text(encoding="utf-8")
        )
    except FileNotFoundError:
        return None
    if draft is None:
        return None
    known = {scene["scene_id"] for scene in understanding["scenes"]}
    return draft if all(known.issuperset(beat["scene_ids"]) for beat in draft["beats"]) else None


@app.get("/api/projects/{project_id}/stories")
def get_stories(project_id: str) -> dict:
    path = _project_path(project_id)
    project = _read_project(path)
    draft = _usable_story(path)
    status = project.get("story_status") or "none"
    if status == "ready" and draft is None:
        status = "none"
    new_draft = project.get("new_draft")
    if new_draft == "story":
        new_draft = {"story": draft} if draft else None
    elif new_draft == "simple":
        new_draft = {"story": None}
    elif new_draft == "note":
        new_draft = {"note": project["story_note"]}
    return {
        "status": status,
        "progress": project.get("story_progress") if status == "running" else None,
        "error": project.get("story_error") if status == "failed" else None,
        "error_details": project.get("story_error_details") if status == "failed" else None,
        # What it lacked, if a simple draft is offered: "ollama", "model" or "descriptions".
        "waits_for": project.get("story_waits_for") if status == "failed" else None,
        "draft": draft,
        # Waits for a page to open it in place of the film.
        "new_draft": new_draft,
        # The note that the director is following, or that has not changed the film yet.
        "note": project.get("story_note"),
        # What the director last read, to tell whether the person has changed it since.
        "description": project.get("story_description"),
        # The person chose a film without a story, and the footage is ready for one.
        "can_write_story": bool(
            project.get("chose_simple_draft")
            and project.get("analysis_status") == "completed"
            and status == "none"
            and _is_film_without_story(path)
            and _has_enough_scenes(path)
        ),
    }


def _is_film_without_story(path: Path) -> bool:
    edit = _read_edit(path)
    return bool(edit["clips"]) and not edit["story"]


def _start_story(project: dict, note: str | None = None) -> None:
    project.update(
        story_note=note,
        story_status="running",
        story_progress=None,
        story_error=None,
        story_error_details=None,
        story_waits_for=None,
        story_run=uuid.uuid4().hex,
        new_draft=None,
    )


@app.post("/api/projects/{project_id}/stories", status_code=202)
def ask_director(project_id: str) -> dict:
    """Have the director make the first draft, or a new one if there is a film.

    A new one waits for a page to open it, because only the page has the latest changes.
    """
    path = _project_path(project_id)

    with _project_lock:
        project = _read_project(path)
        asked = project.get("story_status") != "running"
        if asked:
            if project.get("analysis_status") != "completed":
                raise HTTPException(
                    status_code=409, detail="Analyze the footage before asking the AI director"
                )
            _update_project(path, _start_story)
    if asked:
        _jobs.add(STORY, project_id)
    return get_stories(project_id)


@app.post("/api/projects/{project_id}/notes", status_code=202)
def give_note(project_id: str, request: NoteRequest) -> dict:
    """Have the director change the film as a note asks. The changed film waits for a page."""
    path = _project_path(project_id)
    with _project_lock:
        project = _read_project(path)
        edit = _read_edit(path)
        if project.get("analysis_status") != "completed":
            raise HTTPException(status_code=409, detail="Analyze the footage before giving notes")
        if not edit["clips"] or not (edit["story"] or {}).get("beats"):
            raise HTTPException(
                status_code=409,
                detail="Notes need a film with a story. Make a new draft first.",
            )
        if project.get("story_status") == "running":
            raise HTTPException(status_code=409, detail="The AI director is still working")
        _update_project(path, lambda project: _start_story(project, request.note))
    _jobs.add(STORY, project_id)
    return get_stories(project_id)


@app.post("/api/projects/{project_id}/stories/cancel")
def cancel_new_draft(project_id: str) -> dict:
    """Give up a new draft or note that is being worked on, or that waits to be opened.

    The film stays as it is. A note is kept, so that it can be changed and given again.
    """
    path = _project_path(project_id)

    def cancel(project: dict) -> None:
        if project.get("story_status") == "running":
            project["story_status"] = "none"
        project["new_draft"] = None

    with _project_lock:
        _read_project(path)  # Check that the project exists.
        if not _read_edit(path)["clips"]:
            raise HTTPException(status_code=409, detail="There is no film to go on with yet")
        _update_project(path, cancel)
    return get_stories(project_id)


def _direct(project_id: str, pause_point: Callable[[], None]) -> None:
    """Have the director write a story for a draft, or follow a note."""
    path = _project_path(project_id)
    started = _read_project(path)
    run, note = started.get("story_run"), started.get("story_note")

    def update(change: Callable[[dict], None]) -> dict:
        """Save something, or end the job if the person cancelled it."""

        def checked(project: dict) -> None:
            if project.get("story_status") != "running" or project.get("story_run") != run:
                raise JobStopped
            change(project)

        return _update_project(path, checked)

    def report(scene: int, total: int) -> None:
        pause_point()
        progress = {"scene": scene, "total": total} if total else None
        update(lambda project: project.update(story_progress=progress))

    def finish(
        status: str,
        error: str | None = None,
        new_draft: str | None = None,
        details: str | None = None,
        waits_for: Literal["ollama", "model", "descriptions"] | None = None,
    ) -> None:
        def change(project: dict) -> None:
            project.update(
                story_status=status,
                story_error=error,
                story_error_details=details,
                story_waits_for=waits_for,
                new_draft=new_draft,
            )
            if waits_for:
                _waiting_drafts.add(project_id)

        update(change)

    if note is None:
        _write_director_story(path, pause_point, update, report, finish)
    else:
        _follow_note(path, note, update, report, finish)


def _follow_note(
    path: Path,
    note: str,
    update: Callable[[Callable[[dict], None]], dict],
    report: Callable[[int, int], None],
    finish: Callable[..., None],
) -> None:
    """Plan the changes that a note asks for, or say why it can't be followed."""
    try:
        ai_helper.check()
        client = OllamaClient()
        vision_model, writer_model = choose_note_models(client)
        edit = _read_edit(path)
        plan = plan_note(
            note,
            edit["story"],
            path,
            [VideoScene.model_validate(scene) for scene in _found_scenes(path)],
            film_name=_read_project(path)["name"],
            client=client,
            vision_model=vision_model,
            writer_model=writer_model,
            try_out=lambda plan: _changed_film(path, edit, plan)[0],
            on_progress=report,
        )
        changed, _story = _changed_film(path, edit, plan)
        if not changed.done:
            finish("failed", " ".join(changed.not_done))
            return
        with _project_lock:
            update(lambda _project: None)  # Check that it wasn't cancelled.
            made_for = {"beats": len(edit["story"]["beats"]), "film": _film_mark(edit["story"])}
            write_json_atomic(path / DIRECTOR_NOTE, {**made_for, "plan": plan.model_dump()})
            finish("ready", new_draft="note")
    except (AiHelperError, FilmStoryError, ModelClientError) as exc:
        trouble = ai_helper.explain(exc)
        if trouble:
            finish("failed", trouble.message, details=trouble.details)
        else:
            finish("failed", _missing_for_director(choose_note_models) or str(exc))
    except Exception:
        _LOGGER.exception("Could not follow a note for project %s", path.name)
        finish("failed", "Something went wrong while the AI director was working. Try again.")


def _film_mark(story: dict) -> list:
    """Return what tells this film from the ones that "Go back" and new drafts bring.

    The person can't change it, unlike the story's words.
    """
    return [story.get("why"), [note["note"] for note in story.get("notes") or []]]


def _changed_film(path: Path, edit: dict, plan: NotePlan) -> tuple[ChangedFilm, dict]:
    """Return a saved film with a note's changes made to it, and its story. Saves nothing."""
    scenes = _found_scenes(path)
    story = edit["story"]
    notes = story.get("notes") or []
    changed = change_film(
        edit["clips"],
        story["beats"],
        plan.changes,
        note=plan.note,
        scenes=[scene for scene in scenes if not scene.get("problem")],
        ratings=read_ratings(path),
        scene_of=lambda clip: _scene_of(EditClip.model_validate(clip), scenes),
        left_out_before={scene_id for note in notes for scene_id in note["left_out"]},
        words=[words.model_dump() for words in plan.words],
    )
    new_story = {
        **story,
        "title": plan.title or story["title"],
        "idea": plan.idea or story["idea"],
        "beats": [{"name": part.name, "line": part.line} for part in changed.parts],
    }
    if new_story["title"] != story["title"]:
        changed.done.append(f"The title is now “{new_story['title']}”.")
    if new_story["idea"] != story["idea"]:
        changed.done.append("Wrote a new idea for the film.")
    if changed.done:
        changed.not_done = [reason for reason in changed.not_done if reason != NO_DIFFERENCE]
    reply = " ".join([*changed.done, *changed.not_done])
    followed = {"note": plan.note, "reply": reply, "left_out": changed.left_out}
    new_story["notes"] = [*notes, followed]
    return changed, new_story


def _write_director_story(
    path: Path,
    pause_point: Callable[[], None],
    update: Callable[[Callable[[dict], None]], dict],
    report: Callable[[int, int], None],
    finish: Callable[..., None],
) -> None:
    """Have the director write a story for a draft. The first film is cut from it at once."""

    def fail(problem: str) -> None:
        if _save_simple_draft(path):
            described = (_read_project(path).get("brief") or "").strip()
            how = "by matching the words in your description" if described else "in filming order"
            problem += f" The editor made a simpler draft instead, {how}."
        finish("failed", problem)

    try:
        project = update(
            lambda project: project.update(story_description=project.get("brief") or "")
        )
        description = project["story_description"]
        has_film = bool(_read_edit(path)["clips"])
        if has_film and not _has_enough_scenes(path):
            if any(scene.get("skipped") for scene in _found_scenes(path)):
                finish(
                    "failed",
                    "The AI hasn't described enough of your Scenes for a story yet. "
                    'Choose "Describe the Scenes" first.',
                    waits_for="descriptions",
                )
            else:
                finish("ready", new_draft="simple")
            return
        understanding = json.loads(
            (path / ".video-agent" / "understanding.json").read_text(encoding="utf-8")
        )
        ai_helper.check()
        # An earlier editor may have analyzed the footage without this.
        measure_videos(path, _used_videos(path), pause_point=pause_point)
        client = OllamaClient()
        vision_model, writer_model = choose_models(client)
        told = [StoryIdea.model_validate(idea) for idea in _director_story(path)["told"]]
        in_use = _read_edit(path)["story"]
        # The person may have cleared the title.
        if in_use and in_use["title"].strip():
            in_use = StoryIdea.model_validate(in_use)
            told = [idea for idea in told if not idea.is_same_as(in_use)] + [in_use]
        story = write_film_story(
            path,
            [VideoScene.model_validate(scene) for scene in understanding["scenes"]],
            film_name=project["name"],
            description=description,
            client=client,
            vision_model=vision_model,
            writer_model=writer_model,
            earlier=told,
            on_progress=report,
        )
        told.append(StoryIdea(title=story.title, idea=story.idea))
        saved = {
            "draft": story.model_dump(),
            "told": [idea.model_dump() for idea in told[-REMEMBERED_STORIES:]],
        }
        with _project_lock:
            update(lambda _project: None)  # Check that it wasn't cancelled.
            write_json_atomic(path / DIRECTOR_STORY, saved)
            edit = _read_edit(path)
            has_film = bool(edit["clips"])
            if not has_film:
                _cut_from_story(path, edit, saved["draft"], description, is_first_draft=True)
            finish("ready", new_draft="story" if has_film else None)
    except (AiHelperError, FilmStoryError, ModelClientError) as exc:
        # Without Ollama or a model, the person decides whether to wait for it.
        trouble = ai_helper.explain(exc)
        if trouble:
            # A draft can wait for Ollama, but not for one that runs and fails.
            waits_for = "ollama" if ai_helper.find_problem() else None
            finish("failed", trouble.message, details=trouble.details, waits_for=waits_for)
            return
        missing = str(exc) if isinstance(exc, ModelMissingError) else _missing_for_director()
        finish("failed", missing, waits_for="model") if missing else fail(str(exc))
    except Exception:
        _LOGGER.exception("Could not write a story for project %s", path.name)
        fail("Something went wrong while the AI director was working. Try again.")


def _missing_for_director(
    choose: Callable[[OllamaClient], tuple[str, str]] = choose_models,
) -> str | None:
    """Say what the AI director needs before it can work."""
    try:
        choose(OllamaClient())
    except (FilmStoryError, ModelClientError) as exc:
        return str(exc)
    return None


def _give_up_story(project: dict) -> None:
    project["story_status"] = "failed"
    project["story_error"] = (
        "The editor stopped unexpectedly each time the AI director was working. Try again."
    )
    project["story_error_details"] = None


# A person is waiting for their story, and it takes minutes where an analysis can take an hour.
STORY = JobKind(
    name="story",
    order=0,
    run=lambda project_id, pause_point: _direct(project_id, pause_point),
    is_active=lambda project: project.get("story_status") == "running",
    show_waiting=lambda project: project.update(story_progress=None),
    give_up=_give_up_story,
)


def _read_edit(path: Path) -> dict:
    """Return the saved Edit. A project without one has revision 0, and nothing is written."""
    try:
        edit = json.loads((path / EDIT).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return _edit_before_first_save(path)
    if edit["format_version"] > EDIT_FORMAT_VERSION:
        raise HTTPException(
            status_code=412,
            detail="This film was saved by a newer version of the editor, so this version can't "
            "change it. Update the editor to keep working on it.",
        )
    if edit["format_version"] < 2:
        edit.update(story=_story_before_format_2(path), previous=None)
    return edit


def _story_before_format_2(path: Path) -> dict | None:
    try:
        return json.loads((path / OLD_STORY).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None


def _edit_before_first_save(path: Path) -> dict:
    """Take the Clips from the file earlier editors saved, and the shape from the project."""
    try:
        clips = json.loads((path / OLD_EDIT).read_text(encoding="utf-8"))["clips"]
    except FileNotFoundError:
        clips = []
    # An older project's format also says where it is used, such as "9:16 · Reels / TikTok".
    shape = (_read_project(path).get("format") or "").split(" ")[0]
    return {
        "format_version": EDIT_FORMAT_VERSION,
        "revision": 0,
        "shape": shape if shape in get_args(Shape) else "16:9",
        "clips": clips,
        "story": _story_before_format_2(path),
        "previous": None,
    }


def _check_revision(edit: dict, revision: int) -> None:
    if edit["revision"] != revision:
        raise HTTPException(
            status_code=412,
            detail="This film was changed in another tab. Reload it to get the latest version. "
            "Changes made here since then won't be kept.",
        )


@app.get("/api/projects/{project_id}/edit")
def get_edit(project_id: str) -> dict:
    path = _project_path(project_id)
    _read_project(path)  # Check that the project exists.
    return _read_edit(path)


@app.put("/api/projects/{project_id}/edit")
def save_edit(project_id: str, request: EditSave) -> dict:
    path = _project_path(project_id)
    given = request.model_dump(mode="json", exclude_none=True, exclude={"revision"})
    # What isn't mentioned stays as it was, but no story is a choice.
    changes = {
        name: given.get(name) for name in Edit.model_fields if name in request.model_fields_set
    }
    if changes.get("previous"):
        changes["previous"].setdefault("story", None)
    if "clips" not in changes:
        # A page without a film has no story either. The first draft may have brought one since.
        changes = {name: value for name, value in changes.items() if value is not None}
    # Hold the lock so that two tabs can't both save changes to the same revision.
    with _project_lock:
        _read_project(path)  # Check that the project exists.
        saved = _read_edit(path)
        # A save can arrive twice, when the answer to the first one was lost.
        if saved["revision"] and all(saved[name] == value for name, value in changes.items()):
            return saved
        # The app saves the first draft by itself. A page that doesn't know yet can still save
        # its other choices, because the person can't have changed the draft.
        missed_draft = (
            saved.get("is_first_draft")
            and "clips" not in changes
            and request.revision == saved["revision"] - 1
        )
        if not missed_draft:
            _check_revision(saved, request.revision)
        _check_clips(path, request.clips)
        edit = _write_edit(path, saved, changes)
        _update_project(path, lambda _project: None)  # Refresh updated_at.
    return edit


def _write_edit(path: Path, saved: dict, changes: dict) -> dict:
    """Save changes to the Edit as its next revision. Hold the lock since reading it."""
    edit = {
        **saved,
        "format_version": EDIT_FORMAT_VERSION,
        "revision": saved["revision"] + 1,
        "is_first_draft": False,
        **changes,
    }
    write_json_atomic(path / EDIT, edit)
    return edit


def _found_scenes(path: Path) -> list[dict]:
    """Return the Scenes of the last analysis that finished."""
    understanding = path / ".video-agent" / "understanding.json"
    return json.loads(understanding.read_text(encoding="utf-8")).get("scenes", [])


def _as_saved(clips: list[dict]) -> list[dict]:
    checked = [EditClip.model_validate(clip) for clip in clips]
    return [clip.model_dump(mode="json", exclude_none=True) for clip in checked]


def _own_cuts(edit: dict, scenes: list[dict]) -> set[Cut]:
    """Return the footage of the Clips that the app cut, unlike those that the person changed."""
    if "own_cuts" in edit:
        return {(video, start, end) for video, start, end in edit["own_cuts"]}
    # Earlier editors didn't save this, but they used whole Scenes, and noted what they trimmed.
    if edit.get("is_first_draft"):
        return {cut_of(clip) for clip in edit["clips"]}
    trims = edit.get("story_trims") or {}
    trimmed = {
        cut_of(clip)
        for clip in edit["clips"]
        if [clip["start_seconds"], clip["end_seconds"]] == trims.get(clip["clip_id"], {}).get("to")
    }
    return trimmed | {cut_of(scene) for scene in scenes}


def _director_makes_first_draft(path: Path) -> bool:
    """Whether the first film is still to be made, with enough footage for a story."""
    try:
        if _read_edit(path)["clips"]:
            return False
    except HTTPException:
        return False  # A newer editor saved the film.
    return _has_enough_scenes(path)


def _has_enough_scenes(path: Path) -> bool:
    """Whether there is enough footage for a story."""
    described = [scene for scene in _found_scenes(path) if not scene.get("problem")]
    return len(described) >= MIN_BEATS


def _save_simple_draft(path: Path) -> bool:
    """Choose a project's first film by the words of its description, without the AI director.

    Returns whether it made one. A project that has a film keeps it.
    """
    try:
        with _project_lock:
            saved = _read_edit(path)
            if saved["clips"]:
                return False
            return _cut_without_story(path, saved, is_first_draft=True) is not None
    except HTTPException as exc:
        _LOGGER.info("Project %s gets no first draft: %s", path.name, exc.detail)
    except Exception:
        # The analysis is still good, and opening the project tries again.
        _LOGGER.exception("Could not make a first draft for project %s", path.name)
    return False


def _cut_without_story(path: Path, saved: dict, *, is_first_draft: bool = False) -> dict | None:
    """Replace the saved Edit with a film chosen by the words of the description.

    Hold the lock since reading it. Returns nothing if there is no footage for one.
    """
    project = _read_project(path)
    length = project.get("target_duration") or ""
    clips = first_draft(_found_scenes(path), project.get("brief") or "", length, read_ratings(path))
    if not clips:
        return None
    own_cuts = sorted(map(cut_of, clips))
    return _write_draft(path, saved, clips, None, own_cuts, length, is_first_draft)


def _write_draft(
    path: Path,
    saved: dict,
    clips: list[dict],
    story: dict | None,
    own_cuts: list[Cut],
    length: str,
    is_first_draft: bool,
) -> dict:
    """Save a draft as the film, and the film before it for "Go back"."""
    if story:
        # In the same order as when the page saves it, so that the two can be compared.
        story = AcceptedStory.model_validate(story).model_dump(mode="json", exclude_none=True)
    film = {"clips": _as_saved(clips), "story": story}
    before = {"clips": saved["clips"], "story": saved["story"]} if saved["clips"] else None
    return _write_edit(
        path,
        saved,
        {
            **film,
            "short_of_footage": short_of_footage(clips, length),
            "own_cuts": own_cuts,
            "is_first_draft": is_first_draft,
            "previous": before,
            # A film that is the same as one of these has no changes made by hand.
            "drafts": [film, *sorted(saved.get("drafts", []), key=lambda old: old != before)[:1]],
        },
    )


@app.post("/api/projects/{project_id}/draft/simple")
def make_simple_draft(project_id: str) -> dict:
    """Make the first film without the AI director, for people who don't want to wait for it."""
    path = _project_path(project_id)
    if _read_project(path).get("analysis_status") != "completed":
        raise HTTPException(status_code=409, detail="Analyze the footage before making a draft")
    if _save_simple_draft(path):
        _update_project(path, _choose_simple_draft)
    return _read_edit(path)


def _choose_simple_draft(project: dict) -> None:
    """Note that the person doesn't want to wait for the director. They can still ask it later."""
    project["chose_simple_draft"] = True
    # It may just have started by itself. Then its story must not replace this film.
    if project.get("story_status") in {"running", "failed"}:
        project.update(
            story_status="none", story_error=None, story_error_details=None, story_waits_for=None
        )


@app.post("/api/projects/{project_id}/draft")
def open_draft(project_id: str, request: DraftRequest) -> dict:
    """Replace the film with a new draft. "Go back" returns to the one that was saved before it."""
    path = _project_path(project_id)
    with _project_lock:
        description = _read_project(path).get("brief") or ""
        saved = _read_edit(path)
        _check_revision(saved, request.revision)
        if request.note is not None:
            edit = _open_changed_film(path, saved, request.note)
        elif request.story:
            story = request.story.model_dump(mode="json", exclude_none=True)
            edit = _cut_from_story(path, saved, story, description, start_over=request.start_over)
        else:
            edit = _cut_without_story(path, saved)
        if edit is None:
            raise HTTPException(status_code=409, detail="Analyze the footage before making a draft")
        # The director asked for this one itself if there is too little footage for a story.
        is_choice = not request.story and request.note is None
        if is_choice and _read_project(path).get("new_draft") != "simple":
            _update_project(path, _choose_simple_draft)
        _update_project(path, lambda project: project.update(new_draft=None, story_note=None))
    return edit


def _open_changed_film(path: Path, saved: dict, note: str) -> dict:
    """Make a note's changes to the film as it is now. Hold the lock since reading it."""

    def refuse(problem: str) -> HTTPException:
        """Keep the note, so that it can be given again."""
        _update_project(
            path,
            lambda project: project.update(
                new_draft=None,
                story_status="failed",
                story_error=problem,
                story_error_details=None,
            ),
        )
        return HTTPException(status_code=409, detail=problem)

    project = _read_project(path)
    if project.get("new_draft") != "note" or project.get("story_note") != note:
        raise HTTPException(status_code=409, detail="This note isn't waiting any more.")
    planned = json.loads((path / DIRECTOR_NOTE).read_text(encoding="utf-8"))
    story = saved["story"]
    made_for = [planned["beats"], planned["film"]]
    if not story or [len(story["beats"]), _film_mark(story)] != made_for:
        raise refuse("The note was for another version of this film. Send it again to use it here.")
    changed, new_story = _changed_film(path, saved, NotePlan.model_validate(planned["plan"]))
    if not changed.done:
        raise refuse(" ".join(changed.not_done))
    scenes = _check_clips(path, [EditClip.model_validate(clip) for clip in changed.clips])
    before = set(map(cut_of, saved["clips"]))
    own_cuts = sorted(set(map(cut_of, changed.clips)) - before | before & _own_cuts(saved, scenes))
    # The film is as long as the notes made it, so it can't be too short for the length asked for.
    return _write_draft(path, saved, changed.clips, new_story, own_cuts, "", False)


def _cut_from_story(
    path: Path,
    saved: dict,
    story: dict,
    description: str,
    *,
    is_first_draft: bool = False,
    start_over: bool = False,
) -> dict:
    """Replace the saved Edit with a film cut from a story. Hold the lock since reading it."""
    try:
        scenes = _found_scenes(path)
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=409, detail="Analyze the footage before using a story"
        ) from exc
    beats = usable_beats(story["beats"], scenes)
    if not beats:
        raise HTTPException(
            status_code=409,
            detail="None of this story's Scenes can be used any more. Ask the AI director "
            "for another story.",
        )
    length = _read_project(path).get("target_duration") or ""
    own_cuts = _own_cuts(saved, scenes)
    cuts_before = set(map(cut_of, saved["clips"]))
    clips = cut_story(
        [] if start_over else saved["clips"],
        scenes,
        beats,
        description=description,
        length=length,
        own_cuts=own_cuts,
        ratings=read_ratings(path),
        scene_of=lambda clip: _scene_of(EditClip.model_validate(clip), scenes),
    )
    _check_clips(path, [EditClip.model_validate(clip) for clip in clips])
    words = {
        name: story[name] for name in ("title", "idea", "why", "why_scene_ids") if name in story
    }
    words["beats"] = [{"name": beat["name"], "line": beat["line"]} for beat in beats]
    # "Go back" can bring back the film before it, so its cuts are kept too.
    all_cuts = sorted(set(map(cut_of, clips)) - cuts_before | cuts_before & own_cuts)
    return _write_draft(path, saved, clips, words, all_cuts, length, is_first_draft)


def _check_clips(path: Path, clips: list[EditClip]) -> list[dict]:
    """Refuse Clips that aren't inside a video of the project, and return the project's Scenes.

    A Clip may cross Scenes, because analyzing the footage again can move them under a saved film.
    """
    if not clips:
        return []
    understanding_path = path / ".video-agent" / "understanding.json"
    if not understanding_path.is_file():
        raise HTTPException(status_code=409, detail="Analyze footage before saving edits")
    scenes = json.loads(understanding_path.read_text(encoding="utf-8")).get("scenes", [])

    clips_end: dict[str, float] = {}
    for clip in clips:
        video = clip.source_video_path
        clips_end[video] = max(clips_end.get(video, 0), clip.end_seconds)
    for video, end in clips_end.items():
        source = (path / video).resolve()
        if not source.is_relative_to((path / "source").resolve()):
            raise HTTPException(status_code=400, detail="Edit references an invalid source video")
        if not source.is_file():
            problem = f"{source.name} is missing from the project's source folder. Put it back."
            raise HTTPException(status_code=400, detail=problem)
        # Scenes are inside their video, so it is only measured for a Clip that ends after them.
        known = (scene["end_seconds"] for scene in scenes if scene["source_video_path"] == video)
        if end > max(known, default=0) and end > _video_seconds(source) + VIDEO_END_TOLERANCE:
            raise HTTPException(status_code=400, detail=f"A Clip is outside its video, {video}")
    return scenes


def _video_seconds(source: Path) -> float:
    try:
        return probe_video(source, source.parent).duration_seconds
    except MediaError as exc:
        raise HTTPException(status_code=400, detail=f"Could not read {source.name}") from exc


def _scene_of(clip: EditClip, scenes: list[dict]) -> dict | None:
    """Return the Scene a Clip overlaps most, which describes it.

    The browser follows the same rule in web/src/edits.ts. Both are tested against
    tests/fixtures/web_scenes.json.
    """

    def overlap(scene: dict) -> float:
        if scene["source_video_path"] != clip.source_video_path:
            return 0
        start = max(clip.start_seconds, scene["start_seconds"])
        return min(clip.end_seconds, scene["end_seconds"]) - start

    scene = max(scenes, key=overlap, default=None)
    return scene if scene and overlap(scene) > 0 else None


class _ExportCancelled(Exception):
    """Ends an export that the person cancelled."""


class _ExportProblem(Exception):
    """Why an export failed, in words for the person, and the Clip that caused it, if known."""

    def __init__(self, message: str, details: str = "", clip_id: str | None = None) -> None:
        super().__init__(message)
        self.details = details
        self.clip_id = clip_id


@dataclass
class _RunningExport:
    id: str
    share_done: float = 0.0
    is_cancelled: bool = False


# The one export that is being made. Change it only while holding the project lock.
_running_export: _RunningExport | None = None


def _waiting_exports(project: dict) -> list[dict]:
    """The exports that aren't finished, oldest first. One of them may be running."""
    return [export for export in project.get("exports", []) if export["status"] == "waiting"]


def _exported_video(path: Path, export_id: str) -> Path:
    return path / "exports" / f"video-{export_id}.mp4"


def _forget_export_files(path: Path, export_id: str) -> None:
    """Remove what an export needed, including what is left of one that was killed."""
    (path / EXPORTED_FILMS / f"{export_id}.json").unlink(missing_ok=True)
    shutil.rmtree(path / ".video-agent" / "workspaces" / f"export-{export_id}", ignore_errors=True)


def _exports_for_page(path: Path) -> dict:
    """The project's exports, newest first. A video that somebody deleted isn't offered."""
    with _project_lock:
        project = _read_project(path)
        running = _running_export
    shown = []
    for export in reversed(project.get("exports", [])):
        if export["status"] == "completed" and not _exported_video(path, export["id"]).is_file():
            continue
        if export["status"] == "waiting" and running and running.id == export["id"]:
            export = {**export, "status": "running", "share_done": running.share_done}
        shown.append(export)
    return {"exports": shown}


@app.get("/api/projects/{project_id}/exports")
def get_exports(project_id: str) -> dict:
    return _exports_for_page(_project_path(project_id))


@app.get("/api/projects/{project_id}/exports/space")
def check_export_space(
    project_id: str,
    resolution: Resolution = "1080p",
    frame_rate: Annotated[int, Query(ge=1, le=60)] = 30,
) -> dict:
    """Warn if a video of the saved film may not fit. It can be exported anyway."""
    path = _project_path(project_id)
    _read_project(path)  # Check that the project exists.
    film = Edit.model_validate(_read_edit(path))
    clips = [
        (path / clip.source_video_path, clip.end_seconds - clip.start_seconds)
        for clip in film.clips
        if clip.included
    ]
    free = free_bytes(path)
    if not clips or free is None:
        return {"warning": None}
    try:
        needed = estimate_render_bytes(clips, film.shape, resolution, frame_rate)
    except (OSError, ValueError, MediaError) as exc:
        # The export itself says what is wrong with a video.
        _LOGGER.info("Could not estimate an export of project %s: %s", project_id, exc)
        return {"warning": None}
    if free >= needed:
        return {"warning": None}
    needs, has = needed_and_free(needed, free)
    message = (
        f"This video may not fit. Making it can take up to {needs}, and {has} is free. "
        "Free up some space, or export it anyway."
    )
    return {"warning": Trouble(message, "")}


@app.post("/api/projects/{project_id}/exports", status_code=202)
def start_export(project_id: str, request: ExportRequest) -> dict:
    """Export the saved film as it is now, once the exports before it are done."""
    path = _project_path(project_id)
    _read_project(path)  # Check that the project exists.
    saved = _read_edit(path)
    _check_revision(saved, request.revision)
    film = Edit.model_validate(saved)
    if not any(clip.included for clip in film.clips):
        raise HTTPException(status_code=400, detail="Include at least one clip before exporting")

    export = {
        "id": uuid.uuid4().hex[:12],
        "status": "waiting",
        "created_at": datetime.now(UTC).isoformat(),
        "resolution": request.resolution,
        "frame_rate": request.frame_rate,
    }
    write_json_atomic(
        path / EXPORTED_FILMS / f"{export['id']}.json",
        film.model_dump(mode="json", include={"shape", "clips"}),
    )

    def add(project: dict) -> None:
        # One that gave no video has nothing more to say once there is a newer one.
        kept = [e for e in project.get("exports", []) if e["status"] in {"waiting", "completed"}]
        project["exports"] = [*kept, export]

    _note(path, add)
    _exports.add(EXPORT, project_id)
    return _exports_for_page(path)


@app.post("/api/projects/{project_id}/exports/{export_id}/cancel")
def cancel_export(project_id: str, export_id: str) -> dict:
    """Stop an export, or take it out of the line. One that has ended stays as it is."""
    path = _project_path(project_id)
    with _project_lock:
        if any(export["id"] == export_id for export in _waiting_exports(_read_project(path))):
            _end_export(path, export_id, {"status": "cancelled"})
            if _running_export and _running_export.id == export_id:
                _running_export.is_cancelled = True  # It removes its own files when it stops.
            else:
                _forget_export_files(path, export_id)
    return _exports_for_page(path)


@app.get("/api/projects/{project_id}/exports/{export_id}/video")
def download_export(project_id: str, export_id: str) -> FileResponse:
    path = _project_path(project_id)
    project = _read_project(path)
    for export in project.get("exports", []):
        video = _exported_video(path, export["id"])
        if export["id"] == export_id and export["status"] == "completed" and video.is_file():
            return FileResponse(video, media_type="video/mp4", filename=f"{project['name']}.mp4")
    raise HTTPException(status_code=404, detail="This video isn't there any more")


def _end_export(path: Path, export_id: str, outcome: dict) -> bool:
    """Save how an export ended, unless it has ended already. Returns whether it was saved."""
    with _project_lock:
        waiting = _waiting_exports(_read_project(path))
        if all(export["id"] != export_id for export in waiting):
            return False

        def end(project: dict) -> None:
            for export in project["exports"]:
                if export["id"] == export_id:
                    export.update(outcome)
            made_progress(project, EXPORT.name)

        _note(path, end)
        return True


def _run_exports(project_id: str, pause_point: Callable[[], None]) -> None:
    """Make the videos that the project is waiting for, oldest first."""
    global _running_export
    path = _project_path(project_id)
    while True:
        with _project_lock:
            waiting = _waiting_exports(_read_project(path))
            if not waiting:
                return
            export = waiting[0]
            running = _running_export = _RunningExport(export["id"])
        try:
            _make_export(path, export, running, pause_point)
        finally:
            with _project_lock:
                _running_export = None


def _make_export(
    path: Path, export: dict, running: _RunningExport, pause_point: Callable[[], None]
) -> None:
    """Make one video, and save how that ended. Only a whole video is ever left."""
    video = _exported_video(path, export["id"])

    def on_progress(share_done: float) -> None:
        pause_point()
        if running.is_cancelled:
            raise _ExportCancelled
        running.share_done = share_done

    video.unlink(missing_ok=True)  # The server may have been killed before it could say so.
    try:
        with _copies.paused():
            _render_export(path, export, video, on_progress)
        outcome = {"status": "completed"}
    except _ExportCancelled:
        outcome = {"status": "cancelled"}
    except _ExportProblem as exc:
        outcome = {"status": "failed", "error": str(exc), "details": exc.details}
        if exc.clip_id is not None:
            outcome["clip_id"] = exc.clip_id
    except Exception as exc:
        _LOGGER.exception("Could not export project %s", path.name)
        problem = _general_export_problem(exc)
        outcome = {"status": "failed", "error": problem, "details": str(exc)}
    # First make room, because a full disk can't save how it ended either.
    if outcome["status"] != "completed":
        video.unlink(missing_ok=True)
    _forget_export_files(path, export["id"])
    # It can still be cancelled while the finished video is being checked.
    if not _end_export(path, export["id"], outcome):
        video.unlink(missing_ok=True)


def _general_export_problem(exc: Exception) -> str:
    """Say what went wrong with the computer, if that is known."""
    if isinstance(exc, MediaError) and exc.out_of_memory:
        return "Your computer ran out of memory. Close some apps and try again."
    if is_full(exc):
        return FULL
    return "The video could not be made."


def _render_export(
    path: Path, export: dict, video: Path, on_progress: Callable[[float], None]
) -> None:
    film = json.loads((path / EXPORTED_FILMS / f"{export['id']}.json").read_text(encoding="utf-8"))
    shape = film["shape"]
    clips = [clip for clip in map(EditClip.model_validate, film["clips"]) if clip.included]

    def blame(index: int, reason: str, details: str = "") -> _ExportProblem:
        message = f"Clip {index + 1} stopped the export. {reason}"
        return _ExportProblem(message, details, clips[index].clip_id)

    # The footage may have changed since the film was saved.
    try:
        scenes = _check_clips(path, clips)
    except HTTPException as problem:
        for index, clip in enumerate(clips):
            try:
                _check_clips(path, [clip])
            except HTTPException as exc:
                if exc.status_code == 400:
                    raise blame(index, exc.detail) from exc
        raise _ExportProblem(problem.detail) from problem

    # The render cache knows a film by this file, so every export of the project uses the same one.
    timeline_path = path / ".video-agent" / "web-export-timeline.json"
    write_json_atomic(timeline_path, _export_timeline(path, shape, clips, scenes))
    video.parent.mkdir(parents=True, exist_ok=True)
    try:
        render_approved_shot_timeline(
            path,
            timeline_path=timeline_path,
            output_path=video,
            output_aspect_ratio=shape,
            output_resolution=export["resolution"],
            output_frame_rate=export["frame_rate"],
            use_command_line_choices=False,
            on_progress=on_progress,
            workspace_name=f"export-{export['id']}",
        )
    except RenderError as exc:
        if exc.clip_index is None or exc.out_of_memory:
            raise
        name = Path(clips[exc.clip_index].source_video_path).name
        raise blame(exc.clip_index, f"Its video, {name}, could not be read.", str(exc)) from exc


def _export_timeline(
    path: Path, shape: str, clips: list[EditClip], scenes: list[dict]
) -> ProjectDraftTimeline:
    transitions = plan_transitions(
        [(clip.end_seconds - clip.start_seconds, clip.transition) for clip in clips]
    )
    planned = []
    for clip, (transition, overlap) in zip(clips, transitions, strict=True):
        scene = _scene_of(clip, scenes) or {}
        seconds = clip.end_seconds - clip.start_seconds
        planned.append(
            DraftTimelineClip(
                clip_id=clip.clip_id,
                sequence_index=len(planned) + 1,
                video_path=clip.source_video_path,
                source_start_seconds=clip.start_seconds,
                source_end_seconds=clip.end_seconds,
                duration_seconds=seconds,
                combined_score=100.0,
                scene_summary=scene.get("summary", ""),
                pacing_target_seconds=min(12.0, max(0.1, seconds)),
                transition_in=transition,
                transition_duration_seconds=overlap,
                pacing_fit="within",
                pacing_note="Selected in the web editor.",
                decision="approved",
                review_required=False,
            )
        )
    duration = sum(clip.duration_seconds - clip.transition_duration_seconds for clip in planned)
    return ProjectDraftTimeline(
        project_path=str(path),
        source_selection=EDIT,
        style="cinematic",
        aspect_ratio=shape,
        pacing="moderate",
        target_duration_seconds=max(duration, 0.1),
        proposed_duration_seconds=duration,
        approved_duration_seconds=duration,
        proposed_clip_count=len(planned),
        clips=planned,
        timeline_approved=True,
    )


def _give_up_exports(project: dict) -> None:
    for export in _waiting_exports(project):
        export.update(status="failed", error="The editor stopped each time it made this video.")
        _forget_export_files(_project_path(project["id"]), export["id"])


EXPORT = JobKind(
    name="export",
    order=0,
    run=_run_exports,
    is_active=lambda project: bool(_waiting_exports(project)),
    show_waiting=lambda _project: None,  # An export says so until it runs.
    give_up=_give_up_exports,
)


@app.get("/api/projects/{project_id}/analysis")
def get_project_analysis(project_id: str) -> dict:
    path = _project_path(project_id)
    artifact = path / ".video-agent" / "understanding.json"
    if not artifact.is_file():
        raise HTTPException(status_code=404, detail="Analysis is not available yet")
    return json.loads(artifact.read_text(encoding="utf-8"))


@app.get("/api/projects/{project_id}/analysis/so-far")
def get_analysis_so_far(project_id: str) -> dict:
    """Return the Scenes found so far, described or not, and how far each video is."""
    path = _project_path(project_id)
    _read_project(path)  # Check that the project exists.
    return analysis_so_far(path, _videos_in(path))


@app.get("/api/projects/{project_id}/frames/{frame_path:path}")
def get_project_frame(project_id: str, frame_path: str) -> FileResponse:
    path = _project_path(project_id)
    frames_root = (path / ".video-agent" / "frames").resolve()
    frame = (path / frame_path).resolve()
    if (
        not frame.is_relative_to(frames_root)
        or frame.suffix.lower() not in {".jpg", ".jpeg"}
        or not frame.is_file()
    ):
        raise HTTPException(status_code=404, detail="Frame not found")
    return FileResponse(frame, media_type="image/jpeg")


def _source_video(path: Path, video: str) -> Path:
    media = (path / video).resolve()
    if (
        not media.is_relative_to((path / "source").resolve())
        or media.suffix.lower() not in VIDEO_EXTENSIONS
        or not media.is_file()
    ):
        raise HTTPException(status_code=404, detail="Source video not found")
    return media


@app.get("/api/projects/{project_id}/media/{media_path:path}")
def get_project_media(project_id: str, media_path: str) -> FileResponse:
    """Serve an uploaded source video so the browser can play and seek it."""
    return FileResponse(
        _source_video(_project_path(project_id), media_path), headers=CHECK_FOR_CHANGES
    )


@app.post("/api/projects/{project_id}/copies", status_code=202)
def ask_for_copies(project_id: str, request: CopyRequest) -> dict:
    """Have small copies made for the preview, and say how each one is doing.

    The page asks again until they are ready, which also starts one again after a restart.
    """
    path = _project_path(project_id)
    _read_project(path)  # Check that the project exists.
    videos, missing = {}, {}
    for video in request.videos:
        try:
            videos[video] = _source_video(path, video)
        except HTTPException:
            missing[video] = "failed"  # One missing video must not hold up the others.
    return {"copies": {**_copies.ask(path, videos), **missing}}


@app.get("/api/projects/{project_id}/copies/{media_path:path}")
def get_copy(project_id: str, media_path: str) -> FileResponse:
    """Serve the small copy of a source video."""
    path = _project_path(project_id)
    source = _source_video(path, media_path)
    try:
        copy = copy_path(path, source)
    except OSError as exc:
        raise HTTPException(status_code=404, detail="Source video not found") from exc
    if not copy.is_file():
        raise HTTPException(status_code=404, detail="This video has no copy yet")
    return FileResponse(copy, media_type="video/mp4", headers=CHECK_FOR_CHANGES)
