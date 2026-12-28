import { projectFileUrl } from "./projectFiles.ts";

export type Shot = { id: number; title: string; duration: number; start: number; end: number; image: string; note: string; transition: string; selected: boolean; sceneId?: string; sourceVideoPath?: string; /** The AI couldn't describe its Scene. */ undescribed?: boolean; /** Which part of the accepted story it belongs to, from 0. */ beat?: number };

export const formatTime = (seconds: number) => `${Math.floor(seconds / 60).toString().padStart(2, "0")}:${Math.floor(seconds % 60).toString().padStart(2, "0")}`;

export const transitions = ["Cut", "Cross dissolve", "Fade through black", "Wipe", "Slide"];

/** A moment in the film, to a tenth of a second. */
export const formatMoment = (seconds: number) => {
  const tenths = Math.round(seconds * 10);
  return `${Math.floor(tenths / 600)}:${(tenths % 600 / 10).toFixed(1).padStart(4, "0")}`;
};

/** Clips that will be in the film, in play order. */
export const filmShots = (shots: Shot[]) => shots.filter(shot => shot.selected);

/**
 * How long each clip overlaps the one before it, given durations and transitions in play order.
 * The export applies the same rules in editing/web_transitions.py. Both are tested against
 * tests/fixtures/web_transitions.json.
 */
export const transitionOverlaps = (clips: { duration: number; transition: string }[]) => clips.map((clip, index) => {
  if (index === 0 || clip.transition === "Cut") return 0;
  const shorter = Math.min(clips[index - 1].duration, clip.duration);
  if (shorter < 0.4 - 1e-6) return 0;
  return Math.floor(Math.min(0.5, shorter * 0.25) * 1000 + 1e-6) / 1000;
});

/** The clips in the exported film, and when each one starts to appear, with transition overlaps taken off. */
export const filmPlaces = (shots: Shot[]): { shot: Shot; at: number }[] => {
  const clips = filmShots(shots);
  const overlaps = transitionOverlaps(clips);
  let end = 0;
  return clips.map((shot, index) => {
    const at = end - overlaps[index];
    end = at + shot.duration;
    return { shot, at };
  });
};

/** Length of the exported film. */
export const filmSeconds = (shots: Shot[]) => {
  const last = filmPlaces(shots).at(-1);
  return last ? last.at + last.shot.duration : 0;
};

const timesOf = (start: number, end: number) => ({
  start, end, duration: Math.max(0.1, end - start),
});

export const trimShot = (shot: Shot, start: number, end: number): Shot => ({ ...shot, ...timesOf(start, end) });

/** Seconds of a scene that a clip shows. It is negative or 0 when they don't touch. */
const overlap = (scene: any, shot: Shot) => scene.source_video_path !== shot.sourceVideoPath ? 0
  : Math.min(shot.end, scene.end_seconds) - Math.max(shot.start, scene.start_seconds);

/**
 * Describe each clip by the scene it overlaps most. A clip that touches none keeps its description.
 * The export follows the same rule in web_api.py. Both are tested against tests/fixtures/web_scenes.json.
 */
export const describeShots = (projectId: string, scenes: any[], shots: Shot[]): Shot[] => shots.map(shot => {
  let scene: any;
  let most = 0;
  for (const candidate of scenes) {
    const seconds = overlap(candidate, shot);
    if (seconds > most) [scene, most] = [candidate, seconds];
  }
  if (!scene) return shot;
  const firstFrame = scene.observations?.[0]?.frame_path;
  return {
    ...shot,
    title: scene.problem ? "No description" : scene.summary || "Scene " + (scenes.indexOf(scene) + 1),
    undescribed: Boolean(scene.problem),
    image: firstFrame ? projectFileUrl(projectId, "frames", firstFrame) : "",
    sceneId: scene.scene_id,
    note: scene.problem ? "" : [scene.story_function, scene.dominant_mood].filter(Boolean).join(" · "),
  };
});

/** How far a clip can be trimmed: to the outer edges of the scenes it touches. */
export const trimLimits = (scenes: any[], shot: Shot): { start: number; end: number } => {
  const touched = scenes.filter(scene => overlap(scene, shot) > 0);
  return {
    start: Math.min(shot.start, ...touched.map(scene => scene.start_seconds)),
    end: Math.max(shot.end, ...touched.map(scene => scene.end_seconds)),
  };
};

/** One step of the trim bar, and the shortest clip it can make. */
export const TRIM_STEP = 0.1;

/** A clip's times after one of its trim handles moves to a second of the footage. */
export const dragTrim = ({ start, end }: { start: number; end: number }, reach: { start: number; end: number }, side: "start" | "end", second: number) => {
  // The bar's last step can stop just short of the footage's end.
  const wanted = second > reach.end - TRIM_STEP + 1e-6 ? reach.end : second;
  const round = (seconds: number) => Math.max(reach.start, Math.min(reach.end, Math.round(seconds * 1000) / 1000));
  return side === "start" ? { start: round(Math.min(wanted, end - TRIM_STEP)), end } : { start, end: round(Math.max(wanted, start + TRIM_STEP)) };
};

/** Split a clip in two at its midpoint. The footage is continuous, so the second half starts with a cut. */
export const splitShot = (shots: Shot[], id: number): Shot[] => {
  const newId = Math.max(0, ...shots.map(shot => shot.id)) + 1;
  return shots.flatMap(shot => {
    if (shot.id !== id) return [shot];
    const midpoint = (shot.start + shot.end) / 2;
    return [trimShot(shot, shot.start, midpoint), { ...trimShot(shot, midpoint, shot.end), id: newId, transition: "Cut" }];
  });
};

/** Convert the page's Clips into the Edit's, in play order. */
export const toEditClips = (shots: Shot[]) => shots.filter(shot => shot.sceneId && shot.sourceVideoPath).map(shot => ({
  clip_id: String(shot.id),
  scene_id: shot.sceneId,
  source_video_path: shot.sourceVideoPath,
  start_seconds: shot.start,
  end_seconds: shot.end,
  included: shot.selected,
  transition: shot.transition,
  beat: shot.beat,
}));

/** The first draft's scenes. Those the AI couldn't describe are there too, but left out of the film. */
const firstDraft = (scenes: any[], brief: string, duration: string) => {
  const chosen = new Map(selectScenesForBrief(scenes.filter(scene => !scene.problem), brief, duration).map(scene => [scene.scene_id, scene]));
  return scenes.flatMap(scene => scene.problem ? [{ ...scene, included: false }] : chosen.get(scene.scene_id) ?? []);
};

const selectScenesForBrief = (scenes: any[], briefText: string, durationLabel: string) => {
  if (scenes.length === 0) return scenes;
  const stopWords = new Set(["the", "and", "for", "with", "from", "that", "this", "into", "your", "film", "video", "some", "few", "make", "want", "about", "then", "than", "over", "under", "while", "there", "their", "have", "keep", "more", "less"]);
  const terms = [...new Set((briefText.toLowerCase().match(/[a-z0-9]+/g) ?? []).filter(word => word.length > 2 && !stopWords.has(word)))];
  const durationNumbers = durationLabel.match(/\d+(?:\.\d+)?/g)?.map(Number) ?? [];
  const durationUnit = /min/i.test(durationLabel) ? 60 : 1;
  const targetSeconds = durationNumbers.length > 1
    ? (durationNumbers[0] + durationNumbers[1]) / 2 * durationUnit
    : durationNumbers.length === 1 ? durationNumbers[0] * durationUnit : 75;
  const ranked = scenes.map((scene, index) => {
    const summary = String(scene.summary ?? "").toLowerCase();
    const details = [scene.story_function, scene.dominant_mood, scene.primary_subject, scene.temporal_summary, scene.setting]
      .filter(Boolean).join(" ").toLowerCase();
    const score = terms.reduce((total, term) => total + (summary.includes(term) ? 3 : details.includes(term) ? 1 : 0), 0);
    const confidence = (scene.observations ?? []).reduce((sum: number, item: any) => sum + Number(item.confidence ?? 0), 0)
      / Math.max(1, (scene.observations ?? []).length);
    return { scene, index, score: score || confidence };
  });
  ranked.sort((a, b) => b.score - a.score || a.index - b.index);
  const selected: Array<{ scene: any; index: number; used: number }> = [];
  let remaining = Math.max(1, targetSeconds);
  for (const item of ranked) {
    if (remaining <= 0.5) break;
    const available = Math.max(0, Number(item.scene.end_seconds) - Number(item.scene.start_seconds));
    if (!available) continue;
    const used = Math.min(available, remaining);
    selected.push({ ...item, used });
    remaining -= used;
  }
  return selected
    .sort((a, b) => a.index - b.index)
    .map(({ scene, used }) => ({
      ...scene,
      end_seconds: Math.min(Number(scene.end_seconds), Number(scene.start_seconds) + Math.max(0.1, used)),
    }));
};

/**
 * Build the film from detected scenes and the Clips of the saved Edit.
 * Saved clips keep their exact footage, even if analyzing it again has moved the scenes.
 * Only a project without any gets a first draft, chosen from the brief.
 */
export const buildShots = (projectId: string, scenes: any[], savedClips: any[], brief: string, duration: string): Shot[] => {
  const clips = savedClips.length ? savedClips : firstDraft(scenes, brief, duration);
  let nextId = 1;
  const shots = clips.map((clip): Shot => {
    const savedId = Number.parseInt(clip.clip_id ?? "", 10);
    const id = savedId > 0 ? savedId : nextId;
    nextId = Math.max(nextId, id + 1);
    return {
      ...timesOf(clip.start_seconds, clip.end_seconds),
      id,
      title: "No description",
      image: "",
      sceneId: clip.scene_id,
      sourceVideoPath: clip.source_video_path,
      note: "",
      // "Fade" is the earlier name for a fade through black.
      transition: clip.transition === "Fade" ? "Fade through black" : clip.transition ?? "Cut",
      selected: clip.included !== false,
      beat: clip.beat ?? undefined,
    };
  });
  return describeShots(projectId, scenes, shots);
};
