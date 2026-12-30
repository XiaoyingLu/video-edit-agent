import { useEffect, useState } from "react";
import { RefreshCw, Sparkles, Undo2 } from "lucide-react";
import { directorLine, type StoryProgress } from "./progress";
import type { AcceptedStory, StoryDraft } from "./story";

type Stories = {
  status: "none" | "running" | "ready" | "failed";
  progress: StoryProgress;
  error: string | null;
  /** The AI director's last story, whether or not it is in use. */
  draft: StoryDraft | null;
  /** What the director last read, or null if it has not read any description. */
  description: string | null;
};

const POLL_MS = 2000;

const request = async (url: string, options?: RequestInit): Promise<Stories> => {
  const response = await fetch(url, options);
  if (!response.ok) {
    const problem = await response.json().catch(() => ({}));
    throw new Error(typeof problem.detail === "string" ? problem.detail : "Could not load the story");
  }
  return response.json();
};

/** What the AI director is doing for a project, and its last story. */
export function useStories(projectId: string | null, /** Whether the page shows a film. */ open: boolean, analyzed: boolean, /** Changes each time the film is loaded again. */ film: unknown, onError: (message: string) => void) {
  const [stories, setStories] = useState<Stories | null>(null);
  const url = "/api/projects/" + projectId + "/stories";
  // Kept here, so that it stays the same when another tool is open.
  // Until the person chooses, the director's story is open only when none is in use.
  const [draftOpen, setDraftOpen] = useState<boolean>();
  const running = stories?.status === "running";

  useEffect(() => setStories(null), [projectId, open, film]);
  useEffect(() => setDraftOpen(undefined), [projectId]);
  useEffect(() => { if (running) setDraftOpen(true); }, [running]);

  useEffect(() => {
    if (!projectId || !open) return;
    let current = true;
    // A finished analysis can change whether the director's story still fits.
    request(url).then(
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
      request(url).then(loaded => current && setStories(loaded), () => undefined);
    }, POLL_MS);
    return () => { current = false; window.clearInterval(timer); };
  }, [url, running]);

  return {
    stories, draftOpen, openDraft: setDraftOpen,
    ask: () => request(url, { method: "POST" }).then(setStories, error => onError(error.message)),
  };
}

type Props = {
  stories: Stories;
  draftOpen?: boolean;
  onDraftOpen: (open: boolean) => void;
  story: AcceptedStory | null;
  pictureOf: (sceneId: string) => string;
  /** Missing when the last analysis has not finished, because the director needs it. */
  onAsk?: () => void;
  onUse: (draft: StoryDraft) => void;
  /** The film is being cut from the story. */
  using: boolean;
  onEdit: (story: AcceptedStory) => void;
  /** Swap the film with the one before it. Missing when there is none. */
  onGoBack?: () => void;
  /** Says so when there isn't enough footage for the length asked for. */
  tooShort?: string;
  /** The description isn't the one that the director read. */
  changed: boolean;
};

export function StoryPanel({ stories, draftOpen, onDraftOpen, story, pictureOf, onAsk, onUse, using, onEdit, onGoBack, tooShort, changed }: Props) {
  const { status, progress, error } = stories;
  const idle = status !== "running";
  const draft = idle && (draftOpen ?? !story) ? stories.draft : null;
  const pictures = (sceneIds: string[]) => <div className="story-pictures">{sceneIds.map(id => <span key={id} style={{ backgroundImage: `url(${pictureOf(id)})` }}/>)}</div>;
  const askAgain = <button className="secondary-button" disabled={!onAsk} onClick={onAsk}><RefreshCw size={14}/> Ask for another story</button>;

  return <div className="story-panel">
    {status === "running" && <div className="story-writing" role="status">
      <div className="analysis-spinner"/>
      <div><h2>{directorLine(progress)}</h2>
        <p>{progress ? "Scene " + progress.scene + " of " + progress.total + ". " : ""}This can take a few minutes. You can keep working.</p></div>
    </div>}
    {status === "failed" && <div className="story-failed"><p>{error}</p><button className="secondary-button" disabled={!onAsk} onClick={onAsk}><RefreshCw size={14}/> Try again</button></div>}
    {status === "none" && !story && <div className="story-start"><div><h2>What story does your footage tell?</h2><p>{onAsk ? "The AI director watches your footage, reads your description and writes the story it thinks is best." : "You can ask the AI director for a story once your footage has been analyzed."}</p></div>
      <button className="primary-button" disabled={!onAsk} onClick={onAsk}><Sparkles size={15}/> Ask the director</button></div>}

    {idle && changed && status !== "failed" && <div className="story-changed"><p>You changed the description after the AI director read it. Your film stays as it is until you use a new story.</p>
      <button className="secondary-button" disabled={!onAsk} onClick={onAsk}><RefreshCw size={14}/> Ask the director again</button></div>}

    {draft && <div className="story-draft">
      <span className="analysis-kicker">THE AI DIRECTOR'S STORY</span>
      <h2>{draft.title}</h2><p className="story-idea">{draft.idea}</p>
      <div className="story-why"><b>Why this story</b><p>{draft.why}</p>{draft.why_scene_ids.length > 0 && pictures(draft.why_scene_ids)}</div>
      <ol aria-label="Story beats">{draft.beats.map((beat, index) => <li key={index}>
        {pictures(beat.scene_ids)}
        <div><b>{beat.name}</b><p>{beat.line}</p></div>
      </li>)}</ol>
      <div className="story-actions">
        <button className="primary-button" disabled={using} onClick={() => onUse(draft)}>Use this story</button>
        {status !== "failed" && !changed && askAgain}
        <button className="story-quiet" onClick={() => onDraftOpen(false)}>{story ? "Keep my story" : "Not now"}</button>
      </div>
      <small>Using a story cuts a new film from it, at the length you asked for. Clips you changed stay as they are. The words stay here for now and don't appear in the film.</small>
    </div>}

    {!draft && idle && story && <div className="story-accepted">
      <input aria-label="Story title" className="story-title" maxLength={120} value={story.title} onChange={event => onEdit({ ...story, title: event.target.value })}/>
      <textarea aria-label="Story idea" rows={2} maxLength={500} value={story.idea} onChange={event => onEdit({ ...story, idea: event.target.value })}/>
    </div>}
    {!draft && idle && tooShort && <p className="story-short">{tooShort}</p>}
    {!draft && idle && (story || stories.draft || onGoBack) && <div className="story-actions">
      {stories.draft && <button className="secondary-button" onClick={() => onDraftOpen(true)}>See the director's story</button>}
      {story && status !== "failed" && !changed && askAgain}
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
