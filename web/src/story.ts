import { filmShots, type Shot } from "./edits.ts";

/** A story from the AI director. */
export type StoryDraft = { title: string; idea: string; /** Why the director chose it, and the Scenes this is about. */ why: string; why_scene_ids: string[]; beats: { name: string; line: string; scene_ids: string[] }[] };
/** The story in use, in the person's own words. */
export type AcceptedStory = { title: string; idea: string; beats: { name: string; line: string }[] };

const NEW_CLIP_SECONDS = 8;
const SHORTEST_CLIP_SECONDS = 1.5;

/** The shortest and longest film a length such as "60–90 seconds" asks for. */
export const targetSeconds = (label: string): { min: number; max: number } | null => {
  const numbers = label.match(/\d+(?:\.\d+)?/g)?.map(Number);
  if (!numbers) return null;
  const unit = /min/i.test(label) ? 60 : 1;
  return { min: numbers[0] * unit, max: label.includes("+") ? Infinity : (numbers[1] ?? numbers[0]) * unit };
};

/** Shorten the longest clips until the film is no longer than asked, keeping the middle of each. */
export const fitClips = (clips: any[], maxSeconds: number): any[] => {
  const lengthOf = (clip: any) => clip.end_seconds - clip.start_seconds;
  const lengths = clips.filter(clip => clip.included).map(lengthOf).sort((a, b) => a - b);
  if (lengths.reduce((total, length) => total + length, 0) <= maxSeconds) return clips;
  // Short clips keep their length, and the rest share what is left equally.
  let left = maxSeconds;
  let index = 0;
  while (index < lengths.length && lengths[index] <= left / (lengths.length - index)) left -= lengths[index++];
  const longest = Math.max(SHORTEST_CLIP_SECONDS, left / (lengths.length - index));
  return clips.map(clip => {
    if (!clip.included || lengthOf(clip) <= longest) return clip;
    const start = clip.start_seconds + (lengthOf(clip) - longest) / 2;
    return { ...clip, start_seconds: start, end_seconds: start + longest };
  });
};

/**
 * Put saved clips in a story's order. A scene the film doesn't use yet gets a new clip.
 * Clips the story leaves out go to the end, switched off, so nothing is lost.
 */
export const clipsForStory = (clips: any[], scenes: any[], draft: StoryDraft): any[] => {
  let nextId = Math.max(0, ...clips.map(clip => Number.parseInt(clip.clip_id, 10) || 0)) + 1;
  const inStory = draft.beats.flatMap((beat, index) => beat.scene_ids.flatMap(sceneId => {
    const existing = clips.filter(clip => clip.scene_id === sceneId);
    if (existing.length) {
      const allOff = existing.every(clip => !clip.included);
      return existing.map(clip => ({ ...clip, beat: index, included: allOff || clip.included }));
    }
    const scene = scenes.find(item => item.scene_id === sceneId);
    if (!scene) return [];
    return [{
      clip_id: String(nextId++),
      scene_id: sceneId,
      source_video_path: scene.source_video_path,
      start_seconds: scene.start_seconds,
      end_seconds: Math.min(scene.end_seconds, scene.start_seconds + NEW_CLIP_SECONDS),
      included: true,
      transition: "Cut",
      beat: index,
    }];
  }));
  const used = new Set(inStory.map(clip => clip.clip_id));
  const leftOut = clips.filter(clip => !used.has(clip.clip_id)).map(clip => ({ ...clip, beat: undefined, included: false }));
  return [...inStory, ...leftOut];
};

/** What a story did to a clip's in and out points, by clip id. */
export type Trims = Map<string, { from: [number, number]; to: [number, number] }>;

export const findTrims = (before: any[], after: any[]): Trims => {
  const trims: Trims = new Map();
  for (const clip of after) {
    const old = before.find(item => item.clip_id === clip.clip_id);
    if (old && (old.start_seconds !== clip.start_seconds || old.end_seconds !== clip.end_seconds)) {
      trims.set(clip.clip_id, { from: [old.start_seconds, old.end_seconds], to: [clip.start_seconds, clip.end_seconds] });
    }
  }
  return trims;
};

/** Give shortened clips their length back, except those the person has trimmed since. */
export const undoTrims = (clips: any[], trims: Trims): any[] => clips.map(clip => {
  const trim = trims.get(clip.clip_id);
  if (!trim || clip.start_seconds !== trim.to[0] || clip.end_seconds !== trim.to[1]) return clip;
  return { ...clip, start_seconds: trim.from[0], end_seconds: trim.from[1] };
});

/**
 * Move a clip past the next one that is in the film, joining its part of the story.
 * Clips left out in between keep their place, so that they can be put back there.
 * If a part of the story on the way has no clips in the film, the clip joins that one first.
 */
export const moveInFilm = (shots: Shot[], id: number, delta: -1 | 1, /** How many parts the story has. */ beats = 0): Shot[] => {
  const from = shots.findIndex(shot => shot.id === id);
  let to = from + delta;
  while (shots[to] && !shots[to].selected) to += delta;
  if (from < 0) return shots;
  // Clips outside every part come after the last one.
  const partOf = (shot: Shot) => shot.beat ?? beats;
  const nextPart = shots[to] ? partOf(shots[to]) : delta > 0 ? beats : -1;
  const target = partOf(shots[from]) + delta;
  if (delta > 0 ? target < nextPart : target > nextPart) {
    const list = shots.filter(shot => shot.id !== id);
    const before = list.filter(shot => delta > 0 ? partOf(shot) < target : partOf(shot) <= target).length;
    list.splice(before, 0, { ...shots[from], beat: target });
    return list;
  }
  if (!shots[to]) return shots;
  const [moved, passed] = [shots[from], shots[to]];
  const list = [...shots];
  if (moved.beat === passed.beat) {
    [list[from], list[to]] = [passed, moved];
  } else {
    // A swap would put the passed clip among left-out clips of another part.
    list.splice(from, 1);
    list.splice(to, 0, { ...moved, beat: passed.beat });
  }
  return list;
};

/**
 * The film's clips in play order, in the parts of a story with this many beats.
 * A beat without clips in the film is there too. Clips outside every beat have a part without one.
 */
export const filmParts = (shots: Shot[], beats: number): { beat?: number; shots: Shot[] }[] => {
  const parts: { beat?: number; shots: Shot[] }[] = [];
  let next = 0;
  const addEmptyBefore = (beat: number) => { while (next < beat) parts.push({ beat: next++, shots: [] }); };
  for (const shot of filmShots(shots)) {
    const beat = shot.beat !== undefined && shot.beat < beats ? shot.beat : undefined;
    const last = parts.at(-1);
    if (last && last.beat === beat) {
      last.shots.push(shot);
      continue;
    }
    addEmptyBefore(beat ?? beats);
    parts.push({ beat, shots: [shot] });
    next = Math.max(next, (beat ?? -1) + 1);
  }
  addEmptyBefore(beats);
  return parts;
};
