# Changelog

All notable changes to this project will be documented here.

The project has not published a tagged release yet. Until the first release,
this file records the development baseline rather than implying a stable
semantic-versioning history.

## Unreleased

- `render --dry-run` and `render-draft --dry-run` no longer freeze in the app's
  container on films that join several pieces of videos without sound.
- Exports and the `render` command show iPhone HDR footage in the colors Chrome
  shows, instead of flat and grey, and always mark films that contain HDR as
  ordinary (bt709) video.
- Local-first personal video analysis, story planning, footage matching,
  reviewable timelines, rendering, subtitles, and soundtrack workflows.
- Ollama vision support and opt-in Apple Silicon MLX providers, including
  Qwen3-VL.
- Resumable scene understanding, artifact provenance, and review workflows.
