import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { buildShots, filmSeconds, isFirstInFilm, splitShot, toEditClips, transitionOverlaps } from "./edits.ts";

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

const examples: { name: string; clips: [number, string][]; overlaps: number[]; film_seconds: number }[] = JSON.parse(
  readFileSync(new URL("../../tests/fixtures/web_transitions.json", import.meta.url), "utf8"),
);
for (const example of examples) {
  test("film length matches the export: " + example.name, () => {
    const [template] = build([]);
    const shots = example.clips.map(([duration, transition], index) => ({ ...template, id: index + 1, duration, transition }));
    assert.deepEqual(transitionOverlaps(shots), example.overlaps);
    assert.ok(Math.abs(filmSeconds(shots) - example.film_seconds) < 1e-6);
  });
}

test("excluded clips are skipped when finding the first clip and the film length", () => {
  const [first, second, third] = build([]);
  const shots = [{ ...first, selected: false }, { ...second, transition: "Wipe" }, { ...third, transition: "Slide" }];
  assert.equal(isFirstInFilm(shots, second.id), true);
  assert.equal(isFirstInFilm(shots, first.id), false);
  assert.equal(filmSeconds(shots), 19.5);
  assert.equal(toEditClips(shots)[1].transition, "Wipe");
});

test("splitting keeps the transition on the first half only", () => {
  const [first, second, third] = build([]);
  const shots = splitShot([first, { ...second, transition: "Wipe" }, third], second.id);
  assert.deepEqual(
    shots.map(shot => [shot.id, shot.start, shot.end, shot.duration, shot.transition]),
    [[1, 0, 10, 10, "Cut"], [2, 10, 15, 5, "Wipe"], [4, 15, 20, 5, "Cut"], [3, 20, 30, 10, "Cut"]],
  );
});

test("edits saved as Fade open as Fade through black", () => {
  const [shot] = build([{ clip_id: "1", scene_id: "s0", start_seconds: 0, end_seconds: 5, transition: "Fade" }]);
  assert.equal(shot.transition, "Fade through black");
});
