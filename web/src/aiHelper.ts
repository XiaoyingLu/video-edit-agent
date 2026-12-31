import { useEffect, useState } from "react";

/** What is wrong and what to do about it, with the technical error kept apart. */
export type Trouble = { message: string; details: string | null };

/** What keeps the AI from working now, or else what may go wrong. */
export type AiHelper = { problem: Trouble | null; warning: Trouble | null };
/** Before the first answer, nothing is known yet. */
export type CheckedAiHelper = AiHelper & { checked: boolean };

const CHECK_MS = 15_000;
/** Sooner, so that the message goes soon after the problem does. */
const RECHECK_MS = 3_000;

/** Keep checking the AI helper while it matters. */
export function useAiHelper(open: boolean): CheckedAiHelper {
  const [helper, setHelper] = useState<CheckedAiHelper>({ problem: null, warning: null, checked: false });
  useEffect(() => {
    if (!open) return;
    let current = true;
    let timer = 0;
    const check = async () => {
      let next: AiHelper | null = null;
      try {
        const response = await fetch("/api/ai-helper");
        if (response.ok) next = await response.json();
      } catch { /* The editor itself doesn't answer, which says nothing about the AI helper. */ }
      if (!current) return;
      if (next) setHelper({ ...next, checked: true });
      timer = window.setTimeout(check, next && !next.problem && !next.warning ? CHECK_MS : RECHECK_MS);
    };
    void check();
    return () => { current = false; window.clearTimeout(timer); };
  }, [open]);
  return helper;
}

type BrowserFacts = { userAgent: string; deviceMemory?: number; brave?: unknown };

/** The first version known to report more than 8 GB. Before that, 8 can mean any larger size. */
const CHROME_THAT_TELLS = 159;

/** Whether this is surely a Mac with less than 16 GB of memory. The API sees only Docker's memory. */
export function isSmallMac({ userAgent, deviceMemory, brave }: BrowserFacts): boolean {
  const chrome = Number(/ Chrome\/(\d+)/.exec(userAgent)?.[1] ?? 0);
  return userAgent.includes("Macintosh") && !brave && chrome >= CHROME_THAT_TELLS && deviceMemory !== undefined && deviceMemory < 16;
}
