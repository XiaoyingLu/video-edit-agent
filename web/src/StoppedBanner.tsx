import { useEffect, useRef, type ReactNode } from "react";
import { AlertCircle } from "lucide-react";

/** The page, which can't be changed while the editor's own service has stopped. A banner says so. */
export function WhileRunning({ stopped, children }: { stopped: boolean; children: ReactNode }) {
  const page = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!stopped || !page.current) return;
    const paused = page.current;
    const focused = document.activeElement as HTMLElement | null;
    // The banner can't be seen over a film in full screen.
    if (document.fullscreenElement) document.exitFullscreen().catch(() => undefined);
    paused.inert = true;
    return () => {
      paused.inert = false;
      if (document.activeElement === document.body) focused?.focus({ preventScroll: true });
    };
  }, [stopped]);
  return <>
    {stopped && <div className="stopped-banner" role="alert"><AlertCircle size={18}/><p><b>The editor has stopped. Open Docker and start it again.</b> Keep this page open. Changes that aren't saved yet are saved as soon as it is back.</p></div>}
    <div ref={page} className={stopped ? "page-paused" : undefined}>{children}</div>
  </>;
}
