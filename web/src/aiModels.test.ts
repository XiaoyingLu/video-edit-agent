import assert from "node:assert/strict";
import { test } from "node:test";
import { downloadLine, downloadPercent, offerTitle, type ModelOffer } from "./aiModels.ts";

const offer = (completed_bytes: number, total_bytes: number | null): ModelOffer => ({ models: ["a"], total_bytes, completed_bytes, status: "downloading", problem: null });

test("an offer says its size only if it is known", () => {
  assert.equal(offerTitle("needed", offer(0, 4_174_592_496)), "AI models, 4.2 GB");
  assert.equal(offerTitle("better_director", offer(0, 6_583_656_505)), "Better AI director, 6.6 GB");
  assert.equal(offerTitle("needed", offer(0, null)), "AI models");
});

test("a download says how far it is", () => {
  assert.equal(downloadLine(offer(1_200_000_000, 4_174_592_496)), "1.2 GB of 4.2 GB");
  assert.equal(downloadPercent(offer(1_200_000_000, 4_174_592_496)), 28);
  assert.equal(downloadLine(offer(1_200_000_000, null)), "1.2 GB downloaded");
  assert.equal(downloadPercent(offer(1_200_000_000, null)), null);
});

test("a download isn't done until its models are checked", () => {
  assert.equal(downloadLine(offer(5, 5)), "Checking the download");
  assert.equal(downloadPercent(offer(5, 5)), 99);
});
