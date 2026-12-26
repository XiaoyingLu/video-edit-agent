# The preview plays live in the browser

The browser plays the film from the original files, adding Transitions, titles, captions and music itself, instead of showing a video made by the export code. We chose this because people should see each change at once: rendering even a small, low-quality version of a 32-second film took about 35 seconds on an M3 Mac.

Safari froze badly with the first prototype, so this was looked at again in December 2026 and kept, with two changes:

- **A simpler player, in every browser.** It uses two video players instead of four. The film's time follows the video on screen, so the picture never jumps to catch up.
- **Small copies for Safari.** Safari plays the original files straight away, then switches to small copies as they become ready.

## Considered Options

- **Show a quick render.** It would match the export most closely, because the same code makes both, but every change means waiting.
- **Play live from small copies of all footage.** Playback was slightly smoother and jumps were faster. But making the copies in Docker would take an estimated 25 to 30 minutes for 10 minutes of iPhone footage. We make copies only for Safari, or when a browser can't play a video.

## Consequences

- Transitions, titles and captions are drawn twice, once by the browser and once by the export. A change to one needs the same change to the other, and the two need checking against each other.
- Clip order and trims, length, framing, words, line breaks, text position and the Transition used must match the export. Sharpness, a frame or two of timing, and exact music levels may differ.
- During a Transition both video players are on screen. If the next Clip is late, the one before it plays on to its end, and the Transition starts from there.
- In the darkest part of a Fade through black, the export is slightly darker than the preview, because FFmpeg fades to a deeper black.
- The preview uses the export's fonts.
- For iPhone HDR footage, the export is fixed to look like the preview.
- Playback depends on what each browser can play. In Safari 26.2 on an M3 Mac, the simpler player showed small copies without freezing in two of three plays. The third was interrupted, probably by a hidden tab. Original files had 4 to 9 short freezes in a 32-second film, none longer than 0.35 seconds. The Mac was busy with other work during these tests.
- Safari takes 0.2 to 0.4 seconds to get a video going, so the player starts the next Clip early and out of sight. When that isn't enough, the last picture stays and the Clip starts late, because losing its start would be worse. In Safari most cuts are about 0.2 seconds late from the original files. In Chrome they are on time. The measurements are in [#229](https://github.com/XiaoyingLu/video-edit-agent/issues/229).
- Safari users need time and disk space for the copies, and playback is less smooth until they are ready. In Docker on a busy M3 Mac, copies of 4K iPhone HDR footage took about twice as long as the footage lasts and about 350 MB for 10 minutes. The measurements are in [#235](https://github.com/XiaoyingLu/video-edit-agent/issues/235).
- While the film plays, each Clip that comes in uses its copy. The Clip on screen changes to its copy when the film is paused, so playback is never interrupted.
