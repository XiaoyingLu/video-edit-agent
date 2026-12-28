import type { RefObject } from "react";
import { RefreshCw, Scissors, Trash2 } from "lucide-react";
import { ClipPicture, LeftOutClips, useOpenRow } from "./ClipList";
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
  canMove: (delta: -1 | 1) => boolean;
  onMove: (delta: -1 | 1) => void;
  onSplit: () => void;
  onLeaveOut: () => void;
  onPutBack: (id: number) => void;
  /** Try again to describe the Scenes without a description. Missing while that can't start. */
  onDescribeAgain?: () => void;
};

/** Every Clip in the film, with the selected one open to change, and those left out below. */
export function ClipsTool({ panel, shots, scenes, open, onSelect, onTrim, onTransition, canMove, onMove, onSplit, onLeaveOut, onPutBack, onDescribeAgain }: Props) {
  const inFilm = filmShots(shots);
  const index = inFilm.findIndex(shot => shot.id === open?.id);
  const openRow = useOpenRow<HTMLLIElement>(panel, open?.id, index);

  const settings = (shot: Shot) => {
    const first = index === 0;
    return <div className="clip-settings">
      {shot.undescribed && <>
        <p>The AI couldn't describe this Scene, so its stories leave it out. You can still use it.</p>
        <div className="clip-actions"><button className="secondary-button" disabled={!onDescribeAgain} onClick={onDescribeAgain}><RefreshCw size={14}/> Try again</button></div>
      </>}
      <TrimFields key={shot.id} shot={shot} limits={trimLimits(scenes, shot)} onTrim={onTrim}/>
      <label>Transition into this Clip
        <select className="text-input" disabled={first} value={first ? "Cut" : shot.transition} onChange={event => onTransition(event.target.value)}>{transitions.map(name => <option key={name}>{name}</option>)}</select>
      </label>
      {first && <p>The first Clip always enters with a Cut.{shot.transition !== "Cut" && ` “${shot.transition}” is kept in case you move it.`}</p>}
      <div className="clip-actions">
        <MoveButtons canMove={canMove} onMove={onMove}/>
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
          <ClipPicture shot={shot}/><span><small>Clip {place + 1} · {shot.duration.toFixed(1)} sec</small><b>{shot.title}</b></span>
        </button>
        {isOpen && settings(shot)}
      </li>;
    })}</ol>
    <LeftOutClips shots={shots} onPutBack={onPutBack}/>
  </section>;
}
