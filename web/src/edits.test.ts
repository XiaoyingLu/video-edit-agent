import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { buildShots, describeShots, filmSeconds, dragTrim, filmPlaces, formatMoment, splitShot, toEditClips, transitionOverlaps, trimLimits, trimShot } from "./edits.ts";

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

test("older saves default to a cut", () => {
  const [shot] = build([{ clip_id: "3", scene_id: "s2", source_video_path: "source/a.mp4", start_seconds: 20, end_seconds: 25 }]);
  assert.deepEqual([shot.id, shot.sceneId, shot.transition, shot.selected], [3, "s2", "Cut", true]);
});

test("a scene without a description waits outside the first draft, and can be put back", () => {
  const found = [scene(0, "lake"), { ...scene(1, ""), problem: "No answer." }, scene(2, "lake mountain")];
  const draft = buildShots("p", found, [], "lake", "60-90 seconds");
  assert.deepEqual(draft.map(shot => [shot.id, shot.sceneId, shot.selected, shot.undescribed]), [[1, "s0", true, false], [2, "s1", false, true], [3, "s2", true, false]]);
  assert.equal(draft[1].title, "No description");
  assert.deepEqual([draft[1].start, draft[1].end], [10, 20]);
  // A short film leaves out other scenes, but this one is still offered.
  assert.deepEqual(buildShots("p", found, [], "lake", "5 seconds").map(shot => shot.sceneId), ["s0", "s1"]);
  // It is described once trying again has worked.
  assert.deepEqual(describeShots("p", [scene(1, "a river")], [draft[1]]).map(shot => [shot.title, shot.undescribed, shot.selected]), [["a river", false, false]]);
});

const sceneExamples: { name: string; scenes: [string, number, number][]; clip: [string, number, number]; scene: number | null; limits: [number, number] }[] = JSON.parse(
  readFileSync(new URL("../../tests/fixtures/web_scenes.json", import.meta.url), "utf8"),
);
for (const example of sceneExamples) {
  test("a saved clip is kept when scenes move: " + example.name, () => {
    const moved = example.scenes.map(([video, start, end], index) => ({
      scene_id: "s" + index, source_video_path: video, start_seconds: start, end_seconds: end, summary: "Scene " + index,
    }));
    const [video, start, end] = example.clip;
    const saved = { clip_id: "7", scene_id: "old", source_video_path: video, start_seconds: start, end_seconds: end, included: true, transition: "Wipe" };
    const shots = buildShots("p", moved, [saved], "", "60 seconds");
    assert.equal(shots.length, 1);
    assert.deepEqual([shots[0].id, shots[0].sourceVideoPath, shots[0].start, shots[0].end], [7, video, start, end]);
    assert.equal(shots[0].title, example.scene === null ? "No description" : "Scene " + example.scene);
    assert.equal(shots[0].sceneId, example.scene === null ? "old" : "s" + example.scene);
    assert.deepEqual(Object.values(trimLimits(moved, shots[0])), example.limits);
    assert.equal(toEditClips(shots).length, 1);
  });
}

test("trimming or splitting a clip across scenes describes what is left", () => {
  const [shot] = build([{ clip_id: "1", scene_id: "s0", source_video_path: "source/a.mp4", start_seconds: 2, end_seconds: 14 }]);
  assert.equal(shot.title, "city");
  const [trimmed] = describeShots("p", scenes, [trimShot(shot, 9, 14)]);
  assert.deepEqual([trimmed.title, trimmed.sceneId, trimmed.duration], ["lake", "s1", 5]);
  const halves = describeShots("p", scenes, splitShot([trimShot(shot, 4, 18)], 1));
  assert.deepEqual(halves.map(half => half.title), ["city", "lake"]);
});

const examples: { name: string; clips: [number, string][]; overlaps: number[]; starts: number[]; film_seconds: number }[] = JSON.parse(
  readFileSync(new URL("../../tests/fixtures/web_transitions.json", import.meta.url), "utf8"),
);
for (const example of examples) {
  test("film length matches the export: " + example.name, () => {
    const [template] = build([]);
    const shots = example.clips.map(([duration, transition], index) => ({ ...template, id: index + 1, duration, transition }));
    assert.deepEqual(transitionOverlaps(shots), example.overlaps);
    assert.ok(Math.abs(filmSeconds(shots) - example.film_seconds) < 1e-6);
    const starts = filmPlaces(shots).map(place => place.at);
    assert.equal(starts.length, example.starts.length);
    starts.forEach((at, index) => assert.ok(Math.abs(at - example.starts[index]) < 1e-6, `clip ${index + 1} starts at ${at}`));
  });
}

test("excluded clips are skipped when finding the first clip and the film length", () => {
  const [first, second, third] = build([]);
  const shots = [{ ...first, selected: false }, { ...second, transition: "Wipe" }, { ...third, transition: "Slide" }];
  assert.equal(filmPlaces(shots)[0].shot.id, second.id);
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
  const [shot] = build([{ clip_id: "1", scene_id: "s0", source_video_path: "source/a.mp4", start_seconds: 0, end_seconds: 5, transition: "Fade" }]);
  assert.equal(shot.transition, "Fade through black");
});

test("a moment in the film is shown to a tenth of a second", () => {
  assert.deepEqual([0, 6.5, 9.96, 59.97, 605.04].map(formatMoment), ["0:00.0", "0:06.5", "0:10.0", "1:00.0", "10:05.0"]);
});

test("dragging a trim handle a step always moves it, and stays in the scene", () => {
  const scene = { start: 0, end: 16.2 };
  assert.deepEqual(dragTrim({ start: 0, end: 16.2 }, scene, "end", 16.1), { start: 0, end: 16.1 });
  // The bar's last step stops at 5.9 here, short of the scene's end.
  assert.deepEqual(dragTrim({ start: 0, end: 5 }, { start: 0, end: 5.966 }, "end", 5.9), { start: 0, end: 5.966 });
  // Rounding never takes a handle outside the scene.
  const uneven = { start: 3.0334, end: 5.9666667 };
  assert.deepEqual(dragTrim({ start: 4, end: 5 }, uneven, "end", 5.9334), { start: 4, end: 5.9666667 });
  assert.deepEqual(dragTrim({ start: 4, end: 5 }, uneven, "start", 3.0334), { start: 3.0334, end: 5 });
  // Neither handle passes the other.
  assert.deepEqual(dragTrim({ start: 2, end: 4 }, scene, "start", 9), { start: 3.9, end: 4 });
  assert.deepEqual(dragTrim({ start: 2, end: 4 }, scene, "end", 1), { start: 2, end: 2.1 });
});
