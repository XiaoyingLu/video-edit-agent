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
