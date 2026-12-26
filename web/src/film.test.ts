import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { clipPlace, followEdit, momentAt, planFilm, transitionLook, visiblePart, type FilmClip, type Look } from "./film.ts";

type ExampleClip = { id: number; start: number; end: number; included?: boolean; transition?: string };
type TimingExample = { name: string; clips: ExampleClip[]; film_seconds: number; moments: { at: number; clip: number; source: number }[] };
type FramingExample = { name: string; source: [number, number]; shape: string; visible: Record<"left" | "top" | "width" | "height", number> };
type LookExample = { transition: string; moments: { at: number; progress: number; outgoing: Look; incoming: Look }[] };

// tests/test_web_preview.py checks the exported film against the same examples.
const examples = JSON.parse(readFileSync(new URL("../../tests/fixtures/web_preview.json", import.meta.url), "utf8")) as { timing: TimingExample[]; framing: FramingExample[]; looks: { clips: ExampleClip[]; transitions: LookExample[] } };

const clip = (id: number, start: number, end: number, more: Partial<FilmClip> = {}): FilmClip => ({ id, start, end, selected: true, transition: "Cut", sourceVideoPath: "source/a.mp4", ...more });
const near = (actual: number, expected: number, message?: string) => assert.ok(Math.abs(actual - expected) < 0.001, `${message ?? ""} ${actual} is not ${expected}`);

for (const example of examples.timing) {
  test(`preview timing: ${example.name}`, () => {
    const film = planFilm(example.clips.map(({ id, start, end, included, transition = "Cut" }) => clip(id, start, end, { selected: included !== false, transition })));
    near(film.seconds, example.film_seconds);
    for (const { at, clip: id, source } of example.moments) {
      const moment = momentAt(film, at)!;
      assert.equal(moment.clip.id, id, `clip at ${at}`);
      near(moment.second, source, `source at ${at}:`);
    }
  });
}

for (const { transition, moments } of examples.looks.transitions) {
  test(`preview transition: ${transition}`, () => {
    const [first, second] = examples.looks.clips;
    const film = planFilm([clip(first.id, first.start, first.end), clip(second.id, second.start, second.end, { transition })]);
    for (const { at, progress, ...expected } of moments) {
      const { clip: incoming, joining } = momentAt(film, at)!;
      assert.equal(incoming.id, second.id);
      near(joining!.second, first.start + at, "outgoing footage");
      near(joining!.progress, progress, "progress");
      const look = transitionLook(transition, progress);
      for (const side of ["outgoing", "incoming"] as const) {
        for (const part of ["opacity", "left", "from", "volume"] as const) near(look[side][part], expected[side][part], `${side} ${part} at ${at}:`);
      }
    }
    const after = transitionLook(transition, 1).incoming;
    assert.deepEqual([after.opacity, after.left, after.from, after.volume], [1, 0, 0, 1], "it ends on the incoming Clip alone");
  });
}

for (const example of examples.framing) {
  test(`preview framing: ${example.name}`, () => {
    const visible = visiblePart(...example.source, example.shape);
    for (const side of ["left", "top", "width", "height"] as const) near(visible[side], example.visible[side], side);
  });
}

test("a cut shows the incoming clip, and the film's end shows the last clip's end", () => {
  const film = planFilm([clip(1, 0, 2), clip(2, 5, 6)]);
  assert.deepEqual([momentAt(film, 2)!.clip.id, momentAt(film, 2)!.second], [2, 5]);
  assert.deepEqual([momentAt(film, 99)!.clip.id, momentAt(film, 99)!.second], [2, 6]);
});

test("clips without footage or length are not in the preview", () => {
  const film = planFilm([clip(1, 0, 2), clip(2, 5, 0), clip(3, 1, 2, { sourceVideoPath: undefined }), clip(4, NaN, 2), clip(5, -1, 2)]);
  assert.deepEqual(film.stretches.flatMap(stretch => stretch.clips.map(item => item.id)), [1]);
  assert.equal(momentAt(planFilm([]), 0), undefined);
});

test("only unbroken footage from the same video plays as one stretch", () => {
  const film = planFilm([clip(1, 0, 2), clip(2, 2, 4), clip(3, 4, 6, { sourceVideoPath: "source/b.mp4" })]);
  assert.deepEqual(film.stretches.map(stretch => [stretch.source, stretch.start, stretch.end, stretch.at]), [["source/a.mp4", 0, 4, 0], ["source/b.mp4", 4, 6, 4]]);
});

test("after an edit the preview stays on the moment the person was watching", () => {
  const before = planFilm([clip(1, 0, 4), clip(2, 10, 14)]);
  const after = (...clips: FilmClip[]) => planFilm(clips);
  // Watching second 11 of the footage, one second into clip 2.
  near(followEdit(before, after(clip(2, 10, 14), clip(1, 0, 4)), 5), 1, "reordered");
  near(followEdit(before, after(clip(1, 0, 2), clip(2, 10, 14)), 5), 3, "earlier clip trimmed");
  near(followEdit(before, after(clip(1, 0, 4), clip(2, 12, 14)), 5), 4, "start trimmed past the moment");
  assert.equal(momentAt(before, followEdit(before, after(clip(1, 0, 4), clip(2, 10, 10.5), clip(3, 20, 21)), 5))?.clip.id, 2, "end trimmed before the moment");
  near(followEdit(before, after(clip(1, 0, 4), clip(2, 10, 10.8), clip(3, 10.8, 14)), 5), 5, "split before the moment");
  near(followEdit(before, after(clip(1, 0, 4)), 5), 4, "clip left out");
  near(followEdit(before, planFilm([]), 5), 0, "every clip left out");
  near(followEdit(before, after(clip(1, 0, 4), clip(2, 10, 12)), 8), 6, "the film had ended");
  near(followEdit(planFilm([]), before, 0), 0, "the first clips arrive");
});

test("a transition separates footage that would otherwise play on", () => {
  const film = planFilm([clip(1, 0, 2), clip(2, 2, 4, { transition: "Wipe" }), clip(3, 4, 4.3, { transition: "Wipe" })]);
  assert.deepEqual(film.stretches.map(stretch => [stretch.start, stretch.end, stretch.at, stretch.overlap]), [[0, 2, 0, 0], [2, 4.3, 1.5, 0.5]], "clip 3 is too short for a transition");
});

test("a clip is shown from where its transition ends, and a transition halfway", () => {
  const film = planFilm([clip(1, 0, 4), clip(2, 10, 14, { transition: "Slide" }), clip(3, 14, 16)]);
  assert.deepEqual(clipPlace(film, 1), { alone: 0, joining: 0 });
  assert.deepEqual(clipPlace(film, 2), { alone: 4, joining: 3.75 });
  assert.deepEqual(clipPlace(film, 3), { alone: 7.5, joining: 7.5 });
  assert.equal(momentAt(film, clipPlace(film, 2)!.alone)!.joining, undefined);
  assert.equal(clipPlace(film, 9), undefined);
});

test("adding or changing a transition keeps the footage the person was watching", () => {
  const film = (transition: string) => planFilm([clip(1, 0, 4), clip(2, 10, 14, { transition })]);
  near(followEdit(film("Cut"), film("Wipe"), 5), 4.5, "in the incoming clip");
  near(followEdit(film("Cut"), film("Wipe"), 3.8), 3.8, "in the outgoing clip");
  near(followEdit(film("Wipe"), film("Slide"), 3.7), 3.7, "during the transition");
});
