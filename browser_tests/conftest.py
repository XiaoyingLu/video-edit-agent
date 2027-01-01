"""Run the real editor for the browser tests, with a fake Ollama and a throwaway projects folder."""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import urlopen

import pytest
from playwright.sync_api import Browser, Download, Page, Route, expect, sync_playwright

from tests.fake_ollama import FakeOllama

WEB_DIR = Path(__file__).parents[1] / "web"
RESULTS_DIR = Path(os.environ.get("BROWSER_TEST_RESULTS", "browser-test-results")).resolve()
START_TIMEOUT_SECONDS = 60
ANALYSIS_TIMEOUT_MS = 120_000


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item, call):
    """Keep a screenshot of the page when a test fails."""
    report = yield
    if report.failed and "page" in getattr(item, "funcargs", {}):
        try:
            item.funcargs["page"].screenshot(
                path=RESULTS_DIR / f"{item.name}-{report.when}.png", full_page=True
            )
        except Exception as exc:  # A broken page must not hide why the test failed.
            report.sections.append(("Screenshot", f"Could not take a screenshot: {exc}"))
    return report


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@contextmanager
def _server(name: str, command: list[str], ready_url: str, **options) -> Iterator[None]:
    """Run a server until the block ends, keeping its output in the results folder."""
    log_path = RESULTS_DIR / f"{name}.log"
    with log_path.open("w", encoding="utf-8") as log:
        process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT, **options)
        try:
            deadline = time.monotonic() + START_TIMEOUT_SECONDS
            while True:
                try:
                    with urlopen(ready_url, timeout=5):
                        break
                except (URLError, OSError) as exc:
                    if process.poll() is not None or time.monotonic() > deadline:
                        output = log_path.read_text(encoding="utf-8")
                        raise RuntimeError(f"{name} did not start:\n{output}") from exc
                    time.sleep(0.2)
            yield
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


@pytest.fixture(scope="session", autouse=True)
def results_dir() -> Path:
    """An empty folder for logs and screenshots."""
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    for old in [*RESULTS_DIR.glob("*.log"), *RESULTS_DIR.glob("*.png")]:
        old.unlink()
    return RESULTS_DIR


@pytest.fixture
def ollama() -> Iterator[FakeOllama]:
    with FakeOllama() as server:
        yield server


class WebApi:
    """The editor's own service, which a test can stop and start again."""

    def __init__(self, env: dict[str, str]) -> None:
        port = _free_port()
        self.url = f"http://127.0.0.1:{port}"
        self._command = [sys.executable, "-m", "uvicorn", "video_edit_agent.web_api:app"]
        self._command += ["--port", str(port)]
        self._env = env
        self._starts = 0
        self._running: AbstractContextManager[None] | None = None

    def start(self) -> None:
        self._starts += 1
        name = "web-api" if self._starts == 1 else f"web-api-{self._starts}"
        running = _server(name, self._command, f"{self.url}/api/health", env=self._env)
        running.__enter__()
        self._running = running

    def stop(self) -> None:
        running, self._running = self._running, None
        if running:
            running.__exit__(None, None, None)


@pytest.fixture
def web_api(ollama: FakeOllama, tmp_path: Path) -> Iterator[WebApi]:
    """A running service that has no projects yet."""
    web_api = WebApi(
        {
            **os.environ,
            "VIDEO_PROJECTS_DIR": str(tmp_path / "projects"),
            "VISION_PROVIDER": "ollama",
            "OLLAMA_BASE_URL": ollama.url,
            "OLLAMA_REGISTRY_URL": ollama.url,
            # The model is fake, so it needs none of the memory a real one would.
            "OLLAMA_MIN_MEMORY_GB": "0.01",
        }
    )
    web_api.start()
    try:
        yield web_api
    finally:
        web_api.stop()


@pytest.fixture
def editor_url(web_api: WebApi) -> Iterator[str]:
    """The address of a running editor that has no projects yet."""
    web_port = _free_port()
    web_url = f"http://127.0.0.1:{web_port}"
    web_command = ["node", "node_modules/vite/bin/vite.js", "--host", "127.0.0.1"]
    web_command += ["--port", str(web_port), "--strictPort"]
    web_env = {**os.environ, "WEB_API_URL": web_api.url}
    with _server("web", web_command, web_url, cwd=WEB_DIR, env=web_env):
        yield web_url


@pytest.fixture(scope="session")
def browser() -> Iterator[Browser]:
    # Playwright's own Chromium can't play H.264, which the editor's previews and films use.
    chromium = shutil.which("chromium")
    if chromium is None:
        pytest.fail("Chromium is not installed. Run: docker compose run --rm --build browser-test")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chromium)
        yield browser
        browser.close()


@pytest.fixture
def page(browser: Browser, editor_url: str, results_dir: Path) -> Iterator[Page]:
    """The editor, open in a browser that can only reach this computer. It must not try to."""
    context = browser.new_context(base_url=editor_url, viewport={"width": 1440, "height": 1000})
    outside: list[str] = []

    def refuse(route: Route) -> None:
        outside.append(route.request.url)
        route.abort()

    context.route(lambda url: urlsplit(url).hostname not in {"127.0.0.1", None}, refuse)
    page = context.new_page()
    with (results_dir / "browser.log").open("w", encoding="utf-8") as log:
        page.on("console", lambda message: print(message.type, message.text, file=log, flush=True))
        page.on("pageerror", lambda error: print("page error", error, file=log, flush=True))
        page.goto("/")
        yield page
        context.close()
    assert not outside, f"The editor contacted other websites: {outside}"


@pytest.fixture
def make_footage(tmp_path: Path) -> Callable[..., Path]:
    """Make a video that shows each color in turn, with a steady tone."""

    def make(name: str, colors: list[str], seconds: int) -> Path:
        path = tmp_path / name
        command = ["ffmpeg", "-v", "error"]
        for color in colors:
            command += ["-f", "lavfi", "-i"]
            command += [f"color={color}:size=320x180:rate=30:duration={seconds}"]
        command += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds * len(colors)}"]
        command += ["-filter_complex", f"concat=n={len(colors)}[v]", "-map", "[v]"]
        command += ["-map", f"{len(colors)}:a", "-c:v", "libx264", "-pix_fmt", "yuv420p"]
        subprocess.run([*command, "-c:a", "aac", str(path)], check=True)
        return path

    return make


@pytest.fixture
def create_project(page: Page) -> Callable[..., None]:
    """Make a project called "Tiny film" from footage, which starts analyzing by itself."""

    def create_project(*footage: Path) -> None:
        page.get_by_role("textbox", name="PROJECT NAME").fill("Tiny film")
        page.locator("input[type=file]").set_input_files(footage)
        page.get_by_role("button", name="Create project").click()

    return create_project


@pytest.fixture
def open_edit(page: Page, create_project: Callable[..., None]) -> Callable[..., None]:
    """Make a project from footage and open its first draft in the Clips tool."""

    def open_edit(*footage: Path) -> None:
        create_project(*footage)
        expect(page.locator(".strip-clip").first).to_be_visible(timeout=ANALYSIS_TIMEOUT_MS)
        page.get_by_role("button", name="Clips", exact=True).click()

    return open_edit


@pytest.fixture
def export_video(page: Page) -> Callable[[], Download]:
    """Export the film on the Export step, and download the newest video once it is ready."""

    def export() -> Download:
        newest = page.get_by_role("region", name="Your videos").get_by_role("listitem").first
        page.get_by_role("button", name="Export video").click()
        # The one before it can be finished already.
        expect(newest.get_by_role("button", name="Cancel")).to_be_visible()
        download = newest.get_by_role("link", name="Download")
        problem = page.get_by_role("alert")
        expect(download.or_(problem).first).to_be_visible(timeout=180_000)
        assert not problem.is_visible(), f"The editor reported: {problem.inner_text()}"
        with page.expect_download() as video:
            download.click()
        return video.value

    return export


@pytest.fixture
def fail_analysis(tmp_path: Path) -> Callable[[], Path]:
    """Leave the only project as a server that stopped during a retry does. Return its folder."""

    def fail_analysis() -> Path:
        (project,) = (tmp_path / "projects").glob("*/project.json")
        details = json.loads(project.read_text())
        project.write_text(json.dumps({**details, "analysis_status": "failed"}))
        return project.parent

    return fail_analysis
