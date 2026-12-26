import { useEffect, useRef } from "react";
import { ArrowLeft, ArrowRight } from "lucide-react";
import { filmPlaces, filmSeconds, formatMoment, type Shot } from "./edits";

/** Buttons that move the selected Clip. When it can't move further they do nothing, but keep the keyboard focus. */
export function MoveButtons({ canMove, onMove }: { canMove: (delta: -1 | 1) => boolean; onMove: (delta: -1 | 1) => void }) {
  const button = (delta: -1 | 1, name: string, Icon: typeof ArrowLeft) => {
    const possible = canMove(delta);
    return <button className="secondary-button" aria-label={name} title={name} aria-disabled={!possible} onClick={() => possible && onMove(delta)}><Icon size={15}/></button>;
  };
  return <div className="move-buttons">{button(-1, "Move earlier", ArrowLeft)}{button(1, "Move later", ArrowRight)}</div>;
}

type Props = {
  shots: Shot[];
  selected?: number;
  onSelect: (id: number) => void;
  canMove: (delta: -1 | 1) => boolean;
  onMove: (delta: -1 | 1) => void;
};

/** The film's Clips in order. Above each is the time it starts in the exported film. */
export function ClipStrip({ shots, selected, onSelect, canMove, onMove }: Props) {
  const places = filmPlaces(shots);
  const seconds = filmSeconds(shots);
  const index = places.findIndex(({ shot }) => shot.id === selected);
  const chosen = useRef<HTMLLIElement>(null);
  useEffect(() => { chosen.current?.scrollIntoView({ block: "nearest", inline: "nearest" }); }, [selected, index]);

  return <section className="clip-strip" role="group" aria-label="Clips in your film">
    <div className="strip-header">
      <MoveButtons canMove={canMove} onMove={onMove}/>
      <span>{places.length} {places.length === 1 ? "Clip" : "Clips"}</span>
      <span className="strip-length">Film length <time>{formatMoment(seconds)}</time></span>
    </div>
    <ol className="strip-clips">{places.map(({ shot, at }, place) => {
      const next = places[place + 1];
      const active = shot.id === selected;
      return <li key={shot.id} ref={active ? chosen : undefined} style={{ flexGrow: (next?.at ?? seconds) - at }}>
        <div className="strip-times"><time>{formatMoment(at)}</time>{!next && <time>{formatMoment(seconds)}</time>}</div>
        <button className="strip-clip" aria-current={active} title={shot.title} style={{ backgroundImage: `linear-gradient(0deg,rgba(0,0,0,.65),transparent),url(${shot.image})` }} onClick={() => onSelect(shot.id)}>
          <span>{place + 1}. {shot.title}</span><small>{shot.duration.toFixed(1)}s</small>
        </button>
      </li>;
    })}</ol>
  </section>;
}
