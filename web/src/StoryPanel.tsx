import { useEffect, useState, type ReactNode } from "react";
import { MessageSquare, RefreshCw, Sparkles, Undo2 } from "lucide-react";
import { sendToSave } from "./autoSaver";
import type { NewDraft } from "./editSaver";
import { ErrorDetails, MessageText } from "./TroubleMessage";
import { directorLine, type StoryProgress } from "./progress";
import type { AcceptedStory } from "./story";

type Stories = {
  status: "none" | "running" | "ready" | "failed";
  progress: StoryProgress;
  error: string | null;
  /** The technical error behind it. */
  error_details: string | null;
  /** What the director lacked, if that is why it failed. */
  waits_for: "ollama" | "model" | "descriptions" | null;
  /** A draft that waits to be opened in place of the film. */
  new_draft: NewDraft | null;
  /** The note that the director is working on, or that has not changed the film yet. */
  note: string | null;
  /** What the director last read, or null if it has not read any description. */
  description: string | null;
  /** The person chose a film without a story, and the footage is ready for one. */
  can_write_story: boolean;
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
  // Kept here, so that opening another tool doesn't lose it.
  const [typedNote, setTypedNote] = useState<string | null>(null);
  const url = "/api/projects/" + projectId + "/stories";
  const running = stories?.status === "running";

  useEffect(() => setStories(null), [projectId, open, film]);
  useEffect(() => setTypedNote(null), [projectId]);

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
    /** The next note, as it is typed. One that did not change the film can be given again. */
    note: typedNote ?? (stories?.new_draft ? "" : stories?.note ?? ""),
    typeNote: setTypedNote,
    giveNote: async (note: string) => {
      setStories(await sendToSave("/api/projects/" + projectId + "/notes", "POST", { note }));
      setTypedNote(null);
    },
    ask: async () => setStories(await sendToSave(url, "POST", {})),
    cancel: async () => setStories(await sendToSave(url + "/cancel", "POST", {})),
    /** The new draft is the film now. */
    forgetDraft: () => setStories(known => known && { ...known, new_draft: null, note: null }),
    /** Find out what the API says now. */
    refresh: () => load(url).then(setStories, () => undefined),
  };
}

type Props = {
  stories: Stories;
  /** Offers the AI models that the director lacks, or that make it better. */
  models: ReactNode;
  story: AcceptedStory | null;
  pictureOf: (sceneId: string) => string;
  /** Missing when the last analysis has not finished, because a draft needs it. */
  onNewDraft?: () => void;
  /** Make a draft without the AI director. */
  onSimpleDraft: () => void;
  /** The AI director can work now. */
  canDirect: boolean;
  /** The next note to the director. Notes need a story and a finished analysis. */
  note: string;
  onTypeNote: (note: string) => void;
  onGiveNote?: () => void;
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

export function StoryPanel({ stories, models, story, pictureOf, onNewDraft, onSimpleDraft, canDirect, note, onTypeNote, onGiveNote, onCancel, onOpenDraft, busy, isChanged, onEdit, onGoBack, tooShort, isNewDescription }: Props) {
  const { status, progress, error, new_draft: ready } = stories;
  // The draft that would replace the person's changes.
  const [warning, setWarning] = useState<"story" | "simple" | null>(null);
  const running = status === "running";
  const reason = <MessageText>{error ?? ""}</MessageText>;
  const details = <ErrorDetails lines={stories.error_details ? [stories.error_details] : []}/>;
  const aboutNote = stories.note !== null;
  const idle = !running && !ready;
  const offersSimple = idle && status === "failed" && !aboutNote && stories.waits_for !== null;
  const start = (kind: "story" | "simple") => {
    setWarning(null);
    if (kind === "simple") onSimpleDraft();
    else onNewDraft?.();
  };
  const ask = (kind: "story" | "simple") => isChanged() ? setWarning(kind) : start(kind);
  const newDraft = <button className="secondary-button" disabled={!onNewDraft || busy} onClick={() => ask("story")}>{status === "failed" && !aboutNote ? <><RefreshCw size={14}/> Try again</> : <><Sparkles size={14}/> Make a new draft</>}</button>;

  return <div className="story-panel">
    {running && <div className="story-writing">
      <div className="analysis-spinner"/>
      <div><h2 role="status">{directorLine(progress, aboutNote)}</h2>
        {aboutNote && <blockquote>{stories.note}</blockquote>}
        <p>{progress ? "Scene " + progress.scene + " of " + progress.total + ". " : ""}{aboutNote ? "You can keep working on this film. The changed film then takes its place." : "This can take a few minutes. You can keep working on this film. The new draft then takes its place."}</p>
        <button className="secondary-button" disabled={busy} onClick={onCancel}>{aboutNote ? "Cancel the note" : "Cancel the new draft"}</button></div>
    </div>}
    {ready && <div className="story-failed" role="status"><h2>{aboutNote ? "Your changed film is ready" : "Your new draft is ready"}</h2><p>It takes the place of this film. "Go back" returns to this one.</p>
      <div className="story-actions"><button className="primary-button" disabled={busy} onClick={onOpenDraft}>{aboutNote ? "Open the changed film" : "Open the new draft"}</button><button className="story-quiet" disabled={busy} onClick={onCancel}>Keep this film</button></div></div>}
    {idle && status === "failed" && !aboutNote && <div className="story-failed"><p>{reason}</p>{details}
      {offersSimple && <p>{stories.waits_for === "descriptions" ? "" : "Try again later, or go on without it. "}A simple draft picks Scenes by the words in your description, in filming order.</p>}</div>}
    {idle && status === "none" && stories.can_write_story && canDirect && <p className="story-short" role="status">The AI director can now write a story for this film. Choose "Make a new draft".</p>}

    {story && <div className="story-accepted">
      <input aria-label="Story title" className="story-title" maxLength={120} value={story.title} onChange={event => onEdit({ ...story, title: event.target.value })}/>
      <textarea aria-label="Story idea" rows={2} maxLength={500} value={story.idea} onChange={event => onEdit({ ...story, idea: event.target.value })}/>
      {story.why && <details className="story-why"><summary>Why the director chose this story</summary><p>{story.why}</p>
        {!!story.why_scene_ids?.length && <div className="story-pictures">{story.why_scene_ids.map(id => <span key={id} style={{ backgroundImage: `url(${pictureOf(id)})` }}/>)}</div>}</details>}
    </div>}
    {tooShort && <p className="story-short">{tooShort}</p>}
    {idle && isNewDescription && <p className="story-short">You changed the description after the AI director read it. A new draft follows it.</p>}
    {idle && warning && <div className="story-warning" role="alertdialog" aria-label="Replace your changes?"><p>A new draft replaces this film, with the changes you made to its Clips and story{story?.notes?.length ? ", and those from your notes" : ""}. "Go back" returns to it.</p>
      <div className="story-actions"><button autoFocus className="primary-button" disabled={!onNewDraft || busy} onClick={() => start(warning)}>Replace my changes</button><button className="story-quiet" onClick={() => setWarning(null)}>Keep this film</button></div></div>}
    {(idle && !warning || onGoBack) && <div className="story-actions">
      {idle && !warning && newDraft}
      {offersSimple && !warning && <button className="secondary-button" disabled={!onNewDraft || busy} onClick={() => ask("simple")}>Make a simple draft</button>}
      {onGoBack && <button className="secondary-button" title="Swap this film with the one before it" onClick={onGoBack}><Undo2 size={14}/> Go back</button>}
    </div>}
    {story && <section className="director-notes" aria-label="Notes to the AI director">
      {!!story.notes?.length && <ol aria-label="Notes so far">{story.notes.map((given, index) => <li key={index}><blockquote>{given.note}</blockquote><p>{given.reply}</p></li>)}</ol>}
      {idle && <form onSubmit={event => { event.preventDefault(); onGiveNote?.(); }}>
        {status === "failed" && aboutNote && <><p role="alert">The film stays as it is. {reason}</p>{details}</>}
        <label htmlFor="director-note">Tell the AI director what to change</label>
        <textarea id="director-note" rows={2} maxLength={500} placeholder="Make the ending calmer" value={note} onChange={event => onTypeNote(event.target.value)}/>
        <button className="secondary-button" disabled={!onGiveNote || busy || !note.trim()}><MessageSquare size={14}/> Send the note</button>
      </form>}
    </section>}
    {models}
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
