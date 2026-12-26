import { transitionOverlaps } from "./edits.ts";

/**
 * What the live preview shows at each moment, how its picture is cropped, and how Transitions look.
 * The export does the same work in rendering/shot_renderer.py. Both are tested against
 * tests/fixtures/web_preview.json.
 */

export type FilmClip = { id: number; start: number; end: number; selected: boolean; transition: string; sourceVideoPath?: string };

type PlacedClip = { id: number; start: number; end: number; at: number };

/** Unbroken footage that plays without a jump: one clip, or several that a split left back to back. */
export type Stretch = {
  source: string;
  start: number;
  end: number;
  at: number;
  clips: PlacedClip[];
  /** How it enters, and for how long it overlaps the stretch before it. A cut has no overlap. */
  transition: string;
  overlap: number;
};

/** The end of the stretch before, while a transition from it is under way. */
export type Joining = { from: Stretch; second: number; progress: number };

/** `seconds` is the film's length, and each `at` is a time in the film. */
export type Film = { stretches: Stretch[]; seconds: number };

const SAME_MOMENT = 0.001;

/** Whether a trim makes sense. It may not while the person is still typing it. */
export const hasLength = ({ start, end }: { start: number; end: number }) => start >= 0 && end > start;

/** Place every included clip in play order, overlapping for transitions as the export does. */
export const planFilm = (clips: FilmClip[]): Film => {
  const stretches: Stretch[] = [];
  let seconds = 0;
  const included = clips.filter(clip => clip.selected && clip.sourceVideoPath && hasLength(clip));
  const overlaps = transitionOverlaps(included.map(({ start, end, transition }) => ({ duration: end - start, transition })));
  included.forEach(({ id, start, end, transition, sourceVideoPath }, index) => {
    const source = sourceVideoPath!;
    const overlap = overlaps[index];
    const clip = { id, start, end, at: seconds - overlap };
    const previous = stretches.at(-1);
    if (!overlap && previous?.source === source && Math.abs(previous.end - start) < SAME_MOMENT) {
      previous.end = end;
      previous.clips.push(clip);
    } else {
      stretches.push({ source, start, end, at: clip.at, clips: [clip], transition: overlap ? transition : "Cut", overlap });
    }
    seconds = clip.at + end - start;
  });
  return { stretches, seconds };
};

/** The clip on screen at a time in the film, and the second of its footage that shows. During a transition, that's the incoming clip. */
export const momentAt = (film: Film, at: number) => {
  const index = Math.max(0, film.stretches.findLastIndex(stretch => stretch.at <= at));
  const stretch = film.stretches[index];
  if (!stretch) return undefined;
  const clip = stretch.clips.findLast(item => item.at <= at) ?? stretch.clips[0];
  const second = Math.min(clip.end, Math.max(clip.start, clip.start + at - clip.at));
  const from = film.stretches[index - 1];
  const entered = Math.max(0, at - stretch.at);
  const joining: Joining | undefined = from && entered < stretch.overlap - SAME_MOMENT
    ? { from, second: from.end - stretch.overlap + entered, progress: entered / stretch.overlap }
    : undefined;
  return { index, stretch, clip, second, joining };
};

/** Where a clip is first alone on screen, and the middle of its transition in. */
export const clipPlace = (film: Film, id: number) => {
  for (const { clips, overlap } of film.stretches) {
    const clip = clips.find(item => item.id === id);
    if (!clip) continue;
    const entering = clip === clips[0] ? overlap : 0;
    return { alone: clip.at + entering, middle: clip.at + entering / 2 };
  }
  return undefined;
};

/**
 * How one of the two pictures in a transition is drawn. The incoming one is drawn over the
 * outgoing one, and both are over black.
 */
export type Look = {
  opacity: number;
  /** How far it's moved to the right, as a fraction of the film's width. */
  left: number;
  /** Where it starts to show, as a fraction of the film's width. */
  from: number;
  /** How loud its footage sound is. */
  volume: number;
};

export const ALONE: Look = { opacity: 1, left: 0, from: 0, volume: 1 };

const smoothstep = (low: number, high: number, value: number) => {
  const part = Math.min(1, Math.max(0, (value - low) / (high - low)));
  return part * part * (3 - 2 * part);
};

/** Both pictures at a point in a transition, from 0 to 1, as FFmpeg's xfade and acrossfade make them. */
export const transitionLook = (transition: string, progress: number): { outgoing: Look; incoming: Look } => {
  const remaining = 1 - progress;
  const outgoing = { ...ALONE, volume: remaining };
  const incoming = { ...ALONE, volume: progress };
  if (transition === "Cross dissolve") incoming.opacity = progress;
  if (transition === "Fade through black") {
    incoming.opacity = progress * (1 - smoothstep(0.2, 1, remaining));
    // The export adds the two pictures. Here the incoming one also dims what is behind it.
    outgoing.opacity = progress < 1 ? remaining * smoothstep(0.8, 1, remaining) / (1 - incoming.opacity) : 0;
  }
  if (transition === "Wipe") incoming.from = remaining;
  if (transition === "Slide") {
    incoming.left = remaining;
    outgoing.left = -progress;
  }
  return { outgoing, incoming };
};

/** Where to be in the changed film so that the person keeps watching the same footage. */
export const followEdit = (before: Film, after: Film, at: number): number => {
  const watched = momentAt(before, at);
  if (watched && at >= before.seconds) return after.seconds;
  if (watched) {
    const placed = after.stretches.flatMap(stretch => stretch.clips.map(clip => ({ ...clip, source: stretch.source })));
    const shows = (clip: typeof placed[number]) =>
      clip.source === watched.stretch.source && clip.start <= watched.second && watched.second < clip.end;
    const same = placed.find(clip => clip.id === watched.clip.id);
    const clip = same && shows(same) ? same : placed.find(shows) ?? same;
    if (clip) {
      // Stay just inside the clip, because its end belongs to the next one.
      const last = Math.max(clip.start, clip.end - 0.05);
      const second = shows(clip) ? watched.second : Math.min(last, Math.max(clip.start, watched.second));
      return clip.at + second - clip.start;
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
