import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { followEdit, momentAt, planFilm, visiblePart, type FilmClip } from "./film.ts";

type ExampleClip = { id: number; start: number; end: number; included?: boolean };
type TimingExample = { name: string; clips: ExampleClip[]; film_seconds: number; moments: { at: number; clip: number; source: number }[] };
type FramingExample = { name: string; source: [number, number]; shape: string; visible: Record<"left" | "top" | "width" | "height", number> };

// tests/test_web_preview.py checks the exported film against the same examples.
const examples = JSON.parse(readFileSync(new URL("../../tests/fixtures/web_preview.json", import.meta.url), "utf8")) as { timing: TimingExample[]; framing: FramingExample[] };

const clip = (id: number, start: number, end: number, more: Partial<FilmClip> = {}): FilmClip => ({ id, start, end, selected: true, sourceVideoPath: "source/a.mp4", ...more });
const near = (actual: number, expected: number, message?: string) => assert.ok(Math.abs(actual - expected) < 0.001, `${message ?? ""} ${actual} is not ${expected}`);

for (const example of examples.timing) {
  test(`preview timing: ${example.name}`, () => {
    const film = planFilm(example.clips.map(({ id, start, end, included }) => clip(id, start, end, { selected: included !== false })));
    near(film.seconds, example.film_seconds);
    for (const { at, clip: id, source } of example.moments) {
      const moment = momentAt(film, at)!;
      assert.equal(moment.clip.id, id, `clip at ${at}`);
      near(moment.second, source, `source at ${at}:`);
    }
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
