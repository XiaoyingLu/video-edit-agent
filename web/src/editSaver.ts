import { AutoSaver, problemIn, SaveError, sendToSave } from "./autoSaver";
import type { toEditClips } from "./edits";
import type { AcceptedStory, StoryDraft } from "./story";

export const shapes = ["16:9", "9:16", "1:1"] as const;
export type Shape = typeof shapes[number];

/** The Clips in play order, and the story they tell, if there is one. */
export type SavedFilm = { clips: ReturnType<typeof toEditClips>; story: AcceptedStory | null };

/** A film that waits to replace the one that is open: a new draft, or this film changed by a note. Without a story, the words in the description choose the Scenes. */
export type NewDraft = { story: StoryDraft | null } | { note: string };

/** What the person chose for the film, and the film that "Go back" returns to. */
export type Edit = SavedFilm & { shape: Shape; previous: SavedFilm | null };

/** How long the last draft was, and the length asked for, if there was too little footage for it. */
export type ShortOfFootage = { seconds: number; asked: string };

/** An Edit as the API returns it. Revision 0 means the project has no saved Edit yet. */
export type SavedEdit = Edit & { revision: number; short_of_footage?: ShortOfFootage | null; /** The last drafts as they were made, newest first. Earlier editors didn't keep these. */ drafts?: SavedFilm[] };

/** An Edit's content, to tell whether it has changed. The Scene only describes a Clip, and analyzing the footage again can change it. */
const contentOf = (edit: Edit | SavedFilm) => JSON.stringify(edit, (key, value) => key === "scene_id" ? undefined : value);

export const loadEdit = async (projectId: string): Promise<SavedEdit> => {
  const response = await fetch("/api/projects/" + projectId + "/edit");
  if (!response.ok) throw new Error(await problemIn(response, "Could not load the film"));
  return response.json();
};

/** Saves one open project's Edit. Each save must name the revision that the one before it created. */
export class EditSaver extends AutoSaver<Edit> {
  /** What needs no saving: the Edit as it was opened, then as it was last saved. */
  private kept: string;
  /** Sent without getting an answer, so it may or may not be saved. */
  private unanswered?: Edit;

  constructor(private projectId: string, private savedRevision: number, opened: Edit, private short: ShortOfFootage | null = null, private drafts: SavedFilm[] = []) {
    super(opened, savedRevision > 0);
    this.kept = contentOf(opened);
  }

  /** The last saved revision. */
  get revision() { return this.savedRevision; }

  get shortOfFootage() { return this.short; }

  /** Whether the film isn't as a draft made it. */
  get changedByHand() {
    const film = (of: SavedFilm) => contentOf({ clips: of.clips, story: of.story });
    return !this.drafts.some(draft => film(draft) === film(this.latest));
  }

  /** Replace the film with a new draft or a changed film, and return the Edit to show. The film as it is now becomes the one before it. */
  openDraft(draft: NewDraft): Promise<Edit> {
    return this.insteadOfSaving(async () => {
      const { revision, shape, story: words, previous, clips, short_of_footage, drafts }: SavedEdit = await sendToSave("/api/projects/" + this.projectId + "/draft", "POST", { revision: this.savedRevision, start_over: !("note" in draft), ...draft });
      const cut: Edit = { shape, story: words, previous, clips };
      // What the person changed while waiting isn't in the film that the API kept.
      const now = this.latest;
      this.latest = this.hasChanges() ? { ...cut, shape: now.shape, previous: { clips: now.clips, story: now.story } } : cut;
      this.savedRevision = revision;
      this.short = short_of_footage ?? null;
      this.drafts = drafts ?? [];
      this.kept = contentOf(cut);
      return this.latest;
    });
  }

  protected hasChanges() { return this.unanswered !== undefined || contentOf(this.latest) !== this.kept; }

  protected async send() {
    // Settle an unanswered save first. Sending it again is safe, and returns its revision.
    const edit = this.unanswered ?? this.latest;
    if (edit.clips.some(clip => clip.end_seconds <= clip.start_seconds)) throw new Error("A Clip must end after it starts.");
    try {
      // Without Clips, leave them out: the first draft may have been saved since.
      const clips = edit.clips.length ? edit.clips : undefined;
      const saved = await sendToSave("/api/projects/" + this.projectId + "/edit", "PUT", { ...edit, clips, revision: this.savedRevision });
      this.unanswered = undefined;
      this.savedRevision = saved.revision;
      this.kept = contentOf(edit);
    } catch (error) {
      this.unanswered = error instanceof SaveError && error.reason === "unanswered" ? edit : undefined;
      throw error;
    }
  }
}
