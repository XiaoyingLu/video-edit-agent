import assert from "node:assert/strict";
import { test } from "node:test";
import { buildShots, toEditClips, type Shot } from "./edits.ts";
import { filmParts, moveInFilm, shortFilmNote } from "./story.ts";

test("story parts survive saving and reopening", () => {
  const clip = { scene_id: "s0", source_video_path: "source/a.mp4", start_seconds: 0, end_seconds: 5 };
  const build = (clips: any[]) => buildShots("p", [], clips);
  const shots = build([{ ...clip, clip_id: "2", beat: 0 }, { ...clip, clip_id: "1", included: false }]);
  const reopened = build(JSON.parse(JSON.stringify(toEditClips(shots))));
  assert.deepEqual(reopened, shots);
  assert.deepEqual(reopened.map(shot => shot.beat), [0, undefined]);
});

test("the film is read in order, in the parts of its story", () => {
  const list = (...clips: [number, number | undefined, boolean?][]) => clips.map(([id, beat, selected = true]) => ({ id, beat, selected }) as Shot);
  const outlineOf = (shots: Shot[], beats: number) => filmParts(shots, beats).map(part => [part.beat, part.shots.map(shot => shot.id)]);
  // Without a story there is one part.
  assert.deepEqual(outlineOf(list([1, undefined], [2, undefined, false], [3, undefined]), 0), [[undefined, [1, 3]]]);
  assert.deepEqual(outlineOf([], 0), []);
  // Every part of the story is there, even if none of its clips are in the film.
  const shots = list([1, 1], [2, 1], [3, 2, false], [4, 3], [5, undefined], [6, undefined, false]);
  assert.deepEqual(outlineOf(shots, 5), [[0, []], [1, [1, 2]], [2, []], [3, [4]], [4, []], [undefined, [5]]]);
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

test("a clip can move into a part of the story that has no clips in the film", () => {
  const list = (...clips: [number, number | undefined, boolean?][]) => clips.map(([id, beat, selected = true]) => ({ id, beat, selected }) as Shot);
  const outlineOf = (shots: Shot[]) => shots.map(shot => [shot.id, shot.beat]);
  // Clip 2 is left out, so the middle part is empty. It is entered from both sides.
  const shots = list([1, 0], [2, 1, false], [3, 2]);
  assert.deepEqual(outlineOf(moveInFilm(shots, 1, 1, 3)), [[1, 1], [2, 1], [3, 2]]);
  assert.deepEqual(outlineOf(moveInFilm(shots, 3, -1, 3)), [[1, 0], [2, 1], [3, 1]]);
  // At the film's edges too. A move that empties a part can be taken back.
  const passed = moveInFilm(list([1, 0], [2, 1]), 1, 1, 2);
  assert.deepEqual(outlineOf(passed), [[2, 1], [1, 1]]);
  const back = moveInFilm(moveInFilm(passed, 1, -1, 2), 1, -1, 2);
  assert.deepEqual(outlineOf(back), [[1, 0], [2, 1]]);
  assert.equal(moveInFilm(back, 1, -1, 2), back);
  assert.deepEqual(outlineOf(moveInFilm(list([1, 0], [2, 0]), 2, 1, 2)), [[1, 0], [2, 1]]);
  // A clip outside every part goes back into the nearest one.
  assert.deepEqual(outlineOf(moveInFilm(list([1, 0], [2, undefined]), 2, -1, 2)), [[1, 0], [2, 1]]);
});

test("the person is told when their footage is too short", () => {
  const short = { seconds: 40, asked: "60–90 seconds" };
  assert.equal(shortFilmNote(short, 40), "Your footage makes a 40-second film. You asked for 60–90 seconds.");
  assert.match(shortFilmNote({ ...short, seconds: 85 }, 85)!, /makes an 85-second film/);
  assert.match(shortFilmNote({ ...short, seconds: 118 }, 118)!, /makes a 118-second film/);
  assert.equal(shortFilmNote(short, 35), undefined, "the person has changed the film since");
  assert.equal(shortFilmNote(null, 40), undefined);
});
