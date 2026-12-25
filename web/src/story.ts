import type { Shot } from "./edits";

export type StoryDraft = { title: string; idea: string; voice: string; beats: { name: string; line: string; scene_ids: string[] }[] };
export type AcceptedStory = { title: string; idea: string; beats: { name: string; line: string }[] };

const NEW_CLIP_SECONDS = 8;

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

/** Move a clip one place. At the edge of a story part it first joins the part next to it. */
export const moveShot = (shots: Shot[], id: number, delta: -1 | 1): Shot[] => {
  const from = shots.findIndex(shot => shot.id === id);
  const neighbor = shots[from + delta];
  if (from < 0 || !neighbor) return shots;
  const list = [...shots];
  if (neighbor.beat !== list[from].beat) {
    list[from] = { ...list[from], beat: neighbor.beat, selected: neighbor.beat === undefined ? list[from].selected : true };
  } else {
    [list[from], list[from + delta]] = [neighbor, list[from]];
  }
  return list;
};
