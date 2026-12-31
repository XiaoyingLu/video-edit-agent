import type { Trouble } from "./aiHelper";

/** AI models that can be downloaded together, and how far that is. */
export type ModelOffer = {
  models: string[];
  /** Null when nobody could tell. */
  total_bytes: number | null;
  completed_bytes: number;
  /** "waiting" is for Ollama, and goes on by itself. */
  status: "missing" | "downloading" | "waiting" | "failed";
  problem: Trouble | null;
};

export type OfferName = "needed" | "better_director";

/** Null when there is nothing to download. */
export type AiModels = Record<OfferName, ModelOffer | null>;

/** Bytes as people know them from their disk, such as "4.2 GB". */
export const gigabytes = (bytes: number) => (bytes / 1e9).toFixed(1) + " GB";

export const isGoingOn = (offer: ModelOffer | null) => offer?.status === "downloading" || offer?.status === "waiting";

/** What to download, with its size if it is known. */
export const offerTitle = (name: OfferName, { total_bytes: total }: ModelOffer) =>
  (name === "needed" ? "AI models" : "Better AI director") + (total ? ", " + gigabytes(total) : "");

/** How far a download is. It never claims to be done, because the models are checked at the end. */
export const downloadLine = ({ total_bytes: total, completed_bytes: done }: ModelOffer) =>
  !total ? gigabytes(done) + " downloaded" : done >= total ? "Checking the download" : gigabytes(done) + " of " + gigabytes(total);

export const downloadPercent = ({ total_bytes: total, completed_bytes: done }: ModelOffer) =>
  total ? Math.min(99, Math.floor(100 * done / total)) : null;
