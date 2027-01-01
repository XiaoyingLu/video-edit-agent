import { useEffect, useRef, useState } from "react";
import { ArrowRight, Clock3, Plus, Star, WandSparkles } from "lucide-react";
import type { Details } from "./detailsSaver";
import type { Trouble } from "./aiHelper";
import { TroubleMessage } from "./TroubleMessage";
import { shapes, type Shape } from "./editSaver";

/** The same list as VIDEO_EXTENSIONS in web_api.py. */
const isVideo = (file: File) => /\.(mp4|mov|m4v|mkv|avi|webm)$/i.test(file.name);

type Props = {
  details: Details;
  onChange: (changes: Partial<Details>) => void;
  shape: Shape;
  onShape: (shape: Shape) => void;
  /** Whether a project is open. Otherwise this page makes a new one. */
  open: boolean;
  hasMedia: boolean;
  files: File[];
  onFiles: (files: File[]) => void;
  /** The videos don't fit on the disk. */
  noSpace: Trouble | null;
  onProblem: (message: string) => void;
  /** The project is being made, or its footage is being added. */
  busy: boolean;
  onCreate: () => void;
  onAddFootage: () => void;
  onContinue: () => void;
};

/** A new project's details and footage, or the open project's details. */
export function CreatePage({ details, onChange, shape, onShape, open, hasMedia, files, onFiles, noSpace, onProblem, busy, onCreate, onAddFootage, onContinue }: Props) {
  const fileInput = useRef<HTMLInputElement>(null);
  const [dropping, setDropping] = useState(false);
  const takesFiles = !hasMedia && !busy;
  // For the moment it takes to make the project. After that, changes save by themselves.
  const locked = busy && !open;

  const choose = (chosen: File[], keep: File[]) => {
    const videos = chosen.filter(isVideo);
    const others = chosen.filter(file => !isVideo(file));
    const isKept = (file: File) => keep.some(item => item.name === file.name && item.size === file.size && item.lastModified === file.lastModified);
    if (videos.length) onFiles([...keep, ...videos.filter(file => !isKept(file))]);
    if (others.length) onProblem("Only videos can be added. Left out: " + others.map(file => file.name).join(", "));
  };

  useEffect(() => {
    // Files can be dropped anywhere. Without this, the browser would leave the editor to show them.
    const over = (event: DragEvent) => {
      if (!event.dataTransfer?.types.includes("Files")) return;
      event.preventDefault();
      event.dataTransfer.dropEffect = takesFiles ? "copy" : "none";
      setDropping(takesFiles);
    };
    const leave = (event: DragEvent) => { if (!event.relatedTarget) setDropping(false); };
    const drop = (event: DragEvent) => {
      if (!event.dataTransfer?.types.includes("Files")) return;
      event.preventDefault();
      setDropping(false);
      if (takesFiles) choose(Array.from(event.dataTransfer.files), files);
    };
    window.addEventListener("dragover", over);
    window.addEventListener("dragleave", leave);
    window.addEventListener("drop", drop);
    return () => {
      window.removeEventListener("dragover", over);
      window.removeEventListener("dragleave", leave);
      window.removeEventListener("drop", drop);
    };
  });

  return <section className="create-layout">
    <div className="panel create-panel">
      <div className="panel-heading"><div><h2>{open ? "About this project" : "Let's make something memorable"}</h2><p>{open ? "A new description or length doesn't change the film you have." : "A few details help the AI understand your vision."}</p></div></div>
      <label className="field-label" htmlFor="project-name">PROJECT NAME</label>
      <input id="project-name" className="text-input" placeholder="A weekend in the mountains" maxLength={100} disabled={locked} value={details.name} onChange={event => onChange({ name: event.target.value })}/>
      <label className="field-label" htmlFor="project-brief">WHAT'S THE STORY? (OPTIONAL)</label>
      <textarea id="project-brief" className="brief-input" placeholder="A relaxed, cinematic travel film with a sense of discovery. Let the landscapes breathe, with a few energetic moments." maxLength={5000} disabled={locked} value={details.brief} onChange={event => onChange({ brief: event.target.value })}/>
      <div className="two-fields">
        <div><label className="field-label" htmlFor="project-length">TARGET LENGTH</label>
          <select id="project-length" className="text-input" disabled={locked} value={details.target_duration} onChange={event => onChange({ target_duration: event.target.value })}>
            <option>30–60 seconds</option><option>60–90 seconds</option><option>2–3 minutes</option><option>5+ minutes</option>
          </select></div>
        <div><label className="field-label" htmlFor="project-shape">SHAPE</label>
          <select id="project-shape" className="text-input" disabled={locked} value={shape} onChange={event => onShape(event.target.value as Shape)}>{shapes.map(name => <option key={name}>{name}</option>)}</select></div>
      </div>
      {!hasMedia && <div className={"dropzone" + (dropping ? " dropping" : "")}>
        <div className="upload-icon"><Plus size={20}/></div>
        <div><b>{files.length ? files.length + " video file(s) selected" : "Add your footage"}</b>
          <p>Drop videos anywhere on this page, or <button type="button" disabled={busy} onClick={() => fileInput.current?.click()}>Browse files</button></p>
          <small>MP4, MOV, M4V, MKV, AVI, WEBM · Up to 20 GB per file</small>
          {files.length > 0 && <small>{files.map(file => file.name).join(", ")}</small>}</div>
        {open && files.length > 0 && <button className="secondary-button" disabled={busy || !!noSpace} onClick={onAddFootage}><Plus size={14}/> Add footage</button>}
        <input ref={fileInput} type="file" accept="video/*,.m4v,.mkv" multiple hidden onChange={event => {
          choose(Array.from(event.target.files ?? []), []);
          event.target.value = "";  // So the same videos can be chosen again.
        }}/>
      </div>}
      {noSpace && <TroubleMessage about="Disk space" trouble={noSpace}/>}
      <div className="panel-footer"><span className="muted"><Clock3 size={14}/> {open ? "Changes save by themselves" : "You can change all of this later"}</span>
        {open
          ? <button className="primary-button" disabled={busy} onClick={onContinue}>{busy ? "Adding footage…" : "Continue to edit"} <ArrowRight size={16}/></button>
          : <button className="primary-button" disabled={busy || !!noSpace || !details.name.trim()} onClick={onCreate}>{busy ? "Creating…" : "Create project"} <ArrowRight size={16}/></button>}
      </div>
    </div>
    <aside className="inspiration-card"><div className="inspiration-content"><span className="pill"><WandSparkles size={12}/> YOUR CREATIVE ASSISTANT</span><h3>Good stories start with a feeling.</h3><p>Describe the atmosphere, not every detail. The AI will find the moments that fit.</p><div className="tip"><Star size={15}/><span><b>A little tip</b> Mention a mood, a place, or a moment you don't want to miss.</span></div></div></aside>
  </section>;
}
