import { useSyncExternalStore } from "react";

export type SaveStatus = {
  /** "outdated" means this page can't save again until the project is reloaded. */
  state: "unchanged" | "saving" | "saved" | "failed" | "outdated";
  problem?: string;
};

const SAVE_DELAY_MS = 700;
const OUT_OF_DATE = 412;

/** Why the API didn't save something. "unanswered" means that it may have saved it after all. */
export class SaveError extends Error {
  readonly reason: "refused" | "outdated" | "unanswered";

  constructor(message: string, reason: SaveError["reason"]) {
    super(message);
    this.reason = reason;
  }
}

export const notResponding = "The editor isn't responding. Check that it is still running.";

export const problemIn = async (response: Response, otherwise: string) => {
  const { detail } = await response.json().catch(() => ({}));
  return typeof detail === "string" ? detail : otherwise;
};

/** Send something to save, and return what the API answers. Throws a SaveError. */
export const sendToSave = async (url: string, method: "PUT" | "PATCH" | "POST", body: object) => {
  const unanswered = () => { throw new SaveError(notResponding, "unanswered"); };
  const response = await fetch(url, {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  }).catch(unanswered);
  if (!response.ok) {
    const reason = response.status >= 500 ? "unanswered" : response.status === OUT_OF_DATE ? "outdated" : "refused";
    throw new SaveError(await problemIn(response, "Something went wrong."), reason);
  }
  return response.json().catch(unanswered);
};

/** Saves something shortly after each change, one save at a time. */
export abstract class AutoSaver<T> {
  /** What the page shows. */
  latest: T;
  private status: SaveStatus;
  private timer?: ReturnType<typeof setTimeout>;
  private saving?: Promise<void>;
  private listeners = new Set<() => void>();

  constructor(readonly opened: T, private everSaved: boolean) {
    this.latest = opened;
    this.status = this.settled();
  }

  protected abstract hasChanges(): boolean;
  /** Save the latest changes once. */
  protected abstract send(): Promise<void>;

  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  };

  getStatus = () => this.status;

  change(value: T) {
    this.latest = value;
    // A save that is under way picks up the latest changes before it finishes.
    if (this.saving || this.status.state === "outdated") return;
    clearTimeout(this.timer);
    if (!this.hasChanges()) {
      if (this.status.state !== this.settled().state) this.report(this.settled());
      return;
    }
    this.report({ state: "saving" });
    this.timer = setTimeout(() => { this.save().catch(() => undefined); }, SAVE_DELAY_MS);
  }

  /** Save now, even without changes. */
  save(): Promise<void> {
    clearTimeout(this.timer);
    if (this.status.state === "outdated") return Promise.reject(new Error(this.status.problem));
    this.saving ??= this.sendAll().finally(() => { this.saving = undefined; });
    return this.saving;
  }

  /** Let the API change what is saved, after saving what is waiting. Changes made meanwhile wait until it is done. */
  protected async insteadOfSaving<Result>(work: () => Promise<Result>): Promise<Result> {
    await this.finish();
    clearTimeout(this.timer);
    if (this.status.state === "outdated") throw new Error(this.status.problem);
    this.report({ state: "saving" });
    const done = work().finally(() => { this.saving = undefined; });
    this.saving = done.then(() => undefined, () => undefined);
    try {
      const result = await done;
      this.everSaved = true;
      return result;
    } catch (error) {
      if (error instanceof SaveError && error.reason === "outdated") this.report({ state: "outdated", problem: error.message });
      throw error;
    } finally {
      this.change(this.latest);
    }
  }

  /** Save what is still waiting, before the page shows something else. */
  async finish() {
    if (this.status.state !== "outdated" && (this.saving || this.hasChanges())) await this.save();
  }

  private settled = (): SaveStatus => ({ state: this.everSaved ? "saved" : "unchanged" });

  private async sendAll() {
    this.report({ state: "saving" });
    try {
      do await this.send(); while (this.hasChanges());
    } catch (error) {
      const outdated = error instanceof SaveError && error.reason === "outdated";
      this.report({ state: outdated ? "outdated" : "failed", problem: (error as Error).message });
      throw error;
    }
    this.everSaved = true;
    this.report(this.settled());
  }

  private report(status: SaveStatus) {
    this.status = status;
    this.listeners.forEach(listener => listener());
  }
}

export const useSaveStatus = (saver: AutoSaver<any>) => useSyncExternalStore(saver.subscribe, saver.getStatus);
