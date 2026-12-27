import { AlertCircle, ArrowRight, Check, Film, WandSparkles } from "lucide-react";

const phaseOf = (event: string) => {
  if (event === "waiting") return { title: "Waiting for its turn", detail: "The computer is working on something else first. This continues by itself.", stage: 0 };
  if (event === "queued" || event === "starting") return { title: "Getting analysis ready", detail: "Preparing your footage and vision model.", stage: 0 };
  if (event.startsWith("scene_detection")) return { title: "Finding scene boundaries", detail: "Scanning the video for meaningful cuts and changes. This step can take a while on long footage.", stage: 0 };
  if (event === "frame_workload_ready" || event === "scene_started") return { title: "Extracting key frames", detail: "Selecting representative moments from each detected scene.", stage: 1 };
  if (event === "frame_extraction_completed") return { title: "Key frames extracted", detail: "Representative frames are ready for the vision model to describe.", stage: 2 };
  if (event.startsWith("frame_")) return { title: "Understanding what happens", detail: "The vision model is describing each representative frame.", stage: 2 };
  if (event.startsWith("temporal_analysis")) return { title: "Understanding scene movement", detail: "Comparing frames to understand motion and continuity.", stage: 3 };
  if (event === "scene_completed") return { title: "Scene analysis completed", detail: "This scene is finished. Moving on to the next one.", stage: 3 };
  if (event === "completed") return { title: "Analysis completed", detail: "Your footage has been analyzed.", stage: 4 };
  if (event === "failed") return { title: "Analysis needs attention", detail: "The analysis stopped before it could finish.", stage: 0 };
  return { title: "Analyzing footage", detail: "Working through your video.", stage: 0 };
};

const steps = ["Detect scene boundaries", "Extract representative frames", "Describe frames with AI", "Understand movement and continuity", "Get your film ready"];

type Props = {
  status: string;
  progress: Record<string, unknown>;
  /** Whether the page shows a film. Otherwise this takes the film's place. */
  hasFilm: boolean;
  hasMedia: boolean;
  /** A retry has been asked for, but hasn't started yet. */
  starting: boolean;
  onRetry: () => void;
  onAddFootage: () => void;
};

/** How the analysis of the footage is going, or what is needed before there is a film. */
export function AnalysisStatus({ status, progress, hasFilm, hasMedia, starting, onRetry, onAddFootage }: Props) {
  if (status === "queued" || status === "running") return <AnalysisProgress queued={status === "queued"} progress={progress}/>;
  const failed = status === "failed";
  const retry = failed && <button className="secondary-button" disabled={!hasMedia || starting} onClick={onRetry}><WandSparkles size={15}/>{starting ? "Starting..." : "Retry analysis"}</button>;
  if (hasFilm) return failed ? <section className="analysis-card panel">
    <div className="analysis-card-heading"><AlertCircle size={20}/><div><h2>Analysis needs another try</h2><p>The last analysis did not finish. Your film is safe, and you can keep working on it. Check that the vision model is available, then retry.</p></div>{retry}</div>
  </section> : null;
  return <section className="empty-film panel">
    <div className="upload-icon"><Film size={21}/></div>
    <h2>{failed ? "Analysis needs another try" : hasMedia ? "Your footage is ready to analyze" : "This project has no footage"}</h2>
    <p>{failed ? "The analysis did not finish. Check that the vision model is available, then retry." : hasMedia ? "Analyze your videos to turn them into a first draft." : "Add your videos in Create. Your original files stay untouched."}</p>
    {retry}
    {!hasMedia && <button className="primary-button" onClick={onAddFootage}>Add your footage <ArrowRight size={16}/></button>}
  </section>;
}

function AnalysisProgress({ queued, progress }: { queued: boolean; progress: Record<string, unknown> }) {
  const event = String(progress.event ?? "starting");
  const phase = phaseOf(event);
  const numberOf = (name: string) => typeof progress[name] === "number" ? progress[name] as number : 0;
  const total = numberOf("total_frames");
  const scanning = event === "scene_detection_progress" && total > 0;
  const done = numberOf(scanning ? "frames_processed" : "completed_frames");
  const percent = total > 0 ? Math.min(100, Math.round(done / total * 100)) : null;
  const label = scanning ? done.toLocaleString() + " of " + total.toLocaleString() + " frames scanned"
    : event === "waiting" ? "Nothing is lost while it waits" : percent === null ? "Preparing workload…" : done + " of " + total + " frames analyzed";
  const remaining = numberOf("estimated_remaining_seconds");

  return <section className="analysis-card panel" aria-live="polite">
    <div className="analysis-card-heading"><div className="analysis-spinner"/><div><span className="analysis-kicker">{queued ? "QUEUED" : "ANALYSIS IN PROGRESS"}</span><h2>{phase.title}</h2><p>{phase.detail}</p></div></div>
    <div className="analysis-meter">
      {percent === null ? <div className="analysis-meter-indeterminate"><i/></div> : <div className="analysis-meter-track"><i style={{ width: percent + "%" }}/></div>}
      <div className="analysis-meter-label"><span>{label}</span><b>{event === "waiting" ? "Waiting" : percent === null ? "In progress" : percent + "%"}</b></div>
    </div>
    <div className="analysis-steps">{steps.map((name, index) => {
      const state = index < phase.stage ? "done" : index === phase.stage ? "active" : "";
      return <div key={name} className={"analysis-step " + state}><span className="analysis-step-icon">{state === "done" ? <Check size={12}/> : state === "active" ? <span className="analysis-step-dot"/> : index + 1}</span><span>{name}</span></div>;
    })}</div>
    {Boolean(progress.video_path || progress.scene_index || progress.frame_index) && <div className="analysis-current">
      {typeof progress.video_path === "string" && <span><b>Video</b> {progress.video_path}</span>}
      {typeof progress.scene_index === "number" && <span><b>Scene</b> {progress.scene_index}{typeof progress.scene_count === "number" ? " of " + progress.scene_count : ""}</span>}
      {typeof progress.frame_index === "number" && <span><b>Frame</b> {progress.frame_index}{typeof progress.frame_count === "number" ? " of " + progress.frame_count : ""}</span>}
    </div>}
    {remaining > 0 && <p className="analysis-eta">Estimated time remaining: about {Math.max(1, Math.ceil(remaining / 60))} min</p>}
    <p className="analysis-reassurance">You can close this tab. Keep your computer awake, and Docker and Ollama open. If the computer sleeps or the editor restarts, the analysis continues by itself.</p>
  </section>;
}
