import { useCallback, useEffect, useRef, useState } from "react";
import { notResponding, problemIn } from "./autoSaver";

/** One export of the film. It runs on the server, so it needs no open page. */
export type FilmExport = {
  id: string;
  status: "waiting" | "running" | "completed" | "failed" | "cancelled";
  created_at: string;
  resolution: string;
  frame_rate: number;
  /** While it runs, how much of the video is made, from 0 to 1. */
  share_done?: number;
  /** Why it failed, and what the technical error was. */
  error?: string;
  details?: string;
  /** The Clip that made it fail, if that is known. */
  clip_id?: string;
};

export const isActive = ({ status }: FilmExport) => status === "waiting" || status === "running";

/** What an unfinished export says. */
export const exportLine = ({ status, share_done = 0 }: FilmExport) =>
  status === "waiting" ? "Waiting for another video to finish"
  : share_done >= 1 ? "Checking your video"
  : "Making your video · " + Math.floor(share_done * 100) + "%";

const exportsUrl = (projectId: string) => "/api/projects/" + projectId + "/exports";
export const videoUrl = (projectId: string, exportId: string) => exportsUrl(projectId) + "/" + exportId + "/video";

const CHECK_EVERY_MS = 1000;

/** The open project's exports, newest first, kept up to date while any of them is unfinished. */
export const useExports = (projectId: string | null, onEnded: (ended: FilmExport) => void) => {
  const [answer, setAnswer] = useState<{ projectId: string; exports: FilmExport[] } | null>(null);
  const exports = answer?.projectId === projectId ? answer.exports : [];
  const latest = useRef({ projectId, exports, onEnded });
  latest.current = { projectId, exports, onEnded };
  // Counts the requests, so that a slow answer can't replace a newer one.
  const asked = useRef(0);
  const answered = useRef(0);

  const ask = useCallback(async (project: string, path = "", body?: object) => {
    const request = ++asked.current;
    const response = await fetch(exportsUrl(project) + path, body && {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }).catch(() => { throw new Error(notResponding); });
    if (!response.ok) throw new Error(await problemIn(response, "Something went wrong."));
    const { exports: now }: { exports: FilmExport[] } = await response.json().catch(() => { throw new Error(notResponding); });
    if (request < answered.current || latest.current.projectId !== project) return;
    answered.current = request;
    const unfinished = new Set(latest.current.exports.filter(isActive).map(({ id }) => id));
    setAnswer({ projectId: project, exports: now });
    now.filter(item => unfinished.has(item.id) && !isActive(item)).forEach(item => latest.current.onEnded(item));
  }, []);

  const active = exports.some(isActive);
  useEffect(() => {
    if (!projectId) return;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let left = false;
    const check = async () => {
      // The server may be starting again, and the export with it.
      const failed = await ask(projectId).then(() => false, () => true);
      if (!left && (failed || active)) timer = setTimeout(check, CHECK_EVERY_MS);
    };
    check();
    return () => { left = true; clearTimeout(timer); };
  }, [projectId, active, ask]);

  return {
    exports,
    start: (project: string, film: { revision: number; resolution: string; frame_rate: number }) => ask(project, "", film),
    cancel: (project: string, exportId: string) => ask(project, "/" + exportId + "/cancel", {}),
  };
};
