import assert from "node:assert/strict";
import { test } from "node:test";
import { buildShots, toEditClips, type Shot } from "./edits.ts";
import { clipsForStory, moveShot, type StoryDraft } from "./story.ts";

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
