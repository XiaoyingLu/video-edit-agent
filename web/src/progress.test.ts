import assert from "node:assert/strict";
import { test } from "node:test";
import { directorLine, percentDone, progressLine, tabTitle, timeLeft } from "./progress.ts";

const running = (details: Record<string, unknown>) => ({ event: "scene_started", is_finding: false, ...details });

test("one plain line says what is happening", () => {
  assert.equal(progressLine("queued", { event: "queued" }), "Getting ready");
  assert.equal(progressLine("running", { event: "starting" }), "Getting ready");
  assert.equal(progressLine("running", running({ is_finding: true, completed_scenes: 0, total_scenes: 0 })), "Finding Scenes");
  assert.equal(progressLine("running", running({ is_finding: true, completed_scenes: 2, total_scenes: 5 })), "Describing Scene 3 of 5 found so far");
  assert.equal(progressLine("running", running({ is_finding: true, completed_scenes: 5, total_scenes: 5 })), "Looking for more Scenes");
  assert.equal(progressLine("running", running({ completed_scenes: 5, total_scenes: 20 })), "Describing Scene 6 of 20");
  assert.equal(progressLine("running", running({ completed_scenes: 20, total_scenes: 20 })), "Describing Scene 20 of 20");
  assert.equal(progressLine("running", { event: "rating_moments", completed_videos: 1, total_videos: 9 }), "Choosing the best moments");
  assert.equal(progressLine("queued", { event: "waiting", completed_scenes: 5, total_scenes: 20 }), "Waiting for its turn");
  assert.equal(progressLine("queued", { event: "waiting", waits_for_export: true }), "Paused while your film exports");
  assert.equal(progressLine("stopped", { event: "stopped" }), "Stopped");
  assert.equal(progressLine("paused", { event: "paused", completed_scenes: 5, total_scenes: 20 }), "Paused until the AI helper is ready");
});

test("nothing is said to be described while the AI helper can't work", () => {
  const without = (details: Record<string, unknown>) => progressLine("running", running({ is_describing: false, ...details }));
  assert.equal(without({ is_finding: true, completed_scenes: 0, total_scenes: 0 }), "Finding Scenes");
  assert.equal(without({ is_finding: true, completed_scenes: 2, total_scenes: 5 }), "Looking for more Scenes");
  assert.equal(without({ completed_scenes: 2, total_scenes: 5 }), "Waiting for the AI helper");
});

test("the bar covers the whole analysis", () => {
  assert.equal(percentDone({ event: "queued" }), null);
  assert.equal(percentDone(running({ share_done: 0 })), 0);
  assert.equal(percentDone(running({ share_done: 1 })), 95);
  assert.equal(percentDone({ event: "rating_moments", share_done: 1, completed_videos: 1, total_videos: 5 }), 96);
  assert.equal(percentDone({ event: "waiting", share_done: 0.5 }), 47);
});

test("the time left is rough, and missing without enough to go by", () => {
  assert.equal(timeLeft(running({ seconds_left: null })), "");
  assert.equal(timeLeft(running({})), "");
  assert.equal(timeLeft(running({ seconds_left: 0 })), "");
  assert.equal(timeLeft(running({ seconds_left: 20 })), "About 1 minute left");
  assert.equal(timeLeft(running({ seconds_left: 700 })), "About 12 minutes left");
  assert.equal(timeLeft(running({ seconds_left: 5000 })), "About 1 hour 25 minutes left");
  assert.equal(timeLeft({ event: "waiting", seconds_left: 700 }), "");
});

test("the browser tab says how far it is", () => {
  assert.equal(tabTitle("Trip", "running", running({ share_done: 0.5 })), "47% · Trip");
  assert.equal(tabTitle("Trip", "queued", { event: "queued" }), "Getting ready · Trip");
  assert.equal(tabTitle("Trip", "queued", { event: "waiting", share_done: 0.5 }), "Waiting · Trip");
  assert.equal(tabTitle("Trip", "queued", { event: "waiting", waits_for_export: true }), "Paused · Trip");
  assert.equal(tabTitle("Trip", "paused", { event: "paused", share_done: 0.5 }), "Paused · Trip");
  assert.equal(tabTitle("Trip", "stopped", { event: "stopped", share_done: 0.5 }), "Stopped · Trip");
  assert.equal(tabTitle("Trip", "completed", { event: "completed" }), "Frame — AI Video Editor");
  assert.equal(tabTitle("", "not_started", {}), "Frame — AI Video Editor");
  assert.equal(tabTitle("Trip", "completed", {}, "running"), "Writing the story · Trip");
  assert.equal(tabTitle("Trip", "completed", {}, "ready"), "Draft ready · Trip");
  assert.equal(tabTitle("Trip", "completed", {}, "failed"), "Frame — AI Video Editor");
});

test("one line says what the AI director is doing", () => {
  assert.equal(directorLine(null), "The AI director is getting ready");
  assert.equal(directorLine({ scene: 2, total: 9 }), "The AI director is watching your footage");
  assert.equal(directorLine({ scene: 9, total: 9 }), "The AI director is writing the story");
});
