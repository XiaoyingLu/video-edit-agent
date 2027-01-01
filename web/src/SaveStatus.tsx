import { useEffect } from "react";
import { Check } from "lucide-react";
import { useSaveStatus } from "./autoSaver";
import type { DetailsSaver } from "./detailsSaver";
import type { EditSaver } from "./editSaver";

const messages = { unchanged: "No changes yet", saving: "Saving changes…", saved: "All changes saved" };
/** The film and the project's details share one status, which is the first of these that either has. */
const mostImportant = ["outdated", "failed", "saving", "saved", "unchanged"] as const;

type Props = { film: EditSaver; details: DetailsSaver; onReload: () => void };

/** Says whether the open project is saved, and what to do when it isn't. */
export function SaveStatus({ film, details, onReload }: Props) {
  const statuses = [useSaveStatus(film), useSaveStatus(details)];
  const state = mostImportant.find(state => statuses.some(status => status.state === state)) ?? "unchanged";
  const problem = statuses.find(status => status.state === state)?.problem;
  const unsaved = statuses.some(status => ["saving", "failed", "outdated"].includes(status.state));
  useEffect(() => {
    if (!unsaved) return;
    const warn = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [unsaved]);
  const tryAgain = () => [film, details].filter(saver => saver.getStatus().state === "failed").forEach(saver => saver.save().catch(() => undefined));

  return <span className={"save-status " + state} role="status">
    {state === "saved" && <Check size={12}/>}
    <span>{state === "outdated" ? problem : state === "failed" ? "Changes not saved. " + problem : messages[state]}</span>
    {state === "failed" && <button onClick={tryAgain}>Try again</button>}
    {state === "outdated" && <button onClick={onReload}>Reload</button>}
  </span>;
}
