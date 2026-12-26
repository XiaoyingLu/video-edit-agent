import { useEffect, useState } from "react";
import { RefreshCw, Sparkles, Undo2 } from "lucide-react";
import type { AcceptedStory, StoryDraft } from "./story";

type Stories = {
  status: "none" | "running" | "ready" | "failed";
  progress: { scene: number; total: number } | null;
  error: string | null;
  drafts: StoryDraft[];
  accepted: AcceptedStory | null;
};

/** Which of the drafts is shown. Until the person chooses, drafts are open only when no story is in use. */
export type Browsing = { shown: number; open?: boolean };

const POLL_MS = 2000;
const voices: Record<string, string> = { thoughtful: "Thoughtful", tender: "Tender", funny: "Funny" };

const request = async (url: string, options?: RequestInit): Promise<Stories> => {
  const response = await fetch(url, options);
  if (!response.ok) {
    const problem = await response.json().catch(() => ({}));
    throw new Error(typeof problem.detail === "string" ? problem.detail : "Could not load the story");
  }
  return response.json();
};

/** The stories the AI has written for a project, and the one the person accepted. */
export function useStories(projectId: string | null, /** Whether the page shows a film. */ open: boolean, analyzed: boolean, /** Changes each time the film is loaded again. */ film: unknown, onError: (message: string) => void) {
  const [stories, setStories] = useState<Stories | null>(null);
  const url = "/api/projects/" + projectId + "/stories";
  // Kept here, so that it stays the same when another tool is open.
  const [browsing, setBrowsing] = useState<Browsing>({ shown: 0 });
  const running = stories?.status === "running";

  useEffect(() => setStories(null), [projectId, open, film]);
  useEffect(() => setBrowsing({ shown: 0 }), [projectId]);
  useEffect(() => { if (running) setBrowsing({ shown: 0, open: true }); }, [running]);

  useEffect(() => {
    if (!projectId || !open) return;
    let current = true;
    // A finished analysis can change which drafts still fit. Keep the accepted words, which may be being changed.
    request(url).then(
      loaded => current && setStories(previous => previous ? { ...loaded, accepted: previous.accepted } : loaded),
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
    stories, browsing, browse: setBrowsing,
    write: () => request(url, { method: "POST" }).then(setStories, error => onError(error.message)),
    /** Show the accepted story at once, and save it. */
    accept: (accepted: AcceptedStory | null) => {
      setStories(previous => previous && { ...previous, accepted });
      return request(url + "/accepted", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(accepted) })
        .then(() => undefined, () => onError("Could not save the story. Try again."));
    },
    edit: (accepted: AcceptedStory) => setStories(previous => previous && { ...previous, accepted }),
  };
}

type Props = {
  stories: Stories;
  browsing: Browsing;
  onBrowse: (browsing: Browsing) => void;
  story: AcceptedStory | null;
  pictureOf: (sceneId: string) => string;
  /** Missing when the last analysis has not finished, because writing needs it. */
  onWrite?: () => void;
  onUse: (draft: StoryDraft) => void;
  onEdit: (story: AcceptedStory) => void;
  onSave: (story: AcceptedStory) => void;
  onUndo?: () => void;
  /** Says so when there isn't enough footage for the length asked for. */
  tooShort?: string;
};

export function StoryPanel({ stories, browsing, onBrowse, story, pictureOf, onWrite, onUse, onEdit, onSave, onUndo, tooShort }: Props) {
  const { status, progress, error, drafts } = stories;
  const { shown, open = !story } = browsing;
  const draft = open && status !== "running" ? drafts[shown % Math.max(1, drafts.length)] : undefined;
  const another = () => onBrowse({ shown: (shown + 1) % drafts.length, open: true });

  return <div className="story-panel">
    {status === "running" && <div className="story-writing" role="status">
      <div className="analysis-spinner"/>
      <div><h2>{progress && progress.scene < progress.total ? "Looking for what's special in your clips" : progress ? "Writing three stories" : "Getting ready"}</h2>
        <p>{progress ? "Clip " + progress.scene + " of " + progress.total + ". " : ""}This can take a few minutes. You can keep working.</p></div>
    </div>}
    {status === "failed" && <div className="story-failed"><p>{error}</p><button className="secondary-button" disabled={!onWrite} onClick={onWrite}><RefreshCw size={14}/> Try again</button></div>}
    {status === "none" && !story && <div className="story-start"><div><h2>What story do your clips tell?</h2><p>{onWrite ? "The AI watches your clips again and writes three stories: a thoughtful one, a tender one and a funny one." : "The AI can write stories once your footage has been analyzed."}</p></div>
      <button className="primary-button" disabled={!onWrite} onClick={onWrite}><Sparkles size={15}/> Find a story</button></div>}

    {draft && <div className="story-draft">
      <span className="analysis-kicker">{(voices[draft.voice] ?? draft.voice).toUpperCase()} · STORY {shown % drafts.length + 1} OF {drafts.length}</span>
      <h2>{draft.title}</h2><p className="story-idea">{draft.idea}</p>
      <ol>{draft.beats.map((beat, index) => <li key={index}>
        <div className="story-pictures">{beat.scene_ids.map(id => <span key={id} style={{ backgroundImage: `url(${pictureOf(id)})` }}/>)}</div>
        <div><b>{beat.name}</b><p>{beat.line}</p></div>
      </li>)}</ol>
      <div className="story-actions">
        <button className="primary-button" onClick={() => { onUse(draft); onBrowse({ shown, open: false }); }}>Use this story</button>
        {drafts.length > 1 && <button className="secondary-button" onClick={another}>Try another story</button>}
        <button className="secondary-button" disabled={!onWrite} onClick={onWrite}><RefreshCw size={14}/> Write new ones</button>
        <button className="story-quiet" onClick={() => onBrowse({ shown, open: false })}>{story ? "Keep my story" : "Not now"}</button>
      </div>
      <small>Using a story puts your clips in its order, and shortens long ones if the film would run over. The words stay here for now and don't appear in the film.</small>
    </div>}

    {!draft && status !== "running" && story && <div className="story-accepted">
      <input aria-label="Story title" className="story-title" maxLength={120} value={story.title} onChange={event => onEdit({ ...story, title: event.target.value })} onBlur={() => onSave(story)}/>
      <textarea aria-label="Story idea" rows={2} maxLength={500} value={story.idea} onChange={event => onEdit({ ...story, idea: event.target.value })} onBlur={() => onSave(story)}/>
      {tooShort && <p>{tooShort}</p>}
    </div>}
    {!draft && status !== "running" && (story || drafts.length > 0) && <div className="story-actions">
      {drafts.length > 0 ? <button className="secondary-button" onClick={story ? another : () => onBrowse({ shown, open: true })}>{story ? "Try another story" : "See the stories"}</button>
        : <button className="secondary-button" disabled={!onWrite} onClick={onWrite}><Sparkles size={14}/> Write new stories</button>}
      {onUndo && <button className="secondary-button" onClick={onUndo}><Undo2 size={14}/> Go back to my order</button>}
    </div>}
  </div>;
}

/** The name and line of a Story beat, above its Clips. */
export function BeatHeading({ story, beat, onEdit, onSave }: { story: AcceptedStory; beat?: number; onEdit: (story: AcceptedStory) => void; onSave: (story: AcceptedStory) => void }) {
  const words = beat === undefined ? undefined : story.beats[beat];
  if (!words) return <div className="beat-heading"><b>Not in a part</b><p>Move these Clips into a part with the arrows below the preview.</p></div>;
  const change = (patch: Partial<typeof words>) => onEdit({ ...story, beats: story.beats.map((item, index) => index === beat ? { ...item, ...patch } : item) });
  return <div className="beat-heading">
    <input aria-label="Part name" maxLength={120} value={words.name} onChange={event => change({ name: event.target.value })} onBlur={() => onSave(story)}/>
    <textarea aria-label="Part line" rows={2} maxLength={300} value={words.line} onChange={event => change({ line: event.target.value })} onBlur={() => onSave(story)}/>
  </div>;
}
