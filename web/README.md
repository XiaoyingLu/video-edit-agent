# Frame web editor

The React + TypeScript frontend for the local-first Video Edit Agent. The Create screen creates a real project folder through the local API and uploads selected source videos into that project's `source/` directory. The Storyboard screen runs the existing scene-understanding pipeline and displays extracted representative frames. The Edit screen has a Clips tool to trim, split, reorder and leave out Clips and choose their Transitions, beside a live preview of the whole film from the original files. A strip below shows the Clips at their times in the exported film. Export compiles the selected clips into an approved timeline and invokes the verified FFmpeg shot renderer to create a downloadable MP4.

## Run with Docker Compose

From the repository root:

```bash
docker compose up --build web-api web
```

Open http://localhost:5173. The API is also available at http://localhost:8000/api/health.

Projects and uploaded source files are stored under `./projects/<project-id>/` on the host, because the repository is mounted at `/workspace` inside the API container. The API never overwrites an existing uploaded filename; it adds a short suffix when needed. Multi-file uploads are staged as a batch and committed only after every file passes validation and size checks; a failed batch leaves no partial source files or project-media entries. Analysis artifacts and representative frames are stored inside each project's `.video-agent/` directory; source videos are never modified.

On a Mac, the API uses the Ollama app running on the Mac. Before the first analysis, start Ollama and pull the configured vision model:

```bash
ollama pull qwen2.5vl:3b
```

On Windows and Linux, Ollama runs in Docker. Copy `.env.example` to `.env` and uncomment `COMPOSE_PROFILES` and `COMPOSE_OLLAMA_URL`. Compose then starts Ollama with the API, and you pull the model with:

```bash
docker compose exec ollama ollama pull qwen2.5vl:3b
```

Create a project and upload your footage. Use **All projects** in the top bar to reopen or rename an existing project, and **New project** to start another. completed storyboards and your saved film are restored from that project folder. Go back to Create to change the open project's details. Analysis starts automatically as soon as the upload completes; the storyboard shows progress and refreshes with detected scenes when processing finishes. If analysis fails, you can retry from the Storyboard screen. A saved film stays open meanwhile, using the last analysis that finished, so you can keep editing and exporting it. The first run can take several minutes depending on video length and hardware. Compatible frame observations are checkpointed so interrupted runs can resume. Changes to the film, including its aspect ratio, save by themselves in `edit.json` in the project folder, and the top bar says when they are saved. If the same project was changed in another tab, the editor asks you to reload it instead of overwriting the newer version. In Export, choose a resolution, aspect ratio and frame rate, then render the included clips, with their transitions, into a new MP4 under the project's `exports/` directory. The API returns that file as a download; original source videos remain unchanged.

To stop the services, press Ctrl+C or run `docker compose down`.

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

The live preview's timing and framing are tested against `tests/fixtures/web_preview.json`, and so is the export (`tests/test_web_preview.py`). Change both sides together.

CI runs both on every pull request. It also makes a tiny film with the whole editor in a real browser; see [the browser test](../browser_tests/README.md).
