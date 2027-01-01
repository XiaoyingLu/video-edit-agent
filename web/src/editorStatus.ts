import { createContext, useEffect, useRef, useState } from "react";

const CHECK_MS = 3000;
/** Sooner, so that one lost answer is soon followed by another and the banner goes soon after the problem. */
const RECHECK_MS = 1000;
const ANSWER_MS = 3000;
/** No check for this long means that the computer slept, or the tab was out of sight. */
const SLEPT_MS = 20_000;
/** What a computer gets to connect again after that. */
const WAKE_MS = 8000;

/** "slow" is no answer in time, which a busy editor can give too. */
export type Answer = "ok" | "refused" | "slow";
export type EditorWatch = { stopped: boolean; failures: number; checkedAt: number | null; wokeAt: number | null };
export const notChecked: EditorWatch = { stopped: false, failures: 0, checkedAt: null, wokeAt: null };

/** What a check says about the editor. One bad answer isn't enough to call it stopped. */
export const afterCheck = (before: EditorWatch, answer: Answer, now: number): EditorWatch => {
  const slept = before.checkedAt !== null && now - before.checkedAt > SLEPT_MS;
  const wokeAt = slept ? now : before.wokeAt;
  if (answer === "ok") return { stopped: false, failures: 0, checkedAt: now, wokeAt };
  const failures = (slept ? 0 : before.failures) + 1;
  const isWaking = wokeAt !== null && now - wokeAt < WAKE_MS;
  const stopped = before.stopped || (!isWaking && failures >= (answer === "refused" ? 2 : 3));
  return { stopped, failures, checkedAt: now, wokeAt };
};

const ask = async (): Promise<Answer> => {
  const giveUp = new AbortController();
  const timer = window.setTimeout(() => giveUp.abort(), ANSWER_MS);
  try {
    return (await fetch("/api/health", { signal: giveUp.signal, cache: "no-store" })).ok ? "ok" : "refused";
  } catch {
    return giveUp.signal.aborted ? "slow" : "refused";
  } finally {
    window.clearTimeout(timer);
  }
};

/** Keep checking whether the editor's own service runs. Returns whether it has stopped. */
export function useEditorStopped(/** It answers again after it didn't. */ onBack: () => void): boolean {
  const [stopped, setStopped] = useState(false);
  const latest = useRef(onBack);
  latest.current = onBack;
  useEffect(() => {
    let current = true;
    let timer = 0;
    let watch = notChecked;
    const check = async () => {
      const answer = await ask();
      if (!current) return;
      const before = watch;
      watch = afterCheck(before, answer, Date.now());
      setStopped(watch.stopped);
      if (answer === "ok" && before.failures) latest.current();
      timer = window.setTimeout(check, watch.failures ? RECHECK_MS : CHECK_MS);
    };
    void check();
    return () => { current = false; window.clearTimeout(timer); };
  }, []);
  return stopped;
}

/** Whether the editor's own service has stopped, for parts of the page that need it. */
export const EditorStopped = createContext(false);
