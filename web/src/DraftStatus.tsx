import type { ReactNode } from "react";
import { AlertCircle, Clapperboard, RefreshCw } from "lucide-react";
import type { Trouble } from "./aiHelper";
import { ErrorDetails, MessageText } from "./TroubleMessage";
import { directorLine, type StoryProgress } from "./progress";

/** How the first draft is going, once the footage has been analyzed. */
export type FirstDraft = {
  /** "failed" means that the AI director couldn't work, so the person decides. "ready" waits to be opened. */
  status: "running" | "failed" | "ready";
  progress: StoryProgress;
  error: Trouble | null;
  /** It goes on by itself once Ollama works or a model is downloaded. */
  waitsFor?: "ollama" | "model" | null;
};

/** What a project says about its first draft. Only for a project without a film. */
export const firstDraftOf = (project: any): FirstDraft | null =>
  project.analysis_status === "completed" && ["running", "failed"].includes(project.story_status)
    ? { status: project.story_status, progress: project.story_progress ?? null, error: project.story_error ? { message: project.story_error, details: project.story_error_details ?? null } : null, waitsFor: project.story_status === "failed" ? project.story_waits_for ?? null : null }
    : null;

type Props = {
  draft: FirstDraft;
  /** Offers the AI models that the director lacks. */
  models: ReactNode;
  /** Something has been asked for, but hasn't happened yet. */
  busy: boolean;
  onOpen: () => void;
  onRetry: () => void;
  onSimpleDraft: () => void;
};

export function DraftStatus({ draft: { status, progress, error, waitsFor }, models, busy, onOpen, onRetry, onSimpleDraft }: Props) {
  return <section className="analysis-card panel" aria-label="Your first draft">
    <div className="analysis-card-heading">
      {status === "running" ? <div className="analysis-spinner"/> : status === "ready" ? <Clapperboard size={22}/> : <AlertCircle size={22}/>}
      <div>
        <h2 aria-live="polite">{status === "running" ? directorLine(progress) : status === "ready" ? "Your draft is ready" : waitsFor === "model" ? "The AI director needs an AI model" : waitsFor ? "Waiting for the AI helper" : "The AI director needs another try"}</h2>
        {status === "running" && <p>{progress ? "Scene " + progress.scene + " of " + progress.total + ". " : ""}Your first draft is made from its story and opens by itself.</p>}
        {status === "ready" && <p>Finish watching if you like. It stays here until you open it.</p>}
        {status === "failed" && <>
          {error && <><p><MessageText>{error.message}</MessageText></p><ErrorDetails lines={error.details ? [error.details] : []}/></>}
          {waitsFor === "model" && models}
          <p>{waitsFor ? "Your draft is then made by itself. " : ""}Or go on without it. A simple draft picks Scenes by the words in your description, in filming order.</p>
          <div className="story-actions">
            {!waitsFor && <button className="primary-button" disabled={busy} onClick={onRetry}><RefreshCw size={14}/> Try again</button>}
            <button className="secondary-button" disabled={busy} onClick={onSimpleDraft}>Make a simple draft</button>
          </div>
        </>}
      </div>
      {status === "ready" && <button className="primary-button" disabled={busy} onClick={onOpen}>Open your draft</button>}
    </div>
    {status === "running" && <p className="analysis-reassurance">You can close this tab. Keep your computer awake, and Docker and Ollama open.</p>}
  </section>;
}
