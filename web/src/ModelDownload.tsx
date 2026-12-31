import { useCallback, useEffect, useRef, useState } from "react";
import { Download, RefreshCw, Square } from "lucide-react";
import { downloadLine, downloadPercent, isGoingOn, offerTitle, type AiModels, type OfferName } from "./aiModels";
import { sendToSave } from "./autoSaver";
import { ErrorDetails, MessageText } from "./TroubleMessage";

const CHECK_MS = 15_000;
const RECHECK_MS = 1_000;
const NONE: AiModels = { needed: null, better_director: null };

/** Keep up with the AI models while the page shows them, and download them. */
export function useAiModels(open: boolean, /** Look again when this changes. */ reason: unknown) {
  const [models, setModels] = useState<AiModels>(NONE);
  // An answer from before a click must not replace the one to the click.
  const asked = useRef(0);
  const busy = isGoingOn(models.needed) || isGoingOn(models.better_director);

  const load = useCallback(async () => {
    const mine = ++asked.current;
    try {
      const response = await fetch("/api/ai-models");
      if (response.ok) {
        const next: AiModels = await response.json();
        if (mine === asked.current) setModels(next);
      }
    } catch { /* The next look is soon. */ }
  }, []);

  useEffect(() => {
    if (!open) return;
    void load();
    const timer = window.setInterval(load, busy ? RECHECK_MS : CHECK_MS);
    return () => window.clearInterval(timer);
  }, [open, busy, reason, load]);

  /** Start or stop a download. Throws if the server refuses. */
  const ask = async (offer: OfferName, what: "download" | "stop") => {
    asked.current++;
    try {
      const next = await sendToSave("/api/ai-models/" + offer + "/" + what, "POST", {});
      asked.current++;
      setModels(next);
    } catch (error) {
      await load();  // It says why, if the server got that far.
      throw error;
    }
  };

  return { models, ask };
}

type Props = {
  name: OfferName;
  models: AiModels;
  onAsk: (offer: OfferName, what: "download" | "stop") => Promise<void>;
  /** It stands alone, instead of inside something that says why it is needed. */
  panel?: boolean;
};

const WHY: Record<OfferName, string> = {
  needed: "The AI needs them to describe your footage and find its story. They are downloaded once and stay on this computer.",
  better_director: "Optional. It writes better stories and follows your notes. It can be slow on a computer with 16 GB of memory.",
};

/** Offers AI models with their size, and shows how far their download is. */
export function ModelDownload({ name, models, onAsk, panel = false }: Props) {
  const [asking, setAsking] = useState(false);
  const [refusal, setRefusal] = useState<string | null>(null);
  const offer = models[name];
  if (!offer) return null;

  const ask = async (what: "download" | "stop") => {
    setAsking(true);
    setRefusal(null);
    await onAsk(name, what).catch(error => setRefusal((error as Error).message));
    setAsking(false);
  };
  const { status, problem } = offer;
  const going = isGoingOn(offer);
  const percent = downloadPercent(offer);
  const line = downloadLine(offer);
  const title = offerTitle(name, offer);
  const message = problem?.message ?? refusal;

  return <section className={"model-download" + (panel ? " panel" : "")} aria-label={name === "needed" ? "AI models" : "Better AI director"}>
    <div className="model-download-heading">
      <div><h3>{title}</h3>
        {(going || !message) && <p>{going ? (status === "waiting" ? "Waiting to continue. " : "") + line + ". You can close this tab." : WHY[name]}</p>}
        {message && <p role="alert"><MessageText>{message}</MessageText></p>}
        <ErrorDetails lines={problem?.details ? [problem.details] : []}/></div>
      <button className={name === "needed" && !going ? "primary-button" : "secondary-button"} disabled={asking} onClick={() => ask(going ? "stop" : "download")}>
        {going ? <><Square size={13}/> Stop</> : status === "failed" ? <><RefreshCw size={14}/> Try again</> : <><Download size={14}/> Download</>}</button>
    </div>
    {going && <div className={"analysis-meter" + (percent === null ? " analysis-meter-unknown" : "")} role="progressbar" aria-label={"Download of " + title} aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent ?? undefined} aria-valuetext={line}><i style={percent === null ? undefined : { width: percent + "%" }}/></div>}
  </section>;
}
