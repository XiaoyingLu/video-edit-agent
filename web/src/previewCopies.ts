import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { Film } from "./film";
import { projectFileUrl } from "./projectFiles";

export type CopyState = "waiting" | "making" | "ready" | "failed";

export type PreviewCopies = {
  /** How the small copy of a video is doing, once one has been asked for. */
  stateOf: (source: string) => CopyState | undefined;
  /** Videos in the film that this browser can't play, while their copies are being made. */
  awaited: string[];
  /** Find out whether this browser can play a video that the player failed on. */
  check: (source: string) => void;
};

const ASK_AGAIN_MS = 2000;
/** The editor decides when to try a failed copy again, so ask about it now and then. */
const ASK_ABOUT_FAILED_MS = 15_000;

/** Safari plays 4K originals, but not smoothly (ADR-0003). Every browser on an iPhone or iPad is the same inside. */
const strugglesWithOriginals = () => navigator.vendor.startsWith("Apple");

/** Whether this browser can show a video's first picture. */
const canPlay = (url: string) => new Promise<boolean>(resolve => {
  const video = document.createElement("video");
  const finish = () => {
    // Without a picture, some browsers play only the sound, and report no error.
    const plays = !video.error && video.videoWidth > 0;
    video.onloadeddata = video.onerror = null;
    video.removeAttribute("src");
    video.load();
    resolve(plays);
  };
  video.onloadeddata = video.onerror = finish;
  video.muted = true;
  video.preload = "auto";
  video.src = url;
});

/** Whether the editor sends a video at all. If it doesn't, a copy wouldn't help. */
const isSent = async (url: string) => {
  const response = await fetch(url, { headers: { Range: "bytes=0-0" } }).catch(() => null);
  await response?.body?.cancel();
  return response?.ok ?? false;
};

/**
 * Which file the preview plays for each video. It starts with the originals. Small copies replace
 * them as they become ready: of every video in Safari, and elsewhere of those that can't be played.
 */
export const usePreviewCopies = (projectId: string | null, film: Film): { urlOf: (source: string) => string; copies: PreviewCopies } => {
  const [states, setStates] = useState<Record<string, CopyState>>({});
  const [unplayable, setUnplayable] = useState<string[]>([]);
  const checked = useRef(new Set<string>());
  const openProject = useRef(projectId);
  if (openProject.current !== projectId) {
    // Another project can have videos with the same names.
    openProject.current = projectId;
    checked.current = new Set();
    setStates({});
    setUnplayable([]);
  }

  const sourceKey = [...new Set(film.stretches.map(stretch => stretch.source))].join("\n");
  const sources = useMemo(() => sourceKey ? sourceKey.split("\n") : [], [sourceKey]);

  // Counts the times the player got stuck, to ask about the copies again.
  const [timesStuck, setTimesStuck] = useState(0);
  const check = async (source: string) => {
    const original = projectFileUrl(projectId, "media", source);
    if (await canPlay(original) || !await isSent(original) || openProject.current !== projectId) return;
    setUnplayable(found => found.includes(source) ? found : [...found, source]);
  };
  useEffect(() => {
    if (strugglesWithOriginals()) return;  // It gets a copy of every video anyway.
    let left = false;
    (async () => {
      for (const source of sources) {
        if (left) return;
        if (checked.current.has(source)) continue;
        checked.current.add(source);
        await check(source);
      }
    })();
    return () => { left = true; };
  }, [projectId, sources]);

  // Those that can't be played are needed most.
  const needed = sources.filter(source => unplayable.includes(source));
  const wantedKey = [...new Set([...needed, ...strugglesWithOriginals() ? sources : []])].join("\n");
  useEffect(() => {
    if (!projectId || !wantedKey) return;
    let left = false;
    let timer: number | undefined;
    const ask = async () => {
      const answer: { copies: Record<string, CopyState> } | null = await fetch("/api/projects/" + projectId + "/copies", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ videos: wantedKey.split("\n") }),
      }).then(response => response.ok ? response.json() : null).catch(() => null);
      if (left) return;
      if (answer) setStates(known => JSON.stringify(known) === JSON.stringify(answer.copies) ? known : answer.copies);
      const found = answer && Object.values(answer.copies);
      if (found?.every(state => state === "ready")) return;
      const onlyFailedLeft = found?.every(state => state === "ready" || state === "failed");
      timer = window.setTimeout(ask, onlyFailedLeft ? ASK_ABOUT_FAILED_MS : ASK_AGAIN_MS);
    };
    ask();
    return () => {
      left = true;
      window.clearTimeout(timer);
    };
  }, [projectId, wantedKey, timesStuck]);

  const readyKey = Object.keys(states).filter(source => states[source] === "ready").sort().join("\n");
  const urlOf = useCallback((source: string) => projectFileUrl(projectId, states[source] === "ready" ? "copies" : "media", source), [projectId, readyKey]);
  return { urlOf, copies: {
    stateOf: source => states[source],
    awaited: needed.filter(source => !["ready", "failed"].includes(states[source])),
    check: source => {
      setTimesStuck(times => times + 1);  // A copy may have gone because its video was replaced.
      check(source);
    },
  } };
};
