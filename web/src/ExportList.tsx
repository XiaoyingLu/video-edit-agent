import { AlertCircle, ArrowRight, CirclePause, Download, Film, RefreshCw, X } from "lucide-react";
import { ErrorDetails } from "./TroubleMessage";
import { exportLine, isActive, videoUrl, type FilmExport } from "./exports";

type Props = {
  projectId: string;
  /** Newest first. */
  exports: FilmExport[];
  /** Where a Clip is in the film now, counted from 1, or 0 if it isn't there any more. */
  placeOf: (clipId: string) => number;
  onGoToClip: (clipId: string) => void;
  onCancel: (exportId: string) => void;
  /** Export the film as it is now, with the choices of an earlier export. Missing if that isn't possible now. */
  onTryAgain?: (item: FilmExport) => void;
};

/** The videos made of this film, and those still being made. */
export function ExportList({ projectId, exports, placeOf, onGoToClip, onCancel, onTryAgain }: Props) {
  if (!exports.length) return null;
  return <section className="export-settings" aria-labelledby="export-list">
    <h2 id="export-list">Your videos</h2>
    <ul className="export-list">{exports.map(item => {
      const date = new Date(item.created_at).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
      const place = item.clip_id ? placeOf(item.clip_id) : 0;
      const percent = Math.floor((item.share_done ?? 0) * 100);
      return <li key={item.id}>
        <div className="export-row">
          {item.status === "waiting" ? <CirclePause size={17}/> : item.status === "running" ? <div className="analysis-spinner"/> : item.status === "completed" ? <Film size={17}/> : <AlertCircle size={17}/>}
          <div><b>{date}</b><small>{item.resolution === "4k" ? "4K" : item.resolution} · {item.frame_rate} fps</small></div>
          {isActive(item) && <button className="secondary-button" onClick={() => onCancel(item.id)}><X size={13}/> Cancel</button>}
          {item.status === "completed" && <a className="secondary-button" href={videoUrl(projectId, item.id)} download><Download size={13}/> Download</a>}
          {(item.status === "failed" || item.status === "cancelled") && <button className="secondary-button" disabled={!onTryAgain} onClick={() => onTryAgain?.(item)}><RefreshCw size={13}/> Try again</button>}
        </div>
        {isActive(item) && <p>{exportLine(item)}</p>}
        {item.status === "running" && <div className="analysis-meter" role="progressbar" aria-label="Export" aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent}><i style={{ width: percent + "%" }}/></div>}
        {item.status === "cancelled" && <p>Cancelled. Your film hasn't changed.</p>}
        {item.status === "failed" && <>
          <p>{item.error} Your film hasn't changed.</p>
          {item.clip_id && place > 0 && <button className="secondary-button export-clip" onClick={() => onGoToClip(item.clip_id!)}>Go to Clip {place} <ArrowRight size={12}/></button>}
          {item.details && <ErrorDetails lines={[item.details]}/>}
        </>}
      </li>;
    })}</ul>
  </section>;
}
