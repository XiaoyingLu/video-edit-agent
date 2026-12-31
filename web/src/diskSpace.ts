import { useEffect, useState } from "react";
import type { Trouble } from "./aiHelper";

const CHECK_MS = 15_000;
/** Sooner, so that the message goes soon after the problem does. */
const RECHECK_MS = 3_000;

export const uploadCheck = (files: File[]) => files.length ? "/api/disk-space?upload_bytes=" + files.reduce((sum, file) => sum + file.size, 0) : null;

/** Ask whether something fits on the disk. Says nothing if the editor doesn't answer. */
export const checkSpace = async (url: string): Promise<Trouble | null> => {
  const response = await fetch(url).catch(() => null);
  const answer = response?.ok ? await response.json().catch(() => null) : null;
  return answer?.problem ?? answer?.warning ?? null;
};

/** What doesn't fit on the disk, kept up to date. Checks nothing without a url. */
export function useSpaceCheck(url: string | null): Trouble | null {
  const [answer, setAnswer] = useState<{ url: string; trouble: Trouble | null } | null>(null);
  useEffect(() => {
    if (!url) return;
    let current = true;
    let timer = 0;
    const check = async () => {
      const trouble = await checkSpace(url);
      if (!current) return;
      setAnswer({ url, trouble });
      timer = window.setTimeout(check, trouble ? RECHECK_MS : CHECK_MS);
    };
    void check();
    return () => { current = false; window.clearTimeout(timer); };
  }, [url]);
  return url !== null && answer?.url === url ? answer.trouble : null;
}
