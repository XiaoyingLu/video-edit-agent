import assert from "node:assert/strict";
import { test } from "node:test";
import { buildShots, toEditClips } from "./edits.ts";

const scene = (index: number, summary: string) => ({
  scene_id: "s" + index,
  source_video_path: "source/a.mp4",
  start_seconds: index * 10,
  end_seconds: index * 10 + 10,
  summary,
});
const scenes = [scene(0, "city"), scene(1, "lake"), scene(2, "lake mountain")];
const build = (savedClips: any[], duration = "60-90 seconds") => buildShots("p", scenes, savedClips, "lake mountain", duration);

test("a new project uses scenes in detection order", () => {
  assert.deepEqual(build([]).map(shot => [shot.id, shot.sceneId]), [[1, "s0"], [2, "s1"], [3, "s2"]]);
});

test("a short target length picks the scenes that best match the brief", () => {
  const picked = build([], "15 seconds").map(shot => [shot.sceneId, shot.end - shot.start]);
  assert.deepEqual(picked, [["s1", 5], ["s2", 10]]);
});

test("order, splits, exclusions and transitions survive saving and reopening", () => {
  const [first, second, third] = build([]);
  const saved = toEditClips([
    { ...third, transition: "Wipe" },
    { ...first, end: 5, duration: 5 },
    { ...second, selected: false },
    { ...first, id: 4, start: 5, duration: 5 },
  ]);
  const reloaded = JSON.parse(JSON.stringify(saved));
  assert.deepEqual(toEditClips(build(reloaded, "15 seconds")), saved);
});

test("older saves default to a cut, and clips that no longer fit a scene are dropped", () => {
  const restored = build([
    { clip_id: "3", scene_id: "s2", start_seconds: 20, end_seconds: 25 },
    { clip_id: "9", scene_id: "gone", start_seconds: 0, end_seconds: 1 },
    { clip_id: "1", scene_id: "s0", start_seconds: 0, end_seconds: 99 },
  ]);
  assert.deepEqual(restored.map(shot => [shot.id, shot.sceneId, shot.transition, shot.selected]), [[3, "s2", "Cut", true]]);
});
