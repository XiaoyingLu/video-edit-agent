# PROTOTYPE, throw away: playing the whole film

Question: how should the browser preview play the whole film, and how closely must it match the export?
Answer: live, from the original files. See "Decide how the preview plays the film" (#203). Never merge this branch.

`python3 serve.py` serves the page at http://localhost:8203/ on this computer only. `?variant=A|B|C|D` picks the version, and `&auto=1` plays the film through and saves the numbers to `media/results.jsonl`.

Video is not in the branch. `media/` needs:

- `a.orig` and `b.orig`: links to an iPhone HEVC video (at least 128 s) and a 4K H.264 video (at least 223 s). `film.json` names the moments used.
- `a.small.mp4` and `b.small.mp4`: 720p H.264 copies with a keyframe every 15 frames.
- `quick.mp4` and `export.mp4`: made in the app's container by `render_export.py quick` and `render_export.py export`. The export's Clips were cut out first as `/pv/clips/<n>.mov`, to save time.
- `song.wav`: from `python3 music.py`. `long.wav` is the same song repeated three times.
- `Lato-Regular.ttf`: from `src/video_edit_agent/rendering/fonts`.
- `info.json`: `{"render": 35, "copies": "..."}`.

`bench.sh` timed the small copies and quick render in the app's container. Captions and music are stand-ins.

## Safari trial (#216)

Question: can a simpler player keep the film smooth in Safari? Open `trial.html?files=orig` or `trial.html?files=small`, click "Measure", and the numbers go to `media/results.jsonl`. Saved numbers are in `results/`.

`trial.js` uses two video players instead of four, takes the film's time from the video on screen so it never jumps to catch up, and starts each next Clip 0.15 s early, out of sight.

Known problems, not fixed here:

- 0.15 s is too short in Safari. Clips often come in 0.1 to 0.2 s late, and some lose up to about 0.35 s from their start (0.9 to 1.2 s for the 1-second Clip "Quick 2" from the originals, so almost none of it is seen).
- Nothing pauses the film when its tab is hidden, so the video on screen probably plays past the end of its Clip.
- "Freezes" counts gaps over 0.1 s between pictures of the Clip on screen. It leaves out waits between Clips, which are under "late".

`player.js` also gained a Measure button and `?sync=gentle`, an earlier try that didn't stop the freezing.
