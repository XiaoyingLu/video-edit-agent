// PROTOTYPE, throw away. Sample film held in memory; nothing is saved or sent anywhere.
import { useEffect, useRef, useState } from "react";

export type Clip = { id: string; name: string; image: string; start: number; end: number };
export type Beat = { id: string; name: string; why: string; clipIds: string[] };
export type Title = { id: string; clipId: string; kind: "Opening" | "Place" | "Closing"; text: string };
export type Caption = { id: string; clipId: string; from: number; to: number; text: string };
export type Music = { name: string; volume: number };
export type Film = { draft: number; brief: string; beats: Beat[]; clips: Record<string, Clip>; titles: Title[]; captions: Caption[]; captionsOn: boolean; music: Music | null; footageVolume: number };
export type Selection = { type: "clip" | "title" | "caption" | "music"; id: string };
export type Page = "Create" | "Storyboard" | "Edit" | "Export";

const clip = (id: string, name: string, image: string, start: number, end: number): Clip =>
  ({ id, name, start, end, image: `https://images.unsplash.com/${image}?auto=format&fit=crop&w=900&q=80` });
const clips = Object.fromEntries([
  clip("coast", "First light over the coast", "photo-1500375592092-40eb2168fd21", 2, 10),
  clip("road", "Winding road through the hills", "photo-1464822759023-fed622ff2c3b", 12, 19),
  clip("lake", "A quiet moment by the lake", "photo-1470770841072-f978cf4d019e", 5, 12),
  clip("town", "Exploring the old town", "photo-1519608487953-e999c86e7455", 8, 14),
  clip("peak", "Golden hour on the peaks", "photo-1469474968028-56623f02e42e", 15, 24),
].map(item => [item.id, item]));

const first: Film = {
  draft: 1, clips, captionsOn: true, music: null, footageVolume: 80,
  brief: "A relaxed, cinematic travel film with a sense of discovery. Let the landscapes breathe.",
  beats: [
    { id: "b1", name: "Setting off", why: "Opens wide so we know where we are.", clipIds: ["coast", "road"] },
    { id: "b2", name: "Slowing down", why: "A pause, then people and detail.", clipIds: ["lake", "town"] },
    { id: "b3", name: "The view we came for", why: "Ends on the strongest picture.", clipIds: ["peak"] },
  ],
  titles: [
    { id: "t1", clipId: "coast", kind: "Opening", text: "A weekend in the mountians" },
    { id: "t2", clipId: "town", kind: "Place", text: "The old town" },
    { id: "t3", clipId: "peak", kind: "Closing", text: "Until next time" },
  ],
  captions: [
    { id: "c1", clipId: "coast", from: 3.5, to: 7, text: "We got up at five for this." },
    { id: "c2", clipId: "road", from: 1, to: 4, text: "Is this even the right rode?" },
    { id: "c3", clipId: "lake", from: 1.5, to: 5, text: "Listen. There's nobody here." },
    { id: "c4", clipId: "town", from: 3, to: 5.8, text: "That bakery smells amazing." },
    { id: "c5", clipId: "peak", from: 2, to: 5.5, text: "Okay. Worth the climb." },
  ],
};
const secondBeats: Beat[] = [
  { id: "b1", name: "Start at the top", why: "Opens on the payoff to raise a question.", clipIds: ["peak"] },
  { id: "b2", name: "How we got here", why: "Goes back to the start of the trip.", clipIds: ["coast", "road", "town"] },
  { id: "b3", name: "A quiet ending", why: "Lets the film come to rest.", clipIds: ["lake"] },
];
const secondTitles: Title[] = [
  { id: "t1", clipId: "peak", kind: "Opening", text: "Two days, one summit" },
  { id: "t2", clipId: "lake", kind: "Closing", text: "Home by Monday" },
];

export const length = (item: Clip) => Math.max(0, item.end - item.start);
export const clock = (s: number) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;

export function useFilm() {
  const [film, setFilm] = useState<Film>(first);
  const [before, setBefore] = useState<Film | null>(null);
  const [drafting, setDrafting] = useState(false);
  const [page, setPage] = useState<Page>("Create");
  const [selection, setSelection] = useState<Selection>({ type: "clip", id: "coast" });
  const [time, setTime] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [done, setDone] = useState<Record<string, boolean>>({});
  const nextId = useRef(10);
  const tick = (task: string) => setDone(prev => prev[task] ? prev : { ...prev, [task]: true });

  let at = 0;
  const order = film.beats.flatMap(beat => beat.clipIds).map(id => {
    const item = { ...film.clips[id], at };
    at += length(item);
    return item;
  });
  const total = at;
  const now = order.find(item => time < item.at + length(item)) ?? order[order.length - 1];
  const inside = time - now.at;

  useEffect(() => {
    if (!playing) return;
    const timer = window.setInterval(() => setTime(value => value + 0.1), 100);
    return () => window.clearInterval(timer);
  }, [playing]);
  useEffect(() => { if (playing && time >= total) { setPlaying(false); setTime(0); } }, [playing, time, total]);

  const jump = (clipId: string, offset = 0) => {
    const target = order.find(item => item.id === clipId);
    if (target) setTime(target.at + offset);
  };
  const select = (next: Selection) => {
    setSelection(next);
    if (next.type === "clip") jump(next.id);
    if (next.type === "title") jump(film.titles.find(item => item.id === next.id)?.clipId ?? "", 0.5);
    if (next.type === "caption") {
      const caption = film.captions.find(item => item.id === next.id);
      if (caption) jump(caption.clipId, caption.from + 0.1);
    }
  };
  const patch = (change: Partial<Film>) => setFilm(prev => ({ ...prev, ...change }));
  return {
    film, order, total, now, time, setTime, playing, setPlaying, page, setPage, selection, select, drafting, done, patch,
    canUndoDraft: before !== null,
    liveTitle: inside < 3.2 ? film.titles.find(item => item.clipId === now.id) : undefined,
    liveCaption: film.captionsOn ? film.captions.find(item => item.clipId === now.id && inside >= item.from && inside < item.to) : undefined,
    trim: (id: string, change: Partial<Clip>) => setFilm(prev => ({ ...prev, clips: { ...prev.clips, [id]: { ...prev.clips[id], ...change } } })),
    setTitle: (id: string, text: string) => { tick("title"); setFilm(prev => ({ ...prev, titles: prev.titles.map(item => item.id === id ? { ...item, text } : item) })); },
    addTitle: (clipId: string) => {
      const id = "t" + nextId.current++;
      setFilm(prev => ({ ...prev, titles: [...prev.titles, { id, clipId, kind: "Place", text: "New title" }] }));
      setSelection({ type: "title", id });
      jump(clipId, 0.5);
    },
    removeTitle: (id: string) => { setFilm(prev => ({ ...prev, titles: prev.titles.filter(item => item.id !== id) })); setSelection({ type: "clip", id: now.id }); },
    setCaption: (id: string, text: string) => { tick("caption"); setFilm(prev => ({ ...prev, captions: prev.captions.map(item => item.id === id ? { ...item, text } : item) })); },
    setMusic: (music: Music | null) => { if (music) tick("music"); patch({ music }); },
    newDraft: () => {
      setDrafting(true);
      setPlaying(false);
      window.setTimeout(() => {
        setBefore(film);
        const flip = film.draft % 2 === 1;
        setFilm({ ...film, draft: film.draft + 1, beats: flip ? secondBeats : first.beats, titles: flip ? secondTitles : first.titles });
        setSelection({ type: "clip", id: flip ? "peak" : "coast" });
        setTime(0);
        setDrafting(false);
        tick("draft");
      }, 1200);
    },
    undoDraft: () => { if (before) setFilm(before); setBefore(null); setTime(0); },
  };
}
export type FilmState = ReturnType<typeof useFilm>;
