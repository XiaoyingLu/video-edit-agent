import type { ReactNode } from "react";
import { AlertCircle, ArrowRight, CirclePause, Film, Play, RefreshCw, Square, WandSparkles } from "lucide-react";
import type { Trouble } from "./aiHelper";
import { ErrorDetails, MessageText } from "./TroubleMessage";
import { percentDone, progressLine, timeLeft, type Progress } from "./progress";

/** A video that the analysis couldn't read. */
export type FailedVideo = { path: string; reason: string; detail: string };

type Props = {
  status: string;
  /** Why the analysis failed or is paused. */
  error: Trouble | null;
  /** Offers the AI models that a paused analysis may wait for. */
  models: ReactNode;
  /** What the last finished analysis found. */
  scenes: any[];
  failedVideos: FailedVideo[];
  progress: Progress;
  /** Whether the page shows a film. Otherwise this takes the film's place. */
  hasFilm: boolean;
  hasMedia: boolean;
  /** Starting or stopping has been asked for, but hasn't happened yet. */
  starting: boolean;
  onRetry: () => void;
  onStop: () => void;
  onAddFootage: () => void;
};

/** How the analysis of the footage is going, or what is needed before there is a film. */
export function AnalysisStatus({ status, error, models, scenes, failedVideos, progress, hasFilm, hasMedia, starting, onRetry, onStop, onAddFootage }: Props) {
  if (["queued", "running", "paused", "stopped"].includes(status)) return <AnalysisProgress compact={hasFilm && status !== "paused"} status={status} trouble={status === "paused" ? error : null} models={status === "paused" && models} progress={progress} starting={starting} onStop={onStop} onContinue={onRetry}/>;
  const failed = status === "failed";
  const undescribed = scenes.filter(scene => scene.problem);
  if (status === "completed" && (undescribed.length || failedVideos.length)) return <Unfinished undescribed={undescribed} failedVideos={failedVideos} starting={starting} onRetry={onRetry}/>;
  const retry = failed && <button className="secondary-button" disabled={!hasMedia || starting} onClick={onRetry}><WandSparkles size={15}/>{starting ? "Starting..." : "Retry analysis"}</button>;
  const reason = error && <><p><MessageText>{error.message}</MessageText></p><ErrorDetails lines={error.details ? [error.details] : []}/></>;
  if (hasFilm) return failed ? <section className="analysis-card panel">
    <div className="analysis-card-heading"><AlertCircle size={20}/><div><h2>Analysis needs another try</h2><p>The last analysis did not finish. Your film is safe, and you can keep working on it.</p>{reason}</div>{retry}</div>
  </section> : null;
  return <section className="empty-film panel">
    <div className="upload-icon"><Film size={21}/></div>
    <h2>{failed ? "Analysis needs another try" : hasMedia ? "Your footage is ready to analyze" : "This project has no footage"}</h2>
    <p>{failed ? "The analysis did not finish. What is finished is kept." : hasMedia ? "Analyze your videos to turn them into a first draft." : "Add your videos in Create. Your original files stay untouched."}</p>
    {failed && reason}
    {retry}
    {!hasMedia && <button className="primary-button" onClick={onAddFootage}>Add your footage <ArrowRight size={16}/></button>}
  </section>;
}

/** What a finished analysis could not do. The rest of the footage works. */
function Unfinished({ undescribed, failedVideos, starting, onRetry }: { undescribed: any[]; failedVideos: FailedVideo[]; starting: boolean; onRetry: () => void }) {
  const one = undescribed.length === 1;
  const details = [...failedVideos.map(video => video.detail), ...undescribed.map(scene => scene.problem)].filter(Boolean);
  return <section className="analysis-card panel" aria-label="Footage that needs another try">
    <div className="analysis-card-heading"><AlertCircle size={20}/><div>
      <h2>Some footage needs another try</h2>
      {failedVideos.map(video => <p key={video.path}><b>{video.path.split("/").at(-1)}</b> could not be read. {video.reason}</p>)}
      {undescribed.length > 0 && <p>{undescribed.length} {one ? "Scene has" : "Scenes have"} no description. The AI's stories leave {one ? "it" : "them"} out, but you can still use {one ? "it" : "them"}.</p>}
      <p>The rest of your footage is ready.</p>
      <ErrorDetails lines={[...new Set(details)]}/>
    </div><button className="secondary-button" disabled={starting} onClick={onRetry}><RefreshCw size={14}/>{starting ? "Starting..." : "Try again"}</button></div>
  </section>;
}

/** How far the analysis is, with the button that stops or continues it. */
function AnalysisProgress({ compact, status, trouble, models, progress, starting, onStop, onContinue }: { /** Leaves the room to the film. */ compact: boolean; status: string; /** What it waits for. */ trouble: Trouble | null; models: ReactNode; progress: Progress; starting: boolean; onStop: () => void; onContinue: () => void }) {
  const stopped = status === "stopped";
  const paused = status === "paused";
  const { completed_scenes: done, total_scenes: total } = progress;
  const found = typeof total === "number" && total > 0 ? `${total === 1 ? "1 Scene" : total + " Scenes"} found, ${done ? done : "none"} described. ` : "";
  const line = progressLine(status, progress);
  const percent = percentDone(progress);
  return <section className={"analysis-card panel" + (compact ? " analysis-compact" : "") + (paused ? " analysis-paused" : "")} aria-label="Analyzing your footage">
    <div className="analysis-card-heading">
      {stopped || paused || progress.event === "waiting" ? <CirclePause size={22}/> : <div className="analysis-spinner"/>}
      <div><h2 aria-live="polite">{line}</h2><p>{paused ? found + "This continues by itself." : stopped ? "What is finished is kept. Continue whenever you like." : progress.event === "waiting" ? (progress.waits_for_export ? "Your video is ready sooner this way. This continues by itself." : "The computer is working on something else first. This continues by itself.") : timeLeft(progress) || "Making sense of your footage"}</p>
        {trouble && <><p><MessageText>{trouble.message}</MessageText></p><ErrorDetails lines={trouble.details ? [trouble.details] : []}/></>}</div>
      <button className="secondary-button" disabled={starting} onClick={stopped ? onContinue : onStop}>{stopped ? <Play size={14}/> : <Square size={13}/>}{stopped ? "Continue" : "Stop"}</button>
    </div>
    <div className={"analysis-meter" + (percent === null && !stopped && !paused ? " analysis-meter-unknown" : "")} role="progressbar" aria-label="Analysis" aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent ?? undefined} aria-valuetext={line}><i style={percent === null ? undefined : { width: percent + "%" }}/></div>
    {models}
    {!stopped && !paused && <p className="analysis-reassurance">You can close this tab. Keep your computer awake, and Docker and Ollama open.</p>}
  </section>;
}
