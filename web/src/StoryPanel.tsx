import { useEffect, useState } from "react";
import { RefreshCw, Sparkles, Undo2 } from "lucide-react";
import { sendToSave } from "./autoSaver";
import type { NewDraft } from "./editSaver";
import { directorLine, type StoryProgress } from "./progress";
import type { AcceptedStory } from "./story";

type Stories = {
  status: "none" | "running" | "ready" | "failed";
  progress: StoryProgress;
  error: string | null;
  /** A draft that waits to be opened in place of the film. */
  new_draft: NewDraft | null;
  /** What the director last read, or null if it has not read any description. */
  description: string | null;
};

const POLL_MS = 2000;

const load = async (url: string): Promise<Stories> => {
  const response = await fetch(url);
  if (!response.ok) throw new Error("Could not load the story");
  return response.json();
};

/** What the AI director is doing for a project that has a film. */
export function useStories(projectId: string | null, /** Whether the page shows a film. */ open: boolean, analyzed: boolean, /** Changes each time the film is loaded again. */ film: unknown, onError: (message: string) => void) {
  const [stories, setStories] = useState<Stories | null>(null);
  const url = "/api/projects/" + projectId + "/stories";
  const running = stories?.status === "running";

  useEffect(() => setStories(null), [projectId, open, film]);

  useEffect(() => {
    if (!projectId || !open) return;
    let current = true;
    // A finished analysis can change whether a new draft still fits.
    load(url).then(
      loaded => current && setStories(loaded),
      error => current && onError(error.message),
    );
    return () => { current = false; };
  }, [projectId, open, film, analyzed]);

  useEffect(() => {
    if (!running) return;
    let current = true;
    const timer = window.setInterval(() => {
      // A missed check doesn't matter: the next one is two seconds away.
      load(url).then(loaded => current && setStories(loaded), () => undefined);
    }, POLL_MS);
    return () => { current = false; window.clearInterval(timer); };
  }, [url, running]);

  return {
    stories,
    ask: async () => setStories(await sendToSave(url, "POST", {})),
    cancel: async () => setStories(await sendToSave(url + "/cancel", "POST", {})),
    /** The new draft is the film now. */
    forgetDraft: () => setStories(known => known && { ...known, new_draft: null }),
  };
}

type Props = {
  stories: Stories;
  story: AcceptedStory | null;
  pictureOf: (sceneId: string) => string;
  /** Missing when the last analysis has not finished, because a draft needs it. */
  onNewDraft?: () => void;
  onCancel: () => void;
  onOpenDraft: () => void;
  /** Something has been asked for, but hasn't happened yet. */
  busy: boolean;
  /** Whether a new draft would replace something that the person did. */
  isChanged: () => boolean;
  onEdit: (story: AcceptedStory) => void;
  /** Swap the film with the one before it. Missing when there is none. */
  onGoBack?: () => void;
  /** Says so when there isn't enough footage for the length asked for. */
  tooShort?: string;
  /** The description isn't the one that the director read. */
  isNewDescription: boolean;
};

export function StoryPanel({ stories, story, pictureOf, onNewDraft, onCancel, onOpenDraft, busy, isChanged, onEdit, onGoBack, tooShort, isNewDescription }: Props) {
  const { status, progress, error, new_draft: ready } = stories;
  const [warning, setWarning] = useState(false);
  const running = status === "running";
  const idle = !running && !ready;
  const start = () => {
    setWarning(false);
    onNewDraft?.();
  };
  const newDraft = <button className="secondary-button" disabled={!onNewDraft || busy} onClick={() => isChanged() ? setWarning(true) : start()}>{status === "failed" ? <><RefreshCw size={14}/> Try again</> : <><Sparkles size={14}/> Make a new draft</>}</button>;

  return <div className="story-panel">
    {running && <div className="story-writing">
      <div className="analysis-spinner"/>
      <div><h2 role="status">{directorLine(progress)}</h2>
        <p>{progress ? "Scene " + progress.scene + " of " + progress.total + ". " : ""}This can take a few minutes. You can keep working on this film. The new draft then takes its place.</p>
        <button className="secondary-button" disabled={busy} onClick={onCancel}>Cancel the new draft</button></div>
    </div>}
    {ready && <div className="story-failed" role="status"><h2>Your new draft is ready</h2><p>It takes the place of this film. "Go back" returns to this one.</p>
      <div className="story-actions"><button className="primary-button" disabled={busy} onClick={onOpenDraft}>Open the new draft</button><button className="story-quiet" disabled={busy} onClick={onCancel}>Keep this film</button></div></div>}
    {idle && status === "failed" && <div className="story-failed"><p>{error}</p></div>}

    {story && <div className="story-accepted">
      <input aria-label="Story title" className="story-title" maxLength={120} value={story.title} onChange={event => onEdit({ ...story, title: event.target.value })}/>
      <textarea aria-label="Story idea" rows={2} maxLength={500} value={story.idea} onChange={event => onEdit({ ...story, idea: event.target.value })}/>
      {story.why && <details className="story-why"><summary>Why the director chose this story</summary><p>{story.why}</p>
        {!!story.why_scene_ids?.length && <div className="story-pictures">{story.why_scene_ids.map(id => <span key={id} style={{ backgroundImage: `url(${pictureOf(id)})` }}/>)}</div>}</details>}
    </div>}
    {tooShort && <p className="story-short">{tooShort}</p>}
    {idle && isNewDescription && <p className="story-short">You changed the description after the AI director read it. A new draft follows it.</p>}
    {idle && warning && <div className="story-warning" role="alertdialog" aria-label="Replace your changes?"><p>A new draft replaces this film, with the changes you made to its Clips and story. "Go back" returns to it.</p>
      <div className="story-actions"><button autoFocus className="primary-button" disabled={!onNewDraft || busy} onClick={start}>Replace my changes</button><button className="story-quiet" onClick={() => setWarning(false)}>Keep this film</button></div></div>}
    {(idle && !warning || onGoBack) && <div className="story-actions">
      {idle && !warning && newDraft}
      {onGoBack && <button className="secondary-button" title="Swap this film with the one before it" onClick={onGoBack}><Undo2 size={14}/> Go back</button>}
    </div>}
  </div>;
}

/** The name and line of a Story beat, above its Clips. */
export function BeatHeading({ story, beat, onEdit }: { story: AcceptedStory; beat?: number; onEdit: (story: AcceptedStory) => void }) {
  const words = beat === undefined ? undefined : story.beats[beat];
  if (!words) return <div className="beat-heading"><b>Not in a part</b><p>Move these Clips into a part with the arrows below the preview.</p></div>;
  const change = (patch: Partial<typeof words>) => onEdit({ ...story, beats: story.beats.map((item, index) => index === beat ? { ...item, ...patch } : item) });
  return <div className="beat-heading">
    <input aria-label="Part name" maxLength={120} value={words.name} onChange={event => change({ name: event.target.value })}/>
    <textarea aria-label="Part line" rows={2} maxLength={300} value={words.line} onChange={event => change({ line: event.target.value })}/>
  </div>;
}
