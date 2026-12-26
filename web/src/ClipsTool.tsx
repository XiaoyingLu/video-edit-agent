import { useEffect, useRef, type RefObject } from "react";
import { Scissors, Trash2, Undo2 } from "lucide-react";
import { MoveButtons } from "./ClipStrip";
import { filmShots, transitions, trimLimits, type Shot } from "./edits";
import { TrimFields } from "./TrimFields";

type Props = {
  panel: RefObject<HTMLElement>;
  shots: Shot[];
  scenes: any[];
  /** The Clip that is open. It is always in the film. */
  open?: Shot;
  onSelect: (id: number) => void;
  onTrim: (start: number, end: number) => void;
  onTransition: (transition: string) => void;
  onMove: (delta: -1 | 1) => void;
  onSplit: () => void;
  onLeaveOut: () => void;
  onPutBack: (id: number) => void;
};

const picture = (shot: Shot) => <span className="clip-picture" style={{ backgroundImage: `url(${shot.image})` }}/>;

/** Every Clip in the film, with the selected one open to change, and those left out below. */
export function ClipsTool({ panel, shots, scenes, open, onSelect, onTrim, onTransition, onMove, onSplit, onLeaveOut, onPutBack }: Props) {
  const inFilm = filmShots(shots);
  const leftOut = shots.filter(shot => !shot.selected);
  const index = inFilm.findIndex(shot => shot.id === open?.id);
  const openRow = useRef<HTMLLIElement>(null);
  // Bring the open Clip into view by scrolling the panel only, so that the page stays still.
  useEffect(() => {
    const row = openRow.current?.getBoundingClientRect();
    const view = panel.current?.getBoundingClientRect();
    if (!row || !view) return;
    if (row.top < view.top || row.height > view.height) panel.current!.scrollTop += row.top - view.top;
    else if (row.bottom > view.bottom) panel.current!.scrollTop += row.bottom - view.bottom;
  }, [open?.id, index]);

  const settings = (shot: Shot) => {
    const first = index === 0;
    return <div className="clip-settings">
      <TrimFields key={shot.id} shot={shot} limits={trimLimits(scenes, shot)} onTrim={onTrim}/>
      <label>Transition into this Clip
        <select className="text-input" disabled={first} value={first ? "Cut" : shot.transition} onChange={event => onTransition(event.target.value)}>{transitions.map(name => <option key={name}>{name}</option>)}</select>
      </label>
      {first && <p>The first Clip always enters with a Cut.{shot.transition !== "Cut" && ` “${shot.transition}” is kept in case you move it.`}</p>}
      <div className="clip-actions">
        <MoveButtons index={index} count={inFilm.length} onMove={onMove}/>
        <button className="secondary-button" onClick={onSplit}><Scissors size={14}/> Split at midpoint</button>
        <button className="secondary-button" onClick={onLeaveOut}><Trash2 size={14}/> Leave out</button>
      </div>
    </div>;
  };

  return <section className="tool-panel panel" aria-label="Clips" ref={panel}>
    <h2>Clips</h2>
    {inFilm.length === 0 && <p>No Clips are in the film. Put one back to start again.</p>}
    <ol className="clip-list" aria-label="In the film">{inFilm.map((shot, place) => {
      const isOpen = shot.id === open?.id;
      return <li key={shot.id} className={isOpen ? "open" : ""} ref={isOpen ? openRow : undefined}>
        <button className="clip-row" data-clip={shot.id} aria-expanded={isOpen} onClick={() => onSelect(shot.id)}>
          {picture(shot)}<span><small>Clip {place + 1} · {shot.duration.toFixed(1)} sec</small><b>{shot.title}</b></span>
        </button>
        {isOpen && settings(shot)}
      </li>;
    })}</ol>
    {leftOut.length > 0 && <>
      <h3>Left out</h3>
      <p>These aren't in the film. Putting one back keeps its trim, Transition and place.</p>
      <ul className="clip-list" aria-label="Left out">{leftOut.map(shot => <li key={shot.id}>
        <div className="clip-row">
          {picture(shot)}<span><small>{shot.duration.toFixed(1)} sec</small><b>{shot.title}</b></span>
          <button className="secondary-button" aria-label={"Put back " + shot.title} onClick={() => onPutBack(shot.id)}><Undo2 size={14}/> Put back</button>
        </div>
      </li>)}</ul>
    </>}
  </section>;
}
