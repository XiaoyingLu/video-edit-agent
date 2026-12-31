/** What the page says while footage is being analyzed. The numbers come from the web API. */
export type Progress = Record<string, unknown>;

const PLAIN_TITLE = "Frame — AI Video Editor";
/** Choosing the best moments comes after the Scenes, and is short. */
const SCENES_SHARE = 0.95;

const numberOf = (progress: Progress, name: string) => typeof progress[name] === "number" ? progress[name] as number : 0;

export const progressLine = (status: string, progress: Progress) => {
  if (status === "stopped") return "Stopped";
  if (status === "paused") return "Paused until the AI helper is ready";
  if (progress.event === "waiting") return progress.waits_for_export ? "Paused while your film exports" : "Waiting for its turn";
  if (progress.event === "rating_moments") return "Choosing the best moments";
  if (typeof progress.total_scenes !== "number") return "Getting ready";
  const total = progress.total_scenes;
  const done = numberOf(progress, "completed_scenes");
  if (progress.is_finding && (done >= total || progress.is_describing === false)) return total ? "Looking for more Scenes" : "Finding Scenes";
  if (progress.is_describing === false) return "Waiting for the AI helper";
  return "Describing Scene " + Math.min(done + 1, total) + " of " + total + (progress.is_finding ? " found so far" : "");
};

/** How much of the analysis is done, or null before anyone can tell. */
export const percentDone = (progress: Progress) => {
  const rating = progress.event === "rating_moments";
  if (!rating && typeof progress.share_done !== "number") return null;
  const scenes = rating ? 1 : numberOf(progress, "share_done");
  const moments = rating ? numberOf(progress, "completed_videos") / Math.max(1, numberOf(progress, "total_videos")) : 0;
  return Math.floor(100 * (scenes * SCENES_SHARE + moments * (1 - SCENES_SHARE)) + 1e-6);
};

export const timeLeft = (progress: Progress) => {
  const seconds = numberOf(progress, "seconds_left");
  if (seconds <= 0 || progress.event === "waiting" || progress.event === "rating_moments") return "";
  const all = Math.ceil(seconds / 60);
  const many = (count: number, unit: string) => count + " " + unit + (count === 1 ? "" : "s");
  if (all < 60) return "About " + many(all, "minute") + " left";
  // Nobody can say it to the minute.
  const rounded = Math.round(all / 5) * 5;
  const minutes = rounded % 60;
  return "About " + many(Math.floor(rounded / 60), "hour") + (minutes ? " " + many(minutes, "minute") : "") + " left";
};

/** Which Scene the AI director is looking at, out of how many. */
export type StoryProgress = { scene: number; total: number } | null;

export const directorLine = (progress: StoryProgress, /** Whether it follows a note instead of writing a story. */ note = false) =>
  note ? (progress ? "The AI director is watching your footage" : "The AI director is working on your note")
  : !progress ? "The AI director is getting ready"
  : progress.scene < progress.total ? "The AI director is watching your footage"
  : "The AI director is writing the story";

export const tabTitle = (name: string, status: string, progress: Progress, /** How the first draft is going. */ draft?: "running" | "failed" | "ready" | "noted") => {
  if (name && draft === "noted") return "Changing the film · " + name;
  if (name && draft === "ready") return "Draft ready · " + name;
  if (name && draft === "running") return "Writing the story · " + name;
  if (!name || !["queued", "running", "paused", "stopped"].includes(status)) return PLAIN_TITLE;
  const percent = percentDone(progress);
  const state = status === "stopped" ? "Stopped" : status === "paused" ? "Paused" : progress.event === "waiting" ? (progress.waits_for_export ? "Paused" : "Waiting") : percent === null ? "Getting ready" : percent + "%";
  return state + " · " + name;
};
