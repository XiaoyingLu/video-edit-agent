"""Long work that carries on without an open page, one job at a time.

A project's own file says which work it is waiting for, so nothing is lost when the server stops:
it starts again with the server. Jobs say when they can pause. If something more important is
waiting then, the job waits where it is until that is done, so it repeats nothing.

There can be two lines of jobs, each with one job at a time. Some kinds of work in one line then
wait for as long as the other line has anything to do.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass, field

_LOGGER = logging.getLogger(__name__)

# How often a job may be running when the server dies, without getting anywhere in between.
MAX_CRASHES = 3
# How long a stopping server waits for a job to reach a point where it can pause.
_CLOSE_SECONDS = 2

# Called with a project's ID and a change to its saved details.
SaveProject = Callable[[str, Callable[[dict], None]], object]


class JobStopped(BaseException):
    """Ends a job because the server is stopping. It isn't a failure, so nothing should catch it."""


@dataclass(frozen=True)
class JobKind:
    """A kind of work. The changes to a project's details keep what its page shows up to date."""

    name: str
    # Lower goes first, whichever project is open.
    order: int
    # Does the work, given the project's ID and a function to call whenever it can pause. It must
    # save how it ended, including failures. Its other threads can call that function too: they
    # only wait there until it is the job's turn. They must end before the job does.
    run: Callable[[str, Callable[[], None]], None]
    # Whether a project is waiting for this work, or it was going on when the server stopped.
    is_active: Callable[[dict], bool]
    # Say that the work is waiting for its turn.
    show_waiting: Callable[[dict], None]
    # Say that the work failed because it kept stopping the server.
    give_up: Callable[[dict], None]
    # Say that the work goes on, after show_waiting.
    show_running: Callable[[dict], None] = lambda _project: None
    # Whether it waits while the line that goes ahead has jobs.
    gives_way: bool = False


@dataclass(eq=False)
class _Job:
    kind: JobKind
    project_id: str
    thread: threading.Thread | None = field(default=None, repr=False)


class Watch:
    """Calls a function every few seconds while the server runs, one call at a time."""

    def __init__(self, look: Callable[[], None], seconds: Callable[[], float]) -> None:
        self._look, self._seconds = look, seconds
        self._closed = threading.Event()

    def start(self) -> None:
        self._closed = threading.Event()  # An earlier thread keeps its own, and ends.
        threading.Thread(target=self._work, args=(self._closed,), name="watch", daemon=True).start()

    def close(self) -> None:
        self._closed.set()

    def _work(self, closed: threading.Event) -> None:
        while not closed.wait(self._seconds()):
            try:
                self._look()
            except Exception:
                _LOGGER.exception("Could not check whether work can go on")


def _change_crashes(project: dict, kind: JobKind, change: int) -> None:
    crashes = project.setdefault("job_crashes", {})
    crashes[kind.name] = max(0, crashes.get(kind.name, 0) + change)


def made_progress(project: dict, name: str) -> None:
    """Note that a job saved something it won't have to repeat, so it is worth starting again."""
    project.setdefault("job_crashes", {})[name] = 1


class Jobs:
    """Gives one job at a time its turn: by kind, then the open project's, then the oldest.

    A turn is saved as a crash when it begins, and taken back when it ends in any normal way.
    """

    def __init__(self, save: SaveProject, *, ahead: Jobs | None = None) -> None:
        """Take another line of jobs that goes ahead of the kinds of work that give way."""
        self._save = save
        self._ahead = ahead
        # Called without any lock, whenever a job of this line has ended.
        self._on_end: Callable[[], None] = lambda: None
        if ahead:
            ahead._on_end = self._take_up
        # Never take this while holding a lock that saving a project needs.
        self._changed = threading.Condition()
        self._jobs: list[_Job] = []  # Oldest first.
        self._turn: _Job | None = None
        self._open_project: str | None = None
        self._closing = False

    def start(self) -> None:
        """Take jobs again after close()."""
        with self._changed:
            self._closing = False

    def add(self, kind: JobKind, project_id: str) -> None:
        """Do some work that has just been asked for.

        Check first that the project isn't waiting for it already. An earlier job that has saved
        how it ended may not be gone yet.
        """
        self._save(project_id, lambda project: _forget_crashes(project, kind))
        self._add(kind, project_id)

    def _add(self, kind: JobKind, project_id: str) -> None:
        with self._changed:
            if self._closing:
                return  # It starts with the server next time.
            job = _Job(kind, project_id)
            self._jobs.append(job)
            if self._turn is None:
                self._give_turn()
            if self._turn is not job:
                self._save(project_id, kind.show_waiting)

    def continue_after_restart(self, kind: JobKind, project_id: str, project: dict) -> None:
        """Continue a project's work, if the server stopped before it was done."""
        if not kind.is_active(project):
            return
        if project.get("job_crashes", {}).get(kind.name, 0) >= MAX_CRASHES:
            _LOGGER.warning("Giving up %s of project %s", kind.name, project_id)
            self._save(project_id, kind.give_up)
        else:
            self._save(project_id, kind.show_waiting)
            self._add(kind, project_id)

    def open_project(self, project_id: str) -> None:
        """Put the project that the person is looking at before the others."""
        with self._changed:
            self._open_project = project_id

    def is_busy(self) -> bool:
        """Whether any job is running or waiting."""
        return bool(self._jobs)

    def _take_up(self) -> None:
        """Go on with work that may have been waiting for the line ahead."""
        with self._changed:
            if self._turn is None:
                self._give_turn()

    def close(self) -> None:
        """Pause the work, so that it continues when the server starts again."""
        with self._changed:
            self._closing = True
            self._changed.notify_all()
            self._changed.wait_for(lambda: self._turn is None, timeout=_CLOSE_SECONDS)
            unfinished, self._turn = self._turn, None
            self._jobs.clear()
        if unfinished:
            # It can't pause now, but stopping it isn't a crash.
            self._save(unfinished.project_id, lambda p: _change_crashes(p, unfinished.kind, -1))

    def _first(self) -> _Job | None:
        """The job whose turn it should be, or None if they all have to wait."""
        gives_way = self._ahead is not None and self._ahead.is_busy()
        return min(
            (job for job in self._jobs if not (gives_way and job.kind.gives_way)),
            key=lambda job: (job.kind.order, job.project_id != self._open_project),
            default=None,
        )

    def _give_turn(self) -> None:
        """Let the first job work. Needs the lock, and nobody having the turn."""
        self._turn = None if self._closing else self._first()
        if self._turn and self._turn.thread is None:
            self._turn.thread = threading.Thread(target=self._work, args=(self._turn,), daemon=True)
            self._turn.thread.start()
        self._changed.notify_all()

    def _work(self, job: _Job) -> None:
        def began(project: dict) -> None:
            _change_crashes(project, job.kind, 1)
            job.kind.show_running(project)

        def paused(project: dict) -> None:
            _change_crashes(project, job.kind, -1)
            job.kind.show_waiting(project)

        def pause_point() -> None:
            with self._changed:
                if threading.current_thread() is not job.thread:
                    # The job's own thread gives the turn away, once it has finished a step.
                    self._changed.wait_for(lambda: self._turn is job or self._closing)
                    if self._closing:
                        raise JobStopped
                    return
                if not self._closing and self._first() is job:
                    return
                if self._turn is job:
                    self._save(job.project_id, paused)
                    self._give_turn()
                self._changed.wait_for(lambda: self._turn is job or self._closing)
                if self._closing:
                    raise JobStopped
            self._save(job.project_id, began)

        try:
            self._save(job.project_id, began)
            job.kind.run(job.project_id, pause_point)
            self._save(job.project_id, lambda project: _forget_crashes(project, job.kind))
        except JobStopped:
            pass
        except Exception:
            _LOGGER.exception("Could not finish %s of project %s", job.kind.name, job.project_id)
        finally:
            with self._changed:
                if job in self._jobs:
                    self._jobs.remove(job)
                if self._turn is job:
                    self._give_turn()
            self._on_end()


def _forget_crashes(project: dict, kind: JobKind) -> None:
    project.get("job_crashes", {}).pop(kind.name, None)
