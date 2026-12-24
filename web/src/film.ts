/**
 * What the live preview shows at each moment, and how its picture is cropped.
 * The export does the same work in rendering/shot_renderer.py. Both are tested against
 * tests/fixtures/web_preview.json. Transitions are not in the preview yet, so clips join with cuts.
 */

export type FilmClip = { id: number; start: number; end: number; selected: boolean; sourceVideoPath?: string };

type PlacedClip = { id: number; start: number; end: number; at: number };

/** Unbroken footage that plays without a jump: one clip, or several that a split left back to back. */
export type Stretch = { source: string; start: number; end: number; at: number; clips: PlacedClip[] };

/** `seconds` is the film's length, and each `at` is a time in the film. */
export type Film = { stretches: Stretch[]; seconds: number };

const SAME_MOMENT = 0.001;

/** Join every included clip with a cut, in play order. */
export const planFilm = (clips: FilmClip[]): Film => {
  const stretches: Stretch[] = [];
  let seconds = 0;
  for (const { id, start, end, selected, sourceVideoPath: source } of clips) {
    if (!selected || !source || !(end > start)) continue;
    const clip = { id, start, end, at: seconds };
    const previous = stretches.at(-1);
    if (previous?.source === source && Math.abs(previous.end - start) < SAME_MOMENT) {
      previous.end = end;
      previous.clips.push(clip);
    } else {
      stretches.push({ source, start, end, at: seconds, clips: [clip] });
    }
    seconds += end - start;
  }
  return { stretches, seconds };
};

/** The clip on screen at a time in the film, and the second of its footage that shows. */
export const momentAt = (film: Film, at: number) => {
  const index = Math.max(0, film.stretches.findLastIndex(stretch => stretch.at <= at));
  const stretch = film.stretches[index];
  if (!stretch) return undefined;
  const clip = stretch.clips.findLast(item => item.at <= at) ?? stretch.clips[0];
  const source = Math.min(clip.end, Math.max(clip.start, clip.start + at - clip.at));
  return { index, stretch, clip, source };
};

/** Where to be in the changed film so that the person keeps watching the same footage. */
export const followEdit = (before: Film, after: Film, at: number): number => {
  const watched = momentAt(before, at);
  if (watched && at >= before.seconds) return after.seconds;
  if (watched) {
    const placed = after.stretches.flatMap(stretch => stretch.clips.map(clip => ({ ...clip, source: stretch.source })));
    const shows = (clip: typeof placed[number]) =>
      clip.source === watched.stretch.source && clip.start <= watched.source && watched.source < clip.end;
    const same = placed.find(clip => clip.id === watched.clip.id);
    const clip = same && shows(same) ? same : placed.find(shows) ?? same;
    if (clip) {
      // Stay just inside the clip, because its end belongs to the next one.
      const last = Math.max(clip.start, clip.end - 0.05);
      const source = shows(clip) ? watched.source : Math.min(last, Math.max(clip.start, watched.source));
      return clip.at + source - clip.start;
    }
  }
  return Math.min(at, after.seconds);
};

/** The width of a film shape such as "16:9" for each unit of height. */
export const shapeRatio = (shape: string) => {
  const [width, height] = shape.split(":").map(Number);
  return width / height;
};

/** The part of a source picture that fills the film's shape, cropped around the middle, as fractions of the picture. */
export const visiblePart = (sourceWidth: number, sourceHeight: number, shape: string) => {
  const relative = shapeRatio(shape) / (sourceWidth / sourceHeight);
  const width = Math.min(1, relative);
  const height = Math.min(1, 1 / relative);
  return { left: (1 - width) / 2, top: (1 - height) / 2, width, height };
};
