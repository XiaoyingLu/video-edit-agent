import { filmShots, type Shot } from "./edits.ts";

/** A story from the AI director. */
export type StoryDraft = { title: string; idea: string; /** Why the director chose it, and the Scenes this is about. */ why: string; why_scene_ids: string[]; beats: { name: string; line: string; scene_ids: string[] }[] };
/** A note to the AI director, and what it changed. */
export type FollowedNote = { note: string; reply: string; left_out: string[] };
/** The story in use, in the person's own words. */
export type AcceptedStory = { title: string; idea: string; beats: { name: string; line: string }[]; /** Why the director chose it, and the Scenes this is about. Earlier editors didn't keep these. */ why?: string; why_scene_ids?: string[]; /** The notes that changed the film, oldest first. */ notes?: FollowedNote[] };

/** Say that the footage was too short for the length asked for, while the film is still as the draft made it. */
export const shortFilmNote = (short: { seconds: number; asked: string } | null, filmSeconds: number): string | undefined => {
  if (!short || short.seconds !== filmSeconds) return undefined;
  const article = /^(8|11$|18$)/.test(String(short.seconds)) ? "an" : "a";
  return "Your footage makes " + article + " " + short.seconds + "-second film. You asked for " + short.asked + ".";
};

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
