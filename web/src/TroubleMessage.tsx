import { useState } from "react";
import { AlertCircle, Copy } from "lucide-react";
import { isSmallMac, type AiHelper, type Trouble } from "./aiHelper";

const DOWNLOAD = "ollama.com/download";

/** A message, with a link where it names the page to download Ollama from. */
export function MessageText({ children }: { children: string }) {
  const [before, ...after] = children.split(DOWNLOAD);
  if (!after.length) return <>{before}</>;
  return <>{before}<a href={"https://" + DOWNLOAD} target="_blank" rel="noreferrer">{DOWNLOAD}</a>{after.join(DOWNLOAD)}</>;
}

/** The technical error, for people who want to look it up or send it to someone. */
export function ErrorDetails({ lines }: { lines: string[] }) {
  const [copied, setCopied] = useState<"yes" | "no" | null>(null);
  if (!lines.length) return null;
  const copy = () => navigator.clipboard.writeText(lines.join("\n")).then(() => setCopied("yes"), () => setCopied("no"));
  return <details className="error-details"><summary>Show details</summary>
    <div>{lines.map(line => <p key={line}>{line}</p>)}</div>
    <button type="button" className="secondary-button" onClick={copy}><Copy size={12}/> Copy details</button>
    <span role="status">{copied === "yes" ? "Copied" : copied === "no" ? "Could not copy. Select the text instead." : ""}</span>
  </details>;
}

/** Says what is wrong where it happened, and stays there until that is fixed. */
export function TroubleMessage({ about, trouble, onDismiss }: { /** Names what the message is about. */ about: string; trouble: Trouble; /** Missing when it goes by itself. */ onDismiss?: () => void }) {
  return <section className="trouble-message panel" role="status" aria-label={about}><AlertCircle size={18}/>
    <div><p><MessageText>{trouble.message}</MessageText></p>
      <ErrorDetails lines={trouble.details ? [trouble.details] : []}/></div>
    {onDismiss && <button className="secondary-button" onClick={onDismiss}>OK</button>}
  </section>;
}

const WARNED = "warned-about-small-mac";
const SMALL_MAC: Trouble = { message: "This Mac has less than 16 GB of memory. The AI helper may be slow, or run out of memory. You can still use it.", details: null };

/** What to know about the AI helper before a long upload. Nothing while it works. */
export function AiHelperMessage({ helper: { problem, warning } }: { helper: AiHelper }) {
  const [warned, setWarned] = useState(() => !isSmallMac(navigator) || localStorage.getItem(WARNED) !== null);
  const trouble = problem ?? warning;
  if (trouble) return <TroubleMessage about="AI helper" trouble={trouble}/>;
  if (warned) return null;
  return <TroubleMessage about="AI helper" trouble={SMALL_MAC} onDismiss={() => { localStorage.setItem(WARNED, "yes"); setWarned(true); }}/>;
}
