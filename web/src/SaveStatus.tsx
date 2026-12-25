import { useEffect } from "react";
import { Check } from "lucide-react";
import { useSaveStatus, type EditSaver } from "./editSaver";

const messages = { unchanged: "No changes yet", saving: "Saving changes…", saved: "All changes saved" };

/** Says whether the film is saved, and what to do when it isn't. */
export function SaveStatus({ saver, onReload }: { saver: EditSaver; onReload: () => void }) {
  const { state, problem } = useSaveStatus(saver);
  const unsaved = state === "saving" || state === "failed";
  useEffect(() => {
    if (!unsaved) return;
    const warn = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [unsaved]);

  return <span className={"save-status " + state} role="status">
    {state === "saved" && <Check size={12}/>}
    <span>{state === "outdated" ? problem : state === "failed" ? "Changes not saved. " + problem : messages[state]}</span>
    {state === "failed" && <button onClick={() => saver.save().catch(() => undefined)}>Try again</button>}
    {state === "outdated" && <button onClick={onReload}>Reload</button>}
  </span>;
}
