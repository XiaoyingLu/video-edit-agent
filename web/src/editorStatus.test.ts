import assert from "node:assert/strict";
import { test } from "node:test";
import { afterCheck, notChecked, type Answer, type EditorWatch } from "./editorStatus.ts";

/** Check at these seconds, and return at which of them the editor counted as stopped. */
const stoppedAt = (...checks: [number, Answer][]) => {
  let watch: EditorWatch = notChecked;
  return checks.filter(([second, answer]) => (watch = afterCheck(watch, answer, second * 1000)).stopped).map(([second]) => second);
};

test("one lost or slow answer isn't a stopped editor", () => {
  assert.deepEqual(stoppedAt([0, "ok"], [3, "refused"], [4, "ok"], [7, "slow"], [11, "ok"], [14, "refused"], [15, "ok"]), []);
});

test("an editor that refuses twice has stopped, until it answers", () => {
  assert.deepEqual(stoppedAt([0, "ok"], [3, "refused"], [4, "refused"], [5, "refused"], [6, "ok"], [9, "ok"]), [4, 5]);
});

test("a busy editor gets another chance", () => {
  assert.deepEqual(stoppedAt([0, "ok"], [6, "slow"], [10, "slow"], [14, "ok"]), []);
  assert.deepEqual(stoppedAt([0, "ok"], [6, "slow"], [10, "slow"], [14, "slow"]), [14]);
});

test("a computer that wakes up gets time to connect again", () => {
  assert.deepEqual(stoppedAt([0, "ok"], [3600, "refused"], [3601, "refused"], [3605, "refused"], [3606, "ok"]), []);
  assert.deepEqual(stoppedAt([0, "ok"], [3600, "refused"], [3601, "refused"], [3608, "refused"], [3609, "refused"]), [3608, 3609]);
});

test("a stopped editor is still stopped after a sleep", () => {
  assert.deepEqual(stoppedAt([0, "ok"], [3, "refused"], [4, "refused"], [3600, "refused"]), [4, 3600]);
});
