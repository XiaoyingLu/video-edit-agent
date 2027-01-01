# Frame web editor

The React + TypeScript frontend for the local-first Video Edit Agent. The Create screen creates a real project folder through the local API and uploads selected source videos into that project's `source/` directory. The Edit screen shows the footage being analyzed, and then the film. Its Story tool shows the description and the film as a script, and can find a story with AI. Its Clips tool is there to trim, split, reorder and leave out Clips and choose their Transitions. Both are beside a live preview of the whole film. It plays the original files, or small copies of them in Safari and for videos that a browser can't play. A strip below shows the Clips at their times in the exported film. Export plays the same preview and says what is in the film: its length, its Clips, how many are left out and its shape, each with a button that leads to where it is changed. "Export video" asks the server for an MP4 of the film as it is then, and the page lists the finished videos to download, with the progress of those still being made.

## Run with Docker Compose

From the repository root:

```bash
docker compose up -d --build web-api web
```

Open http://localhost:5173. The API is also available at http://localhost:8000/api/health.

Projects and uploaded source files are stored under `./projects/<project-id>/` on the host, because the repository is mounted at `/workspace` inside the API container. The API never overwrites an existing uploaded filename; it adds a short suffix when needed. Multi-file uploads are staged as a batch and committed only after every file passes validation and size checks; a failed batch leaves no partial source files or project-media entries. Analysis artifacts, representative frames and the preview's small copies are stored inside each project's `.video-agent/` directory; source videos are never modified.

On a Mac, the API uses the Ollama app running on the Mac. Start Ollama (0.30.0 or newer) before the first analysis.

On Windows and Linux, Ollama runs in Docker. Copy `.env.example` to `.env` and uncomment `COMPOSE_PROFILES` and `COMPOSE_OLLAMA_URL`. Compose then starts Ollama with the API.

The editor offers the AI models that are missing, with their size, and downloads them after one click: about 4.2 GB for the default ones. The download continues without the page and after a restart, and work that waits for a model then starts by itself. If you set `OLLAMA_MODEL`, `VIDEO_STORY_MODEL` or `VIDEO_STORY_VISION_MODEL` in `.env`, the editor offers those instead. `gemma4` (6.6 GB) is offered separately as "Better AI director". It is optional, except for notes to the director. The web API has all of this at `/api/ai-models`.

If Ollama isn't running or is too old, Create says so until it is fixed. You can still edit and export. An analysis finds the Scenes anyway, then pauses and carries on by itself once Ollama and the model are there. Or choose "Continue without AI" for a draft in filming order, and add descriptions later.

Create a project and upload your footage. Use **All projects** in the top bar to reopen or rename an existing project, and **New project** to start another. The finished analysis and your saved film are restored from that project folder. Go back to Create to change the open project's details. Analysis starts automatically as soon as the upload completes; Edit shows its progress, and the first draft when it finishes. If analysis fails, you can retry it there. A saved film stays open meanwhile, using the last analysis that finished, so you can keep editing and exporting it. The first run can take several minutes depending on video length and hardware. Finished Scenes are saved as it goes, so interrupted runs can resume. Changes to the film, including its aspect ratio, save by themselves in `edit.json` in the project folder, and the top bar says when they are saved. If the same project was changed in another tab, the editor asks you to reload it instead of overwriting the newer version. In Export, choose a resolution, aspect ratio and frame rate, then export the included clips, with their transitions, into a new MP4 under the project's `exports/` directory. Exports run on the server, one at a time, so you can keep editing or close the tab, and an export starts again by itself after a restart. Analysis pauses meanwhile and continues by itself. Finished videos stay in Export to download; original source videos remain unchanged.

The editor starts again by itself when Docker does, and continues unfinished work. To stop it, run `docker compose stop`. It then stays stopped until you start it again.

## Run the frontend alone

```bash
cd web
npm install
npm run dev
```

When running outside Compose, set `WEB_API_URL` to the API's address, such as `http://127.0.0.1:8000`.

## Test and build

```bash
npm test
npm run build
```

The live preview's timing, framing and Transitions are tested against `tests/fixtures/web_preview.json`, and so is the export (`tests/test_web_preview.py`). Change both sides together.

CI runs both on every pull request. It also makes a tiny film with the whole editor in a real browser; see [the browser test](../browser_tests/README.md).
