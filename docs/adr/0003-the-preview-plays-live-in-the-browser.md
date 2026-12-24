# The preview plays live in the browser

**Status: reopened on 24 December 2026.** Safari can't play the preview smoothly, so how it plays there has to be decided again. See [Find out whether Safari can play the live preview](https://github.com/XiaoyingLu/video-edit-agent/issues/216).

The browser plays the film from the original files, adding Transitions, titles, captions and music itself, instead of showing a video made by the export code. We chose this because people should see each change at once: rendering even a small, low-quality version of a 32-second film took about 35 seconds on an M3 Mac.

## Considered Options

- **Show a quick render.** It would match the export most closely, because the same code makes both, but every change means waiting.
- **Play live from small copies of all footage.** Playback was slightly smoother and jumps were faster. But making the copies in Docker would take an estimated 25 to 30 minutes for 10 minutes of iPhone footage. We make a copy only when a browser can't play a video.

## Consequences

- Transitions, titles and captions are drawn twice, once by the browser and once by the export. A change to one needs the same change to the other, and the two need checking against each other.
- Clip order and trims, length, framing, words, line breaks, text position and the Transition used must match the export. Sharpness, a frame or two of timing, and exact music levels may differ.
- The preview uses the export's fonts.
- For iPhone HDR footage, the export is fixed to look like the preview.
- Playback depends on what each browser can play. On an M3 Mac, Chrome starts each Clip at most about 50 ms late. Safari 26.2 froze often: Clips started up to 1.6 seconds late from the original files, and up to 0.5 seconds late from small copies. So small copies alone don't fix Safari. The cause isn't known, and the Mac was busy with other work during the Safari test.
