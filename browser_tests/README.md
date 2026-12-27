# Browser test

Opens the real editor in a real browser and makes a tiny film: it creates a project, uploads generated footage, waits for the first draft, trims, moves and leaves out Clips, plays the preview, exports, and checks the downloaded file. Other tests check the live preview: short Clips, a late Clip, edits, volume, a hidden tab and full screen. Others check that small copies replace videos that the browser can't play, and all videos in Safari, which is only imitated by its name. Others compare the preview of each Transition with an export of the same film, and play them. Others check the Story tool, the AI director's story, and the analysis that Edit shows. Others check the Clips tool and the strip, using only the keyboard. Others check the top bar, renaming a project, and that nothing made up is shown. Others check what Export says is in the film, its links, and an export that fails. Others check changing a project's details, and dropping videos. Others check saving: reloading, an out-of-date tab, a failed save, a failed or running analysis, and Scenes that move under a saved film. CI runs it on every pull request.

Run it from the repository root. Only Docker is needed:

```bash
docker compose run --rm --build browser-test
```

Every test also fails if the editor contacts another website.

Everything runs inside its own container with a throwaway projects folder, so your projects, your Ollama and a running editor are untouched. The first run builds the image and takes longer.

Logs from the web app, the web API and the browser are saved in `browser-test-results/`, with a screenshot if the test fails. `transitions.png` there shows each Transition in the preview (left) and in the export (right). Each run replaces them.

## What is real

Only the AI model is faked. The web app, web API, Scene detection and FFmpeg are the ones people use. The browser is Debian's Chromium, because the one that comes with Playwright can't play H.264 video.

`tests/fake_ollama.py` answers in place of Ollama over HTTP, so the app's own requests, checks and retries still run. A test can make it slow, stopped, missing a model or give a bad answer through the `ollama` fixture. The ordinary tests can use the same `FakeOllama` class.
