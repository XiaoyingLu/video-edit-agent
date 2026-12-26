import { useEffect, useRef, type RefObject } from "react";
import { Undo2 } from "lucide-react";
import type { Shot } from "./edits";

export const ClipPicture = ({ shot }: { shot: Shot }) => <span className="clip-picture" style={{ backgroundImage: `url(${shot.image})` }}/>;

/** Clips that aren't in the film, each with a button that puts it back. */
export function LeftOutClips({ shots, onPutBack }: { shots: Shot[]; onPutBack: (id: number) => void }) {
  const leftOut = shots.filter(shot => !shot.selected);
  if (!leftOut.length) return null;
  return <>
    <h3>Left out</h3>
    <p>These aren't in the film. Putting one back keeps its trim, Transition and place.</p>
    <ul className="clip-list" aria-label="Left out">{leftOut.map(shot => <li key={shot.id}>
      <div className="clip-row">
        <ClipPicture shot={shot}/><span><small>{shot.duration.toFixed(1)} sec</small><b>{shot.title}</b>{shot.note && <small>{shot.note}</small>}</span>
        <button className="secondary-button" aria-label={"Put back " + shot.title} onClick={() => onPutBack(shot.id)}><Undo2 size={14}/> Put back</button>
      </div>
    </li>)}</ul>
  </>;
}

/** Bring the open Clip's row into view by scrolling the panel only, so that the page stays still. */
export function useOpenRow<Row extends HTMLElement>(panel: RefObject<HTMLElement>, id: number | undefined, index: number, /** Whether the panel first opens at its top instead. */ startAtTop = false) {
  const openRow = useRef<Row>(null);
  const opened = useRef(!startAtTop);
  useEffect(() => {
    if (!opened.current) {
      opened.current = true;
      return;
    }
    const row = openRow.current?.getBoundingClientRect();
    const view = panel.current?.getBoundingClientRect();
    if (!row || !view) return;
    if (row.top < view.top || row.height > view.height) panel.current!.scrollTop += row.top - view.top;
    else if (row.bottom > view.bottom) panel.current!.scrollTop += row.bottom - view.bottom;
  }, [id, index]);
  return openRow;
}
