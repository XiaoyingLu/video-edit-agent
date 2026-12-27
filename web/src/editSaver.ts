import { AutoSaver, problemIn, SaveError, sendToSave } from "./autoSaver";
import type { toEditClips } from "./edits";
import type { AcceptedStory } from "./story";

export const shapes = ["16:9", "9:16", "1:1"] as const;
export type Shape = typeof shapes[number];

/** The Clips in play order, and the story they tell, if there is one. */
export type SavedFilm = { clips: ReturnType<typeof toEditClips>; story: AcceptedStory | null };

/** What the person chose for the film, and the film that "Go back" returns to. */
export type Edit = SavedFilm & { shape: Shape; previous: SavedFilm | null };

/** An Edit as the API returns it. Revision 0 means the project has no saved Edit yet. */
export type SavedEdit = Edit & { revision: number };

/** An Edit's content, to tell whether it has changed. The Scene only describes a Clip, and analyzing the footage again can change it. */
const contentOf = (edit: Edit) => JSON.stringify(edit, (key, value) => key === "scene_id" ? undefined : value);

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

  constructor(private projectId: string, private savedRevision: number, opened: Edit, /** Whether the saved film has Clips. Without them, opening the project makes a first draft. */ private clipsSaved: boolean) {
    super(opened, savedRevision > 0);
    this.kept = contentOf(opened);
  }

  /** The last saved revision. */
  get revision() { return this.savedRevision; }

  /** Save a first draft that isn't saved yet, because opening the project would make it again from the project's details. */
  async keepDraft() {
    if (this.clipsSaved || !this.latest.clips.length || this.getStatus().state === "outdated") return;
    await this.save().catch(error => {
      // Another tab has saved the film, so it is kept.
      if (this.getStatus().state !== "outdated") throw error;
    });
  }

  protected hasChanges() { return this.unanswered !== undefined || contentOf(this.latest) !== this.kept; }

  protected async send() {
    // Settle an unanswered save first. Sending it again is safe, and returns its revision.
    const edit = this.unanswered ?? this.latest;
    if (edit.clips.some(clip => clip.end_seconds <= clip.start_seconds)) throw new Error("A Clip must end after it starts.");
    try {
      const saved = await sendToSave("/api/projects/" + this.projectId + "/edit", "PUT", { ...edit, revision: this.savedRevision });
      this.unanswered = undefined;
      this.savedRevision = saved.revision;
      this.kept = contentOf(edit);
      this.clipsSaved = edit.clips.length > 0;
    } catch (error) {
      this.unanswered = error instanceof SaveError && error.reason === "unanswered" ? edit : undefined;
      throw error;
    }
  }
}
