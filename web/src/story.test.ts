import assert from "node:assert/strict";
import { test } from "node:test";
import { buildShots, toEditClips, type Shot } from "./edits.ts";
import { clipsForStory, findTrims, fitClips, moveInFilm, moveShot, targetSeconds, undoTrims, type StoryDraft } from "./story.ts";

const scenes = [0, 1, 2, 3].map(index => ({ scene_id: "s" + index, source_video_path: "source/a.mp4", start_seconds: index * 20, end_seconds: index * 20 + 20 }));
const clip = (id: number, scene: number, included = true) => ({ clip_id: String(id), scene_id: "s" + scene, source_video_path: "source/a.mp4", start_seconds: scene * 20, end_seconds: scene * 20 + 5, included, transition: "Cut" });
const draft = (...beats: string[][]): StoryDraft => ({ title: "T", idea: "I", voice: "funny", beats: beats.map((scene_ids, index) => ({ name: "Part " + index, line: "Line", scene_ids })) });
const outline = (clips: any[]) => clips.map(item => [item.clip_id, item.scene_id, item.beat, item.included]);

test("a story orders the clips, and those it leaves out wait at the end, switched off", () => {
  const clips = [clip(1, 0), clip(2, 1), clip(3, 2)];
  assert.deepEqual(outline(clipsForStory(clips, scenes, draft(["s2"], ["s0"]))), [
    ["3", "s2", 0, true], ["1", "s0", 1, true], ["2", "s1", undefined, false],
  ]);
});

test("a split clip stays together with its trims, and a switched-off half stays off", () => {
  const clips = [clip(1, 0), clip(2, 1), clip(3, 0, false)];
  assert.deepEqual(outline(clipsForStory(clips, scenes, draft(["s1"], ["s0"]))), [
    ["2", "s1", 0, true], ["1", "s0", 1, true], ["3", "s0", 1, false],
  ]);
});

test("a scene that was switched off or unused comes back for the story", () => {
  const result = clipsForStory([clip(4, 0, false)], scenes, draft(["s0", "s3"]));
  assert.deepEqual(outline(result), [["4", "s0", 0, true], ["5", "s3", 0, true]]);
  assert.deepEqual([result[1].start_seconds, result[1].end_seconds], [60, 68]);
});

test("story parts survive saving and reopening", () => {
  const build = (clips: any[]) => buildShots("p", scenes, clips, "", "60 seconds");
  const shots = build(clipsForStory([clip(1, 0), clip(2, 1)], scenes, draft(["s1"])));
  const reopened = build(JSON.parse(JSON.stringify(toEditClips(shots))).map((item: any) => ({ ...item, beat: item.beat ?? null })));
  assert.deepEqual(reopened, shots);
  assert.deepEqual(reopened.map(shot => shot.beat), [0, undefined]);
});

test("moving a clip swaps it inside a part, and joins the next part at the edge", () => {
  const shots = [[1, 0], [2, 0], [3, 1], [4, undefined]].map(([id, beat]) => ({ id, beat, selected: beat !== undefined }) as Shot);
  const outlineOf = (list: Shot[]) => list.map(shot => [shot.id, shot.beat]);
  assert.deepEqual(outlineOf(moveShot(shots, 1, 1)), [[2, 0], [1, 0], [3, 1], [4, undefined]]);
  assert.deepEqual(outlineOf(moveShot(shots, 2, 1)), [[1, 0], [2, 1], [3, 1], [4, undefined]]);
  const joined = moveShot(shots, 4, -1);
  assert.deepEqual([joined[3].beat, joined[3].selected], [1, true]);
  assert.equal(moveShot(shots, 1, -1), shots);
});

test("moving a clip in the film passes the next clip that is in it", () => {
  const list = (...clips: [number, number | undefined, boolean?][]) => clips.map(([id, beat, selected = true]) => ({ id, beat, selected }) as Shot);
  const outlineOf = (shots: Shot[]) => shots.map(shot => [shot.id, shot.beat]);
  // Clip 2 is left out. It keeps its place, and moving back restores the order.
  const shots = list([1, undefined], [2, undefined, false], [3, undefined]);
  const moved = moveInFilm(shots, 1, 1);
  assert.deepEqual(outlineOf(moved), [[3, undefined], [2, undefined], [1, undefined]]);
  assert.deepEqual(moveInFilm(moved, 1, -1), shots);
  assert.equal(moveInFilm(shots, 3, 1), shots);
  assert.equal(moveInFilm(shots, 1, -1), shots);
  // Passing a clip of another story part joins that part, and every part stays together.
  const story = list([1, 0], [2, 0], [3, 0, false], [4, 1], [5, 1]);
  assert.deepEqual(outlineOf(moveInFilm(story, 2, 1)), [[1, 0], [3, 0], [4, 1], [2, 1], [5, 1]]);
  assert.deepEqual(outlineOf(moveInFilm(story, 4, -1)), [[1, 0], [4, 0], [2, 0], [3, 0], [5, 1]]);
});

test("the target length is read from the project's label", () => {
  assert.deepEqual(targetSeconds("60–90 seconds"), { min: 60, max: 90 });
  assert.deepEqual(targetSeconds("2–3 minutes"), { min: 120, max: 180 });
  assert.deepEqual(targetSeconds("30 seconds"), { min: 30, max: 30 });
  assert.deepEqual(targetSeconds("5+ minutes"), { min: 300, max: Infinity });
  assert.equal(targetSeconds("As long as it needs"), null);
});

const timed = (...seconds: number[]) => seconds.map((length, index) => ({ clip_id: String(index), start_seconds: 10, end_seconds: 10 + length, included: true }));
const lengths = (clips: any[]) => clips.map(item => Math.round((item.end_seconds - item.start_seconds) * 1000) / 1000);

test("a story that is too long has its longest clips shortened, around their middle", () => {
  const result = fitClips(timed(30, 4, 20), 24);
  assert.deepEqual(lengths(result), [10, 4, 10]);
  assert.deepEqual([result[0].start_seconds, result[0].end_seconds], [20, 30]);
});

test("a story that fits is left alone, and switched-off clips don't count", () => {
  const clips = timed(5, 5);
  assert.deepEqual(fitClips(clips, 10), clips);
  const withOff = [...clips, { ...timed(60)[0], included: false }];
  assert.deepEqual(fitClips(withOff, 10), withOff);
});

test("clips are never cut shorter than a second and a half", () => {
  assert.deepEqual(lengths(fitClips(timed(9, 9, 1), 2)), [1.5, 1.5, 1]);
});

test("another story starts from the clips as they were before the last one shortened them", () => {
  const clips = timed(30, 4, 20);
  const fitted = fitClips(clips, 24);
  const trims = findTrims(clips, fitted);
  assert.deepEqual(undoTrims(fitted, trims), clips);
  // A clip the person has trimmed since keeps their trim.
  const edited = fitted.map((item, index) => index === 0 ? { ...item, end_seconds: 25 } : item);
  assert.deepEqual(lengths(undoTrims(edited, trims)), [5, 4, 20]);
});
