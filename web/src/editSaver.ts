import { useSyncExternalStore } from "react";
import type { toEditClips } from "./edits";

export type Shape = "16:9" | "9:16" | "1:1";

/** What the person chose for the film. Clips are in play order. */
export type Edit = { shape: Shape; clips: ReturnType<typeof toEditClips> };

/** An Edit as the API returns it. Revision 0 means the project has no saved Edit yet. */
export type SavedEdit = Edit & { revision: number };

export type SaveStatus = {
  /** "outdated" means this page can't save again until the project is reloaded. */
  state: "unchanged" | "saving" | "saved" | "failed" | "outdated";
  problem?: string;
};

const SAVE_DELAY_MS = 700;
const OUT_OF_DATE = 412;

/** An Edit's content, to tell whether it has changed. The Scene only describes a Clip, and analyzing the footage again can change it. */
const contentOf = (edit: Edit) => JSON.stringify(edit, (key, value) => key === "scene_id" ? undefined : value);

const problemIn = async (response: Response, otherwise: string) => {
  const { detail } = await response.json().catch(() => ({}));
  return typeof detail === "string" ? detail : otherwise;
};

export const loadEdit = async (projectId: string): Promise<SavedEdit> => {
  const response = await fetch("/api/projects/" + projectId + "/edit");
  if (!response.ok) throw new Error(await problemIn(response, "Could not load the film"));
  return response.json();
};

/**
 * Saves one open project's Edit shortly after each change. Saves go one at a time, because each
 * must name the revision that the one before it created.
 */
export class EditSaver {
  private status: SaveStatus;
  /** The Edit as the page shows it. */
  latest: Edit;
  /** What needs no saving: the Edit as it was opened, then as it was last saved. */
  private kept: string;
  /** Sent without getting an answer, so it may or may not be saved. */
  private unanswered?: Edit;
  private timer?: ReturnType<typeof setTimeout>;
  private saving?: Promise<number>;
  private listeners = new Set<() => void>();

  constructor(private projectId: string, private revision: number, readonly opened: Edit) {
    this.latest = opened;
    this.kept = contentOf(opened);
    this.status = { state: revision ? "saved" : "unchanged" };
  }

  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  };

  getStatus = () => this.status;

  change(edit: Edit) {
    this.latest = edit;
    // A save that is under way picks up the latest changes before it finishes.
    if (this.saving || this.status.state === "outdated") return;
    clearTimeout(this.timer);
    if (!this.hasChanges()) {
      if (this.status.state !== "unchanged") this.report({ state: this.revision ? "saved" : "unchanged" });
      return;
    }
    this.report({ state: "saving" });
    this.timer = setTimeout(() => { this.save().catch(() => undefined); }, SAVE_DELAY_MS);
  }

  /** Save now, even a first draft that nobody has changed, and return the saved revision. */
  save(): Promise<number> {
    clearTimeout(this.timer);
    if (this.status.state === "outdated") return Promise.reject(new Error(this.status.problem));
    this.saving ??= this.send().finally(() => { this.saving = undefined; });
    return this.saving;
  }

  /** Save what is still waiting, before the page shows something else. */
  async finish() {
    if (this.status.state !== "outdated" && (this.saving || this.hasChanges())) await this.save();
  }

  private hasChanges = () => this.unanswered !== undefined || contentOf(this.latest) !== this.kept;

  private async send(): Promise<number> {
    this.report({ state: "saving" });
    try {
      do {
        // Settle an unanswered save first. Sending it again is safe, and returns its revision.
        const edit = this.unanswered ?? this.latest;
        if (edit.clips.some(clip => clip.end_seconds <= clip.start_seconds)) throw new Error("A Clip must end after it starts.");
        const response = await fetch("/api/projects/" + this.projectId + "/edit", {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ ...edit, revision: this.revision }),
        }).catch(() => { this.unanswered = edit; throw new Error("The editor isn't responding. Check that it is still running."); });
        this.unanswered = response.status >= 500 ? edit : undefined;
        if (!response.ok) {
          const problem = await problemIn(response, "Something went wrong.");
          this.report({ state: response.status === OUT_OF_DATE ? "outdated" : "failed", problem });
          throw new Error(problem);
        }
        this.revision = (await response.json()).revision;
        this.kept = contentOf(edit);
      } while (this.hasChanges());
    } catch (error) {
      if (this.getStatus().state === "saving") this.report({ state: "failed", problem: (error as Error).message });
      throw error;
    }
    this.report({ state: "saved" });
    return this.revision;
  }

  private report(status: SaveStatus) {
    this.status = status;
    this.listeners.forEach(listener => listener());
  }
}

export const useSaveStatus = (saver: EditSaver) => useSyncExternalStore(saver.subscribe, saver.getStatus);
