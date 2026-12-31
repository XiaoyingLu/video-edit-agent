import type { ReactNode } from "react";
import { Clapperboard, Pencil } from "lucide-react";
import type { Trouble } from "./aiHelper";
import { TroubleMessage } from "./TroubleMessage";
import { formatMoment, type Shot } from "./edits";
import { shapes, type Shape } from "./editSaver";
import type { Film } from "./film";

/** Chosen for each export. They aren't part of the film. */
export type ExportSettings = { resolution: string; frameRate: number };

/** The parts of the film that the summary can lead to. */
export type FilmPart = "length" | "clips" | "left out" | "shape";

type Props = {
  name: string;
  /** The live preview of the whole film. */
  preview: ReactNode;
  film: Film;
  shots: Shot[];
  shape: Shape;
  onShape: (shape: Shape) => void;
  /** Go to where a part of the film is changed. */
  onChangePart: (part: FilmPart) => void;
  settings: ExportSettings;
  onSettings: (settings: ExportSettings) => void;
  /** An export has been asked for, but isn't in the list yet. */
  starting: boolean;
  /** The video may not fit on the disk. It can be exported anyway. */
  littleSpace: Trouble | null;
  onExport: () => void;
  /** The videos made so far. */
  videos: ReactNode;
};

/** The whole film and what is in it, then the choices for this export. */
export function ExportPage({ name, preview, film, shots, shape, onShape, onChangePart, settings, onSettings, starting, littleSpace, onExport, videos }: Props) {
  const clips = film.stretches.reduce((count, stretch) => count + stretch.clips.length, 0);
  const leftOut = shots.filter(shot => !shot.selected).length;
  const parts: { part: FilmPart; label: string; value: string | number; change: string }[] = [
    { part: "length", label: "Length", value: formatMoment(film.seconds), change: "Change the length" },
    { part: "clips", label: "Clips", value: clips || "None", change: "Change the Clips" },
    { part: "left out", label: "Left out", value: leftOut || "None", change: "Change the Clips left out" },
    { part: "shape", label: "Shape", value: shape, change: "Change the shape" },
  ];

  return <div className="export-layout">
    <section className="export-preview">
      {preview}
      <div className="export-meta"><h2>{name}</h2><p>{clips ? "Play your whole film before you export it." : "Your film preview will appear here once Clips are ready."}</p></div>
    </section>
    <div className="export-side">
      <section className="export-settings" aria-labelledby="film-summary">
        <h2 id="film-summary">What's in your film</h2>
        <ul className="film-summary">{parts.map(({ part, label, value, change }) => <li key={part}>
          <span>{label}</span><b>{value}</b>
          <button className="secondary-button" aria-label={change} onClick={() => onChangePart(part)}><Pencil size={13}/> Change</button>
        </li>)}</ul>
      </section>
      <section className="export-settings" aria-labelledby="export-settings">
        <h2 id="export-settings">Export settings</h2>
        <label className="field-label" htmlFor="export-shape">SHAPE</label>
        <select id="export-shape" className="text-input" value={shape} onChange={event => onShape(event.target.value as Shape)}>{shapes.map(name => <option key={name}>{name}</option>)}</select>
        <label className="field-label" htmlFor="export-resolution">RESOLUTION</label>
        <select id="export-resolution" className="text-input" value={settings.resolution} onChange={event => onSettings({ ...settings, resolution: event.target.value })}>
          <option value="1080p">1080p · Full HD</option><option value="4k">4K · Ultra HD</option><option value="720p">720p · HD</option>
        </select>
        <label className="field-label" htmlFor="export-frame-rate">FRAME RATE</label>
        <select id="export-frame-rate" className="text-input" value={settings.frameRate} onChange={event => onSettings({ ...settings, frameRate: Number(event.target.value) })}>
          <option value={24}>24 fps · Cinematic</option><option value={30}>30 fps · Standard</option><option value={60}>60 fps · Smooth</option>
        </select>
        {littleSpace && <TroubleMessage about="Disk space" trouble={littleSpace}/>}
        <button className="primary-button export-button" disabled={!clips || starting} onClick={onExport}><Clapperboard size={16}/> {starting ? "Starting..." : "Export video"}</button>
        <small className="export-note">The video shows your film as it is now. Meanwhile you can keep editing or close this tab.</small>
      </section>
      {videos}
    </div>
  </div>;
}
