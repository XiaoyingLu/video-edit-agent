import { AutoSaver, SaveError, sendToSave } from "./autoSaver";

/** What the person says about a project. Its shape belongs to the Edit. */
export type Details = { name: string; brief: string; target_duration: string };

export const emptyDetails: Details = { name: "", brief: "", target_duration: "60–90 seconds" };

export const detailsOf = (project: any): Details => ({
  name: project.name,
  brief: project.brief ?? emptyDetails.brief,
  target_duration: project.target_duration ?? emptyDetails.target_duration,
});

/** Saves one open project's details. Only the changed ones are sent, so another tab's changes to the others are kept. */
export class DetailsSaver extends AutoSaver<Details> {
  /** What needs no saving. A detail whose save got no answer is missing, because it may or may not be saved. */
  private kept: Partial<Details>;
  savedName: string;

  constructor(private projectId: string, opened: Details, /** Keep the film as it is before a detail that a first draft is made from changes. */ private keepFilm: () => Promise<void>) {
    super(opened, false);
    this.kept = opened;
    this.savedName = opened.name;
  }

  private changes(): Partial<Details> {
    const latest: Details = { ...this.latest, name: this.latest.name.trim() };
    return Object.fromEntries(Object.entries(latest).filter(([detail, value]) => this.kept[detail as keyof Details] !== value));
  }

  protected hasChanges() { return Object.keys(this.changes()).length > 0; }

  protected async send() {
    const changes = this.changes();
    if (changes.name === "") throw new Error("A project needs a name.");
    if (changes.brief !== undefined || changes.target_duration !== undefined) await this.keepFilm();
    try {
      await sendToSave("/api/projects/" + this.projectId, "PATCH", changes);
      this.kept = { ...this.kept, ...changes };
      this.savedName = changes.name ?? this.savedName;
    } catch (error) {
      if (error instanceof SaveError && error.reason === "unanswered") {
        this.kept = Object.fromEntries(Object.entries(this.kept).filter(([detail]) => !(detail in changes)));
      }
      throw error;
    }
  }
}
